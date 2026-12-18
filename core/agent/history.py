"""Histórico de execuções de ferramentas.

Mantém um registro em memória (limitado, thread-safe) e opcionalmente persiste
via repositório SQLite. Cada execução tem um ``execution_id`` e transita por
estados formais; atualizações no mesmo ``execution_id`` substituem o registro
anterior e preservam o histórico de transições.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from core.agent.tool import ToolExecutionState


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class ExecutionRecord:
    execution_id: str
    run_id: str
    task_id: str
    username: str
    step_index: int
    tool_name: str
    args: dict[str, Any] = field(default_factory=dict)
    status: str = "pending"
    state: ToolExecutionState = ToolExecutionState.PENDING_APPROVAL
    observation: str = ""
    error: str = ""
    duration_ms: float = 0.0
    idempotency_key: str = ""
    created_at: str = field(default_factory=_now)
    finished_at: str | None = None
    transitions: list[str] = field(default_factory=list)

    def transition(self, state: ToolExecutionState, **fields: Any) -> "ExecutionRecord":
        self.state = state
        self.transitions.append(state.value)
        for key, value in fields.items():
            setattr(self, key, value)
        if state in (
            ToolExecutionState.COMPLETED,
            ToolExecutionState.FAILED,
            ToolExecutionState.CANCELLED,
            ToolExecutionState.REJECTED,
        ):
            self.finished_at = _now()
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "execution_id": self.execution_id,
            "run_id": self.run_id,
            "task_id": self.task_id,
            "username": self.username,
            "step_index": self.step_index,
            "tool_name": self.tool_name,
            "args": self.args,
            "status": self.status,
            "state": self.state.value,
            "observation": self.observation,
            "error": self.error,
            "duration_ms": self.duration_ms,
            "idempotency_key": self.idempotency_key,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
            "transitions": list(self.transitions),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ExecutionRecord":
        payload = dict(data)
        state = payload.get("state", ToolExecutionState.PENDING_APPROVAL.value)
        payload["state"] = ToolExecutionState(state)
        return cls(**payload)


class ExecutionHistory:
    def __init__(self, repository: Any = None, max_memory: int = 2000) -> None:
        self._repository = repository
        self._max_memory = max(1, int(max_memory))
        self._lock = threading.Lock()
        self._records: dict[str, ExecutionRecord] = {}
        self._order: list[str] = []

    def record(self, entry: ExecutionRecord) -> ExecutionRecord:
        with self._lock:
            previous = self._records.get(entry.execution_id)
            if previous is not None:
                # Preserva created_at/transições caso o chamador tenha criado
                # um objeto novo para a mesma execução.
                if entry.created_at != previous.created_at and not entry.created_at:
                    entry.created_at = previous.created_at
                previous_fields = previous.to_dict()
                current_fields = entry.to_dict()
                merged = {**previous_fields, **current_fields}
                merged["transitions"] = list(current_fields.get("transitions") or previous.transitions)
                entry = ExecutionRecord.from_dict(merged)
            self._records[entry.execution_id] = entry
            if entry.execution_id in self._order:
                self._order.remove(entry.execution_id)
            self._order.append(entry.execution_id)
            while len(self._order) > self._max_memory:
                oldest = self._order.pop(0)
                self._records.pop(oldest, None)

        if self._repository is not None:
            try:
                self._repository.upsert(entry.to_dict())
            except Exception:
                # Persistência não pode interromper a execução; o registro em
                # memória permanece disponível para diagnóstico.
                pass
        return entry

    def get(self, execution_id: str) -> ExecutionRecord | None:
        with self._lock:
            return self._records.get(execution_id)

    def find_by_key(self, idempotency_key: str) -> ExecutionRecord | None:
        if not idempotency_key:
            return None
        with self._lock:
            for execution_id in reversed(self._order):
                record = self._records[execution_id]
                if record.idempotency_key == idempotency_key:
                    return record
        return None

    def list_for_run(self, run_id: str) -> list[ExecutionRecord]:
        with self._lock:
            return [
                self._records[eid]
                for eid in self._order
                if self._records[eid].run_id == run_id
            ]

    def all(self) -> list[ExecutionRecord]:
        with self._lock:
            return [self._records[eid] for eid in self._order]

    def clear(self) -> None:
        with self._lock:
            self._records.clear()
            self._order.clear()
