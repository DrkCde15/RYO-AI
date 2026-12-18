from __future__ import annotations

import hashlib
import logging
from typing import Any

from core.exceptions import EmbeddingUnavailableError
from core.knowledge.bm25 import BM25Index
from core.knowledge.chunker import chunk_by_paragraphs
from core.knowledge.context import ContextBuilder
from core.knowledge.embedder import EmbeddingService
from core.knowledge.metrics import RetrievalMetrics
from core.knowledge.reranker import LexicalReranker, Reranker
from core.knowledge.retrieval import HybridRetriever
from core.knowledge.vector_store import VectorStore

logger = logging.getLogger(__name__)


def _content_hash(text: str) -> str:
    return hashlib.sha256(" ".join(text.split()).encode("utf-8")).hexdigest()


def _is_admin_safe(username: str) -> bool:
    try:
        from modules.permissions.rbac import is_admin

        return bool(is_admin(username))
    except Exception:
        # Fail closed: sem RBAC disponível, trata como usuário comum.
        return False


class RAGService:
    """Pipeline RAG real: lexical BM25 + vetorial + RRF + reranker + contexto.

    - Sem fallback de embeddings por hash: se o backend vetorial/modelo não
      estiver disponível, a busca opera em modo lexical (BM25 real) e registra
      a indisponibilidade nas métricas.
    - Versionamento: metadados carregam ``embedding_version``; ``reindex``
      recalcula vetores com a versão atual do modelo.
    - ACL: por padrão documentos são visíveis ao dono ou a admins, de forma
      consistente com ``modules.rag.processor.pode_acessar_documento``.
    """

    def __init__(
        self,
        vector_store: Any = None,
        embedder: EmbeddingService | None = None,
        reranker: Reranker | None = None,
        metrics: RetrievalMetrics | None = None,
        context_builder: ContextBuilder | None = None,
        *,
        candidate_k: int = 20,
        rrf_k: int = 60,
    ) -> None:
        self._embedder = embedder or getattr(vector_store, "embedder", None) or EmbeddingService()
        self._store = vector_store if vector_store is not None else VectorStore(embedder=self._embedder)
        self._reranker = reranker or Reranker()
        self._metrics = metrics or RetrievalMetrics()
        self._context_builder = context_builder or ContextBuilder()
        self._chunks: dict[str, dict[str, Any]] = {}
        self._candidate_k = max(1, int(candidate_k))
        self._rrf_k = int(rrf_k)
        self._last_embedding_error: str = ""

    @property
    def metrics(self) -> RetrievalMetrics:
        return self._metrics

    @property
    def embedder(self) -> EmbeddingService:
        return self._embedder

    @property
    def last_embedding_error(self) -> str:
        return self._last_embedding_error

    @staticmethod
    def _owner_allowed(metadata: dict[str, Any], username: str | None) -> bool:
        # Fail closed: sem identidade não há como confirmar propriedade.
        if not username:
            return False
        if _is_admin_safe(username):
            return True
        return metadata.get("username") == username

    def _allowed_filter(
        self,
        username: str | None,
        department: str | None,
    ):
        # Fail closed: sem identidade não há como aplicar ACL.
        if not username:
            return lambda item: False
        is_admin = _is_admin_safe(username)

        def allowed(item: dict[str, Any]) -> bool:
            metadata = item.get("metadata") or {}
            if not is_admin and metadata.get("username") != username:
                return False
            if department and metadata.get("department") not in (None, "", department):
                return False
            return True

        return allowed

    def _lexical_search(
        self,
        query: str,
        limit: int,
        allowed,
    ) -> list[dict[str, Any]]:
        corpus = [
            {
                "id": chunk_id,
                "content": chunk["content"],
                "metadata": dict(chunk.get("metadata") or {}),
            }
            for chunk_id, chunk in self._chunks.items()
            if allowed(chunk)
        ]
        if not corpus:
            return []
        index = BM25Index(corpus)
        return index.search(query, k=limit)

    def index(
        self,
        doc_id: str,
        text: str,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        # Reindexação do mesmo doc substitui chunks antigos (idempotente).
        self.delete_document(doc_id)
        chunks = chunk_by_paragraphs(text)
        if not chunks:
            return 0

        base_metadata = dict(metadata or {})
        seen_hashes: set[str] = set()
        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict[str, Any]] = []
        for chunk in chunks:
            content = chunk["content"]
            digest = _content_hash(content)
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
            chunk_id = f"{doc_id}_chunk_{chunk['index']}"
            chunk_meta = {
                **base_metadata,
                "doc_id": doc_id,
                "chunk_index": chunk["index"],
                "content_hash": digest,
            }
            ids.append(chunk_id)
            documents.append(content)
            metadatas.append(chunk_meta)
            self._chunks[chunk_id] = {
                "id": chunk_id,
                "content": content,
                "metadata": dict(chunk_meta),
            }

        if not ids:
            return 0

        vectors: list[list[float]] | None = None
        try:
            vectors = self._embedder.embed_documents(documents)
        except EmbeddingUnavailableError as exc:
            self._last_embedding_error = str(exc)
            self._metrics.record_ingestion(duplicate=False, chunks=len(ids), embedded=0)
            logger.warning("Indexação lexical de %s sem embeddings: %s", doc_id, exc)
            return len(ids)
        except Exception as exc:
            self._last_embedding_error = str(exc)
            logger.warning("Falha ao gerar embeddings para %s: %s", doc_id, exc)
            self._metrics.record_ingestion(duplicate=False, chunks=len(ids), embedded=0)
            return len(ids)

        version = self._embedder.version
        store_metadatas = [
            {**meta, "embedding_version": version}
            for meta in metadatas
        ]

        try:
            self._store.add(ids, documents, store_metadatas, embeddings=vectors)
            for chunk_id, meta in zip(ids, store_metadatas):
                self._chunks[chunk_id]["metadata"] = dict(meta)
            embedded = len(ids)
        except (ImportError, EmbeddingUnavailableError) as exc:
            self._last_embedding_error = str(exc)
            embedded = 0
            logger.warning("Vector store indisponível (%s); chunks ficam lexicais.", exc)
        except Exception as exc:
            embedded = 0
            self._last_embedding_error = str(exc)
            logger.warning("Falha ao gravar no vector store: %s", exc)

        self._metrics.record_ingestion(duplicate=False, chunks=len(ids), embedded=embedded)
        return len(ids)

    def delete_document(self, doc_id: str) -> None:
        for chunk_id in [
            cid for cid, chunk in self._chunks.items()
            if (chunk.get("metadata") or {}).get("doc_id") == doc_id
        ]:
            self._chunks.pop(chunk_id, None)
        try:
            self._store.delete({"doc_id": doc_id})
        except ImportError:
            pass
        except Exception as exc:
            logger.debug("Falha ao remover vetores de %s: %s", doc_id, exc)

    def search(
        self,
        query: str,
        n_results: int = 5,
        department: str | None = None,
        username: str | None = None,
    ) -> list[dict[str, Any]]:
        if not username:
            return []
        allowed = self._allowed_filter(username, department)
        is_admin = _is_admin_safe(username)
        where: dict[str, Any] = {}
        if username and not is_admin:
            where["username"] = username
        if department:
            where["department"] = department

        def lexical(query_text: str, limit: int) -> list[dict[str, Any]]:
            return self._lexical_search(query_text, limit, allowed)

        def vector(query_text: str, limit: int) -> list[dict[str, Any]]:
            try:
                results = self._store.search(
                    query_text,
                    n_results=limit,
                    where=where or None,
                )
            except ImportError as exc:
                raise EmbeddingUnavailableError(
                    "Backend vetorial indisponível (chromadb não instalado)."
                ) from exc
            enriched: list[dict[str, Any]] = []
            for item in results:
                item = dict(item)
                metadata = dict(item.get("metadata") or {})
                item.setdefault("id", f"{metadata.get('doc_id', 'doc')}_chunk_{metadata.get('chunk_index', 0)}")
                item["metadata"] = metadata
                enriched.append(item)
            return enriched

        retriever = HybridRetriever(
            lexical_search=lexical,
            vector_search=vector,
            reranker=self._reranker,
            metrics=self._metrics,
            candidate_k=self._candidate_k,
            rrf_k=self._rrf_k,
        )
        return retriever.search(query, k=n_results, access_filter=allowed)

    def search_with_context(
        self,
        query: str,
        n_results: int = 5,
        department: str | None = None,
        username: str | None = None,
        *,
        max_chars: int | None = None,
        max_tokens: int | None = None,
    ) -> str:
        results = self.search(query, n_results, department, username)
        if not results:
            return ""
        return self._context_builder.build(
            results, max_chars=max_chars, max_tokens=max_tokens
        )

    @staticmethod
    def _rerank(query: str, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return LexicalReranker().rerank(query, results)

    def reindex(self, doc_id: str | None = None) -> int:
        targets = [
            (cid, chunk)
            for cid, chunk in self._chunks.items()
            if doc_id is None or (chunk.get("metadata") or {}).get("doc_id") == doc_id
        ]
        if not targets:
            return 0
        # Agrupa por documento para substituir vetores de forma limpa.
        by_doc: dict[str, list[tuple[str, dict[str, Any]]]] = {}
        for cid, chunk in targets:
            current_doc_id = str((chunk.get("metadata") or {}).get("doc_id", ""))
            by_doc.setdefault(current_doc_id, []).append((cid, chunk))

        reindexed = 0
        for current_doc_id, entries in by_doc.items():
            ids = [cid for cid, _ in entries]
            documents = [chunk["content"] for _, chunk in entries]
            try:
                vectors = self._embedder.embed_documents(documents)
            except Exception as exc:
                # Sem embeddings não é possível reindexar vetores: preserva os
                # dados atuais e expõe o erro de forma explícita.
                self._last_embedding_error = str(exc)
                logger.warning(
                    "Falha ao gerar embeddings no reindex de %s: %s",
                    current_doc_id,
                    exc,
                )
                continue
            version = self._embedder.version
            metadatas: list[dict[str, Any]] = []
            for _, chunk in entries:
                metadata = {
                    **(chunk.get("metadata") or {}),
                    "embedding_version": version,
                }
                metadatas.append(metadata)
            try:
                try:
                    self._store.delete({"doc_id": current_doc_id})
                except Exception:
                    pass
                self._store.add(ids, documents, metadatas, embeddings=vectors)
            except Exception as exc:
                self._last_embedding_error = str(exc)
                logger.warning(
                    "Falha ao gravar vetores no reindex de %s: %s",
                    current_doc_id,
                    exc,
                )
                continue
            for (_, chunk), metadata in zip(entries, metadatas):
                chunk["metadata"] = metadata
            reindexed += len(ids)
        self._metrics.record_reindex(reindexed)
        return reindexed

    def reindex_all(self) -> int:
        return self.reindex(None)

    def stats(self) -> dict[str, Any]:
        store_count: Any = None
        store_error = ""
        try:
            store_count = self._store.count()
        except Exception as exc:
            store_error = str(exc)
        doc_ids = {
            (chunk.get("metadata") or {}).get("doc_id")
            for chunk in self._chunks.values()
        }
        return {
            "chunks": len(self._chunks),
            "documents": len({d for d in doc_ids if d}),
            "embedding_version": self._embedder.version,
            "embedding_available": self._embedder.available,
            "last_embedding_error": self._last_embedding_error,
            "vector_store_count": store_count,
            "vector_store_error": store_error,
            "metrics": self._metrics.snapshot(),
        }
