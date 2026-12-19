from __future__ import annotations

import logging
from typing import Any, Iterable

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

    def subset(self, names: Iterable[str]) -> "ToolRegistry":
        """Cria uma visão restrita com as ferramentas existentes em ``names``."""
        scoped = ToolRegistry()
        for name in sorted(set(names)):
            tool = self._tools.get(name)
            if tool is not None:
                scoped._tools[name] = tool
        return scoped

    def matching(self, patterns: Iterable[str]) -> "ToolRegistry":
        """Cria uma visão restrita por nomes exatos e prefixos ``padrao*``.

        Padrões são a forma de conceder um conjunto mínimo por papel
        especializado; a visão resultante não expõe nenhuma outra ferramenta,
        e o ``Executor`` continua aplicando permissões/aprovação/timeout.
        """
        selected: set[str] = set()
        for raw_pattern in patterns:
            pattern = str(raw_pattern).strip()
            if not pattern:
                continue
            if pattern.endswith("*"):
                prefix = pattern[:-1]
                selected.update(
                    name for name in self._tools if name.startswith(prefix)
                )
            elif pattern in self._tools:
                selected.add(pattern)
        return self.subset(selected)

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
