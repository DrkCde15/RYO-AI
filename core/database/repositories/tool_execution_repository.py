"""Persistência do histórico de execuções de ferramentas."""

from __future__ import annotations

import json
from typing import Any, Optional

from core.database.repository import BaseRepository


class ToolExecutionRepository(BaseRepository):
    def upsert(self, record: dict[str, Any]) -> bool:
        payload = {
            "execution_id": record["execution_id"],
            "run_id": record.get("run_id", ""),
            "task_id": record.get("task_id", ""),
            "username": record.get("username", ""),
            "step_index": int(record.get("step_index", 0)),
            "tool_name": record.get("tool_name", ""),
            "args_json": json.dumps(record.get("args") or {}, ensure_ascii=False),
            "status": record.get("status", "pending"),
            "state": record.get("state", "pending_approval"),
            "observation": record.get("observation", ""),
            "error": record.get("error", ""),
            "duration_ms": float(record.get("duration_ms", 0.0)),
            "idempotency_key": record.get("idempotency_key", ""),
            "created_at": record.get("created_at"),
            "finished_at": record.get("finished_at"),
            "transitions_json": json.dumps(record.get("transitions") or [], ensure_ascii=False),
        }
        columns = ", ".join(payload)
        placeholders = ", ".join("?" for _ in payload)
        updates = ", ".join(
            f"{col} = excluded.{col}"
            for col in payload
            if col != "execution_id"
        )
        query = (
            f"INSERT INTO tool_executions ({columns}) VALUES ({placeholders}) "
            f"ON CONFLICT(execution_id) DO UPDATE SET {updates}"
        )
        return self._execute(query, tuple(payload.values()), commit=True)

    def get(self, execution_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("tool_executions", "execution_id = ?", (execution_id,))
        return self._decode(row) if row else None

    def list_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.find_all(
            "tool_executions",
            "run_id = ?",
            (run_id,),
            order="step_index ASC, created_at ASC",
        )
        return [self._decode(row) for row in rows]

    def list_recent(self, username: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if username:
            rows = self.find_all(
                "tool_executions",
                "username = ?",
                (username,),
                order="created_at DESC",
                limit=limit,
            )
        else:
            rows = self.find_all(
                "tool_executions", order="created_at DESC", limit=limit
            )
        return [self._decode(row) for row in rows]

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        for key, dest in (("args_json", "args"), ("transitions_json", "transitions")):
            try:
                decoded[dest] = json.loads(decoded.get(key) or ("{}" if dest == "args" else "[]"))
            except Exception:
                decoded[dest] = {} if dest == "args" else []
        return decoded
