"""Exceções específicas do Agent Runtime e da camada de ferramentas."""

from __future__ import annotations


class AgentRuntimeError(RuntimeError):
    """Erro base do runtime de agentes."""


class MultiAgentError(AgentRuntimeError):
    """Erro base da camada multiagente (supervisor, memória, checkpoints)."""


class SupervisorPlanError(MultiAgentError):
    """Plano do supervisor ausente, malformado ou inseguro."""


class SchedulerError(MultiAgentError):
    """Dependências inválidas ou configuração inválida do escalonador."""


class UnknownAgentRoleError(MultiAgentError):
    """Papel de agente especializado não registrado."""


class SharedMemoryError(MultiAgentError):
    """Falha de validação ou limite na memória compartilhada."""


class CheckpointError(MultiAgentError):
    """Falha ao salvar/restaurar checkpoints do supervisor."""


class ToolValidationError(AgentRuntimeError):
    """Argumentos inválidos para o schema da ferramenta."""


class ToolPermissionError(AgentRuntimeError):
    """Usuário sem permissão para executar a ferramenta."""


class ToolApprovalRequiredError(AgentRuntimeError):
    """Ferramenta exige aprovação e não havia mecanismo explícito."""


class ToolTimeoutError(AgentRuntimeError):
    """Ferramenta excedeu o tempo máximo de execução."""


class ToolCancelledError(AgentRuntimeError):
    """Execução cancelada antes ou durante a ferramenta."""


class ToolNotFoundError(LookupError):
    """Ferramenta não registrada."""
