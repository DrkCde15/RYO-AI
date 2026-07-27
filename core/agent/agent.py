from __future__ import annotations

import logging
import uuid
from enum import Enum
from typing import Any, Callable

from core.agent.executor import Executor, format_observation
from core.agent.planner import (
    MAX_STEPS,
    build_planner_prompt,
    build_summary_prompt,
    parse_plan,
    validate_plan,
)
from core.agent.registry import ToolRegistry
from core.agent.tool import ToolContext

logger = logging.getLogger(__name__)


class AgentState(Enum):
    IDLE = "idle"
    PLANNING = "planning"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Agent:
    def __init__(self, registry: ToolRegistry, ai_complete: Callable,
                 confirm_callback: Callable | None = None) -> None:
        self._registry = registry
        self._ai_complete = ai_complete
        self._executor = Executor(registry, confirm_callback)
        self._state = AgentState.IDLE
        self._task_id = ""
        self._objective = ""
        self._observations: list[str] = []
        self._steps = 0
        self._result = ""
        self._error = ""
        self._username = ""

    @property
    def state(self) -> AgentState:
        return self._state

    @property
    def task_id(self) -> str:
        return self._task_id

    def _transition(self, new_state: AgentState) -> None:
        self._state = new_state

    def run(self, objective: str, ctx: ToolContext) -> str:
        self._objective = objective
        self._username = ctx.username
        self._task_id = str(uuid.uuid4())
        self._observations = []
        self._steps = 0
        self._result = ""
        self._error = ""

        for step_index in range(1, MAX_STEPS + 1):
            self._steps = step_index
            self._transition(AgentState.PLANNING)

            plan = self._request_plan()
            if plan is None:
                self._transition(AgentState.FAILED)
                return "Nao foi possivel interpretar o plano do agente."

            if plan.get("done"):
                final = plan.get("final", "") or self._summarize()
                self._transition(AgentState.COMPLETED)
                self._result = final
                return final

            validation = validate_plan(plan, self._registry)
            if validation:
                self._transition(AgentState.FAILED)
                self._error = validation
                return f"Plano invalido: {validation}"

            action = plan["action"]
            tool_name = action["tool"]
            args = action.get("args", {})

            self._transition(AgentState.EXECUTING)
            tool_result = self._executor.execute_step(tool_name, args, ctx)

            obs = format_observation(step_index, tool_name, tool_result.status, tool_result.observation)
            self._observations.append(obs)

            if tool_result.status == "cancelled":
                self._transition(AgentState.CANCELLED)
                self._result = obs
                return obs

        summary = self._summarize()
        self._transition(AgentState.COMPLETED)
        self._result = summary
        return summary

    def _request_plan(self) -> dict[str, Any] | None:
        prompt = build_planner_prompt(
            self._objective, self._observations, self._registry, self._steps,
        )
        try:
            response = self._ai_complete(prompt, username=self._username)
        except Exception as e:
            self._error = str(e)
            return None
        return parse_plan(response)

    def _summarize(self) -> str:
        if not self._observations:
            return "Objetivo concluido sem observacoes."
        prompt = build_summary_prompt(self._objective, self._observations)
        try:
            return self._ai_complete(prompt, username=self._username)
        except Exception:
            return self._observations[-1] if self._observations else "Concluido."

    def get_status(self) -> dict[str, Any]:
        return {
            "task_id": self._task_id,
            "state": self._state.value,
            "objective": self._objective,
            "steps": self._steps,
            "result": self._result,
            "error": self._error,
        }
