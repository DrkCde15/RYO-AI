"""Persistência de checkpoints do supervisor multiagente."""

from __future__ import annotations

import json
from typing import Any, Optional

from core.database.repository import BaseRepository


class CheckpointRepository(BaseRepository):
    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("agent_checkpoints", {
            "id": record["checkpoint_id"],
            "task_id": record["task_id"],
            "run_id": record["run_id"],
            "username": record["username"],
            "sequence": int(record["sequence"]),
            "label": record.get("label", ""),
            "state": record["state"],
            "objective": record.get("objective", ""),
            "payload_json": record["payload_json"],
            "created_at": record["created_at"],
        })
        created = self.get(record["checkpoint_id"])
        assert created is not None
        return created

    def get(self, checkpoint_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("agent_checkpoints", "id = ?", (checkpoint_id,))
        return self._decode(row) if row else None

    def list_for_task(self, task_id: str, username: str) -> list[dict[str, Any]]:
        rows = self.find_all(
            "agent_checkpoints",
            "task_id = ? AND username = ?",
            (task_id, username),
            order="sequence DESC",
        )
        return [self._decode(row) for row in rows]

    def latest_for_task(self, task_id: str, username: str) -> Optional[dict[str, Any]]:
        rows = self.find_all(
            "agent_checkpoints",
            "task_id = ? AND username = ?",
            (task_id, username),
            order="sequence DESC",
            limit=1,
        )
        return self._decode(rows[0]) if rows else None

    def max_sequence(self, task_id: str) -> int:
        result = self.raw_query(
            "SELECT COALESCE(MAX(sequence), 0) AS max_seq "
            "FROM agent_checkpoints WHERE task_id = ?",
            (task_id,),
            fetchone=True,
        )
        return int(result["max_seq"]) if result else 0

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        try:
            decoded["payload"] = json.loads(decoded.get("payload_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            decoded["payload"] = {}
        return decoded
