from __future__ import annotations

import json
import logging
from typing import Any, Optional

from core.knowledge.bm25 import BM25Index
from core.knowledge.context import ContextBuilder
from core.knowledge.embedder import EmbeddingService
from core.knowledge.metrics import RetrievalMetrics
from core.knowledge.reranker import Reranker
from core.knowledge.retrieval import HybridRetriever
from core.knowledge.vector_store import _cosine_similarity
from database.sqlite.connection import get_connection, release_connection
from modules.rag.engine import RAGEngine
from modules.rag.metrics import default_metrics

logger = logging.getLogger(__name__)

AREA_POR_ROLE = {
    "admin": "Administração",
    "tech": "Tecnologia",
    "security": "Segurança",
    "marketing": "Marketing",
    "finance": "Financeiro",
    "legal": "Jurídico",
    "rh": "Recursos Humanos",
    "user": "Geral",
}


def _departamento_do_usuario(username: str) -> str | None:
    from modules.permissions.rbac import get_user_roles

    roles = get_user_roles(username)
    for r in roles:
        if r["name"] == "admin":
            return None
        area = AREA_POR_ROLE.get(r["name"])
        if area:
            return area
    return "Geral"


def _is_admin_safe(username: str) -> bool:
    try:
        from modules.permissions.rbac import is_admin

        return bool(is_admin(username))
    except Exception:
        return False


class SemanticSearch:
    """Busca híbrida (BM25 + vetorial) com ACL e contexto citável.

    A busca opera sobre os chunks persistidos em SQLite e seus embeddings
    versionados em ``chunk_embeddings``. Se o modelo de embeddings não estiver
    disponível, degrada explicitamente para BM25 (sem vetores falsos) e
    registra ``embedding_unavailable`` nas métricas.
    """

    def __init__(
        self,
        embedder: EmbeddingService | None = None,
        reranker: Reranker | None = None,
        metrics: RetrievalMetrics | None = None,
        engine: Any = None,
        *,
        candidate_k: int = 20,
        rrf_k: int = 60,
        max_context_chars: int | None = None,
    ) -> None:
        self.engine = engine or RAGEngine()
        self.embedder = embedder or EmbeddingService()
        self._reranker = reranker or Reranker()
        self.metrics = metrics or default_metrics
        self._candidate_k = candidate_k
        self._rrf_k = rrf_k
        self._max_context_chars = max_context_chars
        self._context_builder = ContextBuilder(max_chars=max_context_chars or 4000)

    def _context_budget(self) -> int:
        if self._max_context_chars:
            return self._max_context_chars
        try:
            from core.config import get_settings

            return int(getattr(get_settings(), "rag_max_context_chars", 4000) or 4000)
        except Exception:
            return 4000

    def _fetch_authorized_chunks(
        self,
        username: str,
        *,
        is_admin: bool,
    ) -> dict[str, dict[str, Any]]:
        conn = get_connection()
        try:
            cursor = conn.cursor()
            params: list[Any] = []
            sql = (
                "SELECT dc.id AS chunk_id, dc.document_id, dc.chunk_index, dc.content, "
                "d.original_name, d.file_type, d.username, d.department "
                "FROM document_chunks dc JOIN documents d ON d.id = dc.document_id "
            )
            if not is_admin:
                sql += "WHERE d.username = ? "
                params.append(username)
            sql += "ORDER BY dc.created_at ASC, dc.chunk_index ASC"
            rows = cursor.execute(sql, tuple(params)).fetchall()
            chunks: dict[str, dict[str, Any]] = {}
            for row in rows:
                chunk_id = str(row["chunk_id"])
                chunks[chunk_id] = {
                    "id": chunk_id,
                    "content": row["content"],
                    "metadata": {
                        "filename": row["original_name"],
                        "file_type": row["file_type"],
                        "username": row["username"],
                        "department": row["department"],
                        "document_id": row["document_id"],
                        "doc_id": row["document_id"],
                        "chunk_id": chunk_id,
                        "chunk_index": row["chunk_index"],
                    },
                }
            return chunks
        finally:
            release_connection(conn)

    def _lexical(
        self,
        query: str,
        limit: int,
        chunks: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not chunks:
            return []
        index = BM25Index(list(chunks.values()))
        results = index.search(query, k=limit)
        for item in results:
            raw = float(item.get("bm25_score", 0.0))
            item["score"] = round(raw / (raw + 1.0), 6) if raw > 0 else 0.0
        return results

    def _vector(
        self,
        query: str,
        limit: int,
        username: str,
        is_admin: bool,
        chunks: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not chunks:
            return []
        # Pode levantar EmbeddingUnavailableError: HybridRetriever degrada para
        # lexical e contabiliza a indisponibilidade.
        query_vector = self.embedder.embed_query(query)
        version = self.embedder.version
        conn = get_connection()
        try:
            cursor = conn.cursor()
            params: list[Any] = [version]
            sql = (
                "SELECT ce.chunk_id, ce.vector_json "
                "FROM chunk_embeddings ce "
                "JOIN document_chunks dc ON dc.id = ce.chunk_id "
                "JOIN documents d ON d.id = dc.document_id "
                "WHERE ce.embedding_version = ? "
            )
            if not is_admin:
                sql += "AND d.username = ? "
                params.append(username)
            rows = cursor.execute(sql, tuple(params)).fetchall()
        finally:
            release_connection(conn)

        scored: list[dict[str, Any]] = []
        for row in rows:
            chunk_id = str(row["chunk_id"])
            chunk = chunks.get(chunk_id)
            if not chunk:
                continue
            try:
                vector = json.loads(row["vector_json"])
            except Exception:
                continue
            if len(vector) != len(query_vector):
                continue
            similarity = float(_cosine_similarity(query_vector, vector))
            item = dict(chunk)
            item["metadata"] = dict(chunk["metadata"])
            item["vector_score"] = round(similarity, 6)
            item["score"] = round(similarity, 6)
            scored.append(item)
        scored.sort(key=lambda item: (-item["score"], item["id"]))
        return scored[: max(1, int(limit))]

    def search(
        self,
        query: str,
        n_results: int = 5,
        username: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        # Fail closed: sem identidade não há como aplicar ACL.
        if not query or not username:
            return []
        is_admin = _is_admin_safe(username)
        chunks = self._fetch_authorized_chunks(username, is_admin=is_admin)
        if not chunks:
            return []

        allowed_ids = set(chunks.keys())

        def access_filter(item: dict[str, Any]) -> bool:
            item_id = item.get("id")
            if item_id not in allowed_ids:
                return False
            owner = (item.get("metadata") or {}).get("username")
            return is_admin or owner == username

        retriever = HybridRetriever(
            lexical_search=lambda q, limit: self._lexical(q, limit, chunks),
            vector_search=lambda q, limit: self._vector(
                q, limit, username, is_admin, chunks
            ),
            reranker=self._reranker,
            metrics=self.metrics,
            candidate_k=self._candidate_k,
            rrf_k=self._rrf_k,
            id_resolver=lambda item: str(item.get("id")),
        )
        return retriever.search(query, k=n_results, access_filter=access_filter)

    def _fallback_search(
        self,
        query: str,
        username: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        """Compatibilidade: busca lexical BM25 respeitando o mesmo ACL."""
        if not query or not username:
            return []
        is_admin = _is_admin_safe(username)
        chunks = self._fetch_authorized_chunks(username, is_admin=is_admin)
        return self._lexical(query, 5, chunks)

    def search_with_context(
        self,
        query: str,
        n_results: int = 5,
        username: Optional[str] = None,
    ) -> str:
        results = self.search(query, n_results, username)
        if not results:
            return ""
        builder = ContextBuilder(
            max_chars=self._context_budget(),
            separator="\n\n---\n\n",
        )
        return builder.build(results)

    def stats(self) -> dict[str, Any]:
        return {
            "metrics": self.metrics.snapshot(),
            "embedding_model": self.embedder.model_name,
            "embedding_version": self.embedder.version,
            "embedding_available": self.embedder.available,
            "reranker": "enabled" if getattr(self._reranker, "enabled", False) else "disabled",
        }
