from __future__ import annotations

import logging
from typing import Any

from core.agent.registry import ToolRegistry
from core.agent.tool import ToolContext, ToolResult

logger = logging.getLogger(__name__)

OBSERVATION_TEMPLATE = "{step_index}. {tool_name} [{status}]: {observation}"


def format_observation(step_index: int, tool_name: str, status: str, observation: str) -> str:
    return OBSERVATION_TEMPLATE.format(
        step_index=step_index,
        tool_name=tool_name,
        status=status,
        observation=observation,
    )


class Executor:
    def __init__(self, registry: ToolRegistry, confirm_callback=None) -> None:
        self._registry = registry
        self._confirm_callback = confirm_callback or self._default_confirm

    @staticmethod
    def _default_confirm(tool_name: str, args: dict[str, Any]) -> bool:
        return True

    def execute_step(self, tool_name: str, args: dict[str, Any],
                     ctx: ToolContext) -> ToolResult:
        tool = self._registry.get(tool_name)

        if tool.spec.requires_confirmation:
            if not self._confirm_callback(tool_name, args):
                return ToolResult(
                    observation=f"Execucao de {tool_name} cancelada pelo usuario.",
                    status="cancelled",
                )

        try:
            result = tool.execute(args, ctx)
            return result
        except Exception as e:
            logger.error("Tool %s failed: %s", tool_name, e)
            return ToolResult(
                observation=f"Erro ao executar {tool_name}: {e}",
                status="error",
            )
