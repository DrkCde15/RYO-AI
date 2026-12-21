"""Ponte transitória entre as ferramentas legadas (``tools.py``) e o core.

O adapter existe apenas durante a migração. Regras da Fase 1:

- metadados de risco/permissão são declarados aqui e aplicados pelo
  ``Executor`` do core;
- a confirmação é responsabilidade do ``Executor``; o adapter marca
  ``preapproved`` no contexto legado somente quando o core já aprovou —
  evitando duplo prompt e evitando que o runtime legado contorne o diálogo
  nativo do desktop;
- ferramentas legadas continuam sendo a implementação real (sem reescrever
  handlers nesta etapa).

Plano de descontinuação: substituir cada entrada de ``tools.TOOLS`` por uma
``BaseTool`` nativa em ``core/agent/tools_nativas.py`` e remover este módulo
quando o registry não depender mais de ``tools.py``.
"""

from __future__ import annotations

from typing import Any

from core.agent.tool import (
    BaseTool,
    RiskLevel,
    ToolContext,
    ToolResult,
    ToolSpec,
)

RISK_BY_TOOL: dict[str, RiskLevel] = {
    "execute_powershell": RiskLevel.CRITICAL,
    "clean_trash": RiskLevel.HIGH,
    "analyze_file": RiskLevel.MEDIUM,
    "analyze_code": RiskLevel.MEDIUM,
    "analyse_code": RiskLevel.MEDIUM,
    "run_code": RiskLevel.HIGH,
    "open_site": RiskLevel.LOW,
    "search_google": RiskLevel.LOW,
    "search_web": RiskLevel.LOW,
    "search_web_in_app": RiskLevel.LOW,
    "play_music": RiskLevel.LOW,
    "open_folder": RiskLevel.LOW,
    "open_app": RiskLevel.MEDIUM,
    "list_files": RiskLevel.LOW,
    "list_apps": RiskLevel.LOW,
    "show_agenda": RiskLevel.SAFE,
    "today_agenda": RiskLevel.SAFE,
    "check_time": RiskLevel.SAFE,
    "check_date": RiskLevel.SAFE,
    "check_ip": RiskLevel.SAFE,
    "analysis_history": RiskLevel.SAFE,
    "list_templates": RiskLevel.SAFE,
    "generate_from_template": RiskLevel.MEDIUM,
    "github_list_repos": RiskLevel.LOW,
    "github_list_commits": RiskLevel.LOW,
    "github_list_pulls": RiskLevel.LOW,
    "github_get_diff": RiskLevel.LOW,
    "gitlab_list_projects": RiskLevel.LOW,
    "gitlab_list_commits": RiskLevel.LOW,
    "gitlab_list_merges": RiskLevel.LOW,
    "analyze_site": RiskLevel.MEDIUM,
}

TIMEOUT_BY_TOOL: dict[str, float] = {
    "execute_powershell": 65.0,
    "run_code": 120.0,
}

# Permissão mínima para qualquer ferramenta legada. O RBAC pode ser estendido
# por ferramenta no futuro sem alterar o Executor.
DEFAULT_PERMISSIONS: tuple[str, ...] = ("tools:use",)

# Ferramentas cujo handler não é idempotente (evita deduplicação indevida).
NON_IDEMPOTENT_TOOLS: frozenset[str] = frozenset({
    "execute_powershell",
    "run_code",
    "clean_trash",
    "generate_from_template",
    "play_music",
    "open_site",
    "open_app",
    "open_folder",
})


class LegacyToolAdapter(BaseTool):
    """Envolve uma ``ToolDefinition`` legada como ``BaseTool`` do core."""

    def __init__(self, definition: Any) -> None:
        self._definition = definition
        requires_confirmation = bool(getattr(definition, "requires_confirmation", False))
        risk = RISK_BY_TOOL.get(definition.name, RiskLevel.LOW)
        if requires_confirmation and not risk.requires_approval:
            risk = RiskLevel.HIGH
        self.spec = ToolSpec(
            name=definition.name,
            description=definition.description,
            parameters=dict(definition.parameters),
            requires_confirmation=requires_confirmation,
            risk=risk,
            permissions=DEFAULT_PERMISSIONS,
            timeout_seconds=TIMEOUT_BY_TOOL.get(definition.name, 30.0),
            idempotent=definition.name not in NON_IDEMPOTENT_TOOLS,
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
        # O core já validou/aprovou (ou negou) antes de chamar execute().
        # A flag evita um segundo prompt no terminal; chamadas diretas ao
        # adapter fora do Executor continuam sujeitas à confirmação legada.
        legacy_ctx.preapproved = self.spec.name in ctx.approved_tools
        observation, status = execute_tool(self._definition.name, args or {}, legacy_ctx)
        return ToolResult(observation=str(observation), status=status)


def register_legacy_tools(registry: Any) -> int:
    """Registra as ferramentas legadas ausentes no registry informado.

    Ferramentas já presentes (por exemplo, fakes de teste ou tools nativas
    registradas previamente) são preservadas e não sobrescritas.
    """
    from tools import TOOLS

    registradas = 0
    for definition in TOOLS.values():
        if hasattr(registry, "has") and registry.has(definition.name):
            continue
        registry.register(LegacyToolAdapter(definition))
        registradas += 1
    return registradas
