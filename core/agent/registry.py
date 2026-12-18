from __future__ import annotations

import logging
from typing import Any

from core.agent.errors import ToolNotFoundError
from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec

logger = logging.getLogger(__name__)


class ToolRegistry:
    """Fonte única de ferramentas do Agent Runtime."""

    def __init__(self) -> None:
        self._tools: dict[str, BaseTool] = {}

    def register(self, tool: BaseTool) -> None:
        name = tool.spec.name
        if name in self._tools:
            logger.warning("Sobrescrevendo ferramenta ja registrada: %s", name)
        self._tools[name] = tool

    def register_many(self, *tools: BaseTool) -> None:
        for t in tools:
            self.register(t)

    def unregister(self, name: str) -> bool:
        return self._tools.pop(name, None) is not None

    def get(self, name: str) -> BaseTool:
        tool = self._tools.get(name)
        if not tool:
            raise ToolNotFoundError(f"Unknown tool: {name}")
        return tool

    def get_spec(self, name: str) -> ToolSpec:
        return self.get(name).spec

    def has(self, name: str) -> bool:
        return name in self._tools

    def list_tools(self) -> list[str]:
        return sorted(self._tools.keys())

    def list_specs(self) -> list[dict[str, Any]]:
        return [t.prompt_description() for t in self._tools.values()]

    def execute(self, name: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        """Execução direta (baixo nível).

        Preferir ``Executor.execute_step`` em fluxos reais: ele aplica
        validação, permissões, aprovação, timeout e auditoria.
        """
        tool = self.get(name)
        return tool.execute(args, ctx)

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: object) -> bool:
        return name in self._tools
