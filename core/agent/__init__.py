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
  specialists.py  — especialistas Code/Research/Data/Automation
  parallel.py     — escalonador paralelo controlado por DAG
  shared_memory.py — memória compartilhada isolada por usuário/namespace
  checkpoints.py  — checkpoints persistentes do supervisor
  supervisor.py   — supervisor multiagente
  orchestrator.py — AgentOrchestratorModule (ponto de entrada)
  legacy_adapter.py — adapter transitório de tools.py
"""

from core.agent.agent import Agent
from core.agent.cancellation import CancellationManager, CancellationToken
from core.agent.checkpoints import Checkpoint, CheckpointManager
from core.agent.errors import (
    AgentRuntimeError,
    CheckpointError,
    MultiAgentError,
    SchedulerError,
    SharedMemoryError,
    SupervisorPlanError,
    ToolApprovalRequiredError,
    ToolCancelledError,
    ToolNotFoundError,
    ToolPermissionError,
    ToolTimeoutError,
    ToolValidationError,
    UnknownAgentRoleError,
)
from core.agent.executor import Executor
from core.agent.history import ExecutionHistory, ExecutionRecord
from core.agent.orchestrator import AgentOrchestratorModule
from core.agent.parallel import (
    DEFAULT_MAX_PARALLEL,
    HARD_MAX_PARALLEL,
    ParallelScheduler,
    ScheduledResult,
    ScheduledTask,
    SchedulerReport,
)
from core.agent.permissions import PermissionDecision, ToolPermissionPolicy
from core.agent.planner import MAX_STEPS, build_planner_prompt, parse_plan, validate_plan
from core.agent.registry import ToolRegistry
from core.agent.runtime import AgentRuntime, AgentState
from core.agent.shared_memory import (
    MAX_ENTRIES_PER_NAMESPACE,
    MAX_KEY_LENGTH,
    MAX_NAMESPACE_LENGTH,
    MAX_VALUE_CHARS,
    MemoryEntry,
    SharedMemoryStore,
    format_shared_context,
    task_namespace,
)
from core.agent.specialists import (
    AgentRole,
    AutomationAgent,
    CodeAgent,
    DataAgent,
    ResearchAgent,
    SpecialistAgent,
    SpecialistOutcome,
    SpecialistRegistry,
    SpecialistSpec,
    build_specialist,
    default_specialists,
    get_default_specialist,
)
from core.agent.state import (
    InvalidTaskTransitionError,
    TaskManager,
    TaskRecord,
    TaskState,
)
from core.agent.supervisor import (
    DEFAULT_MAX_SUBTASKS,
    DEFAULT_SUBTASK_TIMEOUT_SECONDS,
    HARD_MAX_SUBTASKS,
    SubtaskRecord,
    Supervisor,
    SupervisorPlan,
    SupervisorResult,
    SupervisorState,
    build_supervisor_plan_prompt,
    build_supervisor_summary_prompt,
    parse_supervisor_plan,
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
    "AgentRole",
    "AgentState",
    "AutomationAgent",
    "BaseTool",
    "CancellationManager",
    "CancellationToken",
    "Checkpoint",
    "CheckpointError",
    "CheckpointManager",
    "CodeAgent",
    "DataAgent",
    "DEFAULT_MAX_PARALLEL",
    "DEFAULT_MAX_SUBTASKS",
    "DEFAULT_SUBTASK_TIMEOUT_SECONDS",
    "ExecutionHistory",
    "ExecutionRecord",
    "Executor",
    "HARD_MAX_PARALLEL",
    "HARD_MAX_SUBTASKS",
    "InvalidTaskTransitionError",
    "MAX_ENTRIES_PER_NAMESPACE",
    "MAX_KEY_LENGTH",
    "MAX_NAMESPACE_LENGTH",
    "MAX_STEPS",
    "MAX_VALUE_CHARS",
    "MemoryEntry",
    "MultiAgentError",
    "ParallelScheduler",
    "PermissionDecision",
    "ResearchAgent",
    "RiskLevel",
    "ScheduledResult",
    "ScheduledTask",
    "SchedulerError",
    "SchedulerReport",
    "SharedMemoryError",
    "SharedMemoryStore",
    "SpecialistAgent",
    "SpecialistOutcome",
    "SpecialistRegistry",
    "SpecialistSpec",
    "SubtaskRecord",
    "Supervisor",
    "SupervisorPlan",
    "SupervisorPlanError",
    "SupervisorResult",
    "SupervisorState",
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
    "UnknownAgentRoleError",
    "AgentRuntimeError",
    "build_planner_prompt",
    "build_specialist",
    "build_supervisor_plan_prompt",
    "build_supervisor_summary_prompt",
    "default_specialists",
    "format_shared_context",
    "get_default_specialist",
    "parse_plan",
    "parse_supervisor_plan",
    "schema_from_parameters",
    "task_namespace",
    "validate_plan",
    "validate_tool_args",
]
