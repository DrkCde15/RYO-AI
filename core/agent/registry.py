from __future__ import annotations

import logging
from typing import Any

from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec

logger = logging.getLogger(__name__)


class ToolNotFoundError(LookupError):
    pass


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        self._tools[tool.name] = tool

    def register_many(self, *tools: BaseTool) -> None:
        for t in tools:
            self.register(t)

    def get(self, name: str) -> BaseTool:
        tool = self._tools.get(name)
        if not tool:
            raise ToolNotFoundError(f"Unknown tool: {name}")
        return tool

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def list_specs(self) -> list[dict[str, Any]]:
        return [t.prompt_description() for t in self._tools.values()]

    def execute(self, name: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        tool = self.get(name)
        return tool.execute(args, ctx)

    def __len__(self) -> int:
        return len(self._tools)
