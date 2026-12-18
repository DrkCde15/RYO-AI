"""Contratos workers/v1: modelos Pydantic + validação por JSON Schema.

Os JSON Schemas em ``contracts/workers/v1/*.schema.json`` são a fonte de
verdade; os modelos Pydantic e os tipos Go em ``workers/go/contracts`` devem
permanecer alinhados (validado em testes de paridade).
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION = "v1"
SCHEMA_NAMES: tuple[str, ...] = ("job", "result", "heartbeat", "cancellation")
SCHEMA_DIR = Path(__file__).resolve().parents[2] / "contracts" / "workers" / "v1"

TRACEPARENT_PATTERN = r"^[0-9a-f]{2}-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}$"
JOB_TYPE_PATTERN = r"^[a-z][a-z0-9_.-]*$"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class WorkerJob(_StrictModel):
    schema_version: Literal["v1"]
    job_id: str = Field(min_length=1, max_length=128)
    type: str = Field(min_length=1, max_length=128, pattern=JOB_TYPE_PATTERN)
    attempt: int = Field(ge=1, le=1000)
    timeout_seconds: float = Field(gt=0, le=86400)
    created_at: AwareDatetime
    idempotency_key: str = Field(min_length=1, max_length=256)
    payload: dict[str, Any]
    priority: int | None = Field(default=None, ge=0, le=100)
    traceparent: str | None = Field(default=None, pattern=TRACEPARENT_PATTERN)
    metadata: dict[str, str] = Field(default_factory=dict)

    @property
    def effective_priority(self) -> int:
        """Prioridade efetiva: default 50 quando ausente."""
        return 50 if self.priority is None else self.priority


class WorkerResultError(_StrictModel):
    code: str = Field(min_length=1, max_length=128)
    message: str = Field(min_length=1, max_length=2000)
    details: dict[str, Any] | None = None


class WorkerResult(_StrictModel):
    schema_version: Literal["v1"]
    job_id: str = Field(min_length=1, max_length=128)
    status: Literal["succeeded", "failed", "cancelled"]
    attempt: int = Field(ge=1, le=1000)
    started_at: AwareDatetime
    finished_at: AwareDatetime
    duration_ms: float = Field(ge=0)
    output: dict[str, Any] | None = None
    error: WorkerResultError | None = None
    retryable: bool = False
    worker_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate_consistency(self) -> "WorkerResult":
        if self.finished_at < self.started_at:
            raise ValueError("finished_at não pode ser anterior a started_at")
        if self.status == "succeeded" and self.output is None:
            raise ValueError("output é obrigatório quando status=succeeded")
        if self.status == "failed" and self.error is None:
            raise ValueError("error é obrigatório quando status=failed")
        return self


class WorkerHeartbeat(_StrictModel):
    schema_version: Literal["v1"]
    worker_id: str = Field(min_length=1, max_length=128)
    sent_at: AwareDatetime
    status: Literal["idle", "busy", "draining"]
    active_jobs: int = Field(ge=0, le=1000)
    current_job_ids: list[str] = Field(default_factory=list)

    @field_validator("current_job_ids")
    @classmethod
    def _validate_job_ids(cls, value: list[str]) -> list[str]:
        if len(value) > 1000:
            raise ValueError("current_job_ids excede 1000 itens")
        if len(set(value)) != len(value):
            raise ValueError("current_job_ids contém duplicados")
        for item in value:
            if not 1 <= len(item) <= 128:
                raise ValueError("current_job_ids: tamanho de item inválido")
        return value

    @model_validator(mode="after")
    def _validate_status(self) -> "WorkerHeartbeat":
        if self.status == "idle":
            if self.active_jobs != 0:
                raise ValueError("status=idle exige active_jobs=0")
            if self.current_job_ids:
                raise ValueError("status=idle não pode ter current_job_ids")
        elif self.status == "busy" and self.active_jobs < 1:
            raise ValueError("status=busy exige active_jobs>=1")
        return self


class WorkerCancellation(_StrictModel):
    schema_version: Literal["v1"]
    job_id: str = Field(min_length=1, max_length=128)
    requested_at: AwareDatetime
    reason: str = Field(min_length=1, max_length=500)
    requested_by: str | None = Field(default=None, min_length=1, max_length=128)
    grace_period_seconds: float | None = Field(default=None, ge=0, le=300)
    note: str = Field(default="", max_length=1000)


def load_schema(name: str) -> dict[str, Any]:
    """Carrega um JSON Schema de workers/v1 por nome lógico."""
    if name not in SCHEMA_NAMES:
        raise ValueError(f"schema de worker desconhecido: {name!r}")
    path = SCHEMA_DIR / f"{name}.schema.json"
    return __import__("json").loads(path.read_text(encoding="utf-8"))


def _build_format_checker():
    from jsonschema import FormatChecker

    checker = FormatChecker()

    @checker.checks("date-time")
    def _is_datetime(value: object) -> bool:
        if not isinstance(value, str):
            return True
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return False
        return parsed.tzinfo is not None

    return checker


def validate_payload(instance: Any, schema_name: str) -> None:
    """Valida ``instance`` contra o JSON Schema workers/v1 indicado.

    Importa ``jsonschema`` apenas quando chamado para manter o custo de import
    baixo em quem usa apenas os modelos Pydantic.
    """
    from jsonschema import Draft202012Validator

    validator = Draft202012Validator(
        load_schema(schema_name),
        format_checker=_build_format_checker(),
    )
    validator.validate(instance)


__all__ = [
    "JOB_TYPE_PATTERN",
    "SCHEMA_DIR",
    "SCHEMA_NAMES",
    "SCHEMA_VERSION",
    "TRACEPARENT_PATTERN",
    "WorkerCancellation",
    "WorkerHeartbeat",
    "WorkerJob",
    "WorkerResult",
    "WorkerResultError",
    "load_schema",
    "validate_payload",
]
