"""Serviço de workflows: validação DAG, persistência, execução e histórico."""

from __future__ import annotations

import json
import logging
import math
import re
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from core.database.repositories.workflow_repository import (
    WorkflowRepository,
    WorkflowRunRepository,
)
from core.events import Event, EventBus, Events
from core.exceptions import WorkflowError
from core.workflow.definition import (
    StepType,
    Workflow,
    WorkflowStatus,
    WorkflowStep,
)

logger = logging.getLogger(__name__)

SUPPORTED_STEP_TYPES = ("tool", "agent", "ai_complete")
MAX_WORKFLOW_STEPS = 100
STEP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")


class WorkflowNotFoundError(WorkflowError):
    """Workflow inexistente."""


class WorkflowValidationError(WorkflowError):
    """Definição inválida do workflow."""

    def __init__(self, issues: list[dict[str, Any]]) -> None:
        self.issues = issues
        summary = "; ".join(
            f"{issue.get('field', 'workflow')}: {issue.get('message', 'inválido')}"
            for issue in issues[:5]
        )
        super().__init__(summary or "Workflow inválido")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _issue(
    message: str,
    *,
    step_id: str = "",
    field: str = "workflow",
    severity: str = "error",
) -> dict[str, Any]:
    return {
        "step_id": step_id,
        "field": field,
        "message": message,
        "severity": severity,
    }


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _sanitize_position(value: Any) -> Optional[dict[str, float]]:
    if value is None:
        return None
    if not isinstance(value, dict):
        return None
    x = value.get("x")
    y = value.get("y")
    if not (_is_number(x) and _is_number(y)):
        return None
    xf, yf = float(x), float(y)
    if not (math.isfinite(xf) and math.isfinite(yf)):
        return None
    return {"x": round(xf, 2), "y": round(yf, 2)}


def normalize_steps(raw_steps: Any) -> list[dict[str, Any]]:
    """Normaliza passos preservando ids existentes e gerando ids ausentes."""
    if not isinstance(raw_steps, list):
        raise WorkflowValidationError(
            [_issue("steps deve ser uma lista", field="steps")]
        )
    normalized: list[dict[str, Any]] = []
    for item in raw_steps:
        if not isinstance(item, dict):
            raise WorkflowValidationError(
                [_issue("cada passo deve ser um objeto", field="steps")]
            )
        data = dict(item)
        step_id = str(data.get("id") or "").strip()
        if not step_id:
            step_id = f"step-{uuid.uuid4().hex[:10]}"
        depends = data.get("depends_on") or []
        if not isinstance(depends, list):
            depends = [depends]
        raw_position = data.get("position")
        position = _sanitize_position(raw_position)
        if raw_position is not None and position is None:
            raise WorkflowValidationError(
                [
                    _issue(
                        "position deve conter x/y numéricos finitos",
                        step_id=step_id,
                        field="position",
                    )
                ]
            )
        args = data.get("args")
        if args is None:
            args = {}
        try:
            max_retries = int(data.get("max_retries", 0) or 0)
        except (TypeError, ValueError):
            max_retries = data.get("max_retries", 0)
        try:
            timeout = int(data.get("timeout", 60) or 60)
        except (TypeError, ValueError):
            timeout = data.get("timeout", 60)
        normalized.append(
            {
                "id": step_id,
                "name": str(data.get("name") or "").strip(),
                "step_type": str(data.get("step_type") or "tool").strip(),
                "tool_name": str(data.get("tool_name") or "").strip(),
                "args": args,
                "depends_on": [str(dep) for dep in depends],
                "condition": str(data.get("condition") or ""),
                "max_retries": max_retries,
                "timeout": timeout,
                "position": position,
            }
        )
    return normalized


def validate_steps(steps: Any) -> dict[str, Any]:
    """Valida estrutura, campos e DAG; retorna erros/avisos estruturados."""
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    if not isinstance(steps, list) or not steps:
        return {
            "valid": False,
            "errors": [_issue("workflow deve ter ao menos um passo", field="steps")],
            "warnings": warnings,
        }
    if len(steps) > MAX_WORKFLOW_STEPS:
        errors.append(
            _issue(
                f"workflow excede o limite de {MAX_WORKFLOW_STEPS} passos",
                field="steps",
            )
        )

    ids: set[str] = set()
    names: set[str] = set()
    valid_steps: list[dict[str, Any]] = []
    for index, raw in enumerate(steps):
        if not isinstance(raw, dict):
            errors.append(
                _issue("passo deve ser um objeto", field=f"steps[{index}]")
            )
            continue
        step_id = str(raw.get("id") or "").strip()
        label = step_id or f"steps[{index}]"
        if not step_id:
            errors.append(
                _issue("id do passo é obrigatório", step_id="", field=f"steps[{index}].id")
            )
        elif not STEP_ID_RE.match(step_id):
            errors.append(
                _issue(
                    "id deve ter 1-64 caracteres [A-Za-z0-9_-]",
                    step_id=step_id,
                    field="id",
                )
            )
        elif step_id in ids:
            errors.append(
                _issue("id duplicado", step_id=step_id, field="id")
            )
        else:
            ids.add(step_id)

        name = str(raw.get("name") or "").strip()
        if not name:
            errors.append(
                _issue("nome do passo é obrigatório", step_id=step_id, field="name")
            )
        elif len(name) > 120:
            errors.append(
                _issue("nome excede 120 caracteres", step_id=step_id, field="name")
            )
        elif name in names:
            errors.append(
                _issue("nome de passo duplicado", step_id=step_id, field="name")
            )
        else:
            names.add(name)

        step_type = str(raw.get("step_type") or "").strip()
        if step_type not in SUPPORTED_STEP_TYPES:
            errors.append(
                _issue(
                    f"tipo não suportado: {step_type or '(vazio)'}; "
                    f"use {', '.join(SUPPORTED_STEP_TYPES)}",
                    step_id=step_id,
                    field="step_type",
                )
            )

        args = raw.get("args")
        if args is None:
            args = {}
        if not isinstance(args, dict):
            errors.append(
                _issue("args deve ser um objeto JSON", step_id=step_id, field="args")
            )
        else:
            try:
                json.dumps(args, ensure_ascii=False)
            except (TypeError, ValueError):
                errors.append(
                    _issue(
                        "args contém valores não serializáveis em JSON",
                        step_id=step_id,
                        field="args",
                    )
                )

        tool_name = str(raw.get("tool_name") or "").strip()
        if step_type == "tool":
            if not tool_name:
                errors.append(
                    _issue(
                        "tool_name é obrigatório para passo de ferramenta",
                        step_id=step_id,
                        field="tool_name",
                    )
                )
            elif not TOOL_NAME_RE.match(tool_name):
                errors.append(
                    _issue(
                        "tool_name inválido",
                        step_id=step_id,
                        field="tool_name",
                    )
                )
        elif step_type == "agent":
            objective = args.get("objective") if isinstance(args, dict) else None
            if not isinstance(objective, str) or not objective.strip():
                errors.append(
                    _issue(
                        "args.objective é obrigatório para passo de agente",
                        step_id=step_id,
                        field="args.objective",
                    )
                )
        elif step_type == "ai_complete":
            prompt = args.get("prompt") if isinstance(args, dict) else None
            if not isinstance(prompt, str) or not prompt.strip():
                errors.append(
                    _issue(
                        "args.prompt é obrigatório para passo de IA",
                        step_id=step_id,
                        field="args.prompt",
                    )
                )

        depends_on = raw.get("depends_on")
        if depends_on is None:
            depends_on = []
        if not isinstance(depends_on, list):
            errors.append(
                _issue(
                    "depends_on deve ser uma lista",
                    step_id=step_id,
                    field="depends_on",
                )
            )
            depends_on = []
        if len(set(str(d) for d in depends_on)) != len(depends_on):
            errors.append(
                _issue(
                    "dependências duplicadas",
                    step_id=step_id,
                    field="depends_on",
                )
            )

        attempts = raw.get("max_retries", 0)
        if not isinstance(attempts, int) or isinstance(attempts, bool) or not (
            0 <= attempts <= 5
        ):
            errors.append(
                _issue(
                    "max_retries deve ser inteiro entre 0 e 5",
                    step_id=step_id,
                    field="max_retries",
                )
            )
        timeout = raw.get("timeout", 60)
        if not isinstance(timeout, int) or isinstance(timeout, bool) or not (
            1 <= timeout <= 3600
        ):
            errors.append(
                _issue(
                    "timeout deve ser inteiro entre 1 e 3600",
                    step_id=step_id,
                    field="timeout",
                )
            )
        position = raw.get("position")
        if position is not None and _sanitize_position(position) is None:
            errors.append(
                _issue(
                    "position deve conter x/y numéricos finitos",
                    step_id=step_id,
                    field="position",
                )
            )
        if step_type == "tool" and "condition" in raw and raw.get("condition"):
            warnings.append(
                _issue(
                    "condition ainda não é avaliada pelo executor",
                    step_id=step_id,
                    field="condition",
                    severity="warning",
                )
            )
        valid_steps.append(
            {
                "id": step_id,
                "step_type": step_type,
                "depends_on": [str(d) for d in depends_on],
                "label": label,
            }
        )

    # Referências e ciclos (Kahn)
    known_ids = {item["id"] for item in valid_steps if item["id"]}
    indegree: dict[str, int] = {sid: 0 for sid in known_ids}
    adjacency: dict[str, list[str]] = {sid: [] for sid in known_ids}
    for item in valid_steps:
        step_id = item["id"]
        for dep in item["depends_on"]:
            if dep == step_id:
                errors.append(
                    _issue(
                        "passo não pode depender de si mesmo",
                        step_id=step_id,
                        field="depends_on",
                    )
                )
                continue
            if dep not in known_ids:
                errors.append(
                    _issue(
                        f"dependência desconhecida: {dep}",
                        step_id=step_id,
                        field="depends_on",
                    )
                )
                continue
            if step_id in known_ids:
                adjacency[dep].append(step_id)
                indegree[step_id] += 1

    queue = sorted(sid for sid, degree in indegree.items() if degree == 0)
    visited: list[str] = []
    while queue:
        current = queue.pop(0)
        visited.append(current)
        for nxt in sorted(set(adjacency.get(current, []))):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
                queue.sort()
    remaining = sorted(known_ids - set(visited))
    if remaining:
        errors.append(
            _issue(
                "ciclo detectado envolvendo: " + ", ".join(remaining),
                step_id=remaining[0],
                field="depends_on",
            )
        )

    return {"valid": not errors, "errors": errors, "warnings": warnings}


class WorkflowService:
    def __init__(
        self,
        repository: WorkflowRepository,
        run_repository: WorkflowRunRepository,
        executor: Any,
        event_bus: EventBus | None = None,
    ) -> None:
        self._repository = repository
        self._run_repository = run_repository
        self._executor = executor
        self._event_bus = event_bus

    @property
    def repository(self) -> WorkflowRepository:
        return self._repository

    @property
    def run_repository(self) -> WorkflowRunRepository:
        return self._run_repository

    def _publish(self, name: str, data: dict[str, Any]) -> None:
        if self._event_bus is None:
            return
        try:
            self._event_bus.publish(Event(name=name, data=data))
        except Exception:
            logger.debug("Evento %s falhou", name, exc_info=True)

    # ------------------------------------------------------------------
    # Serialização
    # ------------------------------------------------------------------
    @staticmethod
    def serialize_workflow(record: dict[str, Any]) -> dict[str, Any]:
        definition = record.get("definition") or {}
        steps = definition.get("steps") if isinstance(definition, dict) else []
        return {
            "id": record["id"],
            "username": record["username"],
            "name": record["name"],
            "description": record.get("description", "") or "",
            "steps": list(steps or []),
            "version": int(record.get("version", 1) or 1),
            "created_at": record.get("created_at", ""),
            "updated_at": record.get("updated_at", ""),
        }

    @staticmethod
    def serialize_run(record: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": record["id"],
            "workflow_id": record["workflow_id"],
            "username": record["username"],
            "status": record.get("status", "running"),
            "started_at": record.get("started_at", ""),
            "finished_at": record.get("finished_at", "") or "",
            "duration_ms": float(record.get("duration_ms", 0.0) or 0.0),
            "steps": list(record.get("steps") or []),
            "context": dict(record.get("context") or {}),
            "error": record.get("error", "") or "",
        }

    # ------------------------------------------------------------------
    # CRUD
    # ------------------------------------------------------------------
    def get_record(self, workflow_id: str) -> dict[str, Any]:
        record = self._repository.get(workflow_id)
        if record is None:
            raise WorkflowNotFoundError(f"Workflow {workflow_id!r} não encontrado")
        return record

    def get_workflow(self, workflow_id: str) -> dict[str, Any]:
        return self.serialize_workflow(self.get_record(workflow_id))

    def list_workflows(self, username: str, include_all: bool = False) -> list[dict[str, Any]]:
        records = (
            self._repository.list_all()
            if include_all
            else self._repository.list_for_user(username)
        )
        return [self.serialize_workflow(record) for record in records]

    def validate_definition(
        self,
        *,
        name: str,
        description: str,
        steps: Any,
    ) -> dict[str, Any]:
        errors: list[dict[str, Any]] = []
        warnings: list[dict[str, Any]] = []
        clean_name = str(name or "").strip()
        if not clean_name:
            errors.append(_issue("nome do workflow é obrigatório", field="name"))
        elif len(clean_name) > 120:
            errors.append(_issue("nome excede 120 caracteres", field="name"))
        if len(str(description or "")) > 2000:
            errors.append(_issue("descrição excede 2000 caracteres", field="description"))
        # Preenche padrões de passos ainda não normalizados para validar
        # definições diretas da API/serviço sem exigir todos os campos.
        prepared = steps
        if isinstance(steps, list):
            prepared = []
            for item in steps:
                if isinstance(item, dict):
                    data = dict(item)
                    data.setdefault("name", "")
                    data.setdefault("step_type", "tool")
                    data.setdefault("tool_name", "")
                    data.setdefault("args", {})
                    data.setdefault("depends_on", [])
                    data.setdefault("condition", "")
                    data.setdefault("max_retries", 0)
                    data.setdefault("timeout", 60)
                    prepared.append(data)
                else:
                    prepared.append(item)
        result = validate_steps(prepared)
        errors.extend(result["errors"])
        warnings.extend(result["warnings"])
        return {"valid": not errors, "errors": errors, "warnings": warnings}

    def _prepare_steps(self, steps: Any) -> list[dict[str, Any]]:
        normalized = normalize_steps(steps)
        validation = validate_steps(normalized)
        if not validation["valid"]:
            raise WorkflowValidationError(validation["errors"])
        return normalized

    def create_workflow(
        self,
        username: str,
        *,
        name: str,
        description: str = "",
        steps: Any,
    ) -> dict[str, Any]:
        validation = self.validate_definition(
            name=name, description=description, steps=steps
        )
        if not validation["valid"]:
            raise WorkflowValidationError(validation["errors"])
        normalized = normalize_steps(steps)
        timestamp = _now()
        workflow_id = str(uuid.uuid4())
        record = self._repository.create(
            {
                "id": workflow_id,
                "username": username,
                "name": name.strip(),
                "description": (description or "").strip(),
                "definition_json": json.dumps(
                    {"steps": normalized}, ensure_ascii=False
                ),
                "version": 1,
                "created_at": timestamp,
                "updated_at": timestamp,
            }
        )
        self._publish(
            Events.WORKFLOW_CREATED,
            {"workflow_id": workflow_id, "username": username, "name": record["name"]},
        )
        return self.serialize_workflow(record)

    def update_workflow(
        self,
        workflow_id: str,
        *,
        name: str,
        description: str = "",
        steps: Any,
    ) -> dict[str, Any]:
        existing = self.get_record(workflow_id)
        validation = self.validate_definition(
            name=name, description=description, steps=steps
        )
        if not validation["valid"]:
            raise WorkflowValidationError(validation["errors"])
        normalized = normalize_steps(steps)
        timestamp = _now()
        updated = self._repository.update(
            workflow_id,
            {
                "name": name.strip(),
                "description": (description or "").strip(),
                "definition_json": json.dumps(
                    {"steps": normalized}, ensure_ascii=False
                ),
                "version": int(existing.get("version", 1) or 1) + 1,
                "updated_at": timestamp,
            },
        )
        assert updated is not None
        self._publish(
            Events.WORKFLOW_UPDATED,
            {
                "workflow_id": workflow_id,
                "username": updated["username"],
                "version": updated["version"],
            },
        )
        return self.serialize_workflow(updated)

    def delete_workflow(self, workflow_id: str) -> None:
        existing = self.get_record(workflow_id)
        self._repository.delete(workflow_id)
        self._publish(
            Events.WORKFLOW_DELETED,
            {"workflow_id": workflow_id, "username": existing["username"]},
        )

    def list_runs(self, workflow_id: str, limit: int = 50) -> list[dict[str, Any]]:
        return [
            self.serialize_run(record)
            for record in self._run_repository.list_for_workflow(workflow_id, limit)
        ]

    # ------------------------------------------------------------------
    # Execução
    # ------------------------------------------------------------------
    @staticmethod
    def build_workflow_model(
        record: dict[str, Any], run_id: str
    ) -> Workflow:
        definition = record.get("definition") or {}
        raw_steps = definition.get("steps") or []
        steps: list[WorkflowStep] = []
        for raw in raw_steps:
            steps.append(
                WorkflowStep(
                    id=raw["id"],
                    name=raw.get("name", ""),
                    step_type=StepType(raw.get("step_type", "tool")),
                    tool_name=raw.get("tool_name", ""),
                    args=dict(raw.get("args") or {}),
                    depends_on=list(raw.get("depends_on") or []),
                    condition=raw.get("condition", "") or "",
                    max_retries=int(raw.get("max_retries", 0) or 0),
                    timeout=int(raw.get("timeout", 60) or 60),
                    status=WorkflowStatus.PENDING,
                    position=dict(raw["position"])
                    if isinstance(raw.get("position"), dict)
                    else None,
                )
            )
        return Workflow(
            id=record["id"],
            name=record["name"],
            description=record.get("description", "") or "",
            steps=steps,
            username=record["username"],
            status=WorkflowStatus.PENDING,
            context={},
            run_id=run_id,
        )

    def run_workflow(
        self,
        workflow_id: str,
        *,
        run_id: str | None = None,
        executor: Any | None = None,
    ) -> dict[str, Any]:
        record = self.get_record(workflow_id)
        run_identifier = run_id or str(uuid.uuid4())
        started_at = _now()
        started_monotonic = time.monotonic()
        self._run_repository.create(
            {
                "id": run_identifier,
                "workflow_id": workflow_id,
                "username": record["username"],
                "status": "running",
                "started_at": started_at,
                "steps_json": "[]",
                "context_json": "{}",
            }
        )
        self._publish(
            Events.WORKFLOW_RUN_STARTED,
            {
                "workflow_id": workflow_id,
                "run_id": run_identifier,
                "username": record["username"],
            },
        )
        self._publish(
            Events.WORKFLOW_STARTED,
            {
                "workflow_id": workflow_id,
                "run_id": run_identifier,
                "username": record["username"],
            },
        )

        workflow: Workflow | None = None
        status = "failed"
        error = ""
        steps_payload: list[dict[str, Any]] = []
        context_payload: dict[str, Any] = {}
        try:
            workflow = self.build_workflow_model(record, run_identifier)
            active_executor = executor if executor is not None else self._executor
            if active_executor is None:
                raise WorkflowError("Executor de workflow indisponível")
            workflow = active_executor.execute(workflow)
            status = workflow.status.value
            steps_payload = [
                {
                    "id": step.id,
                    "name": step.name,
                    "step_type": step.step_type.value,
                    "tool_name": step.tool_name,
                    "status": step.status.value,
                    "result": step.result,
                    "error": step.error,
                }
                for step in workflow.steps
            ]
            context_payload = dict(workflow.context)
            errors = [step.error for step in workflow.steps if step.error]
            error = "; ".join(errors)[:2000]
        except Exception as exc:
            logger.exception("Falha ao executar workflow %s", workflow_id)
            status = "failed"
            error = str(exc)[:2000]
            if workflow is not None:
                steps_payload = [
                    {
                        "id": step.id,
                        "name": step.name,
                        "step_type": step.step_type.value,
                        "tool_name": step.tool_name,
                        "status": step.status.value,
                        "result": step.result,
                        "error": step.error,
                    }
                    for step in workflow.steps
                ]
                context_payload = dict(workflow.context)

        duration_ms = (time.monotonic() - started_monotonic) * 1000.0
        finished_at = _now()
        updated_run = self._run_repository.update(
            run_identifier,
            {
                "status": status,
                "finished_at": finished_at,
                "duration_ms": duration_ms,
                "steps_json": json.dumps(steps_payload, ensure_ascii=False, default=str),
                "context_json": json.dumps(
                    context_payload, ensure_ascii=False, default=str
                ),
                "error": error,
            },
        )
        assert updated_run is not None
        self._publish(
            Events.WORKFLOW_RUN_FINISHED,
            {
                "workflow_id": workflow_id,
                "run_id": run_identifier,
                "username": record["username"],
                "status": status,
                "duration_ms": duration_ms,
                "error": error,
            },
        )
        self._publish(
            Events.WORKFLOW_COMPLETED if status == "completed" else Events.WORKFLOW_FAILED,
            {
                "workflow_id": workflow_id,
                "run_id": run_identifier,
                "username": record["username"],
                "status": status,
                "error": error,
            },
        )
        return self.serialize_run(updated_run)
