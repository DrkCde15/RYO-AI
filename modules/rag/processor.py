import hashlib
import logging
import re
import uuid
from pathlib import Path
from typing import Any, Optional

from core.exceptions import EmbeddingUnavailableError
from core.knowledge.chunker import chunk_by_paragraphs
from core.knowledge.embedder import EmbeddingService
from database.sqlite.connection import get_connection, release_connection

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


def _is_admin(username: str) -> bool:
    try:
        from modules.permissions.rbac import is_admin

        return bool(is_admin(username))
    except Exception:
        return False


def pode_acessar_documento(username: str, documento: dict | None) -> bool:
    """Admins acessam qualquer documento; os demais, apenas os seus.

    Política consistente com a busca e a listagem: não há acesso implícito por
    departamento (documentos de outro usuário do mesmo departamento continuam
    privados).
    """
    if not documento or not username:
        return False
    if _is_admin(username):
        return True
    return documento.get("username") == username


def _departamento_do_usuario(username: str) -> str:
    from modules.permissions.rbac import get_user_roles

    roles = get_user_roles(username)
    for r in roles:
        area = AREA_POR_ROLE.get(r["name"])
        if area:
            return area
    return "Geral"


def _executar(query, params=None, *, fetch=False, fetchone=False, commit=False):
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(query, params or ())
        if commit:
            conn.commit()
            return True
        if fetchone:
            row = cursor.fetchone()
            return dict(row) if row else None
        if fetch:
            return [dict(r) for r in cursor.fetchall()]
        return True
    finally:
        release_connection(conn)


def _normalize_for_hash(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


CHUNK_SIZE = 500
CHUNK_OVERLAP = 50

SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".pptx", ".txt", ".md"}


class DocumentProcessor:
    def __init__(
        self,
        embedder: EmbeddingService | None = None,
        metrics=None,
    ) -> None:
        self._embedder = embedder or EmbeddingService()
        self._metrics = metrics or default_metrics

    @property
    def embedder(self) -> EmbeddingService:
        return self._embedder

    def extract_text(self, file_path: str) -> str:
        ext = Path(file_path).suffix.lower()
        if ext == ".pdf":
            return self._extract_pdf(file_path)
        elif ext == ".docx":
            return self._extract_docx(file_path)
        elif ext == ".pptx":
            return self._extract_pptx(file_path)
        elif ext == ".txt":
            return self._extract_txt(file_path)
        elif ext == ".md":
            return self._extract_txt(file_path)
        else:
            raise ValueError(f"Formato não suportado: {ext}")

    def _extract_pdf(self, file_path: str) -> str:
        try:
            import pymupdf

            doc = pymupdf.open(file_path)
            text = "\n".join(page.get_text() for page in doc)
            doc.close()
            return text
        except ImportError:
            try:
                from PyPDF2 import PdfReader

                reader = PdfReader(file_path)
                return "\n".join(page.extract_text() or "" for page in reader.pages)
            except ImportError:
                return ""

    def _extract_docx(self, file_path: str) -> str:
        try:
            from docx import Document

            doc = Document(file_path)
            return "\n".join(p.text for p in doc.paragraphs)
        except ImportError:
            return ""

    def _extract_pptx(self, file_path: str) -> str:
        try:
            from pptx import Presentation

            prs = Presentation(file_path)
            texts = []
            for slide in prs.slides:
                for shape in slide.shapes:
                    if hasattr(shape, "text"):
                        texts.append(shape.text)
            return "\n".join(texts)
        except ImportError:
            return ""

    def _extract_txt(self, file_path: str) -> str:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()

    def chunk_text(
        self,
        text: str,
        chunk_size: int = CHUNK_SIZE,
        overlap: int = CHUNK_OVERLAP,
    ) -> list[str]:
        chunks = chunk_by_paragraphs(text, max_chars=chunk_size, overlap=overlap)
        return [c["content"] for c in chunks if c.get("content")]

    def _store_embeddings(
        self,
        rows: list[tuple[str, str]],
        vectors: list[list[float]],
        version: str,
    ) -> int:
        stored = 0
        for (chunk_id, _), vector in zip(rows, vectors):
            import json

            _executar(
                """
                INSERT OR REPLACE INTO chunk_embeddings
                    (chunk_id, embedding_version, model_name, dimensions, vector_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    chunk_id,
                    version,
                    self._embedder.model_name,
                    len(vector),
                    json.dumps([round(float(v), 8) for v in vector]),
                ),
                commit=True,
            )
            stored += 1
        return stored

    def process_and_store(
        self,
        file_path: str,
        username: str,
        filename: str,
        original_name: str,
        file_type: str,
        file_size: int,
        department: str = "",
    ) -> str:
        text = self.extract_text(file_path)
        normalized = _normalize_for_hash(text)
        content_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest() if normalized else ""
        if not department:
            department = _departamento_do_usuario(username)

        # Deduplicação por usuário + hash do conteúdo normalizado.
        if content_hash:
            existing = _executar(
                "SELECT id FROM documents WHERE username = ? AND content_hash = ? LIMIT 1",
                (username, content_hash),
                fetchone=True,
            )
            if existing:
                self._metrics.record_ingestion(duplicate=True)
                logger.info(
                    "Documento duplicado para %s; reutilizando %s",
                    username,
                    existing["id"],
                )
                return str(existing["id"])

        chunks = self.chunk_text(text)
        doc_id = str(uuid.uuid4())
        _executar(
            """
            INSERT INTO documents
                (id, filename, original_name, file_type, file_size, username, department,
                 processed, content_hash, embedding_version)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                filename,
                original_name,
                file_type,
                file_size,
                username,
                department,
                1 if chunks else 0,
                content_hash,
                "",
            ),
            commit=True,
        )

        chunk_rows: list[tuple[str, str]] = []
        for i, chunk_content in enumerate(chunks):
            chunk_id = str(uuid.uuid4())
            chunk_rows.append((chunk_id, chunk_content))
            _executar(
                """
                INSERT INTO document_chunks (id, document_id, chunk_index, content)
                VALUES (?, ?, ?, ?)
                """,
                (chunk_id, doc_id, i, chunk_content),
                commit=True,
            )

        embedded = 0
        if chunks:
            try:
                vectors = self._embedder.embed_documents([c for _, c in chunk_rows])
                version = self._embedder.version
                embedded = self._store_embeddings(chunk_rows, vectors, version)
                _executar(
                    "UPDATE documents SET embedding_version = ? WHERE id = ?",
                    (version, doc_id),
                    commit=True,
                )
            except EmbeddingUnavailableError as exc:
                # Sem vetores reais: mantém chunks para busca lexical BM25.
                logger.warning(
                    "Documento %s indexado apenas para busca lexical: %s",
                    doc_id,
                    exc,
                )
            except Exception as exc:
                logger.warning("Falha ao gerar/gravar embeddings para %s: %s", doc_id, exc)

        self._metrics.record_ingestion(duplicate=False, chunks=len(chunk_rows), embedded=embedded)
        return doc_id

    def reindex_document(self, doc_id: str) -> int:
        doc = self.get_document(doc_id)
        if not doc:
            raise ValueError(f"Documento não encontrado: {doc_id}")
        rows = _executar(
            "SELECT id, content FROM document_chunks WHERE document_id = ? ORDER BY chunk_index",
            (doc_id,),
            fetch=True,
        ) or []
        if not rows:
            _executar(
                "UPDATE documents SET embedding_version = '' WHERE id = ?",
                (doc_id,),
                commit=True,
            )
            return 0
        chunk_rows = [(str(r["id"]), r["content"]) for r in rows]
        # Recalcula sempre; se o modelo estiver indisponível, o erro é explícito.
        vectors = self._embedder.embed_documents([c for _, c in chunk_rows])
        version = self._embedder.version
        _executar(
            "DELETE FROM chunk_embeddings WHERE chunk_id IN "
            "(SELECT id FROM document_chunks WHERE document_id = ?)",
            (doc_id,),
            commit=True,
        )
        stored = self._store_embeddings(chunk_rows, vectors, version)
        _executar(
            "UPDATE documents SET embedding_version = ? WHERE id = ?",
            (version, doc_id),
            commit=True,
        )
        self._metrics.record_reindex(stored)
        return stored

    def reindex_all(self, username: Optional[str] = None) -> dict[str, Any]:
        if username and not _is_admin(username):
            rows = _executar(
                "SELECT id FROM documents WHERE username = ?",
                (username,),
                fetch=True,
            ) or []
        else:
            rows = _executar("SELECT id FROM documents", fetch=True) or []
        total_chunks = 0
        errors: list[dict[str, str]] = []
        reindexed_docs = 0
        for row in rows:
            try:
                chunks = self.reindex_document(str(row["id"]))
                total_chunks += chunks
                reindexed_docs += 1
            except Exception as exc:
                errors.append({"document_id": str(row["id"]), "error": str(exc)})
        return {
            "documents": reindexed_docs,
            "chunks": total_chunks,
            "errors": errors,
        }

    def get_document(self, doc_id: str) -> Optional[dict]:
        return _executar(
            "SELECT id, filename, original_name, file_type, file_size, username, department, "
            "uploaded_at, processed, content_hash, embedding_version FROM documents WHERE id = ?",
            (doc_id,),
            fetchone=True,
        )

    def list_documents(
        self,
        username: Optional[str] = None,
        department: Optional[str] = None,
    ) -> list[dict]:
        if department:
            return _executar(
                "SELECT id, filename, original_name, file_type, file_size, username, department, "
                "uploaded_at, processed, content_hash, embedding_version FROM documents "
                "WHERE department = ? ORDER BY uploaded_at DESC",
                (department,),
                fetch=True,
            ) or []
        if username:
            return _executar(
                "SELECT id, filename, original_name, file_type, file_size, username, department, "
                "uploaded_at, processed, content_hash, embedding_version FROM documents "
                "WHERE username = ? ORDER BY uploaded_at DESC",
                (username,),
                fetch=True,
            ) or []
        return _executar(
            "SELECT id, filename, original_name, file_type, file_size, username, department, "
            "uploaded_at, processed, content_hash, embedding_version FROM documents "
            "ORDER BY uploaded_at DESC",
            fetch=True,
        ) or []

    def delete_document(self, doc_id: str):
        _executar(
            "DELETE FROM chunk_embeddings WHERE chunk_id IN "
            "(SELECT id FROM document_chunks WHERE document_id = ?)",
            (doc_id,),
            commit=True,
        )
        _executar(
            "DELETE FROM document_chunks WHERE document_id = ?",
            (doc_id,),
            commit=True,
        )
        _executar(
            "DELETE FROM documents WHERE id = ?",
            (doc_id,),
            commit=True,
        )
        try:
            from modules.rag.engine import RAGEngine

            RAGEngine().delete_document(doc_id)
        except Exception:
            pass

    def stats(self) -> dict[str, Any]:
        docs = _executar("SELECT COUNT(*) AS n FROM documents", fetchone=True) or {"n": 0}
        chunks = _executar("SELECT COUNT(*) AS n FROM document_chunks", fetchone=True) or {"n": 0}
        vectors = _executar(
            "SELECT COUNT(*) AS n FROM chunk_embeddings", fetchone=True
        ) or {"n": 0}
        return {
            "total_documents": int(docs["n"]),
            "total_chunks": int(chunks["n"]),
            "total_vectors": int(vectors["n"]),
            "embedding_version": self._embedder.version,
            "embedding_available": self._embedder.available,
        }
