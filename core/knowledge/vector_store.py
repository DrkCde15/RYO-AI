from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from core.knowledge.embedder import EmbeddingService

logger = logging.getLogger(__name__)

CHROMA_PERSIST_DIR = Path(__file__).resolve().parent.parent.parent / "chroma_db"


class VectorStore:
    def __init__(self, collection_name: str = "ryo_documents",
                 persist_dir: str = "", embedder: EmbeddingService | None = None) -> None:
        self._collection_name = collection_name
        self._persist_dir = persist_dir or str(CHROMA_PERSIST_DIR)
        self._embedder = embedder or EmbeddingService()
        self._client: Any = None
        self._collection: Any = None

    def _lazy_init(self) -> None:
        if self._collection is not None:
            return
        try:
            import chromadb
            from chromadb.config import Settings

            self._client = chromadb.PersistentClient(
                path=self._persist_dir,
                settings=Settings(anonymized_telemetry=False),
            )

            try:
                from chromadb.utils.embedding_functions import EmbeddingFunction

                class CoreEmbeddingFunction(EmbeddingFunction):
                    def __init__(self, embedder: EmbeddingService) -> None:
                        self._embedder = embedder

                    def __call__(self, texts: list[str]) -> list[list[float]]:
                        return self._embedder.embed(texts)

                ef = CoreEmbeddingFunction(self._embedder)
            except Exception:
                ef = None

            self._collection = self._client.get_or_create_collection(
                name=self._collection_name,
                embedding_function=ef,
            )
            logger.debug("Vector store ready: %s (%s)", self._collection_name, self._persist_dir)
        except ImportError:
            raise ImportError("chromadb not installed. Run: pip install chromadb")

    def add(self, ids: list[str], documents: list[str], metadatas: list[dict] | None = None) -> None:
        self._lazy_init()
        self._collection.add(documents=documents, ids=ids, metadatas=metadatas)

    def search(self, query: str, n_results: int = 5,
               where: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        self._lazy_init()
        results = self._collection.query(
            query_texts=[query],
            n_results=n_results,
            where=where,
        )
        docs = results.get("documents", [[]])[0] or []
        metas = results.get("metadatas", [[]])[0] or []
        dists = results.get("distances", [[]])[0] or []
        return [
            {"content": docs[i], "metadata": metas[i] or {}, "score": 1.0 - (dists[i] if i < len(dists) else 0.0)}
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
        for m in metas:
            if m and "doc_id" in m:
                doc_ids.add(m["doc_id"])
        return sorted(doc_ids)
