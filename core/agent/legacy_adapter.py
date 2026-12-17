"""Ponte entre as ferramentas legadas (``tools.py``) e o agente do core.

As ferramentas de negocio ainda vivem em ``tools.py``. Este adaptador as
expõe como ``BaseTool`` para o ``ToolRegistry`` do core sem duplicar
handlers, validacoes ou mensagens de confirmacao.
"""

from __future__ import annotations

from typing import Any

from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec


class LegacyToolAdapter(BaseTool):
    """Envolve uma ``ToolDefinition`` legada como uma ferramenta do core."""

    def __init__(self, definition: Any) -> None:
        self._definition = definition
        self.spec = ToolSpec(
            name=definition.name,
            description=definition.description,
            parameters=dict(definition.parameters),
            # A confirmacao ja e feita por tools.execute_tool(). Marcar True
            # aqui provocaria um segundo prompt — e, com o confirm callback
            # padrao do Executor, autorizaria a acao sem perguntar.
            requires_confirmation=False,
        )

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        from tools import ToolContext as LegacyToolContext
        from tools import execute_tool

        legacy_ctx = LegacyToolContext(
            username=ctx.username,
            token=ctx.token,
            session_id=ctx.session_id,
            status=ctx.extra.get("status"),
        )
        observation, status = execute_tool(
            self._definition.name, args or {}, legacy_ctx
        )
        return ToolResult(observation=str(observation), status=status)


def register_legacy_tools(registry: Any) -> int:
    """Registra todas as ferramentas legadas no registry informado.

    Retorna o numero de ferramentas registradas. O import de ``tools`` e
    tardio para que ``init_core()`` nao exija as bibliotecas de desktop/Windows
    apenas para montar o container.
    """
    from tools import TOOLS

    for definition in TOOLS.values():
        registry.register(LegacyToolAdapter(definition))
    return len(TOOLS)
