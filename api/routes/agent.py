"""Execução do agente autônomo via SSE com aprovação de ferramentas.

Fluxo:
  1. POST /agent/stream inicia o agente em uma thread de trabalho.
  2. Quando uma tool sensível pede confirmação, o stream emite
     ``approval_request`` e a thread aguarda.
  3. A UI (via diálogo nativo do Rust) responde em
     POST /agent/approvals/{approval_id} com ``{"approved": true|false}``.
  4. Ao final o stream emite ``done`` com a resposta do agente.
"""

from __future__ import annotations

import logging
import queue
import threading

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from api.approvals import broker as approvals_broker
from api.middleware import require_permission
from api.schemas import (
    AGENT_SSE_RESPONSE,
    SUPERVISOR_SSE_RESPONSE,
    AgentRequest,
    ApprovalDecision,
    ApprovalResponse,
    SupervisorRequest,
    error_responses,
)
from api.sse import SSE_HEADERS, format_sse
from modules.attachments.service import (
    AttachmentNotFoundError,
    build_agent_context,
    get_attachment_path,
    resolve_attachments,
)

logger = logging.getLogger(__name__)
router = APIRouter()

APPROVAL_TIMEOUT_SECONDS = 600.0


def _get_container():
    from core import get_container, init_core

    try:
        return get_container()
    except RuntimeError:
        return init_core()


@router.post(
    "/stream",
    responses={200: AGENT_SSE_RESPONSE, **error_responses(401, 403, 404, 422, 503)},
)
def agent_stream(
    req: AgentRequest,
    username: str = Depends(require_permission("agent", "execute")),
):
    container = _get_container()
    try:
        orchestrator = container.resolve("agent_orchestrator")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Agente indisponível") from exc

    attachment_rows: list[dict] = []
    if req.attachment_ids:
        try:
            attachment_rows = resolve_attachments(req.attachment_ids, username)
        except AttachmentNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc

    objective = req.objective
    attachment_context = build_agent_context(attachment_rows)
    if attachment_context:
        objective = f"{objective.strip()}\n\n{attachment_context}"

    # Anexos validados e pertencentes ao usuário podem ser lidos sem prompt:
    # o consentimento é o próprio upload + pedido de análise. Nenhum outro
    # caminho do sistema entra nesta lista.
    approved_paths = frozenset(
        str(get_attachment_path(row).resolve()) for row in attachment_rows
    )

    events: queue.Queue = queue.Queue()

    def confirm_tool(tool_name: str, args: dict) -> bool:
        approval_id = approvals_broker.create(username, tool_name, args)
        events.put(("approval_request", {
            "approval_id": approval_id,
            "tool": tool_name,
            "args": args,
            "timeout_seconds": APPROVAL_TIMEOUT_SECONDS,
        }))
        return approvals_broker.wait(approval_id, timeout=APPROVAL_TIMEOUT_SECONDS)

    def worker() -> None:
        try:
            result = orchestrator.run_agent(
                objective,
                username,
                session_id=req.session_id,
                confirm_callback=confirm_tool,
                approved_paths=approved_paths,
            )
            events.put(("done", {"content": result}))
        except Exception as exc:
            logger.exception("Erro na execução do agente")
            events.put(("error", {"detail": str(exc)}))

    def event_generator():
        threading.Thread(target=worker, name="ryo-agent", daemon=True).start()
        yield format_sse("start", {
            "objective": req.objective,
            "session_id": req.session_id,
        })
        while True:
            event, payload = events.get()
            yield format_sse(event, payload)
            if event in ("done", "error"):
                return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post(
    "/supervisor/stream",
    responses={200: SUPERVISOR_SSE_RESPONSE, **error_responses(401, 403, 422, 503)},
)
def supervisor_stream(
    req: SupervisorRequest,
    username: str = Depends(require_permission("agent", "execute")),
):
    container = _get_container()
    try:
        orchestrator = container.resolve("agent_orchestrator")
    except Exception as exc:
        raise HTTPException(status_code=503, detail="Agente indisponível") from exc

    events: queue.Queue = queue.Queue()

    def confirm_tool(tool_name: str, args: dict) -> bool:
        approval_id = approvals_broker.create(username, tool_name, args)
        events.put(("approval_request", {
            "approval_id": approval_id,
            "tool": tool_name,
            "args": args,
            "timeout_seconds": APPROVAL_TIMEOUT_SECONDS,
        }))
        return approvals_broker.wait(approval_id, timeout=APPROVAL_TIMEOUT_SECONDS)

    def worker() -> None:
        try:
            kwargs = {
                "session_id": req.session_id,
                "confirm_callback": confirm_tool,
                "max_parallel": req.max_parallel,
                "max_subtasks": req.max_subtasks,
                "failure_policy": req.failure_policy,
                "subtask_timeout_seconds": req.subtask_timeout_seconds,
            }
            if req.checkpoint_id:
                result = orchestrator.resume_supervisor(
                    req.checkpoint_id,
                    username,
                    objective=req.objective.strip() or None,
                    **kwargs,
                )
            else:
                result = orchestrator.run_supervisor(
                    req.objective.strip(),
                    username,
                    **kwargs,
                )
            events.put(("done", result.to_dict()))
        except Exception as exc:
            logger.exception("Erro na execução do supervisor")
            events.put(("error", {"detail": str(exc)}))

    def event_generator():
        threading.Thread(
            target=worker, name="ryo-supervisor", daemon=True
        ).start()
        yield format_sse("start", {
            "objective": req.objective,
            "session_id": req.session_id,
            "checkpoint_id": req.checkpoint_id,
        })
        while True:
            event, payload = events.get()
            yield format_sse(event, payload)
            if event in ("done", "error"):
                return

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post(
    "/approvals/{approval_id}",
    response_model=ApprovalResponse,
    responses=error_responses(401, 403, 404, 422),
)
def resolve_approval(
    approval_id: str,
    decision: ApprovalDecision,
    username: str = Depends(require_permission("agent", "execute")),
):
    resolved = approvals_broker.resolve(approval_id, decision.approved, username=username)
    if not resolved:
        raise HTTPException(status_code=404, detail="Aprovação inexistente ou expirada")
    return {"approval_id": approval_id, "approved": decision.approved}
