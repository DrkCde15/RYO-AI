"""Endpoint de chat com streaming (SSE) para o app desktop e web."""

from __future__ import annotations

import logging
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from api.middleware import require_permission
from api.sse import SSE_HEADERS, format_sse
from core.ai.provider import ChatMessage

logger = logging.getLogger(__name__)
router = APIRouter()


class ChatMessageIn(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str


class ChatRequest(BaseModel):
    messages: list[ChatMessageIn] = Field(min_length=1)
    conversation_id: str | None = None
    temperature: float = Field(default=0.4, ge=0.0, le=2.0)


def _get_container():
    from core import get_container, init_core

    try:
        return get_container()
    except RuntimeError:
        return init_core()


def _resolve_conversation_id(username: str, requested: str | None) -> str:
    """Reaproveita uma sessão do usuário ou cria uma nova no message_store."""
    from memory import criar_sessao, executar_query, obter_session_id_por_token

    if requested:
        row = executar_query(
            "SELECT id FROM sessoes WHERE id=? AND username=?",
            (requested, username),
            fetchone=True,
        )
        if row:
            return requested

    from api.desktop_auth import get_desktop_token

    desktop_token = get_desktop_token()
    if desktop_token:
        existing = obter_session_id_por_token(desktop_token)
        if existing:
            return existing
        return criar_sessao(username, desktop_token)

    return criar_sessao(username, uuid.uuid4().hex)


def _persist(session_id: str, message: str, msg_type: str) -> None:
    try:
        from memory import adicionar_mensagem_chat

        adicionar_mensagem_chat(session_id, message, msg_type)
    except Exception as exc:  # persistência não pode derrubar o streaming
        logger.warning("Falha ao persistir mensagem de chat: %s", exc)


@router.post("/stream")
def chat_stream(
    req: ChatRequest,
    username: str = Depends(require_permission("chat", "send")),
):
    container = _get_container()
    try:
        gateway = container.resolve("aigatewaymodule")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="AI Gateway indisponível") from exc

    provider = gateway.registry.resolve(username)
    if provider is None:
        raise HTTPException(
            status_code=503,
            detail="Nenhum provedor de IA configurado. Configure uma chave de API.",
        )

    conversation_id = _resolve_conversation_id(username, req.conversation_id)
    messages = [ChatMessage(role=m.role, content=m.content) for m in req.messages]
    last_user_message = next(
        (m.content for m in reversed(req.messages) if m.role == "user"),
        req.messages[-1].content,
    )

    def event_generator():
        yield format_sse("start", {
            "conversation_id": conversation_id,
            "provider": provider.config.name,
            "model": provider.model_name,
        })

        _persist(conversation_id, last_user_message, "human")

        collected: list[str] = []
        try:
            for chunk in gateway.stream_chat(
                messages,
                username=username,
                temperature=req.temperature,
            ):
                collected.append(chunk)
                yield format_sse("token", {"text": chunk})
        except Exception as exc:
            logger.exception("Erro no streaming de chat")
            yield format_sse("error", {"detail": str(exc)})
            return

        content = "".join(collected)
        _persist(conversation_id, content, "ai")
        yield format_sse("done", {
            "content": content,
            "conversation_id": conversation_id,
        })

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )
