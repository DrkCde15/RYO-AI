from __future__ import annotations

import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from typing import Any

from core.agent.executor import Executor
from core.agent.history import ExecutionHistory
from core.agent.registry import ToolRegistry
from core.agent.tool import ToolContext
from core.workflow.definition import StepType, Workflow, WorkflowStep, WorkflowStatus

logger = logging.getLogger(__name__)


class WorkflowExecutor:
    def __init__(self, tool_registry: ToolRegistry | None = None,
                 ai_complete=None, confirm_callback=None,
                 history: ExecutionHistory | None = None,
                 permission_policy=None) -> None:
        self._tool_registry = tool_registry
        self._ai_complete = ai_complete
        self._confirm_callback = confirm_callback
        self._history = history or ExecutionHistory()
        self._permission_policy = permission_policy
        self._secure_executor: Executor | None = None
        self._pool = ThreadPoolExecutor(max_workers=4)

    def _get_secure_executor(self) -> Executor:
        if self._secure_executor is None or self._secure_executor._registry is not self._tool_registry:
            self._secure_executor = Executor(
                self._tool_registry,
                self._confirm_callback,
                history=self._history,
                permission_policy=self._permission_policy,
            )
        return self._secure_executor

    def execute(self, workflow: Workflow) -> Workflow:
        from core.observability.instrumentation import counter, histogram, traced

        started = time.monotonic()
        attrs = {
            "workflow.id": workflow.id,
            "workflow.name": workflow.name,
            "workflow.username": workflow.username,
            "workflow.steps": len(workflow.steps),
        }
        with traced("workflow.execute", attrs) as span:
            result = self._execute_impl(workflow)
            duration = time.monotonic() - started
            status_value = result.status.value
            if span is not None:
                span.set_attribute("workflow.status", status_value)
                span.set_attribute("workflow.run_id", result.run_id or result.id)
                if result.status == WorkflowStatus.FAILED:
                    errors = "; ".join(s.error for s in result.steps if s.error)
                    span.set_status("error", errors[:500] or "workflow failed")
            counter("workflow_executions_total", labels={"status": status_value})
            histogram("workflow_execution_duration_seconds", duration)
            return result

    def _execute_impl(self, workflow: Workflow) -> Workflow:
        workflow.status = WorkflowStatus.RUNNING
        workflow.created_at = datetime.utcnow().isoformat()

        ctx = ToolContext(username=workflow.username)

        while not workflow.is_complete():
            ready = workflow.get_ready_steps()
            if not ready:
                if any(s.status == WorkflowStatus.FAILED for s in workflow.steps):
                    workflow.status = WorkflowStatus.FAILED
                elif workflow.is_complete():
                    break
                else:
                    logger.warning("Workflow %s stalled — no ready steps but not complete", workflow.name)
                    workflow.status = WorkflowStatus.FAILED
                return workflow

            futures = {}
            for step in ready:
                future = self._pool.submit(self._execute_step, step, workflow, ctx)
                futures[future] = step

            for future in as_completed(futures):
                step = futures[future]
                try:
                    future.result()
                except Exception as e:
                    step.status = WorkflowStatus.FAILED
                    step.error = str(e)
                    logger.error("Step %s failed: %s", step.name, e)

        all_completed = all(s.status == WorkflowStatus.COMPLETED for s in workflow.steps)
        workflow.status = WorkflowStatus.COMPLETED if all_completed else WorkflowStatus.FAILED
        return workflow

    def _execute_step(self, step: WorkflowStep, workflow: Workflow, ctx: ToolContext) -> None:
        for attempt in range(1 + step.max_retries):
            try:
                step.status = WorkflowStatus.RUNNING

                if step.step_type == StepType.TOOL:
                    self._execute_tool_step(step, workflow, ctx)
                elif step.step_type == StepType.AI_COMPLETE:
                    self._execute_ai_step(step)
                elif step.step_type == StepType.AGENT:
                    self._execute_agent_step(step, workflow, ctx)
                else:
                    step.result = f"Unknown step type: {step.step_type}"
                    step.status = WorkflowStatus.FAILED
                    return

                workflow.context[step.name] = step.result
                if step.status == WorkflowStatus.FAILED:
                    return

                if step.timeout:
                    time.sleep(0)

                step.status = WorkflowStatus.COMPLETED
                return

            except Exception as e:
                step.error = str(e)
                if attempt < step.max_retries:
                    logger.warning("Retrying step %s (%d/%d)", step.name, attempt + 1, step.max_retries)
                    time.sleep(2 ** attempt)
                else:
                    step.status = WorkflowStatus.FAILED

    def _execute_tool_step(self, step: WorkflowStep, workflow: Workflow,
                           ctx: ToolContext) -> None:
        if not self._tool_registry:
            step.result = "No tool registry available"
            raise RuntimeError("No tool registry available")

        if not self._tool_registry.has(step.tool_name):
            # Registro lazy das ferramentas legadas (mesmo caminho do agente).
            try:
                from core.agent.legacy_adapter import register_legacy_tools

                register_legacy_tools(self._tool_registry)
            except Exception as exc:
                logger.warning("Falha ao registrar ferramentas legadas: %s", exc)

        args = self._resolve_args(step.args, ctx)
        step_index = workflow.steps.index(step) + 1 if step in workflow.steps else 0
        result = self._get_secure_executor().execute_step(
            step.tool_name,
            args,
            ctx,
            step_index=step_index,
            task_id=workflow.id,
            run_id=workflow.run_id or workflow.id,
        )
        step.result = result.observation
        if result.status != "success":
            step.error = result.error or result.status
            if result.status in ("cancelled", "denied", "timeout"):
                step.status = WorkflowStatus.FAILED
                return
            raise RuntimeError(result.observation)

    def _execute_ai_step(self, step: WorkflowStep) -> None:
        if not self._ai_complete:
            step.result = "No AI service available"
            return
        prompt = step.args.get("prompt", "")
        system = step.args.get("system_prompt", "")
        step.result = self._ai_complete(prompt, system_prompt=system)

    def _execute_agent_step(self, step: WorkflowStep, workflow: Workflow,
                            ctx: ToolContext) -> None:
        objective = step.args.get("objective", "")
        if not objective:
            step.result = "No objective for agent step"
            return
        from core.agent.agent import Agent

        agent_ctx = ToolContext(
            username=ctx.username,
            token=ctx.token,
            session_id=ctx.session_id,
            extra=dict(ctx.extra),
        )
        agent = Agent(
            self._tool_registry,
            self._ai_complete,
            confirm_callback=self._confirm_callback,
            history=self._history,
            permission_policy=self._permission_policy,
        )
        step.result = agent.run(objective, agent_ctx)

    @staticmethod
    def _resolve_args(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
        resolved = {}
        for k, v in args.items():
            if isinstance(v, str):
                v = v.replace("{{username}}", ctx.username)
            resolved[k] = v
        return resolved
