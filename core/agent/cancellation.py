"""Cancelamento cooperativo de execuções do agente."""

from __future__ import annotations

import threading

from core.agent.errors import ToolCancelledError


class CancellationToken:
    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def is_set(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self.cancelled:
            raise ToolCancelledError("Execução cancelada.")


class CancellationManager:
    """Registro thread-safe de tokens por ``run_id``/``task_id``."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tokens: dict[str, CancellationToken] = {}

    def create(self, run_id: str) -> CancellationToken:
        token = CancellationToken()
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
