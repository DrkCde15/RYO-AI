"""Agent Runtime — runtime único de agentes da RYO.

Layers:
  tool.py         — contratos (BaseTool, ToolSpec, ToolContext, ToolResult)
  errors.py       — exceções específicas
  validation.py   — validação de argumentos (JSON Schema)
  permissions.py  — política RBAC de ferramentas
  cancellation.py — cancelamento cooperativo
  history.py      — histórico persistente de execuções
  state.py        — TaskManager e estados formais
  registry.py     — ToolRegistry (fonte única de ferramentas)
  planner.py      — prompt, parsing e validação de planos
  executor.py     — execução segura (validação/permissão/aprovação/timeout)
  runtime.py      — AgentRuntime (máquina de estados oficial)
  agent.py        — alias compatível ``Agent``
  orchestrator.py — AgentOrchestratorModule (ponto de entrada)
  legacy_adapter.py — adapter transitório de tools.py
"""

from core.agent.agent import Agent
from core.agent.cancellation import CancellationManager, CancellationToken
from core.agent.errors import (
    AgentRuntimeError,
    ToolApprovalRequiredError,
    ToolCancelledError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolTimeoutError,
    ToolValidationError,
)
from core.agent.executor import Executor
from core.agent.history import ExecutionHistory, ExecutionRecord
from core.agent.orchestrator import AgentOrchestratorModule
from core.agent.permissions import PermissionDecision, ToolPermissionPolicy
from core.agent.planner import MAX_STEPS, build_planner_prompt, parse_plan, validate_plan
from core.agent.registry import ToolRegistry
from core.agent.runtime import AgentRuntime, AgentState
from core.agent.state import (
    InvalidTaskTransitionError,
    TaskManager,
    TaskRecord,
    TaskState,
)
from core.agent.tool import (
    BaseTool,
    RiskLevel,
    ToolContext,
    ToolExecutionState,
    ToolResult,
    ToolSpec,
)
from core.agent.validation import schema_from_parameters, validate_tool_args

__all__ = [
    "Agent",
    "AgentRuntime",
    "AgentOrchestratorModule",
    "AgentState",
    "BaseTool",
    "CancellationManager",
    "CancellationToken",
    "ExecutionHistory",
    "ExecutionRecord",
    "Executor",
    "InvalidTaskTransitionError",
    "MAX_STEPS",
    "PermissionDecision",
    "RiskLevel",
    "TaskManager",
    "TaskRecord",
    "TaskState",
    "ToolApprovalRequiredError",
    "ToolCancelledError",
    "ToolContext",
    "ToolExecutionState",
    "ToolNotFoundError",
    "ToolPermissionError",
    "ToolPermissionPolicy",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "ToolTimeoutError",
    "ToolValidationError",
    "AgentRuntimeError",
    "build_planner_prompt",
    "parse_plan",
    "schema_from_parameters",
    "validate_plan",
    "validate_tool_args",
]
