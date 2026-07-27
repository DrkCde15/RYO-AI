from __future__ import annotations

import logging
from typing import Any

from core.knowledge.chunker import chunk_by_paragraphs
from core.knowledge.vector_store import VectorStore

logger = logging.getLogger(__name__)


class RAGService:
    def __init__(self, vector_store: VectorStore | None = None) -> None:
        self._store = vector_store or VectorStore()

    def index(self, doc_id: str, text: str, metadata: dict[str, Any] | None = None) -> int:
        chunks = chunk_by_paragraphs(text)
        if not chunks:
            return 0

        ids = [f"{doc_id}_chunk_{c['index']}" for c in chunks]
        documents = [c["content"] for c in chunks]
        metadatas = [
            {**(metadata or {}), "doc_id": doc_id, "chunk_index": c["index"]}
            for c in chunks
        ]
        self._store.add(ids, documents, metadatas)
        return len(chunks)

    def search(self, query: str, n_results: int = 5,
               department: str | None = None,
               username: str | None = None) -> list[dict[str, Any]]:
        where: dict[str, Any] = {}
        if department:
            where["department"] = department
        if username and not department:
            where["username"] = username

        try:
            results = self._store.search(query, n_results=n_results, where=where or None)
        except ImportError:
            return []
        except Exception:
            return []

        reranked = self._rerank(query, results)
        return reranked

    def search_with_context(self, query: str, n_results: int = 5,
                            department: str | None = None,
                            username: str | None = None) -> str:
        results = self.search(query, n_results, department, username)
        if not results:
            return ""

        parts = []
        for r in results:
            filename = r["metadata"].get("filename", "desconhecido")
            parts.append(f"[Fonte: {filename}]\n{r['content']}")

        return "\n\n---\n\n".join(parts)

    @staticmethod
    def _rerank(query: str, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        query_lower = query.lower()
        for r in results:
            content = r["content"].lower()
            keyword_score = sum(1 for word in query_lower.split() if word in content) / max(len(query_lower.split()), 1)
            r["_keyword_score"] = keyword_score
            r["score"] = (r["score"] * 0.7) + (keyword_score * 0.3)

        results.sort(key=lambda x: x["score"], reverse=True)
        for r in results:
            r.pop("_keyword_score", None)
        return results
