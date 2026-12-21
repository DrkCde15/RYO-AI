"""Upload de anexos (arquivos e imagens) do composer desktop."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile

from api.middleware import require_permission
from api.schemas import AttachmentResponse, error_responses
from modules.attachments.service import (
    AttachmentTooLargeError,
    InvalidAttachmentError,
    UnsupportedAttachmentError,
    get_max_attachment_bytes,
    save_attachment,
    to_public,
)
from modules.audit.logger import audit_log

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post(
    "",
    response_model=AttachmentResponse,
    responses=error_responses(400, 401, 403, 413, 422, 500),
)
async def upload_attachment(
    file: UploadFile = File(...),
    username: str = Depends(require_permission("chat", "send")),
):
    max_bytes = get_max_attachment_bytes()
    limit = max_bytes + 1
    data = await file.read(limit)
    if len(data) > max_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Arquivo excede o limite de {max_bytes} bytes",
        )

    try:
        row = save_attachment(username, file.filename, data)
        record = to_public(row)
    except AttachmentTooLargeError as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except (UnsupportedAttachmentError, InvalidAttachmentError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Falha ao salvar anexo do usuário %s", username)
        raise HTTPException(
            status_code=500, detail="Erro ao salvar anexo"
        ) from exc

    audit_log(
        username=username,
        action="attachment_upload",
        resource="attachments",
        resource_id=record["id"],
        details=f"Arquivo: {record['filename']} ({record['file_size']} bytes)",
        status="success",
    )
    return record
