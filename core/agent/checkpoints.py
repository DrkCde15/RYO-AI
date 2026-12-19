"""Checkpoints persistentes do supervisor multiagente.

Cada checkpoint é um snapshot JSON autocontido (plano, subtarefas, memória
compartilhada e estado) com sequência monotônica por tarefa e dono explícito
(``username``). Leituras de outro usuário retornam ``None``/lista vazia
(fail-closed). A persistência usa ``CheckpointRepository`` quando disponível,
com fallback em memória para execuções sem banco.
"""

from __future__ import annotations

import copy
import json
import logging
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from core.agent.errors import CheckpointError

logger = logging.getLogger(__name__)

MAX_PAYLOAD_CHARS = 500_000


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


@dataclass
class Checkpoint:
    checkpoint_id: str
    task_id: str
    run_id: str
    username: str
    sequence: int
    label: str
    state: str
    objective: str
    payload: dict[str, Any] = field(default_factory=dict)
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "checkpoint_id": self.checkpoint_id,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "username": self.username,
            "sequence": self.sequence,
            "label": self.label,
            "state": self.state,
            "objective": self.objective,
            "payload": copy.deepcopy(self.payload),
            "created_at": self.created_at,
        }

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "Checkpoint":
        payload = record.get("payload")
        if not isinstance(payload, dict):
            try:
                payload = json.loads(record.get("payload_json") or "{}")
            except (json.JSONDecodeError, TypeError) as exc:
                raise CheckpointError("Checkpoint persistido com payload inválido.") from exc
        return cls(
            checkpoint_id=record["checkpoint_id"] if "checkpoint_id" in record else record["id"],
            task_id=record["task_id"],
            run_id=record["run_id"],
            username=record["username"],
            sequence=int(record.get("sequence", 0)),
            label=record.get("label", "") or "",
            state=record["state"],
            objective=record.get("objective", "") or "",
            payload=payload,
            created_at=record.get("created_at", "") or "",
        )


class CheckpointManager:
    def __init__(
        self,
        repository: Any = None,
        *,
        max_payload_chars: int = MAX_PAYLOAD_CHARS,
    ) -> None:
        self._repository = repository
        self._max_payload_chars = max(1, int(max_payload_chars))
        self._memory: dict[str, Checkpoint] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _validate_identifier(value: str, field_name: str) -> str:
        clean = str(value or "").strip()
        if not clean:
            raise CheckpointError(f"{field_name} obrigatório para checkpoint.")
        return clean

    def _repository_available(self) -> bool:
        return self._repository is not None

    def _max_sequence(self, task_id: str) -> int:
        memory_max = max(
            (cp.sequence for cp in self._memory.values() if cp.task_id == task_id),
            default=0,
        )
        if not self._repository_available():
            return memory_max
        try:
            repo_max = int(self._repository.max_sequence(task_id))
        except Exception:
            logger.warning("Falha ao consultar sequência de checkpoints", exc_info=True)
            repo_max = 0
        return max(memory_max, repo_max)

    def save(
        self,
        task_id: str,
        run_id: str,
        username: str,
        state: str,
        payload: dict[str, Any],
        *,
        objective: str = "",
        label: str = "",
    ) -> Checkpoint:
        task = self._validate_identifier(task_id, "task_id")
        run = self._validate_identifier(run_id, "run_id")
        user = self._validate_identifier(username, "username")
        clean_state = self._validate_identifier(state, "state")
        if len(clean_state) > 64:
            raise CheckpointError("Estado de checkpoint inválido.")
        if not isinstance(payload, dict):
            raise CheckpointError("Payload de checkpoint deve ser um objeto JSON.")
        try:
            payload_json = json.dumps(
                payload,
                ensure_ascii=False,
                allow_nan=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        except (TypeError, ValueError, OverflowError) as exc:
            raise CheckpointError(f"Payload de checkpoint não é JSON válido: {exc}") from exc
        if len(payload_json) > self._max_payload_chars:
            raise CheckpointError(
                "Payload de checkpoint excede o limite de "
                f"{self._max_payload_chars} caracteres."
            )
        stored_payload = json.loads(payload_json)
        with self._lock:
            sequence = self._max_sequence(task) + 1
            created_at = _now()
            checkpoint = Checkpoint(
                checkpoint_id=str(uuid.uuid4()),
                task_id=task,
                run_id=run,
                username=user,
                sequence=sequence,
                label=str(label or ""),
                state=clean_state,
                objective=str(objective or ""),
                payload=stored_payload,
                created_at=created_at,
            )
            self._memory[checkpoint.checkpoint_id] = self._clone(checkpoint)
            if self._repository_available():
                try:
                    record = {
                        "checkpoint_id": checkpoint.checkpoint_id,
                        "task_id": checkpoint.task_id,
                        "run_id": checkpoint.run_id,
                        "username": checkpoint.username,
                        "sequence": checkpoint.sequence,
                        "label": checkpoint.label,
                        "state": checkpoint.state,
                        "objective": checkpoint.objective,
                        "payload_json": payload_json,
                        "created_at": checkpoint.created_at,
                    }
                    self._repository.create(record)
                except Exception:
                    logger.warning(
                        "Falha ao persistir checkpoint %s; mantido em memória",
                        checkpoint.checkpoint_id,
                        exc_info=True,
                    )
        return checkpoint

    @staticmethod
    def _clone(checkpoint: Checkpoint) -> Checkpoint:
        return Checkpoint(
            checkpoint_id=checkpoint.checkpoint_id,
            task_id=checkpoint.task_id,
            run_id=checkpoint.run_id,
            username=checkpoint.username,
            sequence=checkpoint.sequence,
            label=checkpoint.label,
            state=checkpoint.state,
            objective=checkpoint.objective,
            payload=copy.deepcopy(checkpoint.payload),
            created_at=checkpoint.created_at,
        )

    def get(self, checkpoint_id: str, *, username: str) -> Checkpoint | None:
        clean_id = str(checkpoint_id or "").strip()
        user = str(username or "").strip()
        if not clean_id or not user:
            return None
        record: dict[str, Any] | None = None
        if self._repository_available():
            try:
                found = self._repository.get(clean_id)
                if found is not None:
                    record = found
            except Exception:
                logger.warning("Falha ao ler checkpoint %s", clean_id, exc_info=True)
        if record is not None:
            checkpoint = Checkpoint.from_record(record)
            if checkpoint.username != user:
                return None
            return checkpoint
        with self._lock:
            cached = self._memory.get(clean_id)
            if cached is None or cached.username != user:
                return None
            return self._clone(cached)

    def list_for_task(self, task_id: str, *, username: str) -> list[Checkpoint]:
        clean_task = str(task_id or "").strip()
        user = str(username or "").strip()
        if not clean_task or not user:
            return []
        merged: dict[str, Checkpoint] = {}
        with self._lock:
            for cached in self._memory.values():
                if cached.task_id == clean_task and cached.username == user:
                    merged[cached.checkpoint_id] = self._clone(cached)
        if self._repository_available():
            try:
                for record in self._repository.list_for_task(clean_task, user):
                    checkpoint = Checkpoint.from_record(record)
                    if checkpoint.username == user:
                        merged[checkpoint.checkpoint_id] = checkpoint
            except Exception:
                logger.warning("Falha ao listar checkpoints da tarefa %s", clean_task, exc_info=True)
        return sorted(
            merged.values(),
            key=lambda checkpoint: (checkpoint.sequence, checkpoint.created_at),
            reverse=True,
        )

    def latest_for_task(self, task_id: str, *, username: str) -> Checkpoint | None:
        checkpoints = self.list_for_task(task_id, username=username)
        return checkpoints[0] if checkpoints else None

    def count_for_task(self, task_id: str, *, username: str) -> int:
        return len(self.list_for_task(task_id, username=username))
