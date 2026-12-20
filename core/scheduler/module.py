"""Módulo do scheduler persistente.

Resolve o ``workflow_service`` para executar jobs do tipo ``workflow`` e
mantém o serviço de polling em segundo plano apenas quando há jobs.
"""

from __future__ import annotations

import logging
from typing import Any

from core.database.repositories.scheduler_repository import SchedulerRepository
from core.module import Module
from core.scheduler.service import SchedulerService

logger = logging.getLogger(__name__)


class SchedulerModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._service: SchedulerService | None = None

    @property
    def service(self) -> SchedulerService:
        assert self._service is not None
        return self._service

    def init(self) -> None:
        settings = self.container.settings
        repository = self._resolve_optional("scheduler_repository") or SchedulerRepository()
        max_workers = int(getattr(settings, "scheduler_max_workers", 4) or 4)
        poll_interval = float(
            getattr(settings, "scheduler_poll_interval_seconds", 1.0) or 1.0
        )
        self._service = SchedulerService(
            repository,
            runner=self._run_job,
            event_bus=self.container.event_bus,
            max_workers=max_workers,
            poll_interval=poll_interval,
            auto_start=True,
        )
        self.container.register("scheduler_service", self._service)
        self.container.register("scheduler_module", self)
        logger.info("Scheduler module initialized")

    def start(self) -> None:
        try:
            if self.service.repository.list_jobs():
                self.service.start()
        except Exception:
            logger.exception("Falha ao iniciar scheduler persistente")

    def stop(self) -> None:
        if self._service is not None:
            self._service.stop()

    def _resolve_optional(self, name: str) -> Any:
        try:
            return self.container.resolve(name)
        except Exception:
            return None

    def _run_job(self, job: dict[str, Any]) -> Any:
        job_type = job.get("job_type", "")
        if job_type != "workflow":
            raise ValueError(f"job_type não suportado: {job_type}")
        payload = job.get("payload") or {}
        workflow_id = str(payload.get("workflow_id") or "").strip()
        if not workflow_id:
            raise ValueError("payload.workflow_id ausente")
        workflow_service = self._resolve_optional("workflow_service")
        if workflow_service is None:
            raise RuntimeError("workflow_service indisponível")
        run = workflow_service.run_workflow(workflow_id)
        if run.get("status") != "completed":
            raise RuntimeError(
                run.get("error") or f"workflow terminou com status {run.get('status')}"
            )
        return {
            "workflow_id": workflow_id,
            "run_id": run.get("id", ""),
            "status": run.get("status", ""),
        }

    def create_workflow_job(
        self,
        username: str,
        *,
        workflow_id: str,
        name: str = "",
        schedule_kind: str,
        cron_expression: str = "",
        interval_seconds: int = 0,
        run_at: str = "",
        enabled: bool = True,
    ) -> dict[str, Any]:
        return self.service.create_job(
            username,
            name=name or f"workflow:{workflow_id[:8]}",
            job_type="workflow",
            payload={"workflow_id": workflow_id},
            schedule_kind=schedule_kind,
            cron_expression=cron_expression,
            interval_seconds=interval_seconds,
            run_at=run_at,
            enabled=enabled,
        )
