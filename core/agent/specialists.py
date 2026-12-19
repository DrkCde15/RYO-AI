"""Agentes especializados (Code, Research, Data, Automation).

Cada especialista é um invólucro fino sobre o ``AgentRuntime`` oficial:

- recebe uma visão restrita do ``ToolRegistry`` (mínimo privilégio por papel),
  então ferramentas fora do escopo nem aparecem no plano;
- mantém o mesmo ``Executor`` seguro (validação, RBAC, aprovação obrigatória,
  timeout, cancelamento, histórico persistente);
- injeta instruções específicas do papel nos prompts de planejamento/resumo.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable

from core.agent.cancellation import CancellationManager
from core.agent.errors import UnknownAgentRoleError
from core.agent.history import ExecutionHistory
from core.agent.permissions import ToolPermissionPolicy
from core.agent.planner import MAX_STEPS
from core.agent.registry import ToolRegistry
from core.agent.runtime import AgentRuntime
from core.agent.state import TaskManager
from core.agent.tool import ToolContext

CodeAndExecutionPatterns = (
    "analyse_code",
    "analyze_file",
    "analyze_site",
    "analysis_history",
    "list_files",
    "run_code",
    "execute_powershell",
    "github_*",
    "gitlab_*",
    "code_*",
    "repo_*",
)

ResearchPatterns = (
    "search_google",
    "search_web",
    "search_web_in_app",
    "open_site",
    "analyze_site",
    "analyze_file",
    "list_files",
    "github_*",
    "gitlab_*",
    "research_*",
    "search_*",
    "web_*",
    "browse_*",
)

DataPatterns = (
    "run_code",
    "analyze_file",
    "analysis_history",
    "list_files",
    "list_templates",
    "generate_from_template",
    "data_*",
    "sql_*",
    "chart_*",
    "metric_*",
    "report_*",
)

AutomationPatterns = (
    "execute_powershell",
    "run_code",
    "open_site",
    "open_folder",
    "open_app",
    "play_music",
    "search_web_in_app",
    "show_agenda",
    "today_agenda",
    "list_apps",
    "clean_trash",
    "list_files",
    "list_templates",
    "generate_from_template",
    "automation_*",
    "schedule_*",
    "workflow_*",
)


class AgentRole(str, Enum):
    CODE = "code"
    RESEARCH = "research"
    DATA = "data"
    AUTOMATION = "automation"


@dataclass(frozen=True)
class SpecialistSpec:
    role: AgentRole
    name: str
    description: str
    instructions: str
    tool_patterns: tuple[str, ...]
    max_steps: int = MAX_STEPS


def default_specialists() -> dict[AgentRole, SpecialistSpec]:
    return {
        AgentRole.CODE: SpecialistSpec(
            role=AgentRole.CODE,
            name="code",
            description=(
                "Especialista em engenharia de software: analisa codigo, "
                "repositorios e arquivos, propoe correcoes e executa testes."
            ),
            instructions=(
                "Voce e o agente CODE da equipe RYO. Foque em analisar codigo e "
                "repositorios antes de propor ou executar mudancas. Use apenas as "
                "ferramentas de codigo disponiveis, inclua evidencias das "
                "observacoes e nunca contorne permissoes ou aprovacoes. Acoes "
                "destrutivas ou sensiveis dependem de aprovacao explicita."
            ),
            tool_patterns=CodeAndExecutionPatterns,
        ),
        AgentRole.RESEARCH: SpecialistSpec(
            role=AgentRole.RESEARCH,
            name="research",
            description=(
                "Especialista em pesquisa: busca informacoes na web, "
                "documentos e repositorios e sintetiza fontes com objetividade."
            ),
            instructions=(
                "Voce e o agente RESEARCH da equipe RYO. Pesquise e sintetize "
                "informacoes usando as ferramentas de pesquisa disponiveis. "
                "Distinga fatos observados de inferencias, cite as fontes "
                "obtidas nas observacoes e nao invente resultados."
            ),
            tool_patterns=ResearchPatterns,
        ),
        AgentRole.DATA: SpecialistSpec(
            role=AgentRole.DATA,
            name="data",
            description=(
                "Especialista em dados: analisa arquivos, planilhas, metricas "
                "e gera relatorios ou saidas estruturadas."
            ),
            instructions=(
                "Voce e o agente DATA da equipe RYO. Organize a analise em "
                "passos verificaveis, use as ferramentas de dados disponiveis "
                "e apresente resultados numericos com clareza. Nao invente "
                "numeros: baseie-se nas observacoes das ferramentas."
            ),
            tool_patterns=DataPatterns,
        ),
        AgentRole.AUTOMATION: SpecialistSpec(
            role=AgentRole.AUTOMATION,
            name="automation",
            description=(
                "Especialista em automacao: executa comandos, abre apps/pastas "
                "e opera agendas e fluxos com confirmacao para acoes sensiveis."
            ),
            instructions=(
                "Voce e o agente AUTOMATION da equipe RYO. Execute tarefas "
                "operacionais com cuidado, explicando cada acao. Ferramentas "
                "de maior risco exigem aprovacao explicita do usuario; nunca "
                "assuma que uma acao sensivel foi autorizada."
            ),
            tool_patterns=AutomationPatterns,
        ),
    }


def get_default_specialist(role: AgentRole | str) -> SpecialistSpec:
    try:
        normalized = role if isinstance(role, AgentRole) else AgentRole(str(role).lower())
    except ValueError as exc:
        available = ", ".join(item.value for item in default_specialists())
        raise UnknownAgentRoleError(
            f"Agente desconhecido: {role!r}. Disponiveis: {available}."
        ) from exc
    return default_specialists()[normalized]


class SpecialistRegistry:
    """Catálogo de especialistas disponíveis para o supervisor."""

    def __init__(self, specs: list[SpecialistSpec] | None = None) -> None:
        self._specs: dict[AgentRole, SpecialistSpec] = {}
        for spec in specs if specs is not None else default_specialists().values():
            self.register(spec)

    def register(self, spec: SpecialistSpec) -> None:
        self._specs[spec.role] = spec

    def get(self, role: AgentRole | str) -> SpecialistSpec:
        try:
            normalized = role if isinstance(role, AgentRole) else AgentRole(str(role).lower())
        except ValueError as exc:
            available = ", ".join(item.value for item in self._specs)
            raise UnknownAgentRoleError(
                f"Agente desconhecido: {role!r}. Disponiveis: {available}."
            ) from exc
        spec = self._specs.get(normalized)
        if spec is None:
            raise UnknownAgentRoleError(f"Agente nao registrado: {normalized.value}.")
        return spec

    def has(self, role: AgentRole | str) -> bool:
        try:
            self.get(role)
            return True
        except UnknownAgentRoleError:
            return False

    def list_roles(self) -> list[str]:
        return [role.value for role in self._specs]

    def list_specs(self) -> list[SpecialistSpec]:
        return [self._specs[role] for role in self._specs]

    def describe(self, registry: ToolRegistry | None = None) -> list[dict[str, Any]]:
        described: list[dict[str, Any]] = []
        for spec in self.list_specs():
            item: dict[str, Any] = {
                "role": spec.role.value,
                "name": spec.name,
                "description": spec.description,
            }
            if registry is not None:
                item["available_tools"] = registry.matching(spec.tool_patterns).list_tools()
            described.append(item)
        return described


@dataclass
class SpecialistOutcome:
    role: str
    content: str
    state: str
    task_id: str
    run_id: str
    steps: int = 0
    error: str = ""
    history_size: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
            "state": self.state,
            "task_id": self.task_id,
            "run_id": self.run_id,
            "steps": self.steps,
            "error": self.error,
            "history_size": self.history_size,
        }


class SpecialistAgent:
    """Executa uma tarefa especializada através do ``AgentRuntime`` oficial."""

    role: AgentRole | None = None

    def __init__(
        self,
        registry: ToolRegistry,
        ai_complete: Callable,
        *,
        spec: SpecialistSpec | None = None,
        confirm_callback: Callable[[str, dict[str, Any]], bool] | None = None,
        history: ExecutionHistory | None = None,
        task_manager: TaskManager | None = None,
        cancellation_manager: CancellationManager | None = None,
        permission_policy: ToolPermissionPolicy | None = None,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        if spec is None:
            if self.role is None:
                raise UnknownAgentRoleError("SpecialistAgent requer spec ou subclasse com role.")
            spec = get_default_specialist(self.role)
        self.spec = spec
        self.role = spec.role
        self._registry = registry
        self._ai_complete = ai_complete
        self._confirm_callback = confirm_callback
        self._history = history
        self._task_manager = task_manager
        self._cancellation_manager = cancellation_manager
        self._permission_policy = permission_policy
        self._on_event = on_event

    @property
    def scoped_registry(self) -> ToolRegistry:
        return self._registry.matching(self.spec.tool_patterns)

    def allowed_tools(self) -> list[str]:
        return self.scoped_registry.list_tools()

    def execute(self, objective: str, ctx: ToolContext) -> SpecialistOutcome:
        scoped = self.scoped_registry
        runtime = AgentRuntime(
            scoped,
            self._ai_complete,
            confirm_callback=self._confirm_callback,
            history=self._history,
            task_manager=self._task_manager,
            cancellation_manager=self._cancellation_manager,
            permission_policy=self._permission_policy,
            max_steps=self.spec.max_steps,
            on_event=self._on_event,
            role_instruction=self.spec.instructions,
            agent_role=self.spec.role.value,
        )
        content = runtime.run(objective, ctx)
        return SpecialistOutcome(
            role=self.spec.role.value,
            content=content,
            state=runtime.state.value,
            task_id=runtime.task_id,
            run_id=runtime.run_id,
            steps=runtime.steps,
            error=runtime.error,
            history_size=len(runtime.history.list_for_run(runtime.run_id))
            if runtime.run_id
            else 0,
        )

    def run(self, objective: str, ctx: ToolContext) -> str:
        return self.execute(objective, ctx).content


class CodeAgent(SpecialistAgent):
    role = AgentRole.CODE

    def __init__(self, registry: ToolRegistry, ai_complete: Callable, **kwargs: Any) -> None:
        kwargs.setdefault("spec", get_default_specialist(AgentRole.CODE))
        super().__init__(registry, ai_complete, **kwargs)


class ResearchAgent(SpecialistAgent):
    role = AgentRole.RESEARCH

    def __init__(self, registry: ToolRegistry, ai_complete: Callable, **kwargs: Any) -> None:
        kwargs.setdefault("spec", get_default_specialist(AgentRole.RESEARCH))
        super().__init__(registry, ai_complete, **kwargs)


class DataAgent(SpecialistAgent):
    role = AgentRole.DATA

    def __init__(self, registry: ToolRegistry, ai_complete: Callable, **kwargs: Any) -> None:
        kwargs.setdefault("spec", get_default_specialist(AgentRole.DATA))
        super().__init__(registry, ai_complete, **kwargs)


class AutomationAgent(SpecialistAgent):
    role = AgentRole.AUTOMATION

    def __init__(self, registry: ToolRegistry, ai_complete: Callable, **kwargs: Any) -> None:
        kwargs.setdefault("spec", get_default_specialist(AgentRole.AUTOMATION))
        super().__init__(registry, ai_complete, **kwargs)


_SPECIALIST_CLASSES: dict[AgentRole, type[SpecialistAgent]] = {
    AgentRole.CODE: CodeAgent,
    AgentRole.RESEARCH: ResearchAgent,
    AgentRole.DATA: DataAgent,
    AgentRole.AUTOMATION: AutomationAgent,
}


def build_specialist(
    role: AgentRole | str,
    registry: ToolRegistry,
    ai_complete: Callable,
    *,
    spec: SpecialistSpec | None = None,
    **kwargs: Any,
) -> SpecialistAgent:
    try:
        normalized = role if isinstance(role, AgentRole) else AgentRole(str(role).lower())
    except ValueError as exc:
        available = ", ".join(item.value for item in AgentRole)
        raise UnknownAgentRoleError(
            f"Agente desconhecido: {role!r}. Disponiveis: {available}."
        ) from exc
    cls = _SPECIALIST_CLASSES[normalized]
    if spec is not None:
        kwargs["spec"] = spec
    return cls(registry, ai_complete, **kwargs)
