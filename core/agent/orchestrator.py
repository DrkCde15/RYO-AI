"""Orquestrador do agente — único ponto de entrada do Agent Runtime.

Serviços registrados no container:

- ``tool_registry``: registro único de ferramentas;
- ``agent_runtime``: fábrica/gerenciador do runtime;
- ``execution_history``: histórico de execuções de ferramentas;
- ``agent_task_manager``: estado das tarefas;
- ``cancellation_manager``: cancelamento cooperativo;
- ``tool_permission_policy``: política RBAC das ferramentas;
- ``agent_orchestrator``: este módulo.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from core.agent.agent import Agent, AgentState
from core.agent.cancellation import CancellationManager
from core.agent.history import ExecutionHistory
from core.agent.permissions import ToolPermissionPolicy
from core.agent.registry import ToolRegistry
from core.agent.state import TaskManager, TaskRecord, TaskState
from core.agent.tool import ToolContext
from core.events import Event, Events
from core.module import Module

logger = logging.getLogger(__name__)


class AgentOrchestratorModule(Module):
    def __init__(self, container) -> None:
        super().__init__(container)
        self._registry: ToolRegistry | None = None
        self._history: ExecutionHistory | None = None
        self._task_manager: TaskManager | None = None
        self._cancellation: CancellationManager | None = None
        self._permission_policy: ToolPermissionPolicy | None = None
        self._last_agent: Agent | None = None

    @property
    def registry(self) -> ToolRegistry:
        assert self._registry is not None
        return self._registry

    @property
    def history(self) -> ExecutionHistory | None:
        return self._history

    @property
    def task_manager(self) -> TaskManager | None:
        return self._task_manager

    @property
    def cancellation_manager(self) -> CancellationManager | None:
        return self._cancellation

    @property
    def permission_policy(self) -> ToolPermissionPolicy | None:
        return self._permission_policy

    def _resolve_optional(self, name: str) -> Any:
        try:
            return self.container.resolve(name)
        except Exception:
            return None

    def init(self) -> None:
        self._registry = ToolRegistry()
        self._history = ExecutionHistory(
            repository=self._resolve_optional("tool_execution_repository")
        )
        self._task_manager = TaskManager(
            repository=self._resolve_optional("agent_task_repository")
        )
        self._cancellation = CancellationManager()
        self._permission_policy = ToolPermissionPolicy()

        self.container.register("tool_registry", self._registry)
        self.container.register("agent_runtime", self)
        self.container.register("execution_history", self._history)
        self.container.register("agent_task_manager", self._task_manager)
        self.container.register("cancellation_manager", self._cancellation)
        self.container.register("tool_permission_policy", self._permission_policy)
        self.container.register("agent_orchestrator", self)
        self.container.event_bus.subscribe(Events.AGENT_RAN, self._on_agent_event)
        logger.info("Agent Orchestrator initialized")

    def start(self) -> None:
        logger.info("Tool registry has %d tools", len(self._registry))

    def _on_agent_event(self, event: Event) -> None:
        pass

    def _get_ai_complete(self):
        try:
            gw = self.container.resolve("aigatewaymodule")
            return gw.complete
        except Exception:
            from ai_service import gerar_resposta_ia
            return lambda prompt, username=None: gerar_resposta_ia(prompt, username=username or "")

    def _ensure_tools_registered(self) -> bool:
        """Registra as ferramentas legadas na primeira execução do agente.

        O registro é lazy porque ``tools.py`` depende de bibliotecas de
        desktop/Windows que não devem ser exigidas apenas para iniciar o core.
        Retorna False se nenhuma ferramenta pôde ser carregada.
        """
        if len(self._registry) > 0:
            return True
        try:
            from core.agent.legacy_adapter import register_legacy_tools

            total = register_legacy_tools(self._registry)
            logger.info("Registered %d legacy tools in the core registry", total)
        except Exception as exc:
            logger.warning("Could not register legacy tools: %s", exc)
        return len(self._registry) > 0

    def run_agent(self, objective: str, username: str, token: str | None = None,
                  session_id: str | None = None, status: Any = None,
                  confirm_callback: Any = None,
                  task_id: str | None = None,
                  run_id: str | None = None) -> str:
        if not self._ensure_tools_registered():
            raise RuntimeError(
                "Nenhuma ferramenta disponível para o agente; "
                "verifique a instalacao das dependencias de ferramentas."
            )

        agent_kwargs: dict[str, Any] = {}
        if self._history is not None:
            agent_kwargs["history"] = self._history
        if self._task_manager is not None:
            agent_kwargs["task_manager"] = self._task_manager
        if self._cancellation is not None:
            agent_kwargs["cancellation_manager"] = self._cancellation
        if self._permission_policy is not None:
            agent_kwargs["permission_policy"] = self._permission_policy
        if self._history is not None or self._task_manager is not None:
            agent_kwargs["on_event"] = self._handle_runtime_event

        agent = Agent(
            self.registry,
            self._get_ai_complete(),
            confirm_callback=confirm_callback,
            **agent_kwargs,
        )
        self._last_agent = agent
        ctx = ToolContext(
            username=username,
            token=token,
            session_id=session_id,
            extra={"status": status},
            run_id=run_id or "",
            task_id=task_id or "",
        )
        result = agent.run(objective, ctx)

        self.container.event_bus.publish(Event(
            name=Events.AGENT_RAN,
            data={
                "task_id": agent.task_id,
                "run_id": getattr(agent, "run_id", ""),
                "objective": objective,
                "username": username,
                "state": agent.state.value,
                "steps": agent.steps,
                "error": getattr(agent, "error", ""),
            },
        ))

        status_data = agent.get_status()
        if self._task_manager is None:
            # Compatibilidade com containers mínimos de teste que injetam
            # apenas o registry.
            self._persist_task(status_data, username, objective)
        return result

    def run_agent_task(self, objective: str, username: str, token: str | None = None,
                       session_id: str | None = None, status: Any = None,
                       confirm_callback: Any = None) -> TaskRecord:
        """Executa e devolve o registro da tarefa (usado por API/CLI/MCP)."""
        result = self.run_agent(
            objective,
            username,
            token=token,
            session_id=session_id,
            status=status,
            confirm_callback=confirm_callback,
        )
        agent = self._last_agent
        if agent is not None and self._task_manager is not None:
            task = self._task_manager.get(agent.task_id)
            if task is not None:
                return task
        state_map = {
            AgentState.COMPLETED: TaskState.COMPLETED,
            AgentState.CANCELLED: TaskState.CANCELLED,
        }
        agent_state = agent.state if agent is not None else AgentState.FAILED
        return TaskRecord(
            task_id=agent.task_id if agent is not None else str(uuid.uuid4()),
            username=username,
            objective=objective,
            state=state_map.get(agent_state, TaskState.FAILED),
            result=result,
            error=getattr(agent, "error", "") if agent is not None else "",
            steps=agent.steps if agent is not None else 0,
        )

    def _handle_runtime_event(self, name: str, data: dict[str, Any]) -> None:
        try:
            self.container.event_bus.publish(Event(name=name, data=data))
        except Exception:
            logger.debug("Event bus indisponivel para %s", name, exc_info=True)

    def get_task(self, task_id: str) -> TaskRecord | None:
        if self._task_manager is None:
            return None
        return self._task_manager.get(task_id)

    def cancel_task(self, task_id: str) -> bool:
        cancelled = False
        task = self.get_task(task_id)
        run_id = (task.metadata.get("run_id") if task is not None else "") or task_id
        if self._cancellation is not None:
            cancelled = self._cancellation.cancel(run_id)
        agent = self._last_agent
        if agent is not None and agent.task_id == task_id:
            cancelled = agent.cancel() or cancelled
        if self._task_manager is not None:
            cancelled_task = self._task_manager.cancel(task_id)
            cancelled = cancelled or (
                cancelled_task is not None
                and cancelled_task.state == TaskState.CANCELLED
            )
        return cancelled

    def list_tools(self) -> list[dict[str, Any]]:
        if self._registry is None:
            return []
        return self._registry.list_specs()

    def _persist_task(self, status: dict[str, Any], username: str, objective: str) -> None:
        try:
            repo = self.container.resolve("agent_task_repository")
        except Exception:
            return

        task_id = status["task_id"]
        state = status["state"]
        result = status.get("result", "")
        error = status.get("error", "")
        db_status = (
            "completed"
            if state == "completed"
            else ("failed" if state in ("failed", "cancelled") else "running")
        )

        if repo.count("agent_tasks", "id = ?", (task_id,)) == 0:
            repo.create(task_id, username, objective, db_status)
        if state in ("completed", "failed", "cancelled"):
            repo.update_status(task_id, db_status, result or error)
