"""Broker de aprovações de ferramentas para o fluxo SSE do app desktop.

O agente (thread de trabalho) pede confirmação antes de executar uma tool
sensível; a requisição SSE emite ``approval_request`` para a UI, o usuário
decide (diálogo nativo via Rust ou botão na UI) e a UI chama o endpoint
``POST /api/v1/agent/approvals/{id}`` para liberar a thread bloqueada.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class _PendingApproval:
    approval_id: str
    username: str
    tool: str
    args: dict[str, Any]
    event: threading.Event = field(default_factory=threading.Event)
    approved: bool = False


class ApprovalBroker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pending: dict[str, _PendingApproval] = {}

    def create(self, username: str, tool: str, args: dict[str, Any]) -> str:
        approval_id = str(uuid.uuid4())
        pending = _PendingApproval(
            approval_id=approval_id,
            username=username,
            tool=tool,
            args=dict(args),
        )
        with self._lock:
            self._pending[approval_id] = pending
        return approval_id

    def wait(self, approval_id: str, timeout: float = 120.0) -> bool:
        with self._lock:
            pending = self._pending.get(approval_id)
        if pending is None:
            return False
        completed = pending.event.wait(timeout)
        with self._lock:
            self._pending.pop(approval_id, None)
        return completed and pending.approved

    def resolve(self, approval_id: str, approved: bool, username: str | None = None) -> bool:
        with self._lock:
            pending = self._pending.get(approval_id)
        if pending is None:
            return False
        if username is not None and pending.username != username:
            return False
        pending.approved = bool(approved)
        pending.event.set()
        return True

    def pending_ids(self) -> list[str]:
        with self._lock:
            return list(self._pending)


broker = ApprovalBroker()
