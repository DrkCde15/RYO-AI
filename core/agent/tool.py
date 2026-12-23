"""Contratos do Agent Runtime.

Este módulo concentra os tipos compartilhados entre planner, executor,
registry e adapter legado. A partir da Fase 1 ele também carrega metadados de
segurança (risco, permissões, timeout e idempotência), que são aplicados pelo
``Executor``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Callable


class RiskLevel(str, Enum):
    """Nível de risco de uma ferramenta.

    HIGH e CRITICAL exigem aprovação explícita mesmo que a ferramenta não
    declare ``requires_confirmation=True``.
    """

    SAFE = "safe"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"

    @property
    def requires_approval(self) -> bool:
        return self in (RiskLevel.HIGH, RiskLevel.CRITICAL)


class ToolExecutionState(str, Enum):
    """Estados formais de uma execução de ferramenta."""

    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXECUTING = "executing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass
class ToolContext:
    """Contexto de execução de uma ferramenta.

    Campos novos são opcionais para preservar compatibilidade com chamadas
    existentes (``ToolContext(username="x")``).
    """

    username: str
    token: str | None = None
    session_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    run_id: str = ""
    task_id: str = ""
    permissions: frozenset[str] | None = None
    approval_callback: Callable[[str, dict[str, Any]], bool] | None = None
    cancel_event: Any = None
    approved_tools: set[str] = field(default_factory=set)
    """Caminhos absolutos de anexos do próprio usuário, pré-autorizados
    somente para leitura pela ferramenta ``analyze_file``. Qualquer outro
    caminho continua exigindo aprovação explícita."""
    approved_paths: frozenset[str] = field(default_factory=frozenset)

    def has_permission(self, permission: str) -> bool:
        if self.permissions is None:
            return False
        return permission in self.permissions or "*" in self.permissions

    def is_cancelled(self) -> bool:
        event = self.cancel_event
        return bool(event is not None and getattr(event, "is_set", lambda: False)())


@dataclass
class ToolResult:
    observation: str
    status: str = "success"
    data: dict[str, Any] | None = None

    # Campos de observabilidade/segurança. Mantidos com default para não
    # quebrar ferramentas e testes que instanciam ToolResult apenas com
    # observation/status.
    state: ToolExecutionState = ToolExecutionState.COMPLETED
    error: str | None = None
    duration_ms: float = 0.0
    execution_id: str = ""


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, str]
    requires_confirmation: bool = False

    risk: RiskLevel = RiskLevel.SAFE
    input_schema: dict[str, Any] | None = None
    required_parameters: tuple[str, ...] = ()
    permissions: tuple[str, ...] = ()
    timeout_seconds: float = 30.0
    idempotent: bool = False

    @property
    def requires_approval(self) -> bool:
        return self.requires_confirmation or self.risk.requires_approval


class BaseTool(ABC):
    spec: ToolSpec

    @abstractmethod
    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        ...

    @property
    def name(self) -> str:
        return self.spec.name

    def prompt_description(self) -> dict[str, Any]:
        return {
            "name": self.spec.name,
            "description": self.spec.description,
            "parameters": self.spec.parameters,
            "requires_confirmation": self.spec.requires_confirmation,
            "risk": self.spec.risk.value,
            "permissions": list(self.spec.permissions),
        }
