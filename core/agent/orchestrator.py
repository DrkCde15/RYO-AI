"""Orquestrador do agente — único ponto de entrada do Agent Runtime.

Serviços registrados no container:

- ``tool_registry``: registro único de ferramentas;
- ``agent_runtime``: fábrica/gerenciador do runtime;
- ``execution_history``: histórico de execuções de ferramentas;
- ``agent_task_manager``: estado das tarefas;
- ``cancellation_manager``: cancelamento cooperativo;
- ``tool_permission_policy``: política RBAC das ferramentas;
- ``shared_memory``/``shared_memory_store``: memória compartilhada isolada;
- ``checkpoint_manager``: checkpoints do supervisor;
- ``specialist_registry``: especialistas multiagentes;
- ``agent_orchestrator``: este módulo.
"""

from __future__ import annotations

import logging
import threading
import uuid
from typing import Any, Callable

from core.agent.agent import Agent, AgentState
from core.agent.cancellation import CancellationManager
from core.agent.checkpoints import Checkpoint, CheckpointManager
from core.agent.history import ExecutionHistory
from core.agent.parallel import DEFAULT_MAX_PARALLEL
from core.agent.permissions import ToolPermissionPolicy
from core.agent.registry import ToolRegistry
from core.agent.shared_memory import SharedMemoryStore
from core.agent.specialists import SpecialistRegistry
from core.agent.state import TaskManager, TaskRecord, TaskState
from core.agent.supervisor import (
    DEFAULT_MAX_SUBTASKS,
    DEFAULT_SUBTASK_TIMEOUT_SECONDS,
    Supervisor,
    SupervisorResult,
)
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
        self._shared_memory: SharedMemoryStore | None = None
        self._checkpoints: CheckpointManager | None = None
        self._specialists: SpecialistRegistry | None = None
        self._last_agent: Agent | None = None
        self._last_supervisor: Supervisor | None = None
        self._supervisor_lock = threading.RLock()
        self._active_supervisors: dict[str, Supervisor] = {}
        self._legacy_tools_registered = False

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

    @property
    def shared_memory(self) -> SharedMemoryStore:
        assert self._shared_memory is not None
        return self._shared_memory

    @property
    def checkpoints(self) -> CheckpointManager:
        assert self._checkpoints is not None
        return self._checkpoints

    @property
    def specialists(self) -> SpecialistRegistry:
        assert self._specialists is not None
        return self._specialists

    @property
    def last_supervisor(self) -> Supervisor | None:
        return self._last_supervisor

    def _resolve_optional(self, name: str) -> Any:
        try:
            return self.container.resolve(name)
        except Exception:
            return None

    def init(self) -> None:
        self._registry = ToolRegistry()
        self._legacy_tools_registered = False
        self._history = ExecutionHistory(
            repository=self._resolve_optional("tool_execution_repository")
        )
        self._task_manager = TaskManager(
            repository=self._resolve_optional("agent_task_repository")
        )
        self._cancellation = CancellationManager()
        self._permission_policy = ToolPermissionPolicy()
        self._shared_memory = SharedMemoryStore(
            repository=self._resolve_optional("shared_memory_repository")
        )
        self._checkpoints = CheckpointManager(
            repository=self._resolve_optional("checkpoint_repository")
        )
        self._specialists = SpecialistRegistry()

        self.container.register("tool_registry", self._registry)
        self.container.register("agent_runtime", self)
        self.container.register("execution_history", self._history)
        self.container.register("agent_task_manager", self._task_manager)
        self.container.register("cancellation_manager", self._cancellation)
        self.container.register("tool_permission_policy", self._permission_policy)
        self.container.register("shared_memory", self._shared_memory)
        self.container.register("shared_memory_store", self._shared_memory)
        self.container.register("checkpoint_manager", self._checkpoints)
        self.container.register("specialist_registry", self._specialists)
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
        """Garante o registro das ferramentas legadas no registry do agente.

        O registro é lazy porque ``tools.py`` depende de bibliotecas de
        desktop/Windows que não devem ser exigidas apenas para iniciar o core.
        Ferramentas de plugins podem já estar presentes no registry antes da
        primeira execução do agente, então o registro legado não pode depender
        de o registry estar vazio (apenas de ainda não ter sido feito).
        Retorna False se nenhuma ferramenta pôde ser carregada.
        """
        if not self._legacy_tools_registered:
            try:
                from core.agent.legacy_adapter import register_legacy_tools

                total = register_legacy_tools(self._registry)
                self._legacy_tools_registered = True
                logger.info("Registered %d legacy tools in the core registry", total)
            except Exception as exc:
                logger.warning("Could not register legacy tools: %s", exc)
        return len(self._registry) > 0

    def run_agent(self, objective: str, username: str, token: str | None = None,
                  session_id: str | None = None, status: Any = None,
                  confirm_callback: Any = None,
                  task_id: str | None = None,
                  run_id: str | None = None,
                  approved_paths: Any = None) -> str:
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
            approved_paths=frozenset(
                str(path) for path in (approved_paths or ())
            ),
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

    def _supervisor_event_sink(
        self, on_event: Callable[[str, dict[str, Any]], None] | None
    ) -> Callable[[str, dict[str, Any]], None]:
        def emit(name: str, data: dict[str, Any]) -> None:
            self._handle_runtime_event(name, data)
            if on_event is not None:
                try:
                    on_event(name, data)
                except Exception:
                    logger.debug(
                        "Falha no callback de evento do supervisor %s",
                        name,
                        exc_info=True,
                    )

        return emit

    def _build_supervisor(
        self,
        *,
        confirm_callback: Any = None,
        planner: Callable[[str], Any] | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> Supervisor:
        return Supervisor(
            self.registry,
            self._get_ai_complete(),
            specialists=self._specialists,
            confirm_callback=confirm_callback,
            history=self._history,
            task_manager=self._task_manager,
            cancellation_manager=self._cancellation,
            permission_policy=self._permission_policy,
            shared_memory=self._shared_memory,
            checkpoints=self._checkpoints,
            max_parallel=max_parallel,
            max_subtasks=max_subtasks,
            failure_policy=failure_policy,
            subtask_timeout_seconds=subtask_timeout_seconds,
            planner=planner,
            on_event=self._supervisor_event_sink(on_event),
        )

    def _register_active_supervisor(
        self, task_id: str, supervisor: Supervisor
    ) -> None:
        with self._supervisor_lock:
            self._active_supervisors[task_id] = supervisor
            self._last_supervisor = supervisor

    def _unregister_active_supervisor(
        self, task_id: str, supervisor: Supervisor
    ) -> None:
        with self._supervisor_lock:
            self._active_supervisors.pop(task_id, None)
            if supervisor.task_id:
                self._active_supervisors.pop(supervisor.task_id, None)

    def _publish_supervisor_event(
        self, result: SupervisorResult, objective: str, username: str
    ) -> None:
        try:
            self.container.event_bus.publish(
                Event(
                    name=Events.SUPERVISOR_RAN,
                    data={
                        "task_id": result.task_id,
                        "run_id": result.run_id,
                        "objective": objective,
                        "username": username,
                        "state": result.state,
                        "subtasks": len(result.subtasks),
                        "checkpoints": list(result.checkpoints),
                        "resumed_from": result.resumed_from,
                        "error": result.error,
                        "content": result.content,
                    },
                )
            )
        except Exception:
            logger.debug("Event bus indisponivel para supervisor.ran", exc_info=True)

    def run_supervisor(
        self,
        objective: str,
        username: str,
        token: str | None = None,
        session_id: str | None = None,
        status: Any = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        task_id: str | None = None,
        run_id: str | None = None,
        *,
        planner: Callable[[str], Any] | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> SupervisorResult:
        """Executa o supervisor multiagente (DAG, especialistas, checkpoints)."""
        if not self._ensure_tools_registered():
            raise RuntimeError(
                "Nenhuma ferramenta disponível para o supervisor; "
                "verifique a instalacao das dependencias de ferramentas."
            )

        supervisor = self._build_supervisor(
            confirm_callback=confirm_callback,
            planner=planner,
            max_parallel=max_parallel,
            max_subtasks=max_subtasks,
            failure_policy=failure_policy,
            subtask_timeout_seconds=subtask_timeout_seconds,
            on_event=on_event,
        )
        ctx = ToolContext(
            username=username,
            token=token,
            session_id=session_id,
            extra={"status": status},
            run_id=run_id or str(uuid.uuid4()),
            task_id=task_id or str(uuid.uuid4()),
        )
        self._register_active_supervisor(ctx.task_id, supervisor)
        try:
            result = supervisor.run(objective, ctx)
        finally:
            self._unregister_active_supervisor(ctx.task_id, supervisor)
        self._publish_supervisor_event(result, objective, username)
        return result

    def resume_supervisor(
        self,
        checkpoint_id: str,
        username: str,
        *,
        objective: str | None = None,
        token: str | None = None,
        session_id: str | None = None,
        status: Any = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        task_id: str | None = None,
        run_id: str | None = None,
        planner: Callable[[str], Any] | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> SupervisorResult:
        """Retoma um checkpoint do próprio usuário sem repetir subtarefas feitas."""
        if not self._ensure_tools_registered():
            raise RuntimeError(
                "Nenhuma ferramenta disponível para o supervisor; "
                "verifique a instalacao das dependencias de ferramentas."
            )

        supervisor = self._build_supervisor(
            confirm_callback=confirm_callback,
            planner=planner,
            max_parallel=max_parallel,
            max_subtasks=max_subtasks,
            failure_policy=failure_policy,
            subtask_timeout_seconds=subtask_timeout_seconds,
            on_event=on_event,
        )
        ctx = ToolContext(
            username=username,
            token=token,
            session_id=session_id,
            extra={"status": status},
            run_id=run_id or str(uuid.uuid4()),
            task_id=task_id or str(uuid.uuid4()),
        )
        registered_task_id = ctx.task_id
        self._register_active_supervisor(registered_task_id, supervisor)
        try:
            result = supervisor.resume(checkpoint_id, ctx, objective=objective)
        finally:
            self._unregister_active_supervisor(registered_task_id, supervisor)
        self._publish_supervisor_event(
            result, result.objective or objective or "", username
        )
        return result

    @staticmethod
    def _supervisor_task_record(
        result: SupervisorResult, objective: str, username: str
    ) -> TaskRecord:
        state_map = {
            "completed": TaskState.COMPLETED,
            "failed": TaskState.FAILED,
            "cancelled": TaskState.CANCELLED,
        }
        steps = sum(
            int(item.get("steps", 0) or 0)
            for item in result.subtasks
            if isinstance(item, dict)
        )
        return TaskRecord(
            task_id=result.task_id or str(uuid.uuid4()),
            username=username,
            objective=result.objective or objective,
            state=state_map.get(result.state, TaskState.FAILED),
            result=result.content,
            error=result.error,
            steps=steps,
            metadata={
                "kind": "supervisor",
                "run_id": result.run_id,
                "checkpoints": list(result.checkpoints),
                "resumed_from": result.resumed_from,
            },
        )

    def _task_for_supervisor_result(
        self, result: SupervisorResult, objective: str, username: str
    ) -> TaskRecord:
        if self._task_manager is not None and result.task_id:
            task = self._task_manager.get(result.task_id)
            if task is not None:
                return task
        return self._supervisor_task_record(result, objective, username)

    def run_supervisor_task(
        self,
        objective: str,
        username: str,
        token: str | None = None,
        session_id: str | None = None,
        status: Any = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        *,
        planner: Callable[[str], Any] | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> TaskRecord:
        result = self.run_supervisor(
            objective,
            username,
            token=token,
            session_id=session_id,
            status=status,
            confirm_callback=confirm_callback,
            planner=planner,
            max_parallel=max_parallel,
            max_subtasks=max_subtasks,
            failure_policy=failure_policy,
            subtask_timeout_seconds=subtask_timeout_seconds,
            on_event=on_event,
        )
        return self._task_for_supervisor_result(result, objective, username)

    def resume_supervisor_task(
        self,
        checkpoint_id: str,
        username: str,
        *,
        objective: str | None = None,
        token: str | None = None,
        session_id: str | None = None,
        status: Any = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        planner: Callable[[str], Any] | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> TaskRecord:
        result = self.resume_supervisor(
            checkpoint_id,
            username,
            objective=objective,
            token=token,
            session_id=session_id,
            status=status,
            confirm_callback=confirm_callback,
            planner=planner,
            max_parallel=max_parallel,
            max_subtasks=max_subtasks,
            failure_policy=failure_policy,
            subtask_timeout_seconds=subtask_timeout_seconds,
            on_event=on_event,
        )
        return self._task_for_supervisor_result(
            result, result.objective or objective or "", username
        )

    def get_checkpoint(
        self, checkpoint_id: str, username: str
    ) -> Checkpoint | None:
        return self.checkpoints.get(checkpoint_id, username=username)

    def list_checkpoints(self, task_id: str, username: str) -> list[Checkpoint]:
        return self.checkpoints.list_for_task(task_id, username=username)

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
        active_supervisor: Supervisor | None = None
        with self._supervisor_lock:
            for key, candidate in self._active_supervisors.items():
                if (
                    key == task_id
                    or candidate.task_id == task_id
                    or (run_id and (key == run_id or candidate.run_id == run_id))
                ):
                    active_supervisor = candidate
                    break
        if active_supervisor is not None:
            cancelled = active_supervisor.cancel() or cancelled
        if self._cancellation is not None:
            cancelled = self._cancellation.cancel(run_id) or cancelled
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
