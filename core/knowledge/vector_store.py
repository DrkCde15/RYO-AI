from __future__ import annotations

import logging
import math
from pathlib import Path
from typing import Any, Sequence

from core.knowledge.embedder import EmbeddingService

logger = logging.getLogger(__name__)

CHROMA_PERSIST_DIR = Path(__file__).resolve().parent.parent.parent / "chroma_db"


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


class InMemoryVectorStore:
    """Backend vetorial em memória com similaridade de cosseno real.

    Útil para testes, execuções efêmeras e ambientes sem ChromaDB. Os vetores
    vêm sempre do ``EmbeddingService`` configurado (ou são fornecidos
    explicitamente); não há geração sintética de vetores.
    """

    def __init__(
        self,
        collection_name: str = "ryo_documents",
        embedder: EmbeddingService | None = None,
    ) -> None:
        self._collection_name = collection_name
        self._embedder = embedder or EmbeddingService()
        self._items: dict[str, dict[str, Any]] = {}

    @property
    def embedder(self) -> EmbeddingService:
        return self._embedder

    def add(
        self,
        ids: list[str],
        documents: list[str],
        metadatas: list[dict[str, Any]] | None = None,
        embeddings: list[list[float]] | None = None,
    ) -> None:
        if not ids:
            return
        if len(ids) != len(documents):
            raise ValueError("ids e documents devem ter o mesmo tamanho")
        if embeddings is None:
            embeddings = self._embedder.embed_documents(documents)
        if len(embeddings) != len(documents):
            raise ValueError("embeddings e documents devem ter o mesmo tamanho")
        metadatas = metadatas or [{} for _ in documents]
        version = self._embedder.version if self._embedder else ""
        for item_id, content, metadata, vector in zip(ids, documents, metadatas, embeddings):
            meta = dict(metadata or {})
            meta.setdefault("embedding_version", version)
            self._items[str(item_id)] = {
                "id": str(item_id),
                "content": content,
                "metadata": meta,
                "vector": [float(v) for v in vector],
            }

    @staticmethod
    def _matches(metadata: dict[str, Any], where: dict[str, Any] | None) -> bool:
        if not where:
            return True
        return all(metadata.get(key) == value for key, value in where.items())

    def search(
        self,
        query: str,
        n_results: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        if not self._items:
            return []
        query_vector = self._embedder.embed_query(query)
        scored: list[dict[str, Any]] = []
        for item in self._items.values():
            if not self._matches(item["metadata"], where):
                continue
            vector = item["vector"]
            if len(vector) != len(query_vector):
                continue
            score = _cosine_similarity(query_vector, vector)
            scored.append({
                "id": item["id"],
                "content": item["content"],
                "metadata": dict(item["metadata"]),
                "score": score,
                "vector_score": score,
            })
        scored.sort(key=lambda entry: (-entry["score"], entry["id"]))
        return scored[: max(0, int(n_results))]

    def delete(self, where: dict[str, Any]) -> None:
        to_delete = [
            item_id
            for item_id, item in self._items.items()
            if self._matches(item["metadata"], where)
        ]
        for item_id in to_delete:
            self._items.pop(item_id, None)

    def count(self) -> int:
        return len(self._items)

    def list_document_ids(self) -> list[str]:
        return sorted({
            str(item["metadata"]["doc_id"])
            for item in self._items.values()
            if item["metadata"].get("doc_id")
        })

    def clear(self) -> None:
        self._items.clear()


class VectorStore:
    """Wrapper ChromaDB com embeddings explícitos do ``EmbeddingService``.

    A coleção não usa a função de embedding default do Chroma: todos os
    vetores são calculados pelo mesmo serviço (mesma versão de modelo) na
    indexação e na consulta, evitando incompatibilidade de espaços vetoriais.
    """

    def __init__(
        self,
        collection_name: str = "ryo_documents",
        persist_dir: str = "",
        embedder: EmbeddingService | None = None,
    ) -> None:
        self._collection_name = collection_name
        self._persist_dir = persist_dir or str(CHROMA_PERSIST_DIR)
        self._embedder = embedder or EmbeddingService()
        self._client: Any = None
        self._collection: Any = None

    @property
    def embedder(self) -> EmbeddingService:
        return self._embedder

    def _lazy_init(self) -> None:
        if self._collection is not None:
            return
        try:
            import chromadb
            from chromadb.config import Settings
        except ImportError as exc:
            raise ImportError("chromadb not installed. Run: pip install chromadb") from exc

        self._client = chromadb.PersistentClient(
            path=self._persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )
        self._collection = self._client.get_or_create_collection(
            name=self._collection_name,
        )
        logger.debug("Vector store ready: %s (%s)", self._collection_name, self._persist_dir)

    def add(
        self,
        ids: list[str],
        documents: list[str],
        metadatas: list[dict] | None = None,
        embeddings: list[list[float]] | None = None,
    ) -> None:
        self._lazy_init()
        if not ids:
            return
        if embeddings is None:
            embeddings = self._embedder.embed_documents(documents)
        version = self._embedder.version
        metas = []
        for meta in (metadatas or [{} for _ in documents]):
            merged = dict(meta or {})
            merged.setdefault("embedding_version", version)
            metas.append(merged)
        self._collection.add(
            ids=ids,
            documents=documents,
            metadatas=metas,
            embeddings=embeddings,
        )

    def search(
        self,
        query: str,
        n_results: int = 5,
        where: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        self._lazy_init()
        query_embedding = self._embedder.embed_query(query)
        results = self._collection.query(
            query_embeddings=[query_embedding],
            n_results=max(1, int(n_results)),
            where=where,
        )
        docs = results.get("documents", [[]])[0] or []
        metas = results.get("metadatas", [[]])[0] or []
        dists = results.get("distances", [[]])[0] or []
        ids = results.get("ids", [[]])[0] or []
        return [
            {
                "id": ids[i] if i < len(ids) else None,
                "content": docs[i],
                "metadata": metas[i] or {},
                "score": 1.0 - (dists[i] if i < len(dists) else 0.0),
                "vector_score": 1.0 - (dists[i] if i < len(dists) else 0.0),
            }
            for i in range(len(docs))
        ]

    def delete(self, where: dict[str, Any]) -> None:
        self._lazy_init()
        self._collection.delete(where=where)

    def count(self) -> int:
        self._lazy_init()
        return self._collection.count()

    def list_document_ids(self) -> list[str]:
        self._lazy_init()
        metas = self._collection.get()["metadatas"]
        doc_ids: set[str] = set()
        for m in metas or []:
            if m and "doc_id" in m:
                doc_ids.add(str(m["doc_id"]))
        return sorted(doc_ids)
