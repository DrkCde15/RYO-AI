"""Cancelamento cooperativo de execuções do agente.

Tokens podem ser encadeados: um token filho herda o cancelamento de qualquer
ancestral (inclusive ``threading.Event`` externo), permitindo que o
cancelamento do supervisor interrompa todos os subagentes em execução.
"""

from __future__ import annotations

import threading
from typing import Any


def _is_cancelled_state(source: Any) -> bool:
    if source is None:
        return False
    cancelled = getattr(source, "cancelled", None)
    if isinstance(cancelled, bool):
        return cancelled
    if callable(cancelled):
        return bool(cancelled())
    is_set = getattr(source, "is_set", None)
    if callable(is_set):
        return bool(is_set())
    return False


class CancellationToken:
    def __init__(self, parent: Any = None) -> None:
        self._event = threading.Event()
        self._parents: list[Any] = []
        if parent is not None:
            self._parents.append(parent)

    def add_parent(self, parent: Any) -> None:
        if parent is not None and parent is not self and parent not in self._parents:
            self._parents.append(parent)

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        if self._event.is_set():
            return True
        return any(_is_cancelled_state(parent) for parent in self._parents)

    def is_set(self) -> bool:
        return self.cancelled

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            from core.agent.errors import ToolCancelledError

            raise ToolCancelledError("Execução cancelada.")


class CancellationManager:
    """Registro thread-safe de tokens por ``run_id``/``task_id``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, CancellationToken] = {}

    def create(self, run_id: str, parent: Any = None) -> CancellationToken:
        token = CancellationToken(parent=parent)
        with self._lock:
            self._tokens[run_id] = token
        return token

    def get(self, run_id: str) -> CancellationToken | None:
        with self._lock:
            return self._tokens.get(run_id)

    def cancel(self, run_id: str) -> bool:
        with self._lock:
            token = self._tokens.get(run_id)
        if token is None:
            return False
        token.cancel()
        return True

    def is_cancelled(self, run_id: str) -> bool:
        token = self.get(run_id)
        return bool(token and token.cancelled)

    def remove(self, run_id: str) -> None:
        with self._lock:
            self._tokens.pop(run_id, None)

    def active_run_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._tokens)
