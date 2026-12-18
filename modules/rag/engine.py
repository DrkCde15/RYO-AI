from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Optional

from core.knowledge.embedder import EmbeddingService

logger = logging.getLogger(__name__)

CHROMA_PERSIST_DIR = Path(__file__).resolve().parent.parent.parent / "chroma_db"


class _EmbeddingFunctionAdapter:
    """Adapta o ``EmbeddingService`` real à interface do ChromaDB.

    Não existe fallback por hash/MD5: sem modelo real, o erro
    ``EmbeddingUnavailableError`` é propagado.
    """

    def __init__(self, embedder: EmbeddingService) -> None:
        self._embedder = embedder

    def __call__(self, input=None, texts=None, **kwargs):  # noqa: A002
        values = input if input is not None else texts
        if values is None:
            values = kwargs.get("documents") or []
        if isinstance(values, str):
            values = [values]
        return self._embedder.embed_documents(list(values))


class RAGEngine:
    def __init__(
        self,
        persist_directory: Optional[str] = None,
        embedder: EmbeddingService | None = None,
    ):
        self.persist_directory = persist_directory or str(CHROMA_PERSIST_DIR)
        self._chroma_client = None
        self._collection = None
        self._embedder = embedder or EmbeddingService()
        self._embedding_function = _EmbeddingFunctionAdapter(self._embedder)

    @property
    def embedding_version(self) -> str:
        return self._embedder.version

    def _lazy_init(self):
        if self._chroma_client is not None:
            return
        try:
            import chromadb
            from chromadb.config import Settings

            self._chroma_client = chromadb.PersistentClient(
                path=self.persist_directory,
                settings=Settings(anonymized_telemetry=False),
            )
            self._collection = self._chroma_client.get_or_create_collection(
                name="ryo_documents",
                embedding_function=self._embedding_function,
            )
        except ImportError as exc:
            raise ImportError(
                "chromadb não instalado. Execute: pip install chromadb"
            ) from exc

    def index_document(
        self,
        doc_id: str,
        chunks: list[str],
        metadata: Optional[dict] = None,
    ):
        self._lazy_init()
        if not chunks:
            return

        metadata = metadata or {}
        ids = [f"{doc_id}_chunk_{i}" for i in range(len(chunks))]
        vectors = self._embedder.embed_documents(chunks)
        version = self._embedder.version
        metadatas = [
            {
                **metadata,
                "doc_id": doc_id,
                "chunk_index": i,
                "embedding_version": version,
            }
            for i in range(len(chunks))
        ]

        self._collection.add(
            documents=chunks,
            ids=ids,
            metadatas=metadatas,
            embeddings=vectors,
        )

    def search(
        self,
        query: str,
        n_results: int = 5,
        filter_doc_id: Optional[str] = None,
        department: Optional[str] = None,
        username: Optional[str] = None,
    ):
        self._lazy_init()
        where: dict[str, Any] = {}
        if filter_doc_id:
            where["doc_id"] = filter_doc_id
        if username:
            try:
                from modules.permissions.rbac import is_admin

                admin = bool(is_admin(username))
            except Exception:
                admin = False
            if admin:
                if department:
                    where["department"] = department
            else:
                # Fail closed: usuário comum só acessa os próprios documentos,
                # independentemente de departamento.
                where["username"] = username
                if department:
                    where["department"] = department
        elif department:
            where["department"] = department
        where = where if where else None

        query_embedding = self._embedder.embed_query(query)
        results = self._collection.query(
            query_embeddings=[query_embedding],
            n_results=n_results,
            where=where,
        )

        documents = results.get("documents", [[]])[0] if results.get("documents") else []
        metadatas = results.get("metadatas", [[]])[0] if results.get("metadatas") else []
        distances = results.get("distances", [[]])[0] if results.get("distances") else []
        ids = results.get("ids", [[]])[0] if results.get("ids") else []
        current_version = self._embedder.version

        output = []
        for i in range(len(documents)):
            metadata = dict(metadatas[i]) if i < len(metadatas) and metadatas[i] else {}
            stored_version = metadata.get("embedding_version")
            if stored_version is not None and stored_version != current_version:
                # Vetor de outra versão de modelo: requer reindexação.
                continue
            score = 1.0 - distances[i] if i < len(distances) else 0.0
            output.append({
                "id": ids[i] if i < len(ids) else None,
                "content": documents[i],
                "metadata": metadata,
                "score": score,
                "vector_score": score,
            })
        return output

    def delete_document(self, doc_id: str):
        self._lazy_init()
        self._collection.delete(where={"doc_id": doc_id})

    def list_documents(self) -> list[str]:
        self._lazy_init()
        all_metadata = self._collection.get()["metadatas"]
        doc_ids = set()
        for m in all_metadata or []:
            if m and "doc_id" in m:
                doc_ids.add(m["doc_id"])
        return sorted(doc_ids)

    def get_collection_stats(self) -> dict:
        self._lazy_init()
        count = self._collection.count()
        return {
            "total_chunks": count,
            "collection_name": "ryo_documents",
            "embedding_version": self._embedder.version,
        }
