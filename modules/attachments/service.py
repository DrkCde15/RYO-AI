"""Armazenamento, validação e contexto de anexos do chat/agente.

Os arquivos são salvos com nome gerado pelo servidor (nunca o nome enviado
pelo cliente) em ``uploads/attachments`` (ou ``RYO_ATTACHMENTS_DIR``). A
validação é fail-closed: extensão na allowlist, tamanho máximo, conteúdo de
imagem conferido com Pillow e texto extraído de documentos binários/texto.
"""

from __future__ import annotations

import io
import logging
import mimetypes
import os
import re
import uuid
from pathlib import Path
from typing import Any

from core.database.connection import get_connection, release_connection

logger = logging.getLogger(__name__)

DEFAULT_MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENT_IDS = 10
MAX_STORED_TEXT_CHARS = 200_000
MAX_CONTEXT_CHARS_PER_ATTACHMENT = 12_000
MAX_CONTEXT_CHARS_TOTAL = 24_000
MAX_IMAGE_PIXELS = 50_000_000
MAX_FILENAME_CHARS = 255

IMAGE_EXTENSIONS: dict[str, str] = {
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
    ".bmp": "image/bmp",
}

_BINARY_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".pptx"}

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".csv",
    ".json",
    ".log",
    ".yaml",
    ".yml",
    ".xml",
    ".html",
    ".css",
    ".js",
    ".jsx",
    ".ts",
    ".tsx",
    ".py",
    ".java",
    ".go",
    ".rs",
    ".c",
    ".cpp",
    ".h",
    ".sh",
    ".sql",
}

DOCUMENT_EXTENSIONS = _BINARY_DOCUMENT_EXTENSIONS | TEXT_EXTENSIONS
ALLOWED_EXTENSIONS = set(IMAGE_EXTENSIONS) | DOCUMENT_EXTENSIONS

_PIL_FORMAT_MIME = {
    "PNG": "image/png",
    "JPEG": "image/jpeg",
    "WEBP": "image/webp",
    "GIF": "image/gif",
    "BMP": "image/bmp",
}

_ATTACHMENTS_TABLE = """
CREATE TABLE IF NOT EXISTS attachments (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT NOT NULL,
    file_type TEXT NOT NULL,
    mime_type TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_size INTEGER NOT NULL,
    width INTEGER,
    height INTEGER,
    extracted_text TEXT NOT NULL DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
)
"""
_ATTACHMENTS_INDEX = (
    "CREATE INDEX IF NOT EXISTS idx_attachments_user "
    "ON attachments(username, created_at)"
)


class AttachmentError(Exception):
    """Erro base de anexos."""


class UnsupportedAttachmentError(AttachmentError):
    """Extensão/formato fora da allowlist."""


class AttachmentTooLargeError(AttachmentError):
    """Arquivo acima do limite configurado."""


class InvalidAttachmentError(AttachmentError):
    """Conteúdo inválido, corrompido ou não condizente com a extensão."""


class AttachmentNotFoundError(AttachmentError):
    """Anexo inexistente ou pertencente a outro usuário."""


def get_attachments_root() -> Path:
    raw = os.getenv("RYO_ATTACHMENTS_DIR", "").strip()
    if raw:
        return Path(raw).expanduser()
    return Path(__file__).resolve().parents[2] / "uploads" / "attachments"


def get_max_attachment_bytes() -> int:
    raw = os.getenv("RYO_ATTACHMENT_MAX_BYTES", "").strip()
    if raw:
        try:
            value = int(raw)
            if value > 0:
                return value
        except ValueError:
            logger.warning("RYO_ATTACHMENT_MAX_BYTES inválido: %r", raw)
    return DEFAULT_MAX_ATTACHMENT_BYTES


def ensure_attachments_table(conn=None) -> None:
    own_connection = conn is None
    conn = conn or get_connection()
    try:
        conn.execute(_ATTACHMENTS_TABLE)
        conn.execute(_ATTACHMENTS_INDEX)
        conn.commit()
    finally:
        if own_connection:
            release_connection(conn)


def sanitize_original_name(raw: str | None) -> str:
    name = (raw or "").replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch >= " " and ch != "\x7f").strip()
    name = re.sub(r"\s+", " ", name)
    return name[:MAX_FILENAME_CHARS] or "arquivo"


def _document_mime(name: str, ext: str) -> str:
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        return guessed
    if ext in TEXT_EXTENSIONS:
        return "text/plain"
    return "application/octet-stream"


def _validate_image(data: bytes, ext: str) -> tuple[str, int, int]:
    try:
        from PIL import Image
    except ImportError as exc:  # pragma: no cover - Pillow está no requirements base
        raise InvalidAttachmentError(
            "Validação de imagem indisponível (Pillow não instalado)"
        ) from exc

    expected_mime = IMAGE_EXTENSIONS[ext]
    try:
        with Image.open(io.BytesIO(data)) as image:
            fmt = (image.format or "").upper()
            width, height = image.size
            if width <= 0 or height <= 0:
                raise InvalidAttachmentError("Dimensões de imagem inválidas")
            if width * height > MAX_IMAGE_PIXELS:
                raise InvalidAttachmentError(
                    "Imagem excede o limite de resolução permitido"
                )
            image.verify()
    except InvalidAttachmentError:
        raise
    except Exception as exc:
        raise InvalidAttachmentError(
            "Arquivo de imagem inválido ou corrompido"
        ) from exc

    mime = _PIL_FORMAT_MIME.get(fmt)
    if mime is None:
        raise UnsupportedAttachmentError(
            f"Formato de imagem não suportado: {fmt or 'desconhecido'}"
        )
    if mime != expected_mime:
        raise InvalidAttachmentError(
            "Conteúdo da imagem não corresponde à extensão informada"
        )
    return mime, int(width), int(height)


def _extract_binary_document(ext: str, path: Path) -> str:
    try:
        from modules.rag.processor import DocumentProcessor

        processor = DocumentProcessor()
        text = processor.extract_text(str(path))
    except Exception as exc:
        raise InvalidAttachmentError(
            f"Não foi possível ler o documento {ext}: {exc}"
        ) from exc
    return text or ""


def _extract_text_document(data: bytes) -> str:
    if b"\x00" in data[:4096]:
        raise InvalidAttachmentError(
            "Arquivo de texto contém bytes binários incompatíveis com a extensão"
        )
    return data.decode("utf-8-sig", errors="replace")


def _insert_row(conn, row: dict[str, Any]) -> None:
    ensure_attachments_table(conn)
    conn.execute(
        """
        INSERT INTO attachments
            (id, username, original_name, stored_name, file_type, mime_type,
             kind, file_size, width, height, extracted_text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["id"],
            row["username"],
            row["original_name"],
            row["stored_name"],
            row["file_type"],
            row["mime_type"],
            row["kind"],
            row["file_size"],
            row["width"],
            row["height"],
            row["extracted_text"],
        ),
    )
    conn.commit()


def save_attachment(
    username: str,
    original_name: str | None,
    data: bytes,
) -> dict[str, Any]:
    if not username:
        raise InvalidAttachmentError("Usuário inválido para anexo")

    name = sanitize_original_name(original_name)
    ext = Path(name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise UnsupportedAttachmentError(
            f"Formato não suportado: {ext or 'sem extensão'}"
        )

    max_bytes = get_max_attachment_bytes()
    if not data:
        raise InvalidAttachmentError("Arquivo vazio")
    if len(data) > max_bytes:
        raise AttachmentTooLargeError(
            f"Arquivo excede o limite de {max_bytes} bytes"
        )

    width: int | None = None
    height: int | None = None
    if ext in IMAGE_EXTENSIONS:
        kind = "image"
        mime_type, width, height = _validate_image(data, ext)
        extracted_text = ""
    else:
        kind = "document"
        mime_type = _document_mime(name, ext)
        extracted_text = (
            _extract_text_document(data) if ext in TEXT_EXTENSIONS else ""
        )

    attachment_id = str(uuid.uuid4())
    stored_name = f"{attachment_id}{ext}"
    root = get_attachments_root()
    root.mkdir(parents=True, exist_ok=True)
    target = root / stored_name

    try:
        with open(target, "xb") as handle:
            handle.write(data)
    except OSError as exc:
        raise InvalidAttachmentError(
            f"Não foi possível armazenar o anexo: {exc}"
        ) from exc

    try:
        if ext in _BINARY_DOCUMENT_EXTENSIONS:
            extracted_text = _extract_binary_document(ext, target)
        extracted_text = (extracted_text or "")[:MAX_STORED_TEXT_CHARS]

        row = {
            "id": attachment_id,
            "username": username,
            "original_name": name,
            "stored_name": stored_name,
            "file_type": ext,
            "mime_type": mime_type,
            "kind": kind,
            "file_size": len(data),
            "width": width,
            "height": height,
            "extracted_text": extracted_text,
        }

        conn = get_connection()
        try:
            _insert_row(conn, row)
        finally:
            release_connection(conn)

        stored = _fetch_attachment(attachment_id)
        return stored or row
    except Exception:
        try:
            target.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def _fetch_attachment(attachment_id: str) -> dict[str, Any] | None:
    if not attachment_id or not isinstance(attachment_id, str):
        return None
    ensure_attachments_table()
    conn = get_connection()
    try:
        cursor = conn.execute(
            "SELECT id, username, original_name, stored_name, file_type, mime_type, "
            "kind, file_size, width, height, extracted_text, created_at "
            "FROM attachments WHERE id = ?",
            (attachment_id,),
        )
        row = cursor.fetchone()
        return dict(row) if row else None
    finally:
        release_connection(conn)


def resolve_attachments(
    attachment_ids: list[str] | None,
    username: str,
) -> list[dict[str, Any]]:
    """Resolve anexos do próprio usuário; qualquer id inválido falha fechado."""
    if not attachment_ids:
        return []
    if len(attachment_ids) > MAX_ATTACHMENT_IDS:
        raise InvalidAttachmentError(
            f"Máximo de {MAX_ATTACHMENT_IDS} anexos por mensagem"
        )

    resolved: list[dict[str, Any]] = []
    seen: set[str] = set()
    for attachment_id in attachment_ids:
        if not isinstance(attachment_id, str) or attachment_id in seen:
            continue
        seen.add(attachment_id)
        row = _fetch_attachment(attachment_id)
        if not row or row.get("username") != username:
            raise AttachmentNotFoundError(
                "Anexo não encontrado ou sem acesso"
            )
        resolved.append(row)
    if len(seen) > MAX_ATTACHMENT_IDS:
        raise InvalidAttachmentError(
            f"Máximo de {MAX_ATTACHMENT_IDS} anexos por mensagem"
        )
    return resolved


def get_attachment_path(row: dict[str, Any]) -> Path:
    root = get_attachments_root().resolve()
    candidate = (root / str(row["stored_name"])).resolve()
    if candidate.parent != root:
        raise AttachmentNotFoundError("Anexo não encontrado ou sem acesso")
    return candidate


def to_public(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "filename": row["original_name"],
        "file_type": row["file_type"],
        "mime_type": row["mime_type"],
        "kind": row["kind"],
        "file_size": int(row["file_size"]),
        "width": row.get("width"),
        "height": row.get("height"),
        "created_at": row.get("created_at") or "",
    }


def build_chat_context(attachments: list[dict[str, Any]]) -> str:
    if not attachments:
        return ""
    parts = ["[Arquivos anexados pelo usuário]"]
    used_chars = 0
    for row in attachments:
        header = (
            f"--- {row['original_name']} ({row['kind']}, {row['mime_type']}, "
            f"{int(row['file_size'])} bytes) ---"
        )
        if row["kind"] == "image":
            dims = ""
            if row.get("width") and row.get("height"):
                dims = f", {row['width']}x{row['height']}"
            extra = ""
            stored = get_attachment_path(row)
            try:
                from commands.files import ler_imagem

                metadata = ler_imagem(stored)
                if metadata and not metadata.startswith("Erro:"):
                    extra = "\n" + "\n".join(
                        line for line in metadata.splitlines()
                        if "não interpreta" not in line
                    )
            except Exception:
                pass
            body = (
                f"Imagem{dims}.{extra}\n"
                "O modelo de texto atual não interpreta o conteúdo visual da "
                "imagem; baseie-se apenas nos metadados acima e não descreva "
                "nem invente elementos visuais."
            )
        else:
            text = (row.get("extracted_text") or "").strip()
            if not text:
                body = "(documento sem texto extraível)"
            else:
                remaining = MAX_CONTEXT_CHARS_TOTAL - used_chars
                if remaining <= 0:
                    body = "(limite total de contexto dos anexos atingido)"
                else:
                    limit = min(MAX_CONTEXT_CHARS_PER_ATTACHMENT, remaining)
                    excerpt = text[:limit]
                    used_chars += len(excerpt)
                    if len(text) > limit:
                        excerpt += "\n[... conteúdo do anexo truncado ...]"
                    body = excerpt
        parts.append(f"{header}\n{body}")
    parts.append("[Fim dos anexos]")
    return "\n".join(parts)


def build_agent_context(attachments: list[dict[str, Any]]) -> str:
    if not attachments:
        return ""
    lines = ["[Arquivos anexados pelo usuário]"]
    for row in attachments:
        path = get_attachment_path(row)
        extra = ""
        if row["kind"] == "image" and row.get("width") and row.get("height"):
            extra = f", {row['width']}x{row['height']}"
        lines.append(
            f"- {row['original_name']} ({row['kind']}{extra}, "
            f"{int(row['file_size'])} bytes): {path}"
        )
    lines.append(
        "Use as ferramentas disponíveis (por exemplo analyze_file) para "
        "inspecionar os anexos quando precisar do conteúdo."
    )
    return "\n".join(lines)
