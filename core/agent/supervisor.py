"""Supervisor multiagente com delegação, paralelismo controlado e checkpoints.

O supervisor:

1. descompõe o objetivo em subtarefas atribuídas aos especialistas
   (Code/Research/Data/Automation) via planejador JSON validado;
2. executa o DAG de subtarefas com ``ParallelScheduler`` (limite de
   paralelismo, dependências, timeout, cancelamento e fail-fast opcional);
3. delega cada subtarefa a um ``SpecialistAgent`` real sobre ``AgentRuntime``
   (mesmas permissões, aprovações, timeout e histórico de ferramentas);
4. compartilha resultados via ``SharedMemoryStore`` isolada por usuário/tarefa;
5. salva checkpoints em ``CheckpointManager`` e permite retomar subtarefas
   não concluídas sem reexecutar as já concluídas.
"""

from __future__ import annotations

import copy
import json
import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable

from core.agent.cancellation import CancellationManager, CancellationToken
from core.agent.checkpoints import Checkpoint, CheckpointManager
from core.agent.errors import (
    CheckpointError,
    SharedMemoryError,
    SupervisorPlanError,
    UnknownAgentRoleError,
)
from core.agent.history import ExecutionHistory
from core.agent.parallel import (
    DEFAULT_MAX_PARALLEL,
    HARD_MAX_PARALLEL,
    ParallelScheduler,
    ScheduledTask,
)
from core.agent.permissions import ToolPermissionPolicy
from core.agent.registry import ToolRegistry
from core.agent.shared_memory import (
    MemoryEntry,
    SharedMemoryStore,
    format_shared_context,
    task_namespace,
)
from core.agent.specialists import (
    SpecialistRegistry,
    build_specialist,
)
from core.agent.state import TaskManager, TaskRecord, TaskState
from core.agent.tool import ToolContext

logger = logging.getLogger(__name__)

DEFAULT_MAX_SUBTASKS = 8
HARD_MAX_SUBTASKS = 12
DEFAULT_SUBTASK_TIMEOUT_SECONDS = 300.0
VALID_FAILURE_POLICIES = ("continue", "fail_fast")
VALID_SUBTASK_STATUSES = (
    "pending",
    "running",
    "completed",
    "failed",
    "skipped",
    "cancelled",
    "timeout",
)
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class SupervisorState(str, Enum):
    IDLE = "idle"
    PLANNING = "planning"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class SubtaskRecord:
    id: str
    title: str
    objective: str
    agent: str
    depends_on: list[str] = field(default_factory=list)
    status: str = "pending"
    result: str = ""
    error: str = ""
    task_id: str = ""
    run_id: str = ""
    steps: int = 0
    duration_ms: float = 0.0
    started_at: str = ""
    finished_at: str = ""

    def plan_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "objective": self.objective,
            "agent": self.agent,
            "depends_on": list(self.depends_on),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            **self.plan_dict(),
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "steps": self.steps,
            "duration_ms": self.duration_ms,
            "started_at": self.started_at,
            "finished_at": self.finished_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SubtaskRecord":
        depends = data.get("depends_on") or []
        if not isinstance(depends, list):
            depends = []
        try:
            steps = int(data.get("steps", 0) or 0)
        except (TypeError, ValueError):
            steps = 0
        try:
            duration = float(data.get("duration_ms", 0.0) or 0.0)
        except (TypeError, ValueError):
            duration = 0.0
        return cls(
            id=str(data.get("id", "")),
            title=str(data.get("title", "")),
            objective=str(data.get("objective", "")),
            agent=str(data.get("agent", "")),
            depends_on=[str(item) for item in depends],
            status=str(data.get("status", "pending")),
            result=str(data.get("result", "") or ""),
            error=str(data.get("error", "") or ""),
            task_id=str(data.get("task_id", "") or ""),
            run_id=str(data.get("run_id", "") or ""),
            steps=steps,
            duration_ms=duration,
            started_at=str(data.get("started_at", "") or ""),
            finished_at=str(data.get("finished_at", "") or ""),
        )


@dataclass
class SupervisorPlan:
    thought: str
    subtasks: list[SubtaskRecord]

    def to_dict(self) -> dict[str, Any]:
        return {
            "thought": self.thought,
            "subtasks": [record.plan_dict() for record in self.subtasks],
        }


@dataclass
class SupervisorResult:
    content: str
    state: str
    task_id: str
    run_id: str
    objective: str = ""
    error: str = ""
    subtasks: list[dict[str, Any]] = field(default_factory=list)
    checkpoints: list[str] = field(default_factory=list)
    resumed_from: str | None = None
    max_parallel: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "state": self.state,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "objective": self.objective,
            "error": self.error,
            "subtasks": copy.deepcopy(self.subtasks),
            "checkpoints": list(self.checkpoints),
            "resumed_from": self.resumed_from,
            "max_parallel": self.max_parallel,
        }


PLAN_TEMPLATE = """Voce e o supervisor multiagente RYO. Decomponha o objetivo em subtarefas executaveis.

Objetivo: {objective}

Especialistas disponiveis:
{specialists}
{shared_context_section}
Regras:
- Use APENAS especialistas listados acima.
- Cada subtarefa tem um id unico (letras, numeros, '_' ou '-'), um objetivo claro e um agente.
- Use depends_on somente quando uma subtarefa realmente precisar do resultado de outra; tarefas independentes podem rodar em paralelo.
- Maximo de {max_subtasks} subtarefas.
- Responda EXCLUSIVAMENTE em JSON puro, sem markdown.

Formato:
{{
    "thought": "estrategia curta",
    "subtasks": [
        {{
            "id": "t1",
            "title": "titulo curto",
            "objective": "o que o agente deve fazer",
            "agent": "research",
            "depends_on": []
        }}
    ]
}}"""

SUMMARY_TEMPLATE = """Voce e o supervisor multiagente RYO. Gere a resposta final para o usuario com base nas subtarefas.

Objetivo original: {objective}

Resultados das subtarefas:
{subtasks}

Regras:
- Seja claro, objetivo e em portugues do Brasil.
- Use somente os resultados e erros observados; nao invente dados.
- Se houver falhas, informe o que foi concluido e o que falhou.

Resposta final:"""


def build_supervisor_plan_prompt(
    objective: str,
    specialists: SpecialistRegistry,
    registry: ToolRegistry | None = None,
    *,
    max_subtasks: int = DEFAULT_MAX_SUBTASKS,
    shared_context: str = "",
) -> str:
    described = json.dumps(
        specialists.describe(registry), ensure_ascii=False, indent=2
    )
    context_section = ""
    if shared_context and shared_context.strip():
        context_section = (
            "\nMemoria compartilhada existente:\n"
            f"{shared_context.strip()}\n"
        )
    return PLAN_TEMPLATE.format(
        objective=objective,
        specialists=described,
        max_subtasks=max_subtasks,
        shared_context_section=context_section,
    )


def build_supervisor_summary_prompt(
    objective: str, records: list[SubtaskRecord]
) -> str:
    lines: list[str] = []
    for record in records:
        body = record.result if record.status == "completed" else record.error
        lines.append(
            f"- [{record.id}] {record.agent} | {record.status} | "
            f"{record.title}: {body or '(sem saida)'}"
        )
    return SUMMARY_TEMPLATE.format(
        objective=objective,
        subtasks="\n".join(lines) if lines else "(nenhuma subtarefa)",
    )


def parse_supervisor_plan(
    response: Any,
    specialists: SpecialistRegistry,
    *,
    max_subtasks: int = DEFAULT_MAX_SUBTASKS,
) -> SupervisorPlan:
    if isinstance(response, SupervisorPlan):
        raw: Any = response.to_dict()
    elif isinstance(response, dict):
        raw = response
    elif isinstance(response, str):
        match = re.search(r"\{.*\}", response, re.DOTALL)
        if not match:
            raise SupervisorPlanError(
                "Resposta do supervisor não contém JSON válido."
            )
        try:
            raw = json.loads(match.group(0))
        except (json.JSONDecodeError, TypeError) as exc:
            raise SupervisorPlanError(
                f"Resposta do supervisor não é JSON válido: {exc}"
            ) from exc
    else:
        raise SupervisorPlanError("Resposta do supervisor deve ser texto JSON.")

    if not isinstance(raw, dict):
        raise SupervisorPlanError("Plano do supervisor deve ser um objeto JSON.")
    thought = raw.get("thought", "")
    if not isinstance(thought, str):
        thought = str(thought)
    subtasks_raw = raw.get("subtasks")
    if not isinstance(subtasks_raw, list) or not subtasks_raw:
        raise SupervisorPlanError("Plano do supervisor não contém subtarefas.")
    limit = max(1, min(int(max_subtasks), HARD_MAX_SUBTASKS))
    if len(subtasks_raw) > limit:
        raise SupervisorPlanError(
            f"Plano excede o limite de {limit} subtarefas."
        )

    records: list[SubtaskRecord] = []
    ids: set[str] = set()
    for index, item in enumerate(subtasks_raw, start=1):
        if not isinstance(item, dict):
            raise SupervisorPlanError(
                f"Subtarefa #{index} deve ser um objeto JSON."
            )
        raw_id = item.get("id")
        if not isinstance(raw_id, str) or not _ID_RE.match(raw_id.strip()):
            raise SupervisorPlanError(
                f"Subtarefa #{index} possui id inválido (use letras, números, '_' ou '-')."
            )
        subtask_id = raw_id.strip()
        if subtask_id in ids:
            raise SupervisorPlanError(f"Id de subtarefa duplicado: {subtask_id}")
        ids.add(subtask_id)

        raw_objective = item.get("objective")
        if not isinstance(raw_objective, str) or not raw_objective.strip():
            raise SupervisorPlanError(
                f"Subtarefa {subtask_id} não possui objetivo."
            )
        objective = raw_objective.strip()
        if len(objective) > 8000:
            raise SupervisorPlanError(
                f"Objetivo da subtarefa {subtask_id} excede o limite de 8000 caracteres."
            )

        raw_agent = item.get("agent")
        if not isinstance(raw_agent, str) or not raw_agent.strip():
            raise SupervisorPlanError(f"Subtarefa {subtask_id} não define agente.")
        try:
            spec = specialists.get(raw_agent.strip().lower())
        except UnknownAgentRoleError as exc:
            raise SupervisorPlanError(
                f"Subtarefa {subtask_id}: {exc}"
            ) from exc

        raw_title = item.get("title")
        title = str(raw_title).strip() if raw_title is not None else ""
        if not title:
            title = objective[:80]
        if len(title) > 160:
            title = title[:160]

        raw_depends = item.get("depends_on", [])
        if raw_depends is None:
            raw_depends = []
        if not isinstance(raw_depends, list):
            raise SupervisorPlanError(
                f"Subtarefa {subtask_id}: depends_on deve ser uma lista."
            )
        depends_on: list[str] = []
        for dep in raw_depends:
            if not isinstance(dep, str) or not dep.strip():
                raise SupervisorPlanError(
                    f"Subtarefa {subtask_id}: dependência inválida."
                )
            clean_dep = dep.strip()
            if clean_dep == subtask_id:
                raise SupervisorPlanError(
                    f"Subtarefa {subtask_id} depende de si mesma."
                )
            if clean_dep not in depends_on:
                depends_on.append(clean_dep)

        records.append(
            SubtaskRecord(
                id=subtask_id,
                title=title,
                objective=objective,
                agent=spec.role.value,
                depends_on=depends_on,
            )
        )

    by_id = {record.id: record for record in records}
    for record in records:
        for dep in record.depends_on:
            if dep not in by_id:
                raise SupervisorPlanError(
                    f"Subtarefa {record.id} depende de item desconhecido: {dep}"
                )

    # Validação de ciclos (Kahn) + mensagem com caminho quando houver.
    in_degree = {record.id: len(set(record.depends_on)) for record in records}
    dependents: dict[str, list[str]] = {record.id: [] for record in records}
    for record in records:
        for dep in set(record.depends_on):
            dependents[dep].append(record.id)
    queue = [record_id for record_id, degree in in_degree.items() if degree == 0]
    visited = 0
    while queue:
        current = queue.pop(0)
        visited += 1
        for dependent in dependents[current]:
            in_degree[dependent] -= 1
            if in_degree[dependent] == 0:
                queue.append(dependent)
    if visited != len(records):
        cycle = _find_cycle(records)
        suffix = f" ({' -> '.join(cycle)})" if cycle else ""
        raise SupervisorPlanError(
            "Dependências cíclicas entre subtarefas." + suffix
        )
    return SupervisorPlan(thought=thought, subtasks=records)


def _find_cycle(records: list[SubtaskRecord]) -> list[str]:
    by_id = {record.id: record for record in records}
    visiting: set[str] = set()
    visited: set[str] = set()
    stack: list[str] = []

    def visit(node: str) -> list[str] | None:
        if node in visiting:
            if node in stack:
                return stack[stack.index(node):] + [node]
            return [node]
        if node in visited:
            return None
        visiting.add(node)
        stack.append(node)
        for dep in by_id[node].depends_on:
            found = visit(dep)
            if found:
                return found
        stack.pop()
        visiting.remove(node)
        visited.add(node)
        return None

    for record in records:
        found = visit(record.id)
        if found:
            return found
    return []


class _SubtaskFailure(RuntimeError):
    pass


class Supervisor:
    def __init__(
        self,
        registry: ToolRegistry,
        ai_complete: Callable,
        *,
        specialists: SpecialistRegistry | None = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        history: ExecutionHistory | None = None,
        task_manager: TaskManager | None = None,
        cancellation_manager: CancellationManager | None = None,
        permission_policy: ToolPermissionPolicy | None = None,
        shared_memory: SharedMemoryStore | None = None,
        checkpoints: CheckpointManager | None = None,
        max_parallel: int = DEFAULT_MAX_PARALLEL,
        max_subtasks: int = DEFAULT_MAX_SUBTASKS,
        failure_policy: str = "continue",
        subtask_timeout_seconds: float | None = DEFAULT_SUBTASK_TIMEOUT_SECONDS,
        planner: Callable[[str], Any] | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        if failure_policy not in VALID_FAILURE_POLICIES:
            raise ValueError(
                "failure_policy inválida; use 'continue' ou 'fail_fast'."
            )
        if subtask_timeout_seconds is not None and float(subtask_timeout_seconds) <= 0:
            raise ValueError("subtask_timeout_seconds deve ser maior que zero.")
        self._registry = registry
        self._ai_complete = ai_complete
        self._specialists = specialists or SpecialistRegistry()
        self._confirm_callback = confirm_callback
        self._history = history
        self._task_manager = task_manager
        self._cancellation = cancellation_manager
        self._policy = permission_policy or ToolPermissionPolicy()
        self._shared_memory = shared_memory or SharedMemoryStore()
        self._checkpoints = checkpoints or CheckpointManager()
        self._max_parallel = max(1, min(int(max_parallel), HARD_MAX_PARALLEL))
        self._max_subtasks = max(1, min(int(max_subtasks), HARD_MAX_SUBTASKS))
        self._failure_policy = failure_policy
        self._subtask_timeout = (
            float(subtask_timeout_seconds)
            if subtask_timeout_seconds is not None
            else None
        )
        self._planner = planner
        self._on_event = on_event
        self._event_lock = threading.RLock()
        self._reset_state()

    # ------------------------------------------------------------------
    # Estado/propriedades
    # ------------------------------------------------------------------
    def _reset_state(self) -> None:
        self._state = SupervisorState.IDLE
        self._task_id = ""
        self._run_id = ""
        self._objective = ""
        self._username = ""
        self._namespace = ""
        self._error = ""
        self._result_text = ""
        self._plan: SupervisorPlan | None = None
        self._records: list[SubtaskRecord] = []
        self._checkpoint_ids: list[str] = []
        self._resumed_from: str | None = None
        self._task: TaskRecord | None = None
        self._cancel_token: CancellationToken | None = None
        self._started_at = 0.0

    @property
    def state(self) -> SupervisorState:
        return self._state

    @property
    def task_id(self) -> str:
        return self._task_id

    @property
    def run_id(self) -> str:
        return self._run_id

    @property
    def error(self) -> str:
        return self._error

    @property
    def objective(self) -> str:
        return self._objective

    @property
    def plan(self) -> SupervisorPlan | None:
        return self._plan

    @property
    def records(self) -> list[SubtaskRecord]:
        return list(self._records)

    @property
    def checkpoints(self) -> list[str]:
        return list(self._checkpoint_ids)

    @property
    def max_parallel(self) -> int:
        return self._max_parallel

    @property
    def failure_policy(self) -> str:
        return self._failure_policy

    def get_status(self) -> dict[str, Any]:
        return {
            "task_id": self._task_id,
            "run_id": self._run_id,
            "state": self._state.value,
            "objective": self._objective,
            "username": self._username,
            "error": self._error,
            "result": self._result_text,
            "plan": self._plan.to_dict() if self._plan else None,
            "subtasks": [record.to_dict() for record in self._records],
            "checkpoints": list(self._checkpoint_ids),
            "resumed_from": self._resumed_from,
            "max_parallel": self._max_parallel,
            "duration_ms": (time.monotonic() - self._started_at) * 1000.0
            if self._started_at
            else 0.0,
        }

    # ------------------------------------------------------------------
    # Infraestrutura (eventos, tarefa, cancelamento, checkpoints)
    # ------------------------------------------------------------------
    def _emit(self, name: str, data: dict[str, Any]) -> None:
        if self._on_event is None:
            return
        with self._event_lock:
            try:
                self._on_event(name, data)
            except Exception:
                logger.debug("Falha ao publicar evento %s", name, exc_info=True)

    def _task_transition(self, state: TaskState, **kwargs: Any) -> None:
        if self._task_manager is None or self._task is None:
            return
        try:
            self._task_manager.transition(self._task.task_id, state, **kwargs)
        except Exception as exc:
            logger.warning(
                "Transicao da tarefa %s para %s falhou: %s",
                self._task.task_id,
                state.value,
                exc,
            )

    def _prepare_run(
        self,
        ctx: ToolContext,
        extra_metadata: dict[str, Any] | None = None,
    ) -> None:
        self._run_id = ctx.run_id or str(uuid.uuid4())
        self._task_id = ctx.task_id or str(uuid.uuid4())
        ctx.run_id = self._run_id
        ctx.task_id = self._task_id
        try:
            self._namespace = task_namespace(self._task_id)
        except SharedMemoryError:
            self._namespace = f"task:{self._task_id}"[:160]
        if self._task_manager is not None:
            task = self._task_manager.get(self._task_id)
            if task is None:
                task = self._task_manager.create(
                    self._objective, ctx.username, task_id=self._task_id
                )
            self._task = task
            task.metadata["run_id"] = self._run_id
            task.metadata["kind"] = "supervisor"
            if extra_metadata:
                task.metadata.update(extra_metadata)
            if task.state == TaskState.PENDING:
                self._task_transition(TaskState.PLANNING)
        token = (
            self._cancellation.create(self._run_id)
            if self._cancellation is not None
            else CancellationToken()
        )
        if ctx.cancel_event is not None and ctx.cancel_event is not token:
            token.add_parent(ctx.cancel_event)
        elif ctx.cancel_event is None:
            ctx.cancel_event = token
        self._cancel_token = token

    def _is_cancelled(self, ctx: ToolContext | None = None) -> bool:
        if self._cancel_token is not None and self._cancel_token.cancelled:
            return True
        if (
            self._cancellation is not None
            and self._run_id
            and self._cancellation.is_cancelled(self._run_id)
        ):
            return True
        if ctx is not None and ctx.is_cancelled():
            return True
        return False

    def cancel(self) -> bool:
        if not self._run_id or self._state in (
            SupervisorState.COMPLETED,
            SupervisorState.FAILED,
            SupervisorState.CANCELLED,
        ):
            return False
        cancelled = False
        if self._cancellation is not None:
            cancelled = self._cancellation.cancel(self._run_id)
        if self._cancel_token is not None:
            already = self._cancel_token.cancelled
            self._cancel_token.cancel()
            cancelled = cancelled or not already
        if (
            self._task_manager is not None
            and self._task is not None
            and not self._task.state.terminal
        ):
            self._task_transition(TaskState.CANCELLED, error="cancelled")
            cancelled = True
        return cancelled

    def _shared_context_text(self, limit: int = 4000) -> str:
        if not self._namespace or not self._username:
            return ""
        try:
            entries: list[MemoryEntry] = self._shared_memory.list(
                self._namespace, username=self._username
            )
        except Exception:
            logger.debug("Falha ao ler memoria compartilhada", exc_info=True)
            return ""
        return format_shared_context(entries, max_chars=limit)

    def _store_subtask_result(self, record: SubtaskRecord) -> None:
        if not self._namespace or not self._username:
            return
        payload: dict[str, Any] = {
            "agent": record.agent,
            "title": record.title,
            "objective": record.objective,
            "result": record.result,
        }
        key = f"result:{record.id}"
        try:
            self._shared_memory.set(
                self._namespace,
                key,
                payload,
                username=self._username,
                author=record.agent,
            )
        except SharedMemoryError:
            payload["result"] = (record.result or "")[:12_000] + "\n...[truncado]"
            try:
                self._shared_memory.set(
                    self._namespace,
                    key,
                    payload,
                    username=self._username,
                    author=record.agent,
                )
            except SharedMemoryError:
                logger.warning(
                    "Nao foi possivel salvar resultado de %s na memoria compartilhada",
                    record.id,
                )

    def _clip_checkpoint_text(self, value: str, limit: int = 12_000) -> str:
        text = str(value or "")
        if len(text) <= limit:
            return text
        return text[:limit] + "\n...[truncado no checkpoint]"

    def _checkpoint_payload(self, state: str, result: str = "", error: str = "") -> dict[str, Any]:
        memory_snapshot: dict[str, Any] = {}
        if self._namespace and self._username:
            try:
                memory_snapshot = self._shared_memory.snapshot(
                    self._namespace, username=self._username
                )
            except Exception:
                logger.warning("Falha ao capturar snapshot da memoria", exc_info=True)
        subtasks: list[dict[str, Any]] = []
        for record in self._records:
            row = record.to_dict()
            row["result"] = self._clip_checkpoint_text(row.get("result", ""))
            row["error"] = self._clip_checkpoint_text(row.get("error", ""), 4_000)
            subtasks.append(row)
        return {
            "version": 1,
            "objective": self._objective,
            "state": state,
            "result": self._clip_checkpoint_text(result),
            "error": self._clip_checkpoint_text(error, 4_000),
            "plan": self._plan.to_dict() if self._plan else None,
            "subtasks": subtasks,
            "shared_memory": memory_snapshot,
            "max_parallel": self._max_parallel,
            "failure_policy": self._failure_policy,
            "resumed_from": self._resumed_from,
        }

    def _save_checkpoint(
        self, label: str, *, state: str | None = None, result: str = "", error: str = ""
    ) -> Checkpoint | None:
        if self._plan is None or not self._task_id or not self._run_id:
            return None
        checkpoint_state = state or self._state.value
        try:
            checkpoint = self._checkpoints.save(
                self._task_id,
                self._run_id,
                self._username,
                checkpoint_state,
                self._checkpoint_payload(
                    checkpoint_state, result=result, error=error
                ),
                objective=self._objective,
                label=label,
            )
        except Exception as exc:
            logger.warning("Falha ao salvar checkpoint %s: %s", label, exc)
            return None
        self._checkpoint_ids.append(checkpoint.checkpoint_id)
        self._emit(
            "checkpoint.saved",
            {
                "checkpoint_id": checkpoint.checkpoint_id,
                "task_id": checkpoint.task_id,
                "sequence": checkpoint.sequence,
                "label": checkpoint.label,
                "state": checkpoint.state,
            },
        )
        return checkpoint

    # ------------------------------------------------------------------
    # Execução
    # ------------------------------------------------------------------
    def _plan_info(self) -> list[dict[str, Any]]:
        return [record.plan_dict() for record in self._records]

    def _build_plan(self, ctx: ToolContext) -> SupervisorPlan:
        prompt = build_supervisor_plan_prompt(
            self._objective,
            self._specialists,
            self._registry,
            max_subtasks=self._max_subtasks,
            shared_context=self._shared_context_text(),
        )
        try:
            if self._planner is not None:
                response = self._planner(prompt)
            else:
                response = self._ai_complete(prompt, username=self._username)
        except Exception as exc:
            raise SupervisorPlanError(
                f"Falha ao consultar o planejador do supervisor: {exc}"
            ) from exc
        return parse_supervisor_plan(
            response, self._specialists, max_subtasks=self._max_subtasks
        )

    def _result(self, content: str) -> SupervisorResult:
        return SupervisorResult(
            content=content,
            state=self._state.value,
            task_id=self._task_id,
            run_id=self._run_id,
            objective=self._objective,
            error=self._error,
            subtasks=[record.to_dict() for record in self._records],
            checkpoints=list(self._checkpoint_ids),
            resumed_from=self._resumed_from,
            max_parallel=self._max_parallel,
        )

    def _finish_failed(
        self, ctx: ToolContext, message: str, *, save_checkpoint: bool = True
    ) -> SupervisorResult:
        self._state = SupervisorState.FAILED
        self._error = message
        self._result_text = message
        total_steps = sum(record.steps for record in self._records)
        if self._task is not None:
            self._task_transition(TaskState.FAILED, error=message, steps=total_steps)
        if save_checkpoint and self._plan is not None:
            self._save_checkpoint("final", state="failed", error=message)
        self._emit(
            "supervisor.failed",
            {
                "task_id": self._task_id,
                "run_id": self._run_id,
                "state": "failed",
                "error": message,
            },
        )
        return self._result(message)

    def _finish_cancelled(self, ctx: ToolContext) -> SupervisorResult:
        content = "Execução multiagente cancelada."
        self._state = SupervisorState.CANCELLED
        self._error = "cancelled"
        self._result_text = content
        for record in self._records:
            if record.status in ("pending", "running"):
                record.status = "cancelled"
                record.error = record.error or "Execução cancelada."
                if not record.finished_at:
                    record.finished_at = _now()
        if self._task is not None:
            self._task_transition(
                TaskState.CANCELLED,
                result=content,
                error="cancelled",
                steps=sum(record.steps for record in self._records),
            )
        if self._plan is not None:
            self._save_checkpoint("final", state="cancelled", result=content, error="cancelled")
        self._emit(
            "supervisor.cancelled",
            {
                "task_id": self._task_id,
                "run_id": self._run_id,
                "state": "cancelled",
                "content": content,
            },
        )
        return self._result(content)

    def _summarize(self) -> str:
        prompt = build_supervisor_summary_prompt(self._objective, self._records)
        try:
            response = self._ai_complete(prompt, username=self._username)
            text = str(response or "").strip()
            if text:
                return text
        except Exception:
            logger.warning("Falha ao resumir resultado do supervisor", exc_info=True)
        lines = []
        for record in self._records:
            body = record.result if record.status == "completed" else record.error
            lines.append(f"[{record.agent}/{record.id}] {record.status}: {body}")
        return "\n".join(lines) or "Objetivo concluído sem subtarefas."

    def _finish_completed(self, ctx: ToolContext, content: str) -> SupervisorResult:
        self._state = SupervisorState.COMPLETED
        self._error = ""
        self._result_text = content
        total_steps = sum(record.steps for record in self._records)
        if self._task is not None:
            self._task_transition(
                TaskState.COMPLETED, result=content, steps=total_steps
            )
        if self._plan is not None:
            self._save_checkpoint("final", state="completed", result=content)
        self._emit(
            "supervisor.completed",
            {
                "task_id": self._task_id,
                "run_id": self._run_id,
                "state": "completed",
                "content": content,
            },
        )
        return self._result(content)

    def _handle_child_event(
        self, name: str, data: dict[str, Any], record: SubtaskRecord
    ) -> None:
        enriched = dict(data)
        enriched["subtask_id"] = record.id
        enriched["agent"] = record.agent
        with self._event_lock:
            if self._task is not None:
                if name == "tool.approval_required" and self._task.state in (
                    TaskState.PLANNING,
                    TaskState.EXECUTING,
                ):
                    self._task_transition(TaskState.WAITING_APPROVAL)
                elif (
                    name == "tool.execution.started"
                    and self._task.state == TaskState.WAITING_APPROVAL
                ):
                    self._task_transition(TaskState.EXECUTING)
            self._emit(name, enriched)

    def _handle_scheduler_event(self, name: str, data: dict[str, Any]) -> None:
        subtask_id = str(data.get("subtask_id", ""))
        record = next((item for item in self._records if item.id == subtask_id), None)
        if record is None:
            return
        if name == "subtask.started":
            record.status = "running"
            record.started_at = _now()
            record.task_id = str(uuid.uuid4())
            record.run_id = str(uuid.uuid4())
            self._emit(
                "agent.started",
                {
                    "subtask_id": record.id,
                    "agent": record.agent,
                    "objective": record.objective,
                    "child_task_id": record.task_id,
                    "child_run_id": record.run_id,
                },
            )
            return
        if name != "subtask.finished":
            return
        status = str(data.get("status", "failed"))
        if status not in VALID_SUBTASK_STATUSES:
            status = "failed"
        record.status = status
        record.finished_at = _now()
        try:
            record.duration_ms = float(data.get("duration_ms", 0.0) or 0.0)
        except (TypeError, ValueError):
            record.duration_ms = 0.0
        value = data.get("value")
        if status == "completed":
            if isinstance(value, dict):
                record.result = str(value.get("content", ""))
                try:
                    record.steps = int(value.get("steps", 0) or 0)
                except (TypeError, ValueError):
                    record.steps = 0
            else:
                record.result = str(value if value is not None else "")
            record.error = ""
            self._store_subtask_result(record)
        else:
            record.error = str(data.get("error", "") or "")
            if status == "cancelled" and not record.error:
                record.error = "Execução cancelada."
        self._emit(
            "agent.done",
            {
                "subtask_id": record.id,
                "agent": record.agent,
                "status": record.status,
                "result": record.result,
                "error": record.error,
                "steps": record.steps,
                "duration_ms": record.duration_ms,
            },
        )
        if status != "skipped":
            self._save_checkpoint(f"after:{record.id}", state=SupervisorState.RUNNING.value)

    def _run_subtask(
        self, subtask_id: str, child_token: CancellationToken, ctx: ToolContext
    ) -> dict[str, Any]:
        record = next((item for item in self._records if item.id == subtask_id), None)
        if record is None:
            raise _SubtaskFailure(f"Subtarefa desconhecida: {subtask_id}")
        if self._is_cancelled(ctx) or child_token.cancelled:
            raise _SubtaskFailure("Execução cancelada.")

        spec = self._specialists.get(record.agent)

        def provider() -> str:
            return self._shared_context_text()

        extra = dict(ctx.extra or {})
        extra.update(
            {
                "shared_context_provider": provider,
                "subtask_id": record.id,
                "agent_role": record.agent,
                "parent_task_id": self._task_id,
                "parent_run_id": self._run_id,
            }
        )
        child_ctx = ToolContext(
            username=self._username,
            token=ctx.token,
            session_id=ctx.session_id,
            extra=extra,
            run_id=record.run_id,
            task_id=record.task_id,
            permissions=ctx.permissions,
            approval_callback=ctx.approval_callback,
            cancel_event=child_token,
            approved_tools=set(),
        )

        def on_child_event(name: str, data: dict[str, Any]) -> None:
            self._handle_child_event(name, data, record)

        specialist = build_specialist(
            spec.role,
            self._registry,
            self._ai_complete,
            spec=spec,
            confirm_callback=self._confirm_callback,
            history=self._history,
            task_manager=self._task_manager,
            cancellation_manager=self._cancellation,
            permission_policy=self._policy,
            on_event=on_child_event,
        )
        outcome = specialist.execute(record.objective, child_ctx)
        if outcome.state == "completed" and not child_token.cancelled:
            return {"content": outcome.content, "steps": outcome.steps}
        if outcome.state == "cancelled" or child_token.cancelled:
            raise _SubtaskFailure("Execução cancelada.")
        raise _SubtaskFailure(
            outcome.error
            or outcome.content
            or f"Subtarefa {record.id} terminou como {outcome.state}."
        )

    def _execute_plan(self, ctx: ToolContext) -> SupervisorResult:
        if self._is_cancelled(ctx):
            return self._finish_cancelled(ctx)

        completed_ids = {
            record.id for record in self._records if record.status == "completed"
        }
        items: list[ScheduledTask] = []
        for record in self._records:
            if record.id in completed_ids:
                continue
            deps = tuple(dep for dep in record.depends_on if dep not in completed_ids)
            items.append(ScheduledTask(item_id=record.id, depends_on=deps))

        if not items:
            content = self._summarize_results_only()
            return self._finish_completed(ctx, content)

        scheduler = ParallelScheduler(
            max_parallel=self._max_parallel,
            failure_policy=self._failure_policy,
            timeout_seconds=self._subtask_timeout,
        )
        report = scheduler.run(
            items,
            lambda item_id, token: self._run_subtask(item_id, token, ctx),
            cancel_token=self._cancel_token,
            on_event=self._handle_scheduler_event,
        )

        if self._is_cancelled(ctx) or report.state == "cancelled":
            return self._finish_cancelled(ctx)

        for subtask_id, scheduled in report.results.items():
            record = next((item for item in self._records if item.id == subtask_id), None)
            if record is not None and record.status == "pending":
                # Garantia defensiva caso algum resultado não tenha passado
                # pelo callback de eventos.
                record.status = scheduled.status
                record.error = scheduled.error
                record.finished_at = _now()

        if report.state == "completed":
            content = self._summarize()
            return self._finish_completed(ctx, content)

        errors = [
            f"{record.id}: {record.error or record.status}"
            for record in self._records
            if record.status in ("failed", "timeout")
        ]
        message = (
            "Subtarefas falharam: " + "; ".join(errors)
            if errors
            else "Uma ou mais subtarefas não foram concluídas."
        )
        return self._finish_failed(ctx, message)

    def _summarize_results_only(self) -> str:
        # Retomada de checkpoint já concluído ou com todas as subtarefas feitas.
        lines = []
        for record in self._records:
            body = record.result if record.status == "completed" else record.error
            lines.append(f"[{record.agent}/{record.id}] {record.status}: {body}")
        return "\n".join(lines) or "Objetivo concluído sem subtarefas."

    def run(self, objective: str, ctx: ToolContext) -> SupervisorResult:
        self._reset_state()
        self._objective = str(objective or "").strip()
        self._username = ctx.username
        self._started_at = time.monotonic()
        self._prepare_run(ctx, extra_metadata={"kind": "supervisor"})
        try:
            if self._is_cancelled(ctx):
                return self._finish_cancelled(ctx)
            self._state = SupervisorState.PLANNING
            self._emit(
                "supervisor.started",
                {
                    "task_id": self._task_id,
                    "run_id": self._run_id,
                    "username": self._username,
                    "objective": self._objective,
                },
            )
            try:
                plan = self._build_plan(ctx)
            except SupervisorPlanError as exc:
                return self._finish_failed(ctx, str(exc), save_checkpoint=False)
            self._plan = plan
            self._records = [
                SubtaskRecord(
                    id=record.id,
                    title=record.title,
                    objective=record.objective,
                    agent=record.agent,
                    depends_on=list(record.depends_on),
                )
                for record in plan.subtasks
            ]
            self._state = SupervisorState.RUNNING
            if self._task is not None and self._task.state == TaskState.PLANNING:
                self._task_transition(TaskState.EXECUTING)
            self._emit(
                "supervisor.plan",
                {"task_id": self._task_id, "subtasks": self._plan_info()},
            )
            self._save_checkpoint("plan", state=SupervisorState.RUNNING.value)
            return self._execute_plan(ctx)
        except Exception as exc:
            logger.exception("Falha inesperada no supervisor")
            return self._finish_failed(ctx, str(exc) or type(exc).__name__)

    def _restore_records(
        self, plan: SupervisorPlan, stored: Any
    ) -> list[SubtaskRecord]:
        if stored is None:
            stored = []
        if not isinstance(stored, list):
            raise SupervisorPlanError(
                "Checkpoint inválido: lista de subtarefas ausente."
            )
        by_id: dict[str, dict[str, Any]] = {}
        for item in stored:
            if not isinstance(item, dict) or not item.get("id"):
                raise SupervisorPlanError(
                    "Checkpoint inválido: registro de subtarefa malformado."
                )
            by_id[str(item["id"])] = item
        restored: list[SubtaskRecord] = []
        for planned in plan.subtasks:
            record = SubtaskRecord(
                id=planned.id,
                title=planned.title,
                objective=planned.objective,
                agent=planned.agent,
                depends_on=list(planned.depends_on),
            )
            saved = by_id.get(planned.id)
            if saved is not None:
                status = str(saved.get("status", "pending"))
                if status not in VALID_SUBTASK_STATUSES:
                    raise SupervisorPlanError(
                        f"Checkpoint inválido: status {status!r} em {planned.id}."
                    )
                if status == "completed":
                    parsed = SubtaskRecord.from_dict(saved)
                    record.status = "completed"
                    record.result = parsed.result
                    record.task_id = parsed.task_id
                    record.run_id = parsed.run_id
                    record.steps = parsed.steps
                    record.duration_ms = parsed.duration_ms
                    record.started_at = parsed.started_at
                    record.finished_at = parsed.finished_at
            restored.append(record)
        return restored

    def resume(
        self,
        checkpoint_id: str,
        ctx: ToolContext,
        objective: str | None = None,
    ) -> SupervisorResult:
        previous_token = self._cancel_token
        self._reset_state()
        self._username = ctx.username
        self._started_at = time.monotonic()
        # Um contexto reaproveitado da execução anterior não deve carregar o
        # token (possivelmente já cancelado) daquela execução para a retomada.
        if previous_token is not None and ctx.cancel_event is previous_token:
            ctx.cancel_event = None
        checkpoint = self._checkpoints.get(checkpoint_id, username=ctx.username)
        if checkpoint is None:
            self._objective = str(objective or "").strip() or "Retomar checkpoint"
            self._prepare_run(ctx, extra_metadata={"kind": "supervisor"})
            return self._finish_failed(
                ctx,
                "Checkpoint não encontrado ou pertence a outro usuário.",
                save_checkpoint=False,
            )
        payload = checkpoint.payload if isinstance(checkpoint.payload, dict) else {}
        # Uma retomada sempre inicia uma nova execução/tarefa; se o chamador
        # reutilizar o mesmo contexto da execução que falhou, não podemos
        # reutilizar ids terminais já persistidos no TaskManager.
        if ctx.run_id == checkpoint.run_id:
            ctx.run_id = ""
        if ctx.task_id == checkpoint.task_id:
            ctx.task_id = ""
        self._objective = (
            str(payload.get("objective") or checkpoint.objective or objective or "").strip()
        )
        if not self._objective:
            self._objective = str(objective or "").strip()
        self._prepare_run(
            ctx,
            extra_metadata={
                "kind": "supervisor",
                "resumed_from_checkpoint_id": checkpoint.checkpoint_id,
                "original_task_id": checkpoint.task_id,
                "original_run_id": checkpoint.run_id,
            },
        )
        self._resumed_from = checkpoint.checkpoint_id
        try:
            stored_parallel = payload.get("max_parallel")
            if stored_parallel is not None:
                self._max_parallel = max(
                    1, min(int(stored_parallel), HARD_MAX_PARALLEL)
                )
            stored_policy = payload.get("failure_policy")
            if stored_policy in VALID_FAILURE_POLICIES:
                self._failure_policy = stored_policy
            raw_plan = payload.get("plan")
            if not isinstance(raw_plan, dict):
                raise SupervisorPlanError("Checkpoint não contém plano válido.")
            plan = parse_supervisor_plan(
                raw_plan, self._specialists, max_subtasks=HARD_MAX_SUBTASKS
            )
            records = self._restore_records(plan, payload.get("subtasks"))
            self._plan = plan
            self._records = records
            snapshot = payload.get("shared_memory")
            if snapshot is not None:
                if not isinstance(snapshot, dict):
                    raise SupervisorPlanError(
                        "Checkpoint inválido: snapshot de memória malformado."
                    )
                self._shared_memory.restore(
                    self._namespace, snapshot, username=self._username
                )
        except (SupervisorPlanError, SharedMemoryError, CheckpointError) as exc:
            return self._finish_failed(
                ctx, f"Checkpoint inválido: {exc}", save_checkpoint=False
            )
        except Exception as exc:
            logger.exception("Falha ao restaurar checkpoint")
            return self._finish_failed(
                ctx, f"Checkpoint inválido: {exc}", save_checkpoint=False
            )

        if self._is_cancelled(ctx):
            return self._finish_cancelled(ctx)
        self._state = SupervisorState.RUNNING
        if self._task is not None and self._task.state == TaskState.PLANNING:
            self._task_transition(TaskState.EXECUTING)
        self._emit(
            "supervisor.started",
            {
                "task_id": self._task_id,
                "run_id": self._run_id,
                "username": self._username,
                "objective": self._objective,
                "resumed_from": self._resumed_from,
            },
        )
        self._emit(
            "supervisor.plan",
            {"task_id": self._task_id, "subtasks": self._plan_info()},
        )
        if all(record.status == "completed" for record in self._records):
            stored_result = str(payload.get("result") or "").strip()
            content = stored_result or self._summarize_results_only()
            return self._finish_completed(ctx, content)
        self._save_checkpoint("resumed", state=SupervisorState.RUNNING.value)
        try:
            return self._execute_plan(ctx)
        except Exception as exc:
            logger.exception("Falha inesperada ao retomar supervisor")
            return self._finish_failed(ctx, str(exc) or type(exc).__name__)
