from __future__ import annotations

import logging

from core.database.repositories.workflow_repository import (
    WorkflowRepository,
    WorkflowRunRepository,
)
from core.events import Event, Events
from core.module import Module
from core.workflow.executor import WorkflowExecutor
from core.workflow.scheduler import WorkflowScheduler
from core.workflow.service import WorkflowService

logger = logging.getLogger(__name__)


class WorkflowModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._executor: WorkflowExecutor | None = None
        self._scheduler: WorkflowScheduler | None = None
        self._service: WorkflowService | None = None

    @property
    def executor(self) -> WorkflowExecutor:
        assert self._executor is not None
        return self._executor

    @property
    def scheduler(self) -> WorkflowScheduler:
        assert self._scheduler is not None
        return self._scheduler

    @property
    def service(self) -> WorkflowService:
        assert self._service is not None
        return self._service

    def init(self) -> None:
        tool_registry = self._resolve_tool_registry()
        ai_complete = self._get_ai_complete()
        history = self._resolve_optional("execution_history")
        permission_policy = self._resolve_optional("tool_permission_policy")

        self._executor = WorkflowExecutor(
            tool_registry=tool_registry,
            ai_complete=ai_complete,
            history=history,
            permission_policy=permission_policy,
        )
        self._scheduler = WorkflowScheduler()

        repository = self._resolve_optional("workflow_repository") or WorkflowRepository()
        run_repository = (
            self._resolve_optional("workflow_run_repository") or WorkflowRunRepository()
        )
        self._service = WorkflowService(
            repository=repository,
            run_repository=run_repository,
            executor=self._executor,
            event_bus=self.container.event_bus,
        )

        self.container.register("workflow_executor", self._executor)
        self.container.register("workflow_scheduler", self._scheduler)
        self.container.register("workflow_service", self._service)
        self.container.register("workflow_module", self)
        self.container.event_bus.subscribe(Events.WORKFLOW_STARTED, self._on_event)

        logger.info("Workflow module initialized")

    def start(self) -> None:
        self._scheduler.start()

    def stop(self) -> None:
        if self._scheduler is not None:
            self._scheduler.stop()

    def _resolve_tool_registry(self):
        try:
            return self.container.resolve("tool_registry")
        except Exception:
            return None

    def _resolve_optional(self, name: str):
        try:
            return self.container.resolve(name)
        except Exception:
            return None

    def _get_ai_complete(self):
        try:
            gw = self.container.resolve("aigatewaymodule")
            return gw.complete
        except Exception:
            return None

    def _on_event(self, event: Event) -> None:
        pass
