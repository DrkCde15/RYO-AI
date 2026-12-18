"""Compatibilidade do nome histórico ``Agent``.

A implementação oficial vive em ``core.agent.runtime.AgentRuntime``. Esta
classe é um alias fino, mantido para não quebrar imports existentes
(``from core.agent.agent import Agent``).
"""

from __future__ import annotations

from core.agent.runtime import AgentRuntime, AgentState


class Agent(AgentRuntime):
    """Nome histórico do ``AgentRuntime`` (mesma implementação, sem duplicação)."""


__all__ = ["Agent", "AgentRuntime", "AgentState"]
