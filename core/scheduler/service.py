"""Scheduler persistente em SQLite.

Jobs são persistidos em ``scheduler_jobs`` e cada execução em
``scheduler_job_runs``. O serviço faz polling de jobs vencidos, reivindica
cada job atomicamente (evitando execução dupla) e executa com limite de
paralelismo. Ao iniciar, jobs interrompidos por uma parada abrupta são
recuperados e marcados para reexecução.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any, Callable

from core.database.repositories.scheduler_repository import SchedulerRepository
from core.events import Event, EventBus, Events
from core.scheduler.errors import (
    SchedulerJobNotFoundError,
    SchedulerJobStateError,
    SchedulerValidationError,
)
from core.scheduler.schedule import (
    compute_next_run,
    format_iso,
    parse_iso,
    utc_now,
    validate_schedule,
)

logger = logging.getLogger(__name__)

JOB_TYPES = {"workflow"}
MAX_NAME_LENGTH = 120


def _json_text(value: Any, fallback: str) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise SchedulerValidationError(f"payload não serializável: {exc}") from exc


def _public_job(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "name": record.get("name", ""),
        "username": record.get("username", ""),
        "job_type": record.get("job_type", "workflow"),
        "payload": dict(record.get("payload") or {}),
        "schedule_kind": record.get("schedule_kind", ""),
        "cron_expression": record.get("cron_expression", "") or "",
        "interval_seconds": int(record.get("interval_seconds", 0) or 0),
        "run_at": record.get("run_at", "") or "",
        "enabled": bool(record.get("enabled")),
        "status": record.get("status", "active"),
        "next_run_at": record.get("next_run_at", ""),
        "last_run_at": record.get("last_run_at", "") or "",
        "last_status": record.get("last_status", "") or "",
        "last_error": record.get("last_error", "") or "",
        "run_count": int(record.get("run_count", 0) or 0),
        "failure_count": int(record.get("failure_count", 0) or 0),
        "created_at": record.get("created_at", ""),
        "updated_at": record.get("updated_at", ""),
    }


def _public_run(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "job_id": record["job_id"],
        "username": record.get("username", ""),
        "status": record.get("status", "running"),
        "scheduled_for": record.get("scheduled_for", "") or "",
        "started_at": record.get("started_at", ""),
        "finished_at": record.get("finished_at", "") or "",
        "duration_ms": float(record.get("duration_ms", 0.0) or 0.0),
        "result": record.get("result", "") or "",
        "error": record.get("error", "") or "",
    }


class SchedulerService:
    def __init__(
        self,
        repository: SchedulerRepository,
        *,
        runner: Callable[[dict[str, Any]], Any] | None = None,
        event_bus: EventBus | None = None,
        max_workers: int = 4,
        poll_interval: float = 1.0,
        auto_start: bool = False,
    ) -> None:
        self._repository = repository
        self._runner = runner
        self._event_bus = event_bus
        self._max_workers = max(1, min(16, int(max_workers or 4)))
        self._poll_interval = max(0.05, float(poll_interval or 1.0))
        self._auto_start = bool(auto_start)
        self._running = False
        self._thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._lifecycle_lock = threading.RLock()
        self._stop_event = threading.Event()
        self._inflight_lock = threading.Lock()
        self._inflight: set[str] = set()

    @property
    def repository(self) -> SchedulerRepository:
        return self._repository

    @property
    def running(self) -> bool:
        return self._running

    @property
    def max_workers(self) -> int:
        return self._max_workers

    def set_runner(self, runner: Callable[[dict[str, Any]], Any]) -> None:
        self._runner = runner

    def _publish(self, name: str, data: dict[str, Any]) -> None:
        if self._event_bus is None:
            return
        try:
            self._event_bus.publish(Event(name=name, data=data))
        except Exception:
            logger.debug("Falha ao publicar evento %s", name, exc_info=True)

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def get_job_record(self, job_id: str) -> dict[str, Any]:
        record = self._repository.get_job(job_id)
        if record is None:
            raise SchedulerJobNotFoundError(f"Job {job_id!r} não encontrado")
        return record

    def get_job(self, job_id: str) -> dict[str, Any]:
        return _public_job(self.get_job_record(job_id))

    def list_jobs(self) -> list[dict[str, Any]]:
        return [_public_job(record) for record in self._repository.list_jobs()]

    def list_jobs_for_user(self, username: str) -> list[dict[str, Any]]:
        return [
            _public_job(record)
            for record in self._repository.list_jobs_for_user(username)
        ]

    def _validate_payload(self, job_type: str, payload: Any) -> dict[str, Any]:
        kind = str(job_type or "").strip()
        if kind not in JOB_TYPES:
            raise SchedulerValidationError(
                "job_type deve ser um de: " + ", ".join(sorted(JOB_TYPES))
            )
        if not isinstance(payload, dict):
            raise SchedulerValidationError("payload deve ser um objeto JSON")
        _json_text(payload, "{}")
        if kind == "workflow":
            workflow_id = str(payload.get("workflow_id") or "").strip()
            if not workflow_id or len(workflow_id) > 128:
                raise SchedulerValidationError(
                    "payload.workflow_id é obrigatório para jobs de workflow"
                )
        return dict(payload)

    def create_job(
        self,
        username: str,
        *,
        name: str,
        job_type: str = "workflow",
        payload: dict[str, Any] | None = None,
        schedule_kind: str,
        cron_expression: str = "",
        interval_seconds: int = 0,
        run_at: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        clean_name = str(name or "").strip()
        if not clean_name:
            raise SchedulerValidationError("nome do job é obrigatório")
        if len(clean_name) > MAX_NAME_LENGTH:
            raise SchedulerValidationError("nome do job excede 120 caracteres")
        if not str(username or "").strip():
            raise SchedulerValidationError("username é obrigatório")
        clean_payload = self._validate_payload(job_type, payload or {})
        now = utc_now()
        schedule = validate_schedule(
            schedule_kind=schedule_kind,
            cron_expression=cron_expression,
            interval_seconds=interval_seconds,
            run_at=run_at,
            after=now,
        )
        timestamp = format_iso(now)
        job_id = str(uuid.uuid4())
        record = self._repository.create_job(
            {
                "id": job_id,
                "name": clean_name,
                "username": username,
                "job_type": str(job_type).strip(),
                "payload_json": _json_text(clean_payload, "{}"),
                "schedule_kind": schedule["schedule_kind"],
                "cron_expression": schedule["cron_expression"],
                "interval_seconds": schedule["interval_seconds"],
                "run_at": schedule["run_at"],
                "enabled": bool(enabled),
                "status": "active" if enabled else "disabled",
                "next_run_at": schedule["next_run_at"],
                "created_at": timestamp,
                "updated_at": timestamp,
            }
        )
        self._publish(
            Events.SCHEDULER_JOB_CREATED,
            {"job_id": job_id, "username": username, "name": clean_name},
        )
        if self._auto_start and enabled:
            self.start()
        return _public_job(record)

    def update_job(
        self,
        job_id: str,
        *,
        name: str | None = None,
        payload: dict[str, Any] | None = None,
        schedule_kind: str | None = None,
        cron_expression: str | None = None,
        interval_seconds: int | None = None,
        run_at: str | None = None,
        enabled: bool | None = None,
    ) -> dict[str, Any]:
        existing = self.get_job_record(job_id)
        if existing.get("status") == "running":
            raise SchedulerJobStateError("Job em execução não pode ser editado")
        updates: dict[str, Any] = {}
        now = utc_now()
        timestamp = format_iso(now)
        if name is not None:
            clean_name = str(name).strip()
            if not clean_name or len(clean_name) > MAX_NAME_LENGTH:
                raise SchedulerValidationError(
                    "nome do job deve ter 1-120 caracteres"
                )
            updates["name"] = clean_name
        if payload is not None:
            clean_payload = self._validate_payload(
                existing.get("job_type", "workflow"), payload
            )
            updates["payload_json"] = _json_text(clean_payload, "{}")

        schedule_changed = any(
            value is not None
            for value in (schedule_kind, cron_expression, interval_seconds, run_at)
        )
        toggle_on = enabled is True and not bool(existing.get("enabled"))
        if schedule_changed:
            schedule = validate_schedule(
                schedule_kind=schedule_kind or existing.get("schedule_kind", ""),
                cron_expression=(
                    cron_expression
                    if cron_expression is not None
                    else existing.get("cron_expression", "")
                ),
                interval_seconds=(
                    interval_seconds
                    if interval_seconds is not None
                    else existing.get("interval_seconds", 0)
                ),
                run_at=(
                    run_at
                    if run_at is not None
                    else existing.get("run_at", "")
                ),
                after=now,
            )
            updates.update(
                {
                    "schedule_kind": schedule["schedule_kind"],
                    "cron_expression": schedule["cron_expression"],
                    "interval_seconds": schedule["interval_seconds"],
                    "run_at": schedule["run_at"],
                    "next_run_at": schedule["next_run_at"],
                }
            )
        elif toggle_on:
            schedule = validate_schedule(
                schedule_kind=existing.get("schedule_kind", ""),
                cron_expression=existing.get("cron_expression", ""),
                interval_seconds=existing.get("interval_seconds", 0),
                run_at=existing.get("run_at", ""),
                after=now,
            )
            updates.update(
                {
                    "cron_expression": schedule["cron_expression"],
                    "interval_seconds": schedule["interval_seconds"],
                    "run_at": schedule["run_at"],
                    "next_run_at": schedule["next_run_at"],
                }
            )
        if enabled is not None:
            updates["enabled"] = bool(enabled)
            if enabled:
                updates["status"] = "active"
            else:
                updates["status"] = "disabled"
        updates["updated_at"] = timestamp
        updated = self._repository.update_job(job_id, updates)
        assert updated is not None
        self._publish(
            Events.SCHEDULER_JOB_UPDATED,
            {"job_id": job_id, "username": updated.get("username", "")},
        )
        if self._auto_start and updated.get("enabled"):
            self.start()
        return _public_job(updated)

    def delete_job(self, job_id: str) -> None:
        existing = self.get_job_record(job_id)
        if existing.get("status") == "running":
            raise SchedulerJobStateError("Job em execução não pode ser removido")
        self._repository.delete_job(job_id)
        self._publish(
            Events.SCHEDULER_JOB_DELETED,
            {"job_id": job_id, "username": existing.get("username", "")},
        )

    def list_runs(self, job_id: str, limit: int = 50) -> list[dict[str, Any]]:
        self.get_job_record(job_id)
        runs = self._repository.list_runs(job_id, limit=limit)
        return [_public_run(record) for record in runs]

    # ------------------------------------------------------------------
    # Execução
    # ------------------------------------------------------------------
    def _run_payload(self, job: dict[str, Any]) -> tuple[bool, str, str]:
        if self._runner is None:
            return False, "", "runner não configurado"
        try:
            result = self._runner(job)
            if isinstance(result, str):
                text = result
            elif result is None:
                text = ""
            else:
                text = json.dumps(result, ensure_ascii=False, default=str)
            return True, text[:4000], ""
        except Exception as exc:
            logger.exception("Job %s falhou", job.get("id"))
            return False, "", str(exc)[:2000]

    def _execute_claimed(
        self,
        job_snapshot: dict[str, Any],
        *,
        scheduled_for: str,
        trigger: str = "schedule",
    ) -> dict[str, Any]:
        job_id = job_snapshot["id"]
        run_id = str(uuid.uuid4())
        started_dt = utc_now()
        started_at = format_iso(started_dt)
        started_monotonic = time.monotonic()
        self._repository.create_run(
            {
                "id": run_id,
                "job_id": job_id,
                "username": job_snapshot.get("username", ""),
                "status": "running",
                "scheduled_for": scheduled_for,
                "started_at": started_at,
            }
        )
        self._publish(
            Events.SCHEDULER_JOB_STARTED,
            {
                "job_id": job_id,
                "run_id": run_id,
                "username": job_snapshot.get("username", ""),
                "trigger": trigger,
            },
        )
        fresh = job_snapshot
        try:
            fresh = self._repository.get_job(job_id) or job_snapshot
        except Exception:
            fresh = job_snapshot
        success, result_text, error = self._run_payload(fresh)
        duration_ms = (time.monotonic() - started_monotonic) * 1000.0
        finished_at = format_iso()
        status = "success" if success else "failed"
        run_record = self._repository.finish_run(
            run_id,
            {
                "status": status,
                "finished_at": finished_at,
                "duration_ms": duration_ms,
                "result": result_text,
                "error": error,
            },
        )
        # Recomputa o próximo agendamento após a execução.
        try:
            current = self._repository.get_job(job_id)
        except Exception:
            current = None
        if current is not None:
            updates: dict[str, Any] = {
                "last_run_at": started_at,
                "last_status": status,
                "last_error": error,
                "run_count": int(current.get("run_count", 0) or 0) + 1,
                "failure_count": int(current.get("failure_count", 0) or 0)
                + (0 if success else 1),
                "updated_at": finished_at,
            }
            kind = current.get("schedule_kind", "")
            if kind == "once":
                updates["enabled"] = False
                updates["status"] = "completed" if success else "failed"
            elif current.get("enabled") and current.get("status") != "disabled":
                try:
                    next_run = compute_next_run(
                        kind,
                        after=utc_now(),
                        interval_seconds=current.get("interval_seconds", 0),
                        cron_expression=current.get("cron_expression", ""),
                        run_at=current.get("run_at", ""),
                    )
                    updates["next_run_at"] = format_iso(next_run)
                    updates["status"] = "active"
                except Exception as exc:
                    updates["enabled"] = False
                    updates["status"] = "failed"
                    updates["last_error"] = (
                        error or f"Falha ao calcular próxima execução: {exc}"
                    )[:2000]
            else:
                updates["status"] = "disabled"
            try:
                self._repository.update_job(job_id, updates)
            except Exception:
                logger.exception("Falha ao atualizar job %s após execução", job_id)
        self._publish(
            Events.SCHEDULER_JOB_FINISHED,
            {
                "job_id": job_id,
                "run_id": run_id,
                "username": job_snapshot.get("username", ""),
                "status": status,
                "error": error,
                "duration_ms": duration_ms,
            },
        )
        assert run_record is not None
        return _public_run(run_record)

    def _recover_after_unexpected_failure(self, job_id: str) -> None:
        """Libera job preso em ``running`` quando a execução falha fora do runner."""
        try:
            current = self._repository.get_job(job_id)
            if current is None or current.get("status") != "running":
                return
            self._repository.update_job(
                job_id,
                {
                    "status": "active"
                    if current.get("enabled")
                    else "disabled",
                    "last_error": "falha interna na execução",
                    "updated_at": format_iso(),
                },
            )
        except Exception:
            logger.exception(
                "Falha ao liberar job %s após erro interno", job_id
            )

    def _run_claimed_wrapper(
        self,
        job_snapshot: dict[str, Any],
        scheduled_for: str,
        trigger: str,
    ) -> None:
        job_id = job_snapshot["id"]
        try:
            self._execute_claimed(
                job_snapshot,
                scheduled_for=scheduled_for,
                trigger=trigger,
            )
        except Exception:
            logger.exception("Falha inesperada no job %s", job_id)
            self._recover_after_unexpected_failure(job_id)
        finally:
            with self._inflight_lock:
                self._inflight.discard(job_id)

    def _claim_batch(
        self, *, now: datetime | None = None, limit: int = 20
    ) -> list[tuple[dict[str, Any], str]]:
        now_iso = format_iso(now or utc_now())
        candidates = self._repository.list_due_candidates(
            now_iso, limit=max(1, min(100, int(limit)))
        )
        claimed: list[tuple[dict[str, Any], str]] = []
        for candidate in candidates:
            with self._inflight_lock:
                if candidate["id"] in self._inflight:
                    continue
            if self._repository.claim_job(candidate["id"], now_iso):
                with self._inflight_lock:
                    self._inflight.add(candidate["id"])
                claimed.append((candidate, candidate.get("next_run_at", "")))
        return claimed

    def run_due_jobs(
        self,
        *,
        now: datetime | None = None,
        wait: bool = True,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Executa jobs vencidos. ``wait=True`` executa de forma síncrona."""
        claimed = self._claim_batch(now=now, limit=limit)
        if not claimed:
            return []
        runs: list[dict[str, Any]] = []
        if wait:
            for job, scheduled in claimed:
                job_id = job["id"]
                try:
                    run = self._execute_claimed(
                        job, scheduled_for=scheduled, trigger="schedule"
                    )
                    runs.append(run)
                except Exception:
                    logger.exception(
                        "Falha inesperada no job %s durante execução síncrona",
                        job_id,
                    )
                    self._recover_after_unexpected_failure(job_id)
                    raise
                finally:
                    with self._inflight_lock:
                        self._inflight.discard(job_id)
            return runs

        pool = self._pool
        for job, scheduled in claimed:
            job_id = job["id"]
            if pool is None:
                # Sem pool ativo: executa inline para não perder o job.
                try:
                    run = self._execute_claimed(
                        job, scheduled_for=scheduled, trigger="schedule"
                    )
                    runs.append(run)
                finally:
                    with self._inflight_lock:
                        self._inflight.discard(job_id)
                continue
            try:
                pool.submit(
                    self._run_claimed_wrapper, job, scheduled, "schedule"
                )
            except Exception:
                with self._inflight_lock:
                    self._inflight.discard(job_id)
                try:
                    self._repository.update_job(
                        job_id,
                        {
                            "status": "active",
                            "last_error": "falha ao enfileirar execução",
                            "updated_at": format_iso(),
                        },
                    )
                except Exception:
                    logger.exception("Falha ao liberar job %s", job_id)
        return runs

    def run_job_now(self, job_id: str) -> dict[str, Any]:
        record = self.get_job_record(job_id)
        if not record.get("enabled") or record.get("status") not in (
            "active",
            "failed",
            "completed",
        ):
            raise SchedulerJobStateError(
                "Job desabilitado, concluído ou em execução"
            )
        now_iso = format_iso()
        # Reativa job concluído/falho de execução única apenas para rodar.
        if record.get("status") in ("completed", "failed"):
            self._repository.update_job(
                job_id, {"status": "active", "updated_at": now_iso}
            )
        if not self._repository.claim_job(job_id, now_iso):
            raise SchedulerJobStateError("Job já está em execução")
        with self._inflight_lock:
            self._inflight.add(job_id)
        try:
            return self._execute_claimed(
                record,
                scheduled_for=record.get("next_run_at", "") or now_iso,
                trigger="manual",
            )
        except Exception:
            logger.exception(
                "Falha inesperada no job %s durante execução manual", job_id
            )
            self._recover_after_unexpected_failure(job_id)
            raise
        finally:
            with self._inflight_lock:
                self._inflight.discard(job_id)

    # ------------------------------------------------------------------
    # Polling / ciclo de vida
    # ------------------------------------------------------------------
    def recover_interrupted(self) -> int:
        return int(self._repository.recover_interrupted(format_iso()) or 0)

    def start(self) -> None:
        with self._lifecycle_lock:
            if self._running:
                return
            self.recover_interrupted()
            self._running = True
            self._stop_event.clear()
            self._pool = ThreadPoolExecutor(
                max_workers=self._max_workers,
                thread_name_prefix="ryo-scheduler",
            )
            self._thread = threading.Thread(
                target=self._loop,
                name="ryo-scheduler-poll",
                daemon=True,
            )
            self._thread.start()
            logger.info(
                "Scheduler started (interval=%.2fs, workers=%d)",
                self._poll_interval,
                self._max_workers,
            )

    def stop(self, timeout: float = 2.0) -> None:
        with self._lifecycle_lock:
            self._running = False
            self._stop_event.set()
            thread = self._thread
            self._thread = None
            pool = self._pool
            self._pool = None
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        if pool is not None:
            pool.shutdown(wait=False, cancel_futures=True)

    def _loop(self) -> None:
        while self._running:
            try:
                self.run_due_jobs(wait=False)
            except Exception:
                logger.exception("Falha no ciclo do scheduler")
            self._stop_event.wait(self._poll_interval)

    def health(self) -> dict[str, Any]:
        jobs = self._repository.list_jobs()
        runs_running = 0
        for job in jobs:
            for run in self._repository.list_runs(job["id"], limit=5):
                if run.get("status") == "running":
                    runs_running += 1
        return {
            "running": self._running,
            "jobs": len(jobs),
            "active_jobs": sum(
                1
                for job in jobs
                if job.get("enabled") and job.get("status") == "active"
            ),
            "running_jobs": runs_running,
            "max_workers": self._max_workers,
            "poll_interval_seconds": self._poll_interval,
        }
