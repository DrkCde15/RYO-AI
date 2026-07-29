"""Agent Orchestrator — managed agent execution for RYO.

Layers:
  tool.py         — BaseTool ABC, ToolContext, ToolResult, ToolSpec
  registry.py     — ToolRegistry (single source of truth for tool definitions)
  planner.py      — Planner (prompt templates, JSON parsing, plan validation)
  executor.py     — Executor (step dispatch, confirmation, observation formatting)
  agent.py        — Agent state machine (idle → planning → executing → completed/failed)
  orchestrator.py — AgentOrchestratorModule with lifecycle, events, persistence
"""

from core.agent.agent import Agent, AgentState
from core.agent.executor import Executor
from core.agent.orchestrator import AgentOrchestratorModule
from core.agent.planner import MAX_STEPS, build_planner_prompt, parse_plan, validate_plan
from core.agent.registry import ToolRegistry
from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec

__all__ = [
    "Agent",
    "AgentOrchestratorModule",
    "AgentState",
    "BaseTool",
    "Executor",
    "MAX_STEPS",
    "ToolContext",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "build_planner_prompt",
    "parse_plan",
    "validate_plan",
]
