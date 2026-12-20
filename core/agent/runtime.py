"""Agent Runtime oficial da RYO.

Único runtime de planejamento/execução de agentes. Todos os pontos de entrada
(API REST, desktop, CLI, MCP e workflows) devem passar pelo
``AgentOrchestratorModule``/``AgentRuntime``. O agente legado em ``agent.py``
é apenas um adapter de transição e não deve ser usado como implementação
paralela.
"""

from __future__ import annotations

import logging
import time
import uuid
from enum import Enum
from typing import Any, Callable

from core.agent.cancellation import CancellationManager
from core.agent.executor import Executor, format_observation
from core.agent.history import ExecutionHistory
from core.agent.permissions import ToolPermissionPolicy
from core.agent.planner import (
    MAX_STEPS,
    build_planner_prompt,
    build_summary_prompt,
    parse_plan,
    validate_plan,
)
from core.agent.registry import ToolRegistry
from core.agent.state import TaskManager, TaskRecord, TaskState
from core.agent.tool import ToolContext

logger = logging.getLogger(__name__)


class AgentState(Enum):
    IDLE = "idle"
    PLANNING = "planning"
    EXECUTING = "executing"
    WAITING_APPROVAL = "waiting_approval"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class AgentRuntime:
    """Máquina de estados do agente com planejamento, execução segura e tarefa."""

    def __init__(
        self,
        registry: ToolRegistry,
        ai_complete: Callable,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        *,
        history: ExecutionHistory | None = None,
        task_manager: TaskManager | None = None,
        cancellation_manager: CancellationManager | None = None,
        permission_policy: ToolPermissionPolicy | None = None,
        max_steps: int = MAX_STEPS,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
        role_instruction: str = "",
        agent_role: str = "",
    ) -> None:
        self._registry = registry
        self._ai_complete = ai_complete
        self._history = history or ExecutionHistory()
        self._task_manager = task_manager
        self._cancellation = cancellation_manager
        self._on_event = on_event
        self._executor = Executor(
            registry,
            confirm_callback,
            history=self._history,
            permission_policy=permission_policy,
            cancellation_manager=cancellation_manager,
            on_event=self._handle_executor_event,
        )
        self._max_steps = max(1, int(max_steps))
        self._role_instruction = role_instruction or ""
        self._agent_role = agent_role or ""
        self._ctx: ToolContext | None = None
        self._state = AgentState.IDLE
        self._task_id = ""
        self._run_id = ""
        self._objective = ""
        self._observations: list[str] = []
        self._steps = 0
        self._result = ""
        self._error = ""
        self._username = ""
        self._task: TaskRecord | None = None
        self._started_at = 0.0

    # ------------------------------------------------------------------
    # Propriedades usadas por orchestrador, API e testes
    # ------------------------------------------------------------------
    @property
    def state(self) -> AgentState:
        return self._state

    @property
    def task_id(self) -> str:
        return self._task_id

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def steps(self) -> int:
        return self._steps

    @property
    def error(self) -> str:
        return self._error

    @property
    def history(self) -> ExecutionHistory:
        return self._history

    @property
    def task(self) -> TaskRecord | None:
        return self._task

    def _transition(self, new_state: AgentState) -> None:
        self._state = new_state

    def _emit(self, name: str, data: dict[str, Any]) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(name, data)
        except Exception:
            logger.debug("Falha ao publicar evento %s", name, exc_info=True)

    def _handle_executor_event(self, name: str, data: dict[str, Any]) -> None:
        if self._task_manager is not None and self._task is not None:
            if name == "tool.approval_required":
                self._transition(AgentState.WAITING_APPROVAL)
                self._task_transition(TaskState.WAITING_APPROVAL)
            elif name == "tool.execution.started":
                self._transition(AgentState.EXECUTING)
                if self._task.state == TaskState.WAITING_APPROVAL:
                    self._task_transition(TaskState.EXECUTING)
        self._emit(name, data)

    def _task_transition(self, state: TaskState) -> None:
        if self._task_manager is None or self._task is None:
            return
        try:
            self._task_manager.transition(self._task.task_id, state)
        except Exception as exc:
            logger.warning("Transicao de tarefa %s -> %s falhou: %s", self._task.task_id, state.value, exc)

    def _register_run(self, ctx: ToolContext) -> None:
        self._run_id = ctx.run_id or str(uuid.uuid4())
        self._task_id = ctx.task_id or str(uuid.uuid4())
        ctx.run_id = self._run_id
        ctx.task_id = self._task_id
        if self._task_manager is not None:
            task = self._task_manager.get(self._task_id)
            if task is None:
                task = self._task_manager.create(
                    self._objective, ctx.username, task_id=self._task_id
                )
            self._task = task
            task.metadata["run_id"] = self._run_id
            if self._agent_role:
                task.metadata["agent_role"] = self._agent_role
            for meta_key in (
                "subtask_id",
                "parent_task_id",
                "parent_run_id",
            ):
                if (ctx.extra or {}).get(meta_key):
                    task.metadata[meta_key] = ctx.extra[meta_key]
            if task.state == TaskState.PENDING:
                self._task_transition(TaskState.PLANNING)
        if self._cancellation is not None:
            token = self._cancellation.create(self._run_id)
            if ctx.cancel_event is not None and ctx.cancel_event is not token:
                # Herda o cancelamento do supervisor/lote (token pai) para
                # que ``cancellation_manager.is_cancelled(run_id)`` reflita
                # também um cancelamento externo ao token registrado.
                token.add_parent(ctx.cancel_event)
            else:
                ctx.cancel_event = token

    def _is_cancelled(self, ctx: ToolContext) -> bool:
        if ctx.is_cancelled():
            return True
        if self._cancellation is not None and self._cancellation.is_cancelled(self._run_id):
            return True
        return False

    def cancel(self) -> bool:
        if not self._run_id:
            return False
        cancelled = False
        if self._cancellation is not None:
            cancelled = self._cancellation.cancel(self._run_id)
        if not cancelled and self._task is not None and not self._task.state.terminal:
            self._task_transition(TaskState.CANCELLED)
            cancelled = True
        return cancelled

    def run(self, objective: str, ctx: ToolContext) -> str:
        from core.observability.instrumentation import counter, traced

        attrs = {
            "agent.username": ctx.username,
            "agent.role": self._agent_role or "default",
            "agent.run_id": self._run_id,
            "agent.objective_length": len(objective or ""),
        }
        with traced("agent.run", attrs) as span:
            try:
                result = self._run_impl(objective, ctx)
            except Exception as exc:
                if span is not None:
                    span.set_attribute("agent.state", "error")
                counter("agent_runs_total", labels={"state": "error"})
                raise
            if span is not None:
                span.set_attribute("agent.state", self._state.value)
                span.set_attribute("agent.steps", self._steps)
                if self._state == AgentState.FAILED and self._error:
                    span.set_attribute("agent.error", self._error[:300])
                    span.set_status("error", self._error)
            counter("agent_runs_total", labels={"state": self._state.value})
            return result

    def _run_impl(self, objective: str, ctx: ToolContext) -> str:
        self._objective = objective
        self._username = ctx.username
        self._ctx = ctx
        self._observations = []
        self._steps = 0
        self._result = ""
        self._error = ""
        self._task = None
        self._started_at = time.monotonic()
        self._register_run(ctx)

        try:
            for step_index in range(1, self._max_steps + 1):
                if self._is_cancelled(ctx):
                    self._state = AgentState.CANCELLED
                    self._task_transition(TaskState.CANCELLED)
                    self._result = "Execucao cancelada."
                    return self._result

                self._steps = step_index
                self._transition(AgentState.PLANNING)
                if self._task is not None and self._task.state in (
                    TaskState.EXECUTING,
                    TaskState.WAITING_APPROVAL,
                ):
                    self._task_transition(TaskState.PLANNING)

                plan = self._request_plan()
                if plan is None:
                    error = self._error or "Nao foi possivel interpretar o plano do agente."
                    self._transition(AgentState.FAILED)
                    self._error = error
                    self._task_transition(TaskState.FAILED)
                    if self._task_manager is not None and self._task is not None:
                        self._task_manager.fail(self._task.task_id, error, steps=self._steps)
                    return error

                if self._is_cancelled(ctx):
                    self._state = AgentState.CANCELLED
                    self._task_transition(TaskState.CANCELLED)
                    self._result = "Execucao cancelada."
                    return self._result

                if plan.get("done"):
                    final = plan.get("final", "") or self._summarize()
                    self._transition(AgentState.COMPLETED)
                    self._result = final
                    self._task_transition(TaskState.COMPLETED)
                    if self._task_manager is not None and self._task is not None:
                        self._task_manager.complete(self._task.task_id, final, steps=self._steps)
                    return final

                validation = validate_plan(plan, self._registry)
                if validation:
                    self._transition(AgentState.FAILED)
                    self._error = validation
                    self._task_transition(TaskState.FAILED)
                    if self._task_manager is not None and self._task is not None:
                        self._task_manager.fail(self._task.task_id, validation, steps=self._steps)
                    return f"Plano invalido: {validation}"

                action = plan["action"]
                tool_name = action["tool"]
                args = action.get("args", {})

                self._transition(AgentState.EXECUTING)
                if self._task is not None and self._task.state in (TaskState.PLANNING, TaskState.WAITING_APPROVAL):
                    self._task_transition(TaskState.EXECUTING)

                tool_result = self._executor.execute_step(
                    tool_name,
                    args,
                    ctx,
                    step_index=step_index,
                    task_id=self._task_id,
                    run_id=self._run_id,
                )

                observation = format_observation(
                    step_index, tool_name, tool_result.status, tool_result.observation
                )
                self._observations.append(observation)

                if tool_result.status == "cancelled":
                    self._transition(AgentState.CANCELLED)
                    self._result = observation
                    self._error = tool_result.error or "cancelled"
                    self._task_transition(TaskState.CANCELLED)
                    if self._task_manager is not None and self._task is not None:
                        self._task_manager.cancel(self._task.task_id)
                    return observation

            summary = self._summarize()
            self._transition(AgentState.COMPLETED)
            self._result = summary
            self._task_transition(TaskState.COMPLETED)
            if self._task_manager is not None and self._task is not None:
                self._task_manager.complete(self._task.task_id, summary, steps=self._steps)
            return summary

        except Exception as exc:
            logger.exception("Falha na execucao do agente")
            self._transition(AgentState.FAILED)
            self._error = str(exc)
            if self._task_manager is not None and self._task is not None:
                self._task_manager.fail(self._task.task_id, str(exc), steps=self._steps)
            return f"Erro no agente: {exc}"

    def _shared_context(self) -> str:
        ctx = self._ctx
        if ctx is None:
            return ""
        provider = (ctx.extra or {}).get("shared_context_provider")
        if not callable(provider):
            return ""
        try:
            value = provider()
        except Exception:
            logger.debug("Falha ao ler contexto compartilhado", exc_info=True)
            return ""
        return str(value or "")

    def _request_plan(self) -> dict[str, Any] | None:
        prompt = build_planner_prompt(
            self._objective,
            self._observations,
            self._registry,
            self._steps,
            role_instruction=self._role_instruction,
            shared_context=self._shared_context(),
        )
        try:
            response = self._ai_complete(prompt, username=self._username)
        except Exception as exc:
            self._error = str(exc)
            logger.warning("Falha ao consultar plano do agente: %s", exc)
            return None
        plan = parse_plan(response)
        if plan is None:
            self._error = "Resposta do planejador nao e um JSON valido."
        return plan

    def _summarize(self) -> str:
        if not self._observations:
            return "Objetivo concluido sem observacoes."
        prompt = build_summary_prompt(
            self._objective,
            self._observations,
            role_instruction=self._role_instruction,
            shared_context=self._shared_context(),
        )
        try:
            return self._ai_complete(prompt, username=self._username)
        except Exception:
            return self._observations[-1]

    def get_status(self) -> dict[str, Any]:
        return {
            "task_id": self._task_id,
            "run_id": self._run_id,
            "state": self._state.value,
            "objective": self._objective,
            "username": self._username,
            "steps": self._steps,
            "result": self._result,
            "error": self._error,
            "agent_role": self._agent_role,
            "history_size": len(self._history.list_for_run(self._run_id)) if self._run_id else 0,
            "duration_ms": (time.monotonic() - self._started_at) * 1000.0
            if self._started_at
            else 0.0,
        }
