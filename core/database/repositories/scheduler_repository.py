"""Persistência de jobs e execuções do scheduler persistente."""

from __future__ import annotations

import json
from typing import Any, Optional

from core.database.connection import get_connection, release_connection
from core.database.repository import BaseRepository


class SchedulerRepository(BaseRepository):
    def create_job(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("scheduler_jobs", {
            "id": record["id"],
            "name": record["name"],
            "username": record["username"],
            "job_type": record.get("job_type", "workflow"),
            "payload_json": record.get("payload_json", "{}"),
            "schedule_kind": record["schedule_kind"],
            "cron_expression": record.get("cron_expression", ""),
            "interval_seconds": int(record.get("interval_seconds", 0) or 0),
            "run_at": record.get("run_at", ""),
            "enabled": 1 if record.get("enabled", True) else 0,
            "status": record.get("status", "active"),
            "next_run_at": record["next_run_at"],
            "last_run_at": record.get("last_run_at", ""),
            "last_status": record.get("last_status", ""),
            "last_error": record.get("last_error", ""),
            "run_count": 0,
            "failure_count": 0,
            "created_at": record["created_at"],
            "updated_at": record["updated_at"],
        })
        created = self.get_job(record["id"])
        assert created is not None
        return created

    def get_job(self, job_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("scheduler_jobs", "id = ?", (job_id,))
        return self._decode_job(row) if row else None

    def list_jobs_for_user(self, username: str) -> list[dict[str, Any]]:
        rows = self.find_all(
            "scheduler_jobs",
            "username = ?",
            (username,),
            order="created_at DESC, id ASC",
        )
        return [self._decode_job(row) for row in rows]

    def list_jobs(self) -> list[dict[str, Any]]:
        rows = self.find_all("scheduler_jobs", order="created_at DESC, id ASC")
        return [self._decode_job(row) for row in rows]

    def update_job(
        self, job_id: str, data: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        if not data:
            return self.get_job(job_id)
        prepared = dict(data)
        if "enabled" in prepared:
            prepared["enabled"] = 1 if prepared["enabled"] else 0
        self.update("scheduler_jobs", prepared, "id = ?", (job_id,))
        return self.get_job(job_id)

    def delete_job(self, job_id: str) -> bool:
        return self.delete("scheduler_jobs", "id = ?", (job_id,))

    def list_due_candidates(
        self, now_iso: str, limit: int = 20
    ) -> list[dict[str, Any]]:
        rows = self.find_all(
            "scheduler_jobs",
            "enabled = 1 AND status = 'active' AND next_run_at <= ?",
            (now_iso,),
            order="next_run_at ASC",
            limit=max(1, min(100, int(limit))),
        )
        return [self._decode_job(row) for row in rows]

    def claim_job(self, job_id: str, claimed_at: str) -> bool:
        """Reivindica atomicamente um job (evita execução dupla)."""
        conn = get_connection()
        try:
            cursor = conn.execute(
                "UPDATE scheduler_jobs SET status = 'running', updated_at = ? "
                "WHERE id = ? AND enabled = 1 AND status = 'active'",
                (claimed_at, job_id),
            )
            conn.commit()
            return cursor.rowcount > 0
        finally:
            release_connection(conn)

    def recover_interrupted(self, recovered_at: str) -> int:
        conn = get_connection()
        try:
            jobs_cursor = conn.execute(
                "UPDATE scheduler_jobs SET status = CASE WHEN enabled = 1 "
                "THEN 'active' ELSE 'disabled' END, updated_at = ?, "
                "last_error = CASE WHEN last_error = '' THEN 'interrupted' "
                "ELSE last_error END WHERE status = 'running'",
                (recovered_at,),
            )
            conn.execute(
                "UPDATE scheduler_job_runs SET status = 'failed', "
                "error = 'interrupted', finished_at = ? WHERE status = 'running'",
                (recovered_at,),
            )
            conn.commit()
            return int(jobs_cursor.rowcount or 0)
        finally:
            release_connection(conn)


    def create_run(self, record: dict[str, Any]) -> dict[str, Any]:
        self.insert("scheduler_job_runs", {
            "id": record["id"],
            "job_id": record["job_id"],
            "username": record["username"],
            "status": record.get("status", "running"),
            "scheduled_for": record.get("scheduled_for", ""),
            "started_at": record["started_at"],
            "finished_at": record.get("finished_at", ""),
            "duration_ms": float(record.get("duration_ms", 0.0)),
            "result": record.get("result", ""),
            "error": record.get("error", ""),
        })
        created = self.get_run(record["id"])
        assert created is not None
        return created

    def finish_run(
        self, run_id: str, data: dict[str, Any]
    ) -> Optional[dict[str, Any]]:
        self.update("scheduler_job_runs", data, "id = ?", (run_id,))
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> Optional[dict[str, Any]]:
        row = self.find_one("scheduler_job_runs", "id = ?", (run_id,))
        return row

    def list_runs(
        self, job_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        return self.find_all(
            "scheduler_job_runs",
            "job_id = ?",
            (job_id,),
            order="started_at DESC",
            limit=max(1, min(200, int(limit))),
        )

    @staticmethod
    def _decode_job(row: dict[str, Any]) -> dict[str, Any]:
        decoded = dict(row)
        decoded["enabled"] = bool(decoded.get("enabled"))
        try:
            payload = json.loads(decoded.get("payload_json") or "{}")
        except (json.JSONDecodeError, TypeError):
            payload = {}
        decoded["payload"] = payload if isinstance(payload, dict) else {}
        return decoded
