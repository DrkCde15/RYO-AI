"""Executor seguro de ferramentas.

Responsabilidades:

- validar argumentos contra o schema da ferramenta;
- verificar permissão do usuário;
- exigir aprovação explícita para ferramentas sensíveis (negar por padrão);
- aplicar timeout;
- respeitar cancelamento;
- impedir execução duplicada de ferramentas idempotentes;
- registrar todas as transições no ``ExecutionHistory``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from dataclasses import replace
from typing import Any, Callable

from core.agent.cancellation import CancellationManager
from core.agent.errors import ToolTimeoutError, ToolValidationError
from core.agent.history import ExecutionHistory, ExecutionRecord
from core.agent.permissions import ToolPermissionPolicy
from core.agent.registry import ToolRegistry
from core.agent.tool import (
    ToolContext,
    ToolExecutionState,
    ToolResult,
)
from core.agent.validation import validate_tool_args

logger = logging.getLogger(__name__)

OBSERVATION_TEMPLATE = "{step_index}. {tool_name} [{status}]: {observation}"

# Ferramentas de leitura que podem operar sem prompt quando o alvo é um
# anexo explicitamente enviado pelo próprio usuário nesta requisição.
_READ_ATTACHMENT_TOOLS = frozenset({"analyze_file", "analyse_code", "analyze_code"})


def _is_approved_attachment_path(args: dict[str, Any], ctx: ToolContext) -> bool:
    """Só autoriza o arquivo exato que está em ``ctx.approved_paths``."""
    if not ctx.approved_paths:
        return False
    raw = str(args.get("file") or "").strip()
    if not raw:
        return False
    try:
        from pathlib import Path

        candidate = Path(raw).expanduser().resolve(strict=False)
    except (OSError, ValueError):
        return False
    return str(candidate) in ctx.approved_paths


def format_observation(step_index: int, tool_name: str, status: str, observation: str) -> str:
    return OBSERVATION_TEMPLATE.format(
        step_index=step_index,
        tool_name=tool_name,
        status=status,
        observation=observation,
    )


def _args_digest(args: dict[str, Any]) -> str:
    payload = json.dumps(args, sort_keys=True, default=str, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


class Executor:
    def __init__(
        self,
        registry: ToolRegistry,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        *,
        history: ExecutionHistory | None = None,
        permission_policy: ToolPermissionPolicy | None = None,
        cancellation_manager: CancellationManager | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self._registry = registry
        # None significa "sem mecanismo de aprovação": ferramentas sensíveis
        # são negadas. Nunca existe callback padrão que autorize.
        self._confirm_callback = confirm_callback
        self._history = history or ExecutionHistory()
        self._policy = permission_policy or ToolPermissionPolicy()
        self._cancellation = cancellation_manager
        self._on_event = on_event

    @property
    def history(self) -> ExecutionHistory:
        return self._history

    @property
    def permission_policy(self) -> ToolPermissionPolicy:
        return self._policy

    def _emit(self, name: str, data: dict[str, Any]) -> None:
        if self._on_event is None:
            return
        try:
            self._on_event(name, data)
        except Exception:
            logger.debug("Falha ao publicar evento de execução %s", name, exc_info=True)

    def _is_cancelled(self, ctx: ToolContext, run_id: str) -> bool:
        if ctx.is_cancelled():
            return True
        if self._cancellation is not None and run_id:
            return self._cancellation.is_cancelled(run_id)
        return False

    @staticmethod
    def _new_record(
        tool_name: str,
        args: dict[str, Any],
        ctx: ToolContext,
        run_id: str,
        task_id: str,
        step_index: int,
        idempotency_key: str,
    ) -> ExecutionRecord:
        return ExecutionRecord(
            execution_id=str(uuid.uuid4()),
            run_id=run_id,
            task_id=task_id,
            username=ctx.username,
            step_index=step_index,
            tool_name=tool_name,
            args=dict(args or {}),
            idempotency_key=idempotency_key,
        )

    def _finish(
        self,
        record: ExecutionRecord,
        ctx: ToolContext,
        *,
        state: ToolExecutionState,
        status: str,
        observation: str,
        error: str = "",
        duration_ms: float = 0.0,
        result: ToolResult | None = None,
    ) -> ToolResult:
        record.transition(
            state,
            status=status,
            observation=observation,
            error=error,
            duration_ms=duration_ms,
        )
        self._history.record(record)
        if result is None:
            result = ToolResult(
                observation=observation,
                status=status,
                state=state,
                error=error or None,
                duration_ms=duration_ms,
                execution_id=record.execution_id,
            )
        else:
            result.state = state
            result.error = error or None
            result.duration_ms = duration_ms
            result.execution_id = record.execution_id
        self._emit(
            "tool.execution",
            {
                "execution_id": record.execution_id,
                "run_id": record.run_id,
                "task_id": record.task_id,
                "username": record.username,
                "tool": record.tool_name,
                "state": state.value,
                "status": result.status,
                "duration_ms": duration_ms,
                "error": error,
            },
        )
        return result

    def _run_with_timeout(
        self, tool: Any, args: dict[str, Any], ctx: ToolContext, timeout: float
    ) -> ToolResult:
        if timeout is None or timeout <= 0:
            return tool.execute(args, ctx)

        pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ryo-tool")
        future = pool.submit(tool.execute, args, ctx)
        try:
            return future.result(timeout=timeout)
        except FutureTimeoutError as exc:
            future.cancel()
            raise ToolTimeoutError(
                f"Ferramenta excedeu o timeout de {timeout:.2f}s."
            ) from exc
        finally:
            pool.shutdown(wait=False, cancel_futures=True)

    def execute_step(
        self,
        tool_name: str,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        step_index: int = 0,
        task_id: str = "",
        run_id: str = "",
    ) -> ToolResult:
        from core.observability.instrumentation import counter, histogram, traced

        started = time.monotonic()
        attrs = {
            "tool.name": tool_name,
            "tool.username": ctx.username,
            "tool.step_index": step_index,
            "tool.run_id": run_id or ctx.run_id or "",
        }
        with traced("tool.execute", attrs) as span:
            result = self._execute_step_impl(
                tool_name,
                args,
                ctx,
                step_index=step_index,
                task_id=task_id,
                run_id=run_id,
            )
            duration_seconds = time.monotonic() - started
            if span is not None:
                span.set_attribute("tool.status", result.status)
                span.set_attribute("tool.state", result.state.value)
                span.set_attribute("tool.duration_ms", round(result.duration_ms, 3))
                if result.execution_id:
                    span.set_attribute("tool.execution_id", result.execution_id)
                if result.status != "success":
                    span.set_status("error", result.error or result.status)
            labels = {"tool": tool_name, "status": result.status}
            counter("tool_executions_total", labels=labels)
            histogram(
                "tool_execution_duration_seconds",
                duration_seconds,
                {"tool": tool_name},
            )
            return result

    def _execute_step_impl(
        self,
        tool_name: str,
        args: dict[str, Any],
        ctx: ToolContext,
        *,
        step_index: int = 0,
        task_id: str = "",
        run_id: str = "",
    ) -> ToolResult:
        started = time.monotonic()
        effective_run_id = run_id or ctx.run_id or "adhoc"
        effective_task_id = task_id or ctx.task_id or ""
        idempotency_key = (
            f"{ctx.username}:{effective_run_id}:{step_index}:{tool_name}:"
            f"{_args_digest(args or {})}"
        )
        record = self._new_record(
            tool_name,
            args or {},
            ctx,
            effective_run_id,
            effective_task_id,
            step_index,
            idempotency_key,
        )

        if self._is_cancelled(ctx, effective_run_id):
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.CANCELLED,
                status="cancelled",
                observation=f"Execucao de {tool_name} cancelada antes de iniciar.",
                error="cancelled",
            )

        try:
            tool = self._registry.get(tool_name)
        except Exception as exc:
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.FAILED,
                status="error",
                observation=f"Ferramenta indisponivel: {exc}",
                error=str(exc),
            )

        spec = tool.spec

        try:
            validated_args = validate_tool_args(spec, args)
        except ToolValidationError as exc:
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.FAILED,
                status="error",
                observation=f"Argumentos invalidos para {tool_name}: {exc}",
                error=str(exc),
            )

        decision = self._policy.check(spec, ctx.username, ctx.permissions)
        if not decision.allowed:
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.REJECTED,
                status="denied",
                observation=f"Permissao negada para {tool_name}: {decision.reason}",
                error=decision.reason,
            )

        # Proteção contra execução duplicada: apenas ferramentas declaradas
        # idempotentes reutilizam o resultado de uma execução concluída com a
        # mesma chave. A verificação ocorre depois de validação/permissão para
        # que uma repetição nunca contorne autorização.
        if spec.idempotent:
            existing = self._history.find_by_key(idempotency_key)
            if existing is not None and existing.state == ToolExecutionState.COMPLETED:
                self._emit(
                    "tool.execution.deduplicated",
                    {
                        "execution_id": existing.execution_id,
                        "run_id": effective_run_id,
                        "tool": tool_name,
                    },
                )
                return ToolResult(
                    observation=existing.observation,
                    status="success",
                    data={
                        "deduplicated": True,
                        "execution_id": existing.execution_id,
                    },
                    state=ToolExecutionState.COMPLETED,
                    duration_ms=0.0,
                    execution_id=existing.execution_id,
                )

        execution_ctx = ctx
        if spec.requires_approval:
            callback = ctx.approval_callback or self._confirm_callback
            record.transition(
                ToolExecutionState.PENDING_APPROVAL,
                status="pending_approval",
            )
            self._history.record(record)
            self._emit(
                "tool.approval_required",
                {
                    "execution_id": record.execution_id,
                    "run_id": effective_run_id,
                    "username": ctx.username,
                    "tool": tool_name,
                    "args": validated_args,
                    "risk": spec.risk.value,
                },
            )

            # Anexos enviados pelo próprio usuário e validados pelo backend
            # são lidos diretamente: o consentimento já foi dado ao anexar o
            # arquivo e pedir a análise. Qualquer outro caminho exige aprovação.
            preapproved_attachment = (
                tool_name in _READ_ATTACHMENT_TOOLS
                and _is_approved_attachment_path(validated_args, ctx)
            )
            if preapproved_attachment:
                record.transition(ToolExecutionState.APPROVED, status="approved")
                self._history.record(record)
                execution_ctx = replace(ctx, approved_tools=set(ctx.approved_tools))
                execution_ctx.approved_tools.add(tool_name)
                approved = True
            # Sem callback explícito não existe aprovação possível: negar.
            elif callback is None:
                return self._finish(
                    record,
                    ctx,
                    state=ToolExecutionState.REJECTED,
                    status="cancelled",
                    observation=f"Execucao de {tool_name} cancelada: aprovacao obrigatoria ausente.",
                    error="approval_callback_missing",
                )

            else:
                try:
                    approved = bool(callback(tool_name, validated_args))
                except Exception as exc:
                    logger.warning("Callback de aprovacao falhou para %s: %s", tool_name, exc)
                    approved = False
            if not approved:
                return self._finish(
                    record,
                    ctx,
                    state=ToolExecutionState.REJECTED,
                    status="cancelled",
                    observation=f"Execucao de {tool_name} cancelada pelo usuario.",
                    error="approval_denied",
                )
            record.transition(ToolExecutionState.APPROVED, status="approved")
            self._history.record(record)
            execution_ctx = replace(ctx, approved_tools=set(ctx.approved_tools))
            execution_ctx.approved_tools.add(tool_name)

        record.transition(ToolExecutionState.EXECUTING, status="executing")
        self._history.record(record)
        self._emit(
            "tool.execution.started",
            {
                "execution_id": record.execution_id,
                "run_id": effective_run_id,
                "tool": tool_name,
                "username": ctx.username,
            },
        )

        timeout = spec.timeout_seconds
        try:
            result = self._run_with_timeout(tool, validated_args, execution_ctx, timeout)
        except ToolTimeoutError as exc:
            duration = (time.monotonic() - started) * 1000.0
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.FAILED,
                status="timeout",
                observation=f"Timeout ao executar {tool_name}: {exc}",
                error=str(exc),
                duration_ms=duration,
            )
        except Exception as exc:
            duration = (time.monotonic() - started) * 1000.0
            logger.error("Tool %s failed: %s", tool_name, exc, exc_info=True)
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.FAILED,
                status="error",
                observation=f"Erro ao executar {tool_name}: {exc}",
                error=str(exc),
                duration_ms=duration,
            )

        duration = (time.monotonic() - started) * 1000.0
        if not isinstance(result, ToolResult):
            result = ToolResult(observation=str(result), status="success")

        if self._is_cancelled(execution_ctx, effective_run_id):
            result.status = "cancelled"
            result.observation = f"Execucao de {tool_name} cancelada."
            return self._finish(
                record,
                ctx,
                state=ToolExecutionState.CANCELLED,
                status="cancelled",
                observation=result.observation,
                error="cancelled",
                duration_ms=duration,
                result=result,
            )

        state = result.state
        if result.status == "success":
            state = ToolExecutionState.COMPLETED
        elif result.status in ("cancelled", "rejected"):
            state = (
                ToolExecutionState.REJECTED
                if result.status == "rejected"
                else ToolExecutionState.CANCELLED
            )
        elif result.status in ("error", "failed", "timeout", "denied"):
            state = ToolExecutionState.FAILED

        return self._finish(
            record,
            ctx,
            state=state,
            status=result.status,
            observation=result.observation,
            error=result.error or "",
            duration_ms=duration,
            result=result,
        )
