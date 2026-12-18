"""Gerenciamento de tarefas do Agent Runtime.

Cada execução do agente recebe um ``TaskRecord`` com estado formal. O
``TaskManager`` mantém tarefas ativas em memória e pode persistir o estado
agregado via ``AgentTaskRepository`` (tabela ``agent_tasks``).
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class TaskState(str, Enum):
    PENDING = "pending"
    PLANNING = "planning"
    EXECUTING = "executing"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def terminal(self) -> bool:
        return self in (TaskState.COMPLETED, TaskState.FAILED, TaskState.CANCELLED)


_ALLOWED_TRANSITIONS: dict[TaskState, set[TaskState]] = {
    TaskState.PENDING: {
        TaskState.PLANNING,
        TaskState.CANCELLED,
        TaskState.FAILED,
    },
    TaskState.PLANNING: {
        TaskState.EXECUTING,
        TaskState.WAITING_APPROVAL,
        TaskState.COMPLETED,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.EXECUTING: {
        TaskState.PLANNING,
        TaskState.WAITING_APPROVAL,
        TaskState.COMPLETED,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.WAITING_APPROVAL: {
        TaskState.EXECUTING,
        TaskState.PLANNING,
        TaskState.COMPLETED,
        TaskState.FAILED,
        TaskState.CANCELLED,
    },
    TaskState.COMPLETED: set(),
    TaskState.FAILED: set(),
    TaskState.CANCELLED: set(),
}


class InvalidTaskTransitionError(RuntimeError):
    pass


@dataclass
class TaskRecord:
    task_id: str
    username: str
    objective: str
    state: TaskState = TaskState.PENDING
    created_at: str = field(default_factory=_now)
    updated_at: str = field(default_factory=_now)
    result: str = ""
    error: str = ""
    steps: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    transitions: list[str] = field(default_factory=list)

    def transition(self, state: TaskState) -> None:
        if state == self.state:
            return
        allowed = _ALLOWED_TRANSITIONS.get(self.state, set())
        if state not in allowed:
            raise InvalidTaskTransitionError(
                f"Transição inválida de {self.state.value} para {state.value} "
                f"(tarefa {self.task_id})."
            )
        self.state = state
        self.updated_at = _now()
        self.transitions.append(state.value)

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "username": self.username,
            "objective": self.objective,
            "state": self.state.value,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "result": self.result,
            "error": self.error,
            "steps": self.steps,
            "metadata": self.metadata,
            "transitions": list(self.transitions),
        }


class TaskManager:
    def __init__(self, repository: Any = None, max_tasks: int = 1000) -> None:
        self._repository = repository
        self._max_tasks = max(1, int(max_tasks))
        self._lock = threading.RLock()
        self._tasks: dict[str, TaskRecord] = {}
        self._order: list[str] = []

    def _persist_create(self, task: TaskRecord) -> None:
        if self._repository is None:
            return
        try:
            self._repository.create(
                task.task_id, task.username, task.objective, task.state.value
            )
        except Exception:
            pass

    def _persist_update(self, task: TaskRecord) -> None:
        if self._repository is None:
            return
        try:
            self._repository.update_status(
                task.task_id,
                task.state.value,
                task.result or task.error or "",
            )
        except Exception:
            pass

    def create(
        self,
        objective: str,
        username: str,
        task_id: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> TaskRecord:
        task = TaskRecord(
            task_id=task_id or str(uuid.uuid4()),
            username=username,
            objective=objective,
            metadata=dict(metadata or {}),
        )
        with self._lock:
            self._tasks[task.task_id] = task
            self._order.append(task.task_id)
            while len(self._order) > self._max_tasks:
                oldest = self._order.pop(0)
                existing = self._tasks.get(oldest)
                if existing and not existing.state.terminal:
                    continue
                self._tasks.pop(oldest, None)
        self._persist_create(task)
        return task

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(task_id)

    def transition(
        self,
        task_id: str,
        state: TaskState,
        *,
        result: str | None = None,
        error: str | None = None,
        steps: int | None = None,
    ) -> TaskRecord | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if state != task.state:
                task.transition(state)
            if result is not None:
                task.result = result
            if error is not None:
                task.error = error
            if steps is not None:
                task.steps = steps
        self._persist_update(task)
        return task

    def complete(self, task_id: str, result: str = "", steps: int | None = None) -> TaskRecord | None:
        return self.transition(task_id, TaskState.COMPLETED, result=result, steps=steps)

    def fail(self, task_id: str, error: str = "", steps: int | None = None) -> TaskRecord | None:
        return self.transition(task_id, TaskState.FAILED, error=error, steps=steps)

    def cancel(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                return None
            if task.state.terminal:
                return task
        return self.transition(task_id, TaskState.CANCELLED)

    def list_active(self) -> list[TaskRecord]:
        with self._lock:
            return [t for t in self._tasks.values() if not t.state.terminal]

    def list_for_user(self, username: str) -> list[TaskRecord]:
        with self._lock:
            return [t for t in self._tasks.values() if t.username == username]
