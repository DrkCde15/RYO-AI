"""Persistência de workflows e histórico de execuções (Workflow Builder)."""

from __future__ import annotations

import json
from typing import Any, Optional

from core.database.repository import BaseRepository


class WorkflowRepository(BaseRepository):
    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("workflows", {
            "id": record["id"],
            "username": record["username"],
            "name": record["name"],
            "description": record.get("description", ""),
            "definition_json": record["definition_json"],
            "version": int(record.get("version", 1)),
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        })
        created = self.get(record["id"])
        assert created is not None
        return created

    def get(self, workflow_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("workflows", "id = ?", (workflow_id,))
        return self._decode(row) if row else None

    def list_for_user(self, username: str) -> list[dict[str, Any]]:
        rows = self.find_all(
            "workflows",
            "username = ?",
            (username,),
            order="updated_at DESC, id ASC",
        )
        return [self._decode(row) for row in rows]

    def list_all(self) -> list[dict[str, Any]]:
        rows = self.find_all("workflows", order="updated_at DESC, id ASC")
        return [self._decode(row) for row in rows]

    def update(self, workflow_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        if not data:
            return self.get(workflow_id)
        BaseRepository.update(self, "workflows", data, "id = ?", (workflow_id,))
        return self.get(workflow_id)

    def delete(self, workflow_id: str) -> bool:
        return BaseRepository.delete(self, "workflows", "id = ?", (workflow_id,))

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        try:
            definition = json.loads(decoded.get("definition_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            definition = {}
        decoded["definition"] = definition if isinstance(definition, dict) else {}
        return decoded


class WorkflowRunRepository(BaseRepository):
    def create(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("workflow_runs", {
            "id": record["id"],
            "workflow_id": record["workflow_id"],
            "username": record["username"],
            "status": record.get("status", "running"),
            "started_at": record["started_at"],
            "finished_at": record.get("finished_at", ""),
            "duration_ms": float(record.get("duration_ms", 0.0)),
            "steps_json": record.get("steps_json", "[]"),
            "context_json": record.get("context_json", "{}"),
            "error": record.get("error", ""),
        })
        created = self.get(record["id"])
        assert created is not None
        return created

    def update(self, run_id: str, data: dict[str, Any]) -> Optional[dict[str, Any]]:
        if not data:
            return self.get(run_id)
        BaseRepository.update(self, "workflow_runs", data, "id = ?", (run_id,))
        return self.get(run_id)

    def get(self, run_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("workflow_runs", "id = ?", (run_id,))
        return self._decode(row) if row else None

    def list_for_workflow(
        self, workflow_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        rows = self.find_all(
            "workflow_runs",
            "workflow_id = ?",
            (workflow_id,),
            order="started_at DESC",
            limit=max(1, min(200, int(limit))),
        )
        return [self._decode(row) for row in rows]

    @staticmethod
    def _decode(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        try:
            decoded["steps"] = json.loads(decoded.get("steps_json") or "[]")
        except (json.JSONDecodeError, TypeError):
            decoded["steps"] = []
        try:
            decoded["context"] = json.loads(decoded.get("context_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            decoded["context"] = {}
        return decoded
