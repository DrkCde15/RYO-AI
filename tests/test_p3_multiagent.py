"""Testes da Fase 3 — Inteligência Multiagente.

Cobre:
- Especialistas por papel (Code/Research/Data/Automation), escopo mínimo de
  ferramentas, instruções de papel e integração com o AgentRuntime oficial;
- Escalonador paralelo controlado por DAG (limite de concorrência,
  dependências, ordem determinística, timeout, cancelamento e fail policy);
- Memória compartilhada isolada por usuário/namespace, versionamento,
  snapshot/restore, limites e persistência SQLite;
- Checkpoints com sequência, isolamento por dono, validação, fallback em
  memória e persistência SQLite;
- Supervisor (planejamento JSON validado, delegação, memória, checkpoints,
  cancelamento e retomada sem repetir subtarefas concluídas);
- Integração no AgentOrchestratorModule (serviços, eventos, persistência,
  cancelamento propagado) e rota SSE do supervisor com RBAC/validação;
- Extensões do AgentRuntime (papel/contexto compartilhado/metadados e
  encadeamento de tokens de cancelamento).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import threading
import time
import uuid
from typing import Any

import pytest

from core.agent import (
    AgentOrchestratorModule,
    AgentRole,
    AgentRuntime,
    AgentState,
    AutomationAgent,
    BaseTool,
    CancellationManager,
    CancellationToken,
    Checkpoint,
    CheckpointError,
    CheckpointManager,
    CodeAgent,
    DataAgent,
    ExecutionHistory,
    ParallelScheduler,
    ResearchAgent,
    RiskLevel,
    SchedulerError,
    ScheduledTask,
    SharedMemoryError,
    SharedMemoryStore,
    SpecialistAgent,
    SpecialistRegistry,
    Supervisor,
    SupervisorPlanError,
    SupervisorState,
    TaskManager,
    TaskState,
    ToolContext,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    UnknownAgentRoleError,
    build_specialist,
    build_supervisor_plan_prompt,
    build_supervisor_summary_prompt,
    default_specialists,
    format_shared_context,
    get_default_specialist,
    parse_supervisor_plan,
    task_namespace,
)
from core.agent.parallel import HARD_MAX_PARALLEL
from core.agent.shared_memory import (
    MAX_ENTRIES_PER_NAMESPACE,
    MAX_KEY_LENGTH,
    MAX_NAMESPACE_LENGTH,
)
from core.agent.specialists import SpecialistSpec
from core.agent.supervisor import (
    DEFAULT_MAX_PARALLEL,
    DEFAULT_MAX_SUBTASKS,
    HARD_MAX_SUBTASKS,
)
from core.database.connection import reset_memory_connections
from core.database.repositories.checkpoint_repository import CheckpointRepository
from core.database.repositories.shared_memory_repository import (
    SharedMemoryRepository,
)


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------
@pytest.fixture
def db(monkeypatch):
    caminho = os.path.join(
        tempfile.gettempdir(), f"ryo_p3_{uuid.uuid4().hex}.sqlite3"
    )
    monkeypatch.setenv("SQLITE_DB_PATH", caminho)
    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import database.sqlite.schema as legacy_schema

    legacy_schema._database_initialized_new = False
    from core.database.seed import ensure_seed

    ensure_seed()
    yield caminho
    reset_memory_connections()
    for suffix in ("", "-wal", "-shm"):
        path = caminho + suffix
        if os.path.exists(path):
            os.remove(path)


@pytest.fixture
def users(db):
    from memory import criar_usuario

    criar_usuario("admin_p3", "Senha@123")  # primeiro usuário => admin
    criar_usuario("alice", "Senha@123")
    criar_usuario("bob", "Senha@123")
    return {"admin": "admin_p3", "alice": "alice", "bob": "bob"}


@pytest.fixture
def core_env(users):
    import core

    core._core_container = None
    container = core.init_core(reload_config=True)
    yield container
    core._core_container = None


class RecorderTool(BaseTool):
    def __init__(
        self,
        name: str,
        *,
        requires_confirmation: bool = False,
        risk: RiskLevel = RiskLevel.SAFE,
        permissions: tuple[str, ...] = (),
        timeout_seconds: float = 30.0,
        handler=None,
    ) -> None:
        self.spec = ToolSpec(
            name=name,
            description=f"Ferramenta de teste {name}",
            parameters={"msg": "mensagem"},
            requires_confirmation=requires_confirmation,
            risk=risk,
            permissions=permissions,
            timeout_seconds=timeout_seconds,
        )
        self.calls: list[dict[str, Any]] = []
        self.contexts: list[ToolContext] = []
        self._handler = handler
        self._lock = threading.Lock()

    def execute(self, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
        with self._lock:
            self.calls.append(dict(args))
            self.contexts.append(ctx)
        if self._handler is not None:
            return self._handler(args, ctx)
        return ToolResult(observation=f"{self.spec.name}:ok", status="success")


def make_registry(*tools: BaseTool) -> ToolRegistry:
    registry = ToolRegistry()
    for tool in tools:
        registry.register(tool)
    return registry


def scripted_ai(responses: list[str], calls: list[str] | None = None):
    queue = list(responses)

    def complete(prompt: str, username: str | None = None) -> str:
        if calls is not None:
            calls.append(prompt)
        if not queue:
            raise AssertionError("IA chamada além do esperado")
        return queue.pop(0)

    return complete


def done_plan(final: str) -> str:
    return json.dumps({"thought": "pronto", "done": True, "final": final})


def action_plan(tool: str, args: dict[str, Any] | None = None) -> str:
    return json.dumps(
        {
            "thought": "executar",
            "done": False,
            "action": {"tool": tool, "args": args or {}},
        }
    )


def subtask(
    item_id: str,
    objective: str,
    agent: str = "code",
    depends_on: list[str] | None = None,
    title: str | None = None,
) -> dict[str, Any]:
    data: dict[str, Any] = {
        "id": item_id,
        "objective": objective,
        "agent": agent,
        "depends_on": depends_on or [],
    }
    if title is not None:
        data["title"] = title
    return data


def plan_json(subtasks: list[dict[str, Any]], thought: str = "plano") -> str:
    return json.dumps({"thought": thought, "subtasks": subtasks})


class FakeSupervisorAI:
    """IA determinística e thread-safe para planejador dos agentes/supervisor.

    Distingue prompts pelo template e responde por objetivo. Listas de
    respostas são consumidas em ordem; callables recebem ``(prompt, chamada)``
    para objetivos e ``(prompt,)`` para plano/resumo do supervisor.
    """

    def __init__(
        self,
        plan_response: Any = None,
        objective_responses: dict[str, Any] | None = None,
        summary: Any = "Resumo final",
    ) -> None:
        self.plan_response = plan_response
        self.objective_responses: dict[str, Any] = {}
        for key, value in (objective_responses or {}).items():
            self.objective_responses[key] = (
                list(value) if isinstance(value, list) else value
            )
        self.summary_response = summary
        self.lock = threading.Lock()
        self.prompts: list[str] = []
        self.plan_prompts: list[str] = []
        self.summary_prompts: list[str] = []
        self.objective_calls: dict[str, int] = {}
        self.plan_calls = 0
        self.supervisor_summary_calls = 0

    def __call__(self, prompt: str, username: str | None = None) -> str:
        kind = "objective"
        objective = ""
        call_count = 0
        with self.lock:
            self.prompts.append(prompt)
            if "Voce e o supervisor multiagente RYO. Decomponha" in prompt:
                kind = "plan"
                self.plan_calls += 1
                self.plan_prompts.append(prompt)
                value = self.plan_response
            elif (
                "Voce e o supervisor multiagente RYO. Gere a resposta final"
                in prompt
            ):
                kind = "summary"
                self.supervisor_summary_calls += 1
                self.summary_prompts.append(prompt)
                value = self.summary_response
            else:
                match = re.search(r"^Objetivo(?: original)?: (.+)$", prompt, re.M)
                objective = match.group(1).strip() if match else ""
                call_count = self.objective_calls.get(objective, 0) + 1
                self.objective_calls[objective] = call_count
                value = self.objective_responses.get(objective)
                if value is None:
                    raise AssertionError(
                        f"FakeSupervisorAI sem resposta para objetivo {objective!r}"
                    )
                if isinstance(value, list):
                    if not value:
                        raise AssertionError(
                            f"FakeSupervisorAI sem respostas restantes para {objective!r}"
                        )
                    value = value.pop(0)
        if callable(value):
            value = (
                value(prompt, call_count)
                if kind == "objective"
                else value(prompt)
            )
        return value


# ---------------------------------------------------------------------------
# Registry / especialistas
# ---------------------------------------------------------------------------
class TestRegistryScoping:
    def test_subset_e_matching_isolam_visao(self):
        a = RecorderTool("analyze_file")
        b = RecorderTool("code_lint")
        c = RecorderTool("search_web")
        registry = make_registry(a, b, c)

        assert registry.subset(["search_web", "analyze_file", "inexistente"]).list_tools() == [
            "analyze_file",
            "search_web",
        ]
        assert registry.matching(["code_*"]).list_tools() == ["code_lint"]
        assert registry.matching(["analyze_file"]).list_tools() == ["analyze_file"]
        assert registry.matching(["*"]).list_tools() == [
            "analyze_file",
            "code_lint",
            "search_web",
        ]
        assert registry.matching([]).list_tools() == []
        assert registry.subset([]).list_tools() == []

        scoped = registry.matching(["code_*"])
        extra = RecorderTool("code_extra")
        scoped.register(extra)
        assert scoped.has("code_extra")
        assert not registry.has("code_extra")


class TestSpecialists:
    def _registry(self):
        return make_registry(
            RecorderTool("analyze_file"),
            RecorderTool("code_lint"),
            RecorderTool("search_web"),
            RecorderTool("sql_query"),
            RecorderTool("execute_powershell"),
            RecorderTool("unscoped_danger"),
        )

    def test_papeis_padrao_e_escopo_minimo_por_especialista(self):
        registry = self._registry()
        assert default_specialists().keys() == set(AgentRole)

        expectations = {
            "code": ["analyze_file", "code_lint", "execute_powershell"],
            "research": ["analyze_file", "search_web"],
            "data": ["analyze_file", "sql_query"],
            "automation": ["execute_powershell"],
        }
        classes = {
            "code": CodeAgent,
            "research": ResearchAgent,
            "data": DataAgent,
            "automation": AutomationAgent,
        }
        for role, tools in expectations.items():
            specialist = build_specialist(role, registry, scripted_ai([]))
            assert isinstance(specialist, classes[role])
            assert specialist.allowed_tools() == tools
            assert "unscoped_danger" not in specialist.allowed_tools()
            assert "unscoped_danger" not in specialist.scoped_registry.list_tools()
        assert isinstance(
            build_specialist("CODE", registry, scripted_ai([])), CodeAgent
        )

    def test_specialist_executa_com_papel_e_metadados(self):
        tool = RecorderTool(
            "code_lint",
            handler=lambda args, ctx: ToolResult(
                f"lint:{args.get('msg', 'ok')}", "success"
            ),
        )
        registry = make_registry(tool, RecorderTool("sql_query"))
        prompts: list[str] = []
        fake = FakeSupervisorAI(
            objective_responses={
                "revisar codigo": [
                    action_plan("code_lint", {"msg": "x"}),
                    done_plan("codigo limpo"),
                ]
            }
        )
        task_manager = TaskManager()
        history = ExecutionHistory()
        specialist = CodeAgent(
            registry,
            lambda prompt, username=None: prompts.append(prompt) or fake(prompt),
            history=history,
            task_manager=task_manager,
        )
        outcome = specialist.execute("revisar codigo", ToolContext(username="alice"))

        assert outcome.role == "code"
        assert outcome.state == "completed"
        assert outcome.content == "codigo limpo"
        assert outcome.steps == 2
        assert outcome.history_size == 1
        assert outcome.error == ""
        assert tool.calls == [{"msg": "x"}]
        assert prompts and "Voce e o agente CODE da equipe RYO." in prompts[0]
        assert "Papel especializado:" in prompts[0]
        assert "sql_query" not in prompts[0]
        task = task_manager.get(outcome.task_id)
        assert task is not None
        assert task.metadata["agent_role"] == "code"
        assert task.metadata["run_id"] == outcome.run_id
        records = history.list_for_run(outcome.run_id)
        assert [record.tool_name for record in records] == ["code_lint"]

    def test_ferramenta_fora_do_escopo_e_rejeitada_no_plano(self):
        scoped_tool = RecorderTool("code_lint")
        forbidden = RecorderTool("sql_query")
        registry = make_registry(scoped_tool, forbidden)
        fake = FakeSupervisorAI(
            objective_responses={
                "tarefa": [action_plan("sql_query", {"msg": "select 1"})]
            }
        )
        specialist = CodeAgent(registry, fake)
        outcome = specialist.execute("tarefa", ToolContext(username="alice"))

        assert outcome.state == "failed"
        assert "desconhecida" in outcome.error.lower()
        assert scoped_tool.calls == []
        assert forbidden.calls == []

    def test_specialist_exige_aprovacao_para_ferramenta_sensivel(self):
        def handle(args, ctx):
            return ToolResult("executado", "success")

        denied_tool = RecorderTool(
            "analyze_file", requires_confirmation=True, handler=handle
        )
        registry = make_registry(denied_tool)
        fake = FakeSupervisorAI(
            objective_responses={
                "analisar": [action_plan("analyze_file", {"msg": "a"})]
            }
        )
        denied = CodeAgent(
            registry, fake, confirm_callback=lambda name, args: False
        ).execute("analisar", ToolContext(username="alice"))
        assert denied.state == "cancelled"
        assert denied.error == "approval_denied"
        assert denied_tool.calls == []

        approved_tool = RecorderTool(
            "analyze_file", requires_confirmation=True, handler=handle
        )
        approved_fake = FakeSupervisorAI(
            objective_responses={
                "analisar": [
                    action_plan("analyze_file", {"msg": "a"}),
                    done_plan("feito"),
                ]
            }
        )
        seen = []
        approved = CodeAgent(
            make_registry(approved_tool),
            approved_fake,
            confirm_callback=lambda name, args: seen.append(name) or True,
        ).execute("analisar", ToolContext(username="alice"))
        assert approved.state == "completed"
        assert approved.content == "feito"
        assert seen == ["analyze_file"]
        assert len(approved_tool.calls) == 1

    def test_registro_e_especialistas_customizados_e_erros_de_papel(self):
        registry = self._registry()
        specs = SpecialistRegistry()
        described = specs.describe(registry)
        assert {item["role"] for item in described} == {role.value for role in AgentRole}
        assert described[0]["available_tools"]
        assert specs.list_roles() == [role.value for role in AgentRole]
        assert specs.has("code") and specs.has("CODE")
        assert not specs.has("inexistente")
        assert get_default_specialist("Research").role == AgentRole.RESEARCH
        assert isinstance(get_default_specialist(AgentRole.DATA), SpecialistSpec)

        custom_spec = SpecialistSpec(
            role=AgentRole.CODE,
            name="custom-code",
            description="Custom",
            instructions="Instrucao customizada",
            tool_patterns=("code_*",),
        )
        custom_registry = SpecialistRegistry([custom_spec])
        assert custom_registry.get("code").name == "custom-code"
        assert custom_registry.describe(registry) == [
            {
                "role": "code",
                "name": "custom-code",
                "description": "Custom",
                "available_tools": ["code_lint"],
            }
        ]
        specialist = SpecialistAgent(
            registry, scripted_ai([]), spec=custom_spec
        )
        assert specialist.allowed_tools() == ["code_lint"]
        custom_registry.register(get_default_specialist("research"))
        assert set(custom_registry.list_roles()) == {"code", "research"}

        for call in (
            lambda: get_default_specialist("hacker"),
            lambda: build_specialist("hacker", registry, scripted_ai([])),
            lambda: SpecialistRegistry().get("hacker"),
        ):
            with pytest.raises(UnknownAgentRoleError):
                call()
        with pytest.raises(UnknownAgentRoleError):
            SpecialistAgent(registry, scripted_ai([]))


class TestRuntimeExtensions:
    def test_runtime_injeta_papel_contexto_compartilhado_e_metadados(self):
        tool = RecorderTool("echo")
        prompts: list[str] = []
        fake = FakeSupervisorAI(
            objective_responses={
                "ecoar": [action_plan("echo", {"msg": "oi"}), done_plan("eco feito")]
            }
        )
        runtime = AgentRuntime(
            make_registry(tool),
            lambda prompt, username=None: prompts.append(prompt) or fake(prompt),
            task_manager=TaskManager(),
            role_instruction="Instrucao do papel teste",
            agent_role="research",
        )
        ctx = ToolContext(
            username="alice",
            run_id="run-papel",
            task_id="task-papel",
            extra={
                "shared_context_provider": lambda: "- result:t0: contexto teste",
                "subtask_id": "s1",
                "parent_task_id": "parent-task",
                "parent_run_id": "parent-run",
            },
        )
        result = runtime.run("ecoar", ctx)
        assert result == "eco feito"
        assert runtime.state == AgentState.COMPLETED
        assert "Papel especializado:\nInstrucao do papel teste" in prompts[0]
        assert "Memoria compartilhada da equipe:\n- result:t0: contexto teste" in prompts[0]
        assert runtime.get_status()["agent_role"] == "research"
        task = runtime.task
        assert task is not None
        assert task.metadata["agent_role"] == "research"
        assert task.metadata["subtask_id"] == "s1"
        assert task.metadata["parent_task_id"] == "parent-task"
        assert task.metadata["parent_run_id"] == "parent-run"

    def test_contexto_compartilhado_com_provider_com_erro_nao_quebra(self):
        tool = RecorderTool("echo")
        prompts: list[str] = []
        runtime = AgentRuntime(
            make_registry(tool),
            lambda prompt, username=None: prompts.append(prompt) or done_plan("ok"),
            role_instruction="Papel",
        )

        def bad_provider():
            raise RuntimeError("memoria fora")

        ctx = ToolContext(
            username="alice",
            extra={"shared_context_provider": bad_provider},
        )
        assert runtime.run("objetivo", ctx) == "ok"
        assert "Memoria compartilhada da equipe" not in prompts[0]
        assert "Papel especializado:\nPapel" in prompts[0]

    def test_runtime_token_registrado_herda_cancelamento_do_pai(self):
        tool = RecorderTool("echo")
        manager = CancellationManager()
        parent = CancellationToken()
        run_id = "run-cancel-pai"

        def plan_and_cancel_parent(prompt, username=None):
            parent.cancel()
            return done_plan("nao concluir")

        runtime = AgentRuntime(
            make_registry(tool),
            plan_and_cancel_parent,
            cancellation_manager=manager,
            task_manager=TaskManager(),
        )
        ctx = ToolContext(username="alice", run_id=run_id, cancel_event=parent)
        result = runtime.run("cancelar pelo pai", ctx)

        assert result == "Execucao cancelada."
        assert runtime.state == AgentState.CANCELLED
        registered = manager.get(run_id)
        assert registered is not None
        assert registered.cancelled is True
        assert manager.is_cancelled(run_id) is True
        assert runtime.task is not None
        assert runtime.task.state == TaskState.CANCELLED

    def test_runtime_cancelamento_pelo_manager_do_run(self):
        tool = RecorderTool("echo")
        manager = CancellationManager()
        holder: dict[str, AgentRuntime] = {}
        run_id = "run-cancel-mgr"

        def plan_and_cancel(prompt, username=None):
            assert manager.cancel(run_id) is True
            return done_plan("x")

        runtime = AgentRuntime(
            make_registry(tool), plan_and_cancel, cancellation_manager=manager
        )
        holder["runtime"] = runtime
        result = runtime.run(
            "cancelar", ToolContext(username="alice", run_id=run_id)
        )
        assert result == "Execucao cancelada."
        assert runtime.state == AgentState.CANCELLED
        assert manager.is_cancelled(run_id) is True


# ---------------------------------------------------------------------------
# Escalonador paralelo
# ---------------------------------------------------------------------------
class TestParallelScheduler:
    def test_lista_vazia_conclui(self):
        calls = []
        report = ParallelScheduler(max_parallel=2).run(
            [], lambda item_id, token: calls.append(item_id)
        )
        assert report.state == "completed"
        assert report.results == {}
        assert report.order == []
        assert report.cancelled is False
        assert calls == []
        assert report.max_observed_parallel == 0

    @pytest.mark.parametrize(
        "items, message",
        [
            (
                [ScheduledTask("a"), ScheduledTask("a")],
                "duplicado",
            ),
            ([ScheduledTask("a", ("x",))], "desconhecido"),
            ([ScheduledTask("a", ("a",))], "si mesma"),
            (
                [
                    ScheduledTask("a", ("b",)),
                    ScheduledTask("b", ("a",)),
                ],
                "cíclicas",
            ),
            (
                [
                    ScheduledTask("a", ("c",)),
                    ScheduledTask("b", ("a",)),
                    ScheduledTask("c", ("b",)),
                ],
                "cíclicas",
            ),
            ([ScheduledTask("", ())], "identificador"),
            ([ScheduledTask("a"), ScheduledTask(" ", ())], "identificador"),
        ],
    )
    def test_validacao_de_dependencias_e_ids(self, items, message):
        scheduler = ParallelScheduler()
        with pytest.raises(SchedulerError, match=message):
            scheduler.run(items, lambda item_id, token: item_id)

    def test_validacao_de_configuracao_e_limites(self):
        with pytest.raises(SchedulerError):
            ParallelScheduler(failure_policy="continue_all")
        with pytest.raises(SchedulerError):
            ParallelScheduler(timeout_seconds=0)
        with pytest.raises(SchedulerError):
            ParallelScheduler().run(
                [ScheduledTask("a")], lambda i, t: i, timeout_seconds=-1
            )
        scheduler = ParallelScheduler(max_parallel=99, hard_limit=3)
        assert scheduler.max_parallel == 3
        assert scheduler.failure_policy == "continue"
        assert ParallelScheduler(max_parallel=0).max_parallel == 1
        assert ParallelScheduler(max_parallel=99).max_parallel == HARD_MAX_PARALLEL

    def test_limite_de_paralelismo_e_ordem_deterministica(self):
        scheduler = ParallelScheduler(max_parallel=2, failure_policy="continue")
        lock = threading.Lock()
        active = {"now": 0, "max": 0}
        barrier = threading.Barrier(2, timeout=3)
        tasks = [
            ScheduledTask("t1"),
            ScheduledTask("t2"),
            ScheduledTask("t3"),
            ScheduledTask("t4"),
        ]

        def runner(item_id, token):
            with lock:
                active["now"] += 1
                active["max"] = max(active["max"], active["now"])
            try:
                barrier.wait()
                if item_id in ("t1", "t3"):
                    time.sleep(0.03)
                return f"valor:{item_id}"
            finally:
                with lock:
                    active["now"] -= 1

        report = scheduler.run(tasks, runner)
        assert report.state == "completed"
        assert report.cancelled is False
        assert report.max_observed_parallel == 2
        assert active["max"] == 2
        assert report.order == ["t1", "t2", "t3", "t4"]
        assert list(report.results) == ["t1", "t2", "t3", "t4"]
        assert all(result.status == "completed" for result in report.results.values())
        assert report.results["t3"].value == "valor:t3"

    def test_respeita_dependencias_e_ordem_de_inicio(self):
        tasks = [
            ScheduledTask("a"),
            ScheduledTask("b"),
            ScheduledTask("c", ("a", "b")),
            ScheduledTask("d", ("c",)),
        ]
        scheduler = ParallelScheduler(max_parallel=2)
        events: dict[str, list[str]] = {"start": [], "end": []}
        lock = threading.Lock()

        def runner(item_id, token):
            with lock:
                events["start"].append(item_id)
            if item_id == "c":
                assert set(events["end"]) >= {"a", "b"}
            if item_id == "d":
                assert "c" in events["end"]
            time.sleep(0.01 if item_id == "a" else 0.002)
            with lock:
                events["end"].append(item_id)
            return item_id.upper()

        report = scheduler.run(tasks, runner)
        assert report.state == "completed"
        assert list(report.results) == ["a", "b", "c", "d"]
        assert report.results["d"].value == "D"
        assert events["start"][-2:] == ["c", "d"]
        assert report.max_observed_parallel <= 2

    def test_timeout_marca_subtarefa_e_pula_dependentes(self):
        scheduler = ParallelScheduler(max_parallel=2, timeout_seconds=0.05)
        started: list[str] = []

        def runner(item_id, token):
            started.append(item_id)
            if item_id == "slow":
                deadline = time.monotonic() + 2.0
                while not token.cancelled and time.monotonic() < deadline:
                    time.sleep(0.01)
                return "encerrado"
            return f"ok:{item_id}"

        report = scheduler.run(
            [
                ScheduledTask("slow"),
                ScheduledTask("fast"),
                ScheduledTask("after", ("slow",)),
            ],
            runner,
        )
        assert report.state == "failed"
        assert report.results["slow"].status == "timeout"
        assert "limite" in report.results["slow"].error.lower()
        assert report.results["fast"].status == "completed"
        assert report.results["after"].status == "skipped"
        assert "slow" in report.results["after"].error
        assert "after" not in started

    def test_cancelamento_externo_interrompe_lote_e_pendentes(self):
        cancel_token = CancellationToken()
        scheduler = ParallelScheduler(max_parallel=2)

        def runner(item_id, token):
            cancel_token.cancel()
            for _ in range(100):
                if token.cancelled:
                    return "cancelado"
                time.sleep(0.005)
            return "tarde"

        report = scheduler.run(
            [ScheduledTask("a"), ScheduledTask("b"), ScheduledTask("c", ("a",))],
            runner,
            cancel_token=cancel_token,
        )
        assert report.state == "cancelled"
        assert report.cancelled is True
        assert all(
            result.status == "cancelled" for result in report.results.values()
        )
        assert list(report.results) == ["a", "b", "c"]

    def test_cancelamento_previo_nao_inicia_runner(self):
        cancel_token = CancellationToken()
        cancel_token.cancel()
        calls: list[str] = []
        report = ParallelScheduler().run(
            [ScheduledTask("a"), ScheduledTask("b", ("a",))],
            lambda item_id, token: calls.append(item_id),
            cancel_token=cancel_token,
        )
        assert report.state == "cancelled"
        assert calls == []
        assert [r.status for r in report.results.values()] == [
            "cancelled",
            "cancelled",
        ]

    def test_continue_executa_independentes_e_pula_dependentes_falhos(self):
        scheduler = ParallelScheduler(max_parallel=1, failure_policy="continue")
        called: list[str] = []

        def runner(item_id, token):
            called.append(item_id)
            if item_id == "a":
                raise RuntimeError("falha proposital")
            return f"ok:{item_id}"

        report = scheduler.run(
            [
                ScheduledTask("a"),
                ScheduledTask("b"),
                ScheduledTask("c", ("a",)),
                ScheduledTask("d", ("b",)),
                ScheduledTask("e", ("c",)),
            ],
            runner,
        )
        assert report.state == "failed"
        assert called == ["a", "b", "d"]
        assert report.results["a"].status == "failed"
        assert "falha proposital" in report.results["a"].error
        assert report.results["b"].status == "completed"
        assert report.results["d"].status == "completed"
        assert report.results["c"].status == "skipped"
        assert report.results["e"].status == "skipped"
        assert list(report.results) == ["a", "b", "c", "d", "e"]

    def test_fail_fast_interrompe_novas_tarefas(self):
        scheduler = ParallelScheduler(max_parallel=1, failure_policy="fail_fast")
        called: list[str] = []

        def runner(item_id, token):
            called.append(item_id)
            if item_id == "a":
                raise RuntimeError("quebrou")
            return item_id

        report = scheduler.run(
            [ScheduledTask("a"), ScheduledTask("b"), ScheduledTask("c")], runner
        )
        assert report.state == "failed"
        assert called == ["a"]
        assert report.results["a"].status == "failed"
        assert report.results["b"].status == "skipped"
        assert report.results["c"].status == "skipped"
        assert "fail_fast" in report.results["b"].error

    def test_eventos_e_excecao_em_callback_nao_quebram(self):
        events: list[tuple[str, dict[str, Any]]] = []

        def on_event(name, data):
            events.append((name, data))
            if name == "subtask.started":
                raise RuntimeError("listener com defeito")

        report = ParallelScheduler(max_parallel=2).run(
            [ScheduledTask("a"), ScheduledTask("b", ("a",))],
            lambda item_id, token: {"item": item_id},
            on_event=on_event,
        )
        assert report.state == "completed"
        names = [name for name, _ in events]
        assert names.count("subtask.started") == 2
        assert names.count("subtask.finished") == 2
        finished = [data for name, data in events if name == "subtask.finished"]
        assert {item["subtask_id"] for item in finished} == {"a", "b"}
        assert all(item["status"] == "completed" for item in finished)


# ---------------------------------------------------------------------------
# Memória compartilhada
# ---------------------------------------------------------------------------
class TestSharedMemory:
    def test_validacoes_fail_closed(self):
        store = SharedMemoryStore(max_entries_per_namespace=2)
        with pytest.raises(SharedMemoryError):
            store.set("ns", "k", 1, username="")
        with pytest.raises(SharedMemoryError):
            store.get("ns", "k", username="  ")
        for namespace in ("", "com espaco", "-comeca", "a/b", "x" * 200):
            with pytest.raises(SharedMemoryError):
                store.set(namespace, "k", 1, username="alice")
        for key in ("", "chave invalida", "a/b", "k" * (MAX_KEY_LENGTH + 1)):
            with pytest.raises(SharedMemoryError):
                store.set("ns", key, 1, username="alice")
        with pytest.raises(SharedMemoryError):
            store.set("ns", "k", object(), username="alice")
        with pytest.raises(SharedMemoryError):
            store.set("ns", "k", float("nan"), username="alice")
        with pytest.raises(SharedMemoryError):
            SharedMemoryStore(max_value_chars=5).set(
                "ns", "k", "123456", username="alice"
            )
        with pytest.raises(SharedMemoryError):
            task_namespace("")
        with pytest.raises(SharedMemoryError):
            task_namespace("t" * 200)
        assert task_namespace("task-1") == "task:task-1"
        assert len("ns") < MAX_NAMESPACE_LENGTH

    def test_crud_versionamento_e_limites(self):
        store = SharedMemoryStore(max_entries_per_namespace=2)
        first = store.set(
            "ns", "k1", {"a": [1, 2]}, username="alice", author="code"
        )
        assert first.version == 1
        assert first.value == {"a": [1, 2]}
        assert first.author == "code"
        assert first.created_at and first.updated_at
        second = store.set("ns", "k1", {"a": [3]}, username="alice")
        assert second.version == 2
        assert second.created_at == first.created_at
        assert second.updated_at >= first.updated_at
        entry = store.get("ns", "k1", username="alice")
        assert entry is not None and entry.value == {"a": [3]}
        assert store.count("ns", username="alice") == 1
        assert store.set("ns", "k2", "v2", username="alice").version == 1
        with pytest.raises(SharedMemoryError, match="Limite"):
            store.set("ns", "k3", "v3", username="alice")
        # Atualizar existente continua permitido no limite.
        assert store.set("ns", "k2", "v2b", username="alice").version == 2
        assert [item.key for item in store.list("ns", username="alice")] == [
            "k1",
            "k2",
        ]
        assert store.delete("ns", "k1", username="alice") is True
        assert store.delete("ns", "k1", username="alice") is False
        assert store.set("ns", "k3", "v3", username="alice").version == 1
        assert store.clear("ns", username="alice") is True
        assert store.clear("ns", username="alice") is False
        assert store.count("ns", username="alice") == 0
        assert store.get("ns", "k2", username="alice") is None
        assert store.delete("ns", "inexistente", username="alice") is False

    def test_isolamento_por_usuario_e_namespace(self):
        store = SharedMemoryStore()
        store.set("task:t1", "result:a", "segredo-alice", username="alice")
        store.set("task:t1", "result:a", "segredo-bob", username="bob")
        store.set("task:t2", "result:a", "outro-ns", username="alice")

        assert store.get("task:t1", "result:a", username="alice").value == "segredo-alice"
        assert store.get("task:t1", "result:a", username="bob").value == "segredo-bob"
        assert store.get("task:t1", "result:a", username="carol") is None
        assert store.list_namespaces(username="alice") == ["task:t1", "task:t2"]
        assert store.list_namespaces(username="bob") == ["task:t1"]
        assert store.clear("task:t1", username="bob") is True
        assert store.get("task:t1", "result:a", username="alice").value == "segredo-alice"
        assert store.get("task:t2", "result:a", username="alice").value == "outro-ns"
        assert store.list("task:t1", username="bob") == []

    def test_snapshot_restore_e_validacao(self):
        store = SharedMemoryStore(max_entries_per_namespace=2)
        store.set("task:t1", "k1", {"x": 1}, username="alice")
        store.set("task:t1", "k2", [1, 2], username="alice")
        snapshot = store.snapshot("task:t1", username="alice")
        assert snapshot["namespace"] == "task:t1"
        assert snapshot["entries"] == {"k1": {"x": 1}, "k2": [1, 2]}

        store.set("task:t1", "k2", "alterado", username="alice")
        store.set("task:t1", "k1", {"x": 9}, username="alice")
        with pytest.raises(SharedMemoryError):
            store.restore(
                "task:t1", {"entries": {"k1": "ok", "k3": "novo", "k4": "x"}},
                username="alice",
            )
        # Restore inválido não deve limpar o estado existente.
        assert store.get("task:t1", "k1", username="alice").value == {"x": 9}
        with pytest.raises(SharedMemoryError):
            store.restore("task:t1", "nao-dict", username="alice")
        with pytest.raises(SharedMemoryError):
            store.restore(
                "task:t1", {"entries": ["invalido"]}, username="alice"
            )
        assert store.restore("task:t1", snapshot, username="alice") == 2
        assert store.list("task:t1", username="alice")[0].value == {"x": 1}
        # Restore de um usuário não toca o outro.
        store.set("task:t1", "k1", "bob-value", username="bob")
        store.restore("task:t1", {"entries": {}}, username="alice")
        assert store.count("task:t1", username="alice") == 0
        assert store.get("task:t1", "k1", username="bob").value == "bob-value"

    def test_persistencia_sqlite_e_isolamento(self, users):
        repo = SharedMemoryRepository()
        store = SharedMemoryStore(repo)
        created = store.set("task:persist", "k1", {"n": 1}, username="alice", author="code")
        assert created.version == 1
        store.set("task:persist", "k1", {"n": 2}, username="alice", author="research")
        store.set("task:persist", "k2", "valor", username="alice")
        store.set("task:persist", "k1", {"n": 99}, username="bob")

        another = SharedMemoryStore(repo)
        assert another.count("task:persist", username="alice") == 2
        entry = another.get("task:persist", "k1", username="alice")
        assert entry is not None
        assert entry.value == {"n": 2}
        assert entry.version == 2
        assert entry.created_at == created.created_at
        assert entry.author == "research"
        assert [e.key for e in another.list("task:persist", username="alice")] == [
            "k1",
            "k2",
        ]
        assert another.get("task:persist", "k1", username="bob").value == {"n": 99}
        assert another.get("task:persist", "k1", username="carol") is None
        assert another.list_namespaces(username="alice") == ["task:persist"]
        assert another.list_namespaces(username="bob") == ["task:persist"]

        snapshot = another.snapshot("task:persist", username="alice")
        another.restore("task:persist", {"entries": {"k9": "novo"}}, username="alice")
        assert another.count("task:persist", username="alice") == 1
        assert another.get("task:persist", "k9", username="alice").value == "novo"
        assert another.get("task:persist", "k1", username="bob").value == {"n": 99}
        another.restore("task:persist", snapshot, username="alice")
        assert another.count("task:persist", username="alice") == 2
        assert another.delete("task:persist", "k1", username="alice") is True
        assert another.delete("task:persist", "k1", username="alice") is False
        assert another.clear("task:persist", username="alice") is True
        assert another.clear("task:persist", username="alice") is False
        assert another.count("task:persist", username="alice") == 0
        assert another.get("task:persist", "k1", username="bob").value == {"n": 99}

    def test_format_shared_context(self):
        entries = [
            store_entry("z", "ultimo"),
            store_entry("a", {"linha": "um\ndois", "n": 1}),
            store_entry("m", "x" * 700),
        ]
        text = format_shared_context(entries)
        lines = text.splitlines()
        assert lines[0].startswith("- a: ")
        assert "\\n" in lines[0]
        assert lines[1].startswith("- m: ")
        assert len(lines[1]) < 700
        assert lines[1].endswith("...")
        assert lines[2] == "- z: ultimo"
        limited = format_shared_context(entries, max_chars=30)
        assert "contexto truncado por limite" in limited
        assert format_shared_context([]) == ""
        assert format_shared_context(entries, max_chars=0) == ""


def store_entry(key: str, value: Any):
    from core.agent import MemoryEntry

    return MemoryEntry(
        namespace="ns",
        key=key,
        username="alice",
        value=value,
        version=1,
    )


# ---------------------------------------------------------------------------
# Checkpoints
# ---------------------------------------------------------------------------
class TestCheckpoints:
    def test_validacoes_de_salvamento(self):
        manager = CheckpointManager(max_payload_chars=80)
        good_payload = {"plan": {"subtasks": []}}
        with pytest.raises(CheckpointError):
            manager.save("", "run", "alice", "running", good_payload)
        with pytest.raises(CheckpointError):
            manager.save("task", "", "alice", "running", good_payload)
        with pytest.raises(CheckpointError):
            manager.save("task", "run", "", "running", good_payload)
        with pytest.raises(CheckpointError):
            manager.save("task", "run", "alice", "", good_payload)
        with pytest.raises(CheckpointError):
            manager.save("task", "run", "alice", "x" * 65, good_payload)
        with pytest.raises(CheckpointError):
            manager.save("task", "run", "alice", "running", ["nao", "dict"])
        with pytest.raises(CheckpointError):
            manager.save("task", "run", "alice", "running", {"obj": object()})
        with pytest.raises(CheckpointError, match="limite"):
            manager.save(
                "task", "run", "alice", "running", {"data": "x" * 120}
            )
        saved = manager.save("task", "run", "alice", "running", good_payload)
        assert saved.payload == good_payload

    def test_crud_sequencia_clone_e_isolamento_por_dono(self):
        manager = CheckpointManager()
        payload = {"plan": {"subtasks": [{"id": "t1"}]}, "n": [1]}
        first = manager.save(
            "task-1", "run-1", "alice", "running", payload, objective="obj"
        )
        payload["n"].append(2)
        assert first.payload["n"] == [1]
        assert first.sequence == 1
        assert first.objective == "obj"
        second = manager.save(
            "task-1",
            "run-1",
            "alice",
            "failed",
            {"result": "erro"},
            objective="obj",
            label="final",
        )
        assert second.sequence == 2
        assert second.label == "final"
        assert first.checkpoint_id != second.checkpoint_id

        listed = manager.list_for_task("task-1", username="alice")
        assert [item.sequence for item in listed] == [2, 1]
        assert manager.latest_for_task("task-1", username="alice").checkpoint_id == second.checkpoint_id
        assert manager.count_for_task("task-1", username="alice") == 2

        fetched = manager.get(first.checkpoint_id, username="alice")
        assert fetched is not None and fetched.payload["n"] == [1]
        fetched.payload["n"].append(99)
        again = manager.get(first.checkpoint_id, username="alice")
        assert again is not None and again.payload["n"] == [1]

        assert manager.get(first.checkpoint_id, username="bob") is None
        assert manager.list_for_task("task-1", username="bob") == []
        assert manager.latest_for_task("task-1", username="bob") is None
        assert manager.count_for_task("task-1", username="bob") == 0
        assert manager.get("", username="alice") is None
        assert manager.get(first.checkpoint_id, username="") is None
        assert manager.list_for_task("", username="alice") == []
        assert manager.list_for_task("task-1", username="") == []

    def test_persistencia_sqlite_sequencia_e_clear(self, users):
        repo = CheckpointRepository()
        manager = CheckpointManager(repo)
        first = manager.save(
            "task-db", "run-1", "alice", "running", {"etapa": 1}, objective="obj"
        )
        second = manager.save(
            "task-db", "run-1", "alice", "failed", {"etapa": 2}, label="final"
        )
        assert [first.sequence, second.sequence] == [1, 2]
        assert repo.max_sequence("task-db") == 2
        latest_repo = repo.latest_for_task("task-db", "alice")
        assert latest_repo is not None
        assert latest_repo["payload"] == {"etapa": 2}
        assert repo.list_for_task("task-db", "bob") == []

        another = CheckpointManager(repo)
        listed = another.list_for_task("task-db", username="alice")
        assert [item.sequence for item in listed] == [2, 1]
        assert another.get(second.checkpoint_id, username="alice").payload == {
            "etapa": 2
        }
        assert another.get(second.checkpoint_id, username="bob") is None
        third = another.save(
            "task-db", "run-2", "bob", "running", {"etapa": 3}
        )
        # Sequência é monotônica por tarefa (compartilhada entre donos).
        assert third.sequence == 3
        assert another.count_for_task("task-db", username="alice") == 2
        assert another.count_for_task("task-db", username="bob") == 1

    def test_fallback_em_memoria_quando_repositorio_falha(self):
        class BrokenRepo:
            def max_sequence(self, task_id):
                raise RuntimeError("db off")

            def create(self, record):
                raise RuntimeError("db off")

            def get(self, checkpoint_id):
                raise RuntimeError("db off")

            def list_for_task(self, task_id, username):
                raise RuntimeError("db off")

        manager = CheckpointManager(BrokenRepo())
        saved = manager.save(
            "task-fallback", "run", "alice", "running", {"ok": True}
        )
        assert saved.sequence == 1
        fetched = manager.get(saved.checkpoint_id, username="alice")
        assert fetched is not None and fetched.payload == {"ok": True}
        assert manager.list_for_task("task-fallback", username="alice")[
            0
        ].checkpoint_id == saved.checkpoint_id
        assert manager.get(saved.checkpoint_id, username="bob") is None

    def test_from_record_converte_payload_e_rejeita_corrompido(self):
        checkpoint = Checkpoint.from_record(
            {
                "id": "cp-1",
                "task_id": "task",
                "run_id": "run",
                "username": "alice",
                "sequence": 2,
                "state": "running",
                "payload_json": '{"a": 1}',
                "created_at": "agora",
            }
        )
        assert checkpoint.checkpoint_id == "cp-1"
        assert checkpoint.payload == {"a": 1}
        assert checkpoint.sequence == 2
        with pytest.raises(CheckpointError):
            Checkpoint.from_record(
                {
                    "id": "cp-2",
                    "task_id": "task",
                    "run_id": "run",
                    "username": "alice",
                    "sequence": 1,
                    "state": "running",
                    "payload_json": "{invalido",
                }
            )


# ---------------------------------------------------------------------------
# Planejamento do supervisor
# ---------------------------------------------------------------------------
class TestSupervisorPlanning:
    def test_parse_plano_valido_dict_string_e_objeto(self):
        specialists = SpecialistRegistry()
        raw = {
            "thought": "dividir",
            "subtasks": [
                {
                    "id": "t1",
                    "title": "Primeira",
                    "objective": "Analisar codigo",
                    "agent": "CODE",
                    "depends_on": [],
                },
                {
                    "id": "t2",
                    "objective": "Pesquisar referencias",
                    "agent": "Research",
                    "depends_on": ["t1", "t1"],
                },
                {
                    "id": "t3",
                    "objective": "Resumir dados",
                    "agent": "data",
                    "depends_on": None,
                },
            ],
        }
        plan = parse_supervisor_plan(json.dumps(raw), specialists)
        assert plan.thought == "dividir"
        assert [r.id for r in plan.subtasks] == ["t1", "t2", "t3"]
        assert plan.subtasks[0].agent == "code"
        assert plan.subtasks[1].agent == "research"
        assert plan.subtasks[1].depends_on == ["t1"]
        assert plan.subtasks[2].title == "Resumir dados"
        assert plan.subtasks[0].title == "Primeira"
        assert parse_supervisor_plan(raw, specialists).to_dict() == plan.to_dict()
        assert (
            parse_supervisor_plan(plan, specialists).to_dict()
            == plan.to_dict()
        )
        # Texto com markdown ao redor é aceito.
        fenced = "```json\n" + json.dumps(raw) + "\n```"
        assert len(parse_supervisor_plan(fenced, specialists).subtasks) == 3

    @pytest.mark.parametrize(
        "response, message",
        [
            (123, "texto JSON"),
            ("sem json", "JSON"),
            ("{invalido", "JSON"),
            ("[]", "JSON"),
            ({"thought": "x"}, "subtarefas"),
            ({"thought": "x", "subtasks": []}, "subtarefas"),
            ({"thought": "x", "subtasks": "nope"}, "subtarefas"),
            ({"subtasks": ["x"]}, "objeto JSON"),
            ({"subtasks": [{"id": "1 ruim", "objective": "o", "agent": "code"}]}, "id inválido"),
            ({"subtasks": [{"id": "", "objective": "o", "agent": "code"}]}, "id inválido"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code"}, {"id": "t1", "objective": "o2", "agent": "code"}]}, "duplicado"),
            ({"subtasks": [{"id": "t1", "objective": "", "agent": "code"}]}, "objetivo"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": ""}]}, "agente"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "hacker"}]}, "desconhecido"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code", "depends_on": "t1"}]}, "lista"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code", "depends_on": [1]}]}, "dependência"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code", "depends_on": [""]}]}, "dependência"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code", "depends_on": ["t1"]}]}, "si mesma"),
            ({"subtasks": [{"id": "t1", "objective": "o", "agent": "code", "depends_on": ["t9"]}]}, "desconhecido"),
            ({"subtasks": [{"id": "a", "objective": "o", "agent": "code", "depends_on": ["b"]}, {"id": "b", "objective": "o", "agent": "code", "depends_on": ["a"]}]}, "cíclicas"),
            ({"subtasks": [{"id": "t1", "objective": "o" * 8001, "agent": "code"}]}, "8000"),
        ],
    )
    def test_parse_rejeita_planos_inseguros(self, response, message):
        with pytest.raises(SupervisorPlanError, match=message):
            parse_supervisor_plan(response, SpecialistRegistry())

    def test_parse_limita_quantidade_e_aceita_ciclo_com_caminho(self):
        specialists = SpecialistRegistry()
        many = {
            "subtasks": [
                {"id": f"t{i}", "objective": "o", "agent": "code"}
                for i in range(4)
            ]
        }
        with pytest.raises(SupervisorPlanError, match="limite"):
            parse_supervisor_plan(many, specialists, max_subtasks=3)
        # O limite físico (12) prevalece mesmo se o chamador pedir mais.
        many_hard = {
            "subtasks": [
                {"id": f"t{i}", "objective": "o", "agent": "code"}
                for i in range(13)
            ]
        }
        with pytest.raises(SupervisorPlanError, match="12"):
            parse_supervisor_plan(many_hard, specialists, max_subtasks=100)
        cycle = {
            "subtasks": [
                {"id": "a", "objective": "o", "agent": "code", "depends_on": ["c"]},
                {"id": "b", "objective": "o", "agent": "code", "depends_on": ["a"]},
                {"id": "c", "objective": "o", "agent": "code", "depends_on": ["b"]},
            ]
        }
        with pytest.raises(SupervisorPlanError) as excinfo:
            parse_supervisor_plan(cycle, specialists)
        assert "->" in str(excinfo.value)
        # Título longo é truncado e id é normalizado por strip.
        long_title = parse_supervisor_plan(
            {
                "subtasks": [
                    {
                        "id": " t1 ",
                        "title": "x" * 200,
                        "objective": "o",
                        "agent": "code",
                    }
                ]
            },
            specialists,
        )
        assert long_title.subtasks[0].id == "t1"
        assert len(long_title.subtasks[0].title) == 160

    def test_prompts_de_planejamento_e_resumo(self):
        registry = make_registry(RecorderTool("analyze_file"), RecorderTool("search_web"))
        plan_prompt = build_supervisor_plan_prompt(
            "objetivo x",
            SpecialistRegistry(),
            registry,
            max_subtasks=5,
            shared_context="- result:t0: ok",
        )
        assert "objetivo x" in plan_prompt
        assert "Maximo de 5 subtarefas" in plan_prompt
        assert "Memoria compartilhada existente:\n- result:t0: ok" in plan_prompt
        assert "analyze_file" in plan_prompt and "search_web" in plan_prompt
        assert '"role": "code"' in plan_prompt
        from core.agent import SubtaskRecord

        records = [
            SubtaskRecord(
                id="t1", title="A", objective="o", agent="code", status="completed", result="ok"
            ),
            SubtaskRecord(
                id="t2", title="B", objective="o", agent="research", status="failed", error="falhou"
            ),
        ]
        summary = build_supervisor_summary_prompt("objetivo x", records)
        assert "objetivo x" in summary
        assert "[t1] code | completed | A: ok" in summary
        assert "[t2] research | failed | B: falhou" in summary


# ---------------------------------------------------------------------------
# Execução do supervisor
# ---------------------------------------------------------------------------
class TestSupervisorExecution:
    def _common(self, registry=None, **kwargs):
        if registry is None:
            registry = make_registry(
                RecorderTool("analyze_file"),
                RecorderTool("search_web"),
                RecorderTool("sql_query"),
                RecorderTool("execute_powershell"),
            )
        task_manager = kwargs.pop("task_manager", TaskManager())
        history = kwargs.pop("history", ExecutionHistory())
        shared = kwargs.pop("shared_memory", SharedMemoryStore())
        checkpoints = kwargs.pop("checkpoints", CheckpointManager())
        supervisor = Supervisor(
            registry,
            kwargs.pop("ai_complete"),
            task_manager=task_manager,
            history=history,
            shared_memory=shared,
            checkpoints=checkpoints,
            **kwargs,
        )
        return supervisor, task_manager, history, shared, checkpoints

    def test_execucao_completa_delega_memoria_dependencias_e_checkpoints(self):
        timeline: list[tuple[str, str]] = []
        lock = threading.Lock()

        def analyze(args, ctx):
            with lock:
                timeline.append(("analyze", "start"))
            time.sleep(0.02)
            with lock:
                timeline.append(("analyze", "end"))
            return ToolResult(f"codigo:{args.get('path')}", "success")

        def sql(args, ctx):
            with lock:
                timeline.append(("sql", "start"))
            with lock:
                timeline.append(("sql", "end"))
            return ToolResult(f"dados:{args.get('query')}", "success")

        analyze_tool = RecorderTool("analyze_file", handler=analyze)
        search_tool = RecorderTool(
            "search_web", handler=lambda args, ctx: ToolResult("pesquisa:ok", "success")
        )
        sql_tool = RecorderTool("sql_query", handler=sql)
        registry = make_registry(analyze_tool, search_tool, sql_tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "analisar codigo", "code", title="Codigo"),
                    subtask("t2", "pesquisar algo", "research"),
                    subtask("t3", "consultar dados", "data", ["t1"]),
                ]
            ),
            objective_responses={
                "analisar codigo": [
                    action_plan("analyze_file", {"path": "app.py"}),
                    done_plan("analise concluida"),
                ],
                "pesquisar algo": [
                    action_plan("search_web", {"msg": "q"}),
                    done_plan("pesquisa concluida"),
                ],
                "consultar dados": [
                    action_plan("sql_query", {"query": "select 1"}),
                    done_plan("dados concluidos"),
                ],
            },
            summary="Resumo geral do supervisor",
        )
        events: list[tuple[str, dict[str, Any]]] = []
        supervisor, task_manager, history, shared, checkpoints = self._common(
            registry,
            ai_complete=fake,
            max_parallel=2,
            on_event=lambda name, data: events.append((name, dict(data))),
        )
        ctx = ToolContext(
            username="alice", run_id="run-sup-1", task_id="task-sup-1"
        )
        result = supervisor.run("objetivo multiagente", ctx)

        assert result.state == "completed"
        assert result.content == "Resumo geral do supervisor"
        assert result.task_id == "task-sup-1"
        assert result.run_id == "run-sup-1"
        assert result.objective == "objetivo multiagente"
        assert result.error == ""
        assert result.max_parallel == 2
        assert result.resumed_from is None
        assert [item["id"] for item in result.subtasks] == ["t1", "t2", "t3"]
        assert all(item["status"] == "completed" for item in result.subtasks)
        by_id = {item["id"]: item for item in result.subtasks}
        assert by_id["t1"]["agent"] == "code"
        assert by_id["t1"]["result"] == "analise concluida"
        assert by_id["t1"]["steps"] == 2
        # Dependência respeitada: a consulta inicia após a análise terminar.
        assert timeline.index(("sql", "start")) > timeline.index(("analyze", "end"))
        # Prompt da subtarefa dependente recebe o contexto compartilhado.
        t3_prompt = next(
            prompt
            for prompt in fake.prompts
            if "Objetivo: consultar dados" in prompt
        )
        assert "Memoria compartilhada da equipe" in t3_prompt
        assert "result:t1" in t3_prompt
        assert "analise concluida" in t3_prompt
        assert "Papel especializado:\nVoce e o agente DATA" in t3_prompt

        # Tarefa oficial do supervisor concluída.
        task = task_manager.get("task-sup-1")
        assert task is not None
        assert task.state == TaskState.COMPLETED
        assert task.result == "Resumo geral do supervisor"
        assert task.metadata["kind"] == "supervisor"
        assert task.metadata["run_id"] == "run-sup-1"
        assert task.steps == 6
        assert task.transitions[0] == "planning"
        assert task.transitions[-1] == "completed"

        # Histórico persistido por subtarefa com run/task próprios.
        all_records = history.all()
        assert len(all_records) == 3
        assert {record.username for record in all_records} == {"alice"}
        assert {record.tool_name for record in all_records} == {
            "analyze_file",
            "search_web",
            "sql_query",
        }
        child_runs = {by_id[key]["run_id"] for key in by_id}
        assert len(child_runs) == 3
        assert all(
            history.list_for_run(by_id[key]["run_id"])
            for key in by_id
        )

        # Memória compartilhada isolada por usuário/namespace da tarefa.
        namespace = task_namespace("task-sup-1")
        entries = shared.list(namespace, username="alice")
        assert [entry.key for entry in entries] == [
            "result:t1",
            "result:t2",
            "result:t3",
        ]
        values = {entry.key: entry.value for entry in entries}
        assert values["result:t1"]["result"] == "analise concluida"
        assert values["result:t1"]["agent"] == "code"
        assert values["result:t2"]["agent"] == "research"
        assert values["result:t3"]["result"] == "dados concluidos"
        assert shared.list(namespace, username="bob") == []

        # Checkpoints: plano, após cada subtarefa e final.
        assert len(result.checkpoints) >= 5
        assert result.checkpoints == supervisor.checkpoints
        final_checkpoint = checkpoints.get(result.checkpoints[-1], username="alice")
        assert final_checkpoint is not None
        assert final_checkpoint.label == "final"
        assert final_checkpoint.state == "completed"
        payload = final_checkpoint.payload
        assert payload["state"] == "completed"
        assert payload["result"] == "Resumo geral do supervisor"
        assert payload["plan"]["subtasks"][0]["id"] == "t1"
        assert len(payload["subtasks"]) == 3
        assert payload["shared_memory"]["entries"]["result:t1"]["result"] == "analise concluida"
        assert checkpoints.get(result.checkpoints[-1], username="bob") is None

        event_names = [name for name, _ in events]
        assert event_names[0] == "supervisor.started"
        assert "supervisor.plan" in event_names
        assert event_names.count("agent.started") == 3
        assert event_names.count("agent.done") == 3
        assert event_names[-1] == "supervisor.completed"
        assert event_names.count("checkpoint.saved") >= 5
        assert "tool.execution.started" in event_names
        tool_events = [
            data for name, data in events if name == "tool.execution.started"
        ]
        assert all(data.get("subtask_id") for data in tool_events)
        assert all(data.get("agent") in ("code", "research", "data") for data in tool_events)
        agent_done = [data for name, data in events if name == "agent.done"]
        assert all(data["status"] == "completed" for data in agent_done)
        assert all(data["result"] for data in agent_done)
        # Prompt do supervisor recebeu especialistas/ferramentas e o resumo final
        # foi pedido ao modelo.
        assert fake.plan_calls == 1
        assert fake.supervisor_summary_calls == 1
        assert "analyze_file" in fake.plan_prompts[0]
        assert "[t1] code | completed | Codigo: analise concluida" in fake.summary_prompts[0]

    def test_falha_parcial_continue_pula_dependentes_e_persiste_estado(self):
        analyze_tool = RecorderTool("analyze_file")
        fail_tool = RecorderTool(
            "search_web",
            handler=lambda args, ctx: (_ for _ in ()).throw(
                RuntimeError("busca indisponivel")
            ),
        )
        sql_tool = RecorderTool("sql_query")
        registry = make_registry(analyze_tool, fail_tool, sql_tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "analisar codigo", "code"),
                    subtask("t2", "pesquisar algo", "research"),
                    subtask("t3", "consultar dados", "data", ["t2"]),
                    subtask("t4", "outra analise", "code"),
                ]
            ),
            objective_responses={
                "analisar codigo": [
                    action_plan("analyze_file", {"msg": "a"}),
                    done_plan("analise ok"),
                ],
                "pesquisar algo": [
                    action_plan("search_web", {"msg": "a"}),
                    "isso nao e json",
                ],
                "consultar dados": [
                    action_plan("sql_query", {"msg": "a"}),
                    done_plan("dados ok"),
                ],
                "outra analise": [
                    action_plan("analyze_file", {"msg": "b"}),
                    done_plan("outra ok"),
                ],
            },
        )
        supervisor, task_manager, history, shared, checkpoints = self._common(
            registry,
            ai_complete=fake,
            max_parallel=1,
            failure_policy="continue",
        )
        result = supervisor.run(
            "objetivo com falha",
            ToolContext(username="alice", run_id="run-fail", task_id="task-fail"),
        )

        assert result.state == "failed"
        assert result.error.startswith("Subtarefas falharam")
        assert "t2" in result.error
        statuses = {item["id"]: item for item in result.subtasks}
        assert statuses["t1"]["status"] == "completed"
        assert statuses["t2"]["status"] == "failed"
        assert statuses["t3"]["status"] == "skipped"
        assert "t2" in statuses["t3"]["error"]
        assert statuses["t4"]["status"] == "completed"
        assert len(analyze_tool.calls) == 2
        assert sql_tool.calls == []
        assert fail_tool.calls == [{"msg": "a"}]
        assert fake.supervisor_summary_calls == 0

        task = task_manager.get("task-fail")
        assert task is not None
        assert task.state == TaskState.FAILED
        assert task.error == result.error

        final = checkpoints.get(result.checkpoints[-1], username="alice")
        assert final is not None
        assert final.state == "failed"
        assert final.label == "final"
        payload = final.payload
        assert payload["error"] == result.error
        assert payload["subtasks"][1]["status"] == "failed"
        assert payload["subtasks"][2]["status"] == "skipped"
        # Resultados concluídos continuam disponíveis; falha/skip não.
        entries = shared.list(task_namespace("task-fail"), username="alice")
        assert [entry.key for entry in entries] == ["result:t1", "result:t4"]

    def test_fail_fast_nao_inicia_novas_subtarefas(self):
        fail_tool = RecorderTool(
            "analyze_file",
            handler=lambda args, ctx: (_ for _ in ()).throw(
                RuntimeError("falha imediata")
            ),
        )
        other_tool = RecorderTool("search_web")
        registry = make_registry(fail_tool, other_tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "falhar", "code"),
                    subtask("t2", "pesquisar", "research"),
                ]
            ),
            objective_responses={
                "falhar": [
                    action_plan("analyze_file", {}),
                    "json invalido",
                ],
                "pesquisar": [
                    action_plan("search_web", {}),
                    done_plan("nunca"),
                ],
            },
        )
        supervisor, task_manager, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            max_parallel=1,
            failure_policy="fail_fast",
        )
        result = supervisor.run("falha rapida", ToolContext(username="alice"))
        assert result.state == "failed"
        by_id = {item["id"]: item for item in result.subtasks}
        assert by_id["t1"]["status"] == "failed"
        assert by_id["t2"]["status"] == "skipped"
        assert "fail_fast" in by_id["t2"]["error"]
        assert other_tool.calls == []
        assert "pesquisar" not in fake.objective_calls

    def test_plano_invalido_ou_planejador_com_erro_falha_sem_checkpoint(self):
        registry = make_registry(RecorderTool("analyze_file"))
        for plan_response in (
            "resposta sem json",
            plan_json([subtask("t1", "x", "hacker")]),
            lambda prompt: (_ for _ in ()).throw(RuntimeError("IA fora do ar")),
        ):
            events: list[str] = []
            fake = FakeSupervisorAI(plan_response=plan_response)
            supervisor, task_manager, _, shared, checkpoints = self._common(
                registry,
                ai_complete=fake,
                on_event=lambda name, data, acc=events: acc.append(name),
            )
            result = supervisor.run(
                "planejar", ToolContext(username="alice", run_id="run-plan", task_id="task-plan")
            )
            assert result.state == "failed"
            assert result.content == result.error
            assert result.subtasks == []
            assert result.checkpoints == []
            assert supervisor.state == SupervisorState.FAILED
            assert checkpoints.count_for_task("task-plan", username="alice") == 0
            assert shared.list(task_namespace("task-plan"), username="alice") == []
            task = task_manager.get("task-plan")
            assert task is not None and task.state == TaskState.FAILED
            assert "supervisor.plan" not in events
            assert "supervisor.failed" in events
            assert "supervisor.started" in events

    def test_cancelamento_previo_e_durante_execucao(self):
        # Antes de planejar: não chama IA e não cria checkpoint.
        tool = RecorderTool("echo")
        registry = make_registry(tool)
        fake = FakeSupervisorAI(plan_response=plan_json([subtask("t1", "x")]))
        supervisor, task_manager, _, _, checkpoints = self._common(
            registry, ai_complete=fake
        )
        cancel_event = threading.Event()
        cancel_event.set()
        ctx = ToolContext(
            username="alice",
            run_id="run-pre-cancel",
            task_id="task-pre-cancel",
            cancel_event=cancel_event,
        )
        result = supervisor.run("cancelar antes", ctx)
        assert result.state == "cancelled"
        assert result.content == "Execução multiagente cancelada."
        assert result.error == "cancelled"
        assert fake.plan_calls == 0
        assert checkpoints.count_for_task("task-pre-cancel", username="alice") == 0
        assert task_manager.get("task-pre-cancel").state == TaskState.CANCELLED
        assert supervisor.cancel() is False  # terminal
        assert Supervisor(registry, fake).cancel() is False  # sem execução

        # Durante execução: cancela token pai e interrompe subtarefa/pendentes.
        started = threading.Event()
        manager = CancellationManager()

        def wait_cancel(args, ctx_tool):
            started.set()
            deadline = time.monotonic() + 3.0
            while not ctx_tool.cancel_event.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            return ToolResult("encerrou", "success")

        slow_tool = RecorderTool("analyze_file", handler=wait_cancel)
        other_tool = RecorderTool("search_web")
        registry2 = make_registry(slow_tool, other_tool)
        fake2 = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "demorar", "code"),
                    subtask("t2", "depois", "research"),
                ]
            ),
            objective_responses={
                "demorar": [action_plan("analyze_file", {}), done_plan("tarde")],
                "depois": [action_plan("search_web", {}), done_plan("nunca")],
            },
        )
        events: list[str] = []
        sup2, tm2, _, _, cps2 = self._common(
            registry2,
            ai_complete=fake2,
            cancellation_manager=manager,
            max_parallel=1,
            on_event=lambda name, data: events.append(name),
        )
        holder: dict[str, Any] = {}

        def run_sup():
            holder["result"] = sup2.run(
                "cancelar durante",
                ToolContext(username="alice", run_id="run-cancel", task_id="task-cancel"),
            )

        worker = threading.Thread(target=run_sup)
        worker.start()
        assert started.wait(timeout=5)
        assert sup2.cancel() is True
        worker.join(timeout=5)
        assert not worker.is_alive()
        cancelled = holder["result"]
        assert cancelled.state == "cancelled"
        assert cancelled.error == "cancelled"
        by_id = {item["id"]: item for item in cancelled.subtasks}
        assert by_id["t1"]["status"] == "cancelled"
        assert by_id["t2"]["status"] == "cancelled"
        assert other_tool.calls == []
        assert manager.is_cancelled("run-cancel") is True
        assert tm2.get("task-cancel").state == TaskState.CANCELLED
        assert "supervisor.cancelled" in events
        final = cps2.get(cancelled.checkpoints[-1], username="alice")
        assert final is not None and final.state == "cancelled"
        assert sup2.cancel() is False

    def test_retomada_executa_apenas_pendentes_e_restaura_memoria(self):
        analyze_tool = RecorderTool("analyze_file")
        state = {"search_calls": 0}

        def search(args, ctx):
            state["search_calls"] += 1
            if state["search_calls"] == 1:
                raise RuntimeError("busca fora do ar")
            return ToolResult("busca recuperada", "success")

        search_tool = RecorderTool("search_web", handler=search)
        sql_tool = RecorderTool("sql_query")
        registry = make_registry(analyze_tool, search_tool, sql_tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "analisar codigo", "code"),
                    subtask("t2", "pesquisar algo", "research", ["t1"]),
                    subtask("t3", "consultar dados", "data", ["t2"]),
                ]
            ),
            objective_responses={
                "analisar codigo": [
                    action_plan("analyze_file", {"msg": "a"}),
                    done_plan("analise ok"),
                ],
                "pesquisar algo": [
                    action_plan("search_web", {"msg": "a"}),
                    "nao json",  # 1ª execução falha
                    action_plan("search_web", {"msg": "a"}),
                    done_plan("pesquisa ok"),
                ],
                "consultar dados": [
                    action_plan("sql_query", {"msg": "a"}),
                    done_plan("dados ok"),
                ],
            },
            summary="Resumo retomado",
        )
        task_manager = TaskManager()
        history = ExecutionHistory()
        shared = SharedMemoryStore()
        checkpoints = CheckpointManager()
        supervisor, _, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            task_manager=task_manager,
            history=history,
            shared_memory=shared,
            checkpoints=checkpoints,
            max_parallel=1,
        )
        ctx = ToolContext(
            username="alice", run_id="run-orig", task_id="task-orig"
        )
        first = supervisor.run("objetivo original", ctx)
        assert first.state == "failed"
        assert {item["id"]: item["status"] for item in first.subtasks} == {
            "t1": "completed",
            "t2": "failed",
            "t3": "skipped",
        }
        assert len(analyze_tool.calls) == 1
        assert state["search_calls"] == 1
        assert sql_tool.calls == []
        first_calls = {
            "analyze": len(analyze_tool.calls),
            "search": state["search_calls"],
            "sql": len(sql_tool.calls),
            "plan": fake.plan_calls,
            "t1_ai": fake.objective_calls.get("analisar codigo"),
        }
        first_checkpoint_id = first.checkpoints[-1]
        old_checkpoint = checkpoints.get(first_checkpoint_id, username="alice")
        assert old_checkpoint is not None and old_checkpoint.state == "failed"
        assert old_checkpoint.payload["shared_memory"]["entries"]["result:t1"]["result"] == "analise ok"

        # Retomada com novo contexto/instância reutilizando os mesmos serviços.
        resumed_sup, _, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            task_manager=task_manager,
            history=history,
            shared_memory=shared,
            checkpoints=checkpoints,
            max_parallel=1,
        )
        resumed = resumed_sup.resume(
            first_checkpoint_id,
            ToolContext(username="alice", run_id="run-resume", task_id="task-resume"),
        )
        assert resumed.state == "completed"
        assert resumed.content == "Resumo retomado"
        assert resumed.resumed_from == first_checkpoint_id
        assert resumed.task_id == "task-resume"
        assert resumed.run_id == "run-resume"
        assert resumed.objective == "objetivo original"
        assert {item["id"]: item["status"] for item in resumed.subtasks} == {
            "t1": "completed",
            "t2": "completed",
            "t3": "completed",
        }
        by_id = {item["id"]: item for item in resumed.subtasks}
        assert by_id["t1"]["result"] == "analise ok"
        assert by_id["t1"]["task_id"] == first.subtasks[0]["task_id"]
        assert by_id["t2"]["result"] == "pesquisa ok"
        assert by_id["t3"]["result"] == "dados ok"

        # Subtarefa concluída não repetiu ferramenta nem IA; planejador do
        # supervisor não foi chamado de novo; falha anterior executou de novo.
        assert len(analyze_tool.calls) == first_calls["analyze"]
        assert fake.objective_calls.get("analisar codigo") == first_calls["t1_ai"]
        assert state["search_calls"] == 2
        assert len(sql_tool.calls) == 1
        assert fake.plan_calls == first_calls["plan"]
        assert fake.supervisor_summary_calls == 1

        # Memória restaurada e ampliada com as novas subtarefas.
        entries = {
            entry.key: entry.value
            for entry in shared.list(task_namespace("task-resume"), username="alice")
        }
        assert set(entries) == {"result:t1", "result:t2", "result:t3"}
        assert entries["result:t1"]["result"] == "analise ok"
        assert entries["result:t2"]["result"] == "pesquisa ok"
        assert entries["result:t3"]["result"] == "dados ok"
        assert task_manager.get("task-orig").state == TaskState.FAILED
        assert task_manager.get("task-resume").state == TaskState.COMPLETED
        # Checkpoint antigo permanece íntegro.
        still_old = checkpoints.get(first_checkpoint_id, username="alice")
        assert still_old.state == "failed" and still_old.payload == old_checkpoint.payload
        new_final = checkpoints.get(resumed.checkpoints[-1], username="alice")
        assert new_final is not None
        assert new_final.state == "completed"
        assert new_final.payload["resumed_from"] == first_checkpoint_id

    def test_retomada_de_checkpoint_ja_concluido_nao_reexecuta_nada(self):
        tool = RecorderTool("analyze_file")
        fake = FakeSupervisorAI(
            plan_response=plan_json([subtask("t1", "analisar", "code")]),
            objective_responses={
                "analisar": [
                    action_plan("analyze_file", {}),
                    done_plan("analise pronta"),
                ]
            },
            summary="Resumo concluido",
        )
        shared = SharedMemoryStore()
        checkpoints = CheckpointManager()
        supervisor, task_manager, _, _, _ = self._common(
            make_registry(tool),
            ai_complete=fake,
            shared_memory=shared,
            checkpoints=checkpoints,
        )
        first = supervisor.run(
            "objetivo", ToolContext(username="alice", run_id="r1", task_id="t1")
        )
        assert first.state == "completed"
        calls_before = (fake.plan_calls, fake.supervisor_summary_calls, dict(fake.objective_calls), len(tool.calls))
        checkpoint_id = first.checkpoints[-1]

        resumed_sup, _, _, _, _ = self._common(
            make_registry(tool),
            ai_complete=fake,
            task_manager=task_manager,
            shared_memory=shared,
            checkpoints=checkpoints,
        )
        resumed = resumed_sup.resume(
            checkpoint_id,
            ToolContext(username="alice", run_id="r2", task_id="t2"),
        )
        assert resumed.state == "completed"
        assert resumed.content == "Resumo concluido"
        assert resumed.resumed_from == checkpoint_id
        assert [item["status"] for item in resumed.subtasks] == ["completed"]
        assert calls_before == (
            fake.plan_calls,
            fake.supervisor_summary_calls,
            fake.objective_calls,
            len(tool.calls),
        )
        assert task_manager.get("t2").state == TaskState.COMPLETED

    def test_retomada_reutilizando_contexto_cancelado_e_ids_terminais(self):
        state = {"search_calls": 0}

        def search(args, ctx):
            state["search_calls"] += 1
            if state["search_calls"] == 1:
                raise RuntimeError("falha inicial")
            return ToolResult("ok depois", "success")

        analyze_tool = RecorderTool("analyze_file")
        search_tool = RecorderTool("search_web", handler=search)
        registry = make_registry(analyze_tool, search_tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "analisar", "code"),
                    subtask("t2", "buscar", "research", ["t1"]),
                ]
            ),
            objective_responses={
                "analisar": [
                    action_plan("analyze_file", {}),
                    done_plan("analise ok"),
                ],
                "buscar": [
                    action_plan("search_web", {}),
                    "falha no plano",
                    action_plan("search_web", {}),
                    done_plan("busca ok"),
                ],
            },
            summary="Resumo apos retomar",
        )
        task_manager = TaskManager()
        checkpoints = CheckpointManager()
        supervisor, _, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            task_manager=task_manager,
            checkpoints=checkpoints,
            max_parallel=1,
        )
        ctx = ToolContext(
            username="alice", run_id="run-reuse", task_id="task-reuse"
        )
        first = supervisor.run("reutilizar", ctx)
        assert first.state == "failed"
        assert ctx.cancel_event is not None and not ctx.cancel_event.cancelled
        ctx.cancel_event.cancel()
        checkpoint_id = first.checkpoints[-1]

        resumed = supervisor.resume(checkpoint_id, ctx)
        assert resumed.state == "completed"
        assert resumed.content == "Resumo apos retomar"
        assert resumed.task_id != "task-reuse"
        assert resumed.run_id != "run-reuse"
        assert ctx.run_id == resumed.run_id
        assert ctx.task_id == resumed.task_id
        assert ctx.cancel_event is not None and not ctx.cancel_event.cancelled
        assert state["search_calls"] == 2
        assert task_manager.get("task-reuse").state == TaskState.FAILED
        assert task_manager.get(resumed.task_id).state == TaskState.COMPLETED

    def test_retomada_rejeita_checkpoint_ausente_de_outro_usuario_ou_invalido(self):
        tool = RecorderTool("analyze_file")
        registry = make_registry(tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json([subtask("t1", "x", "code")]),
            objective_responses={"x": [done_plan("nunca")]},
        )
        shared = SharedMemoryStore()
        checkpoints = CheckpointManager()
        supervisor, task_manager, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            shared_memory=shared,
            checkpoints=checkpoints,
        )
        # Checkpoint de outro dono.
        foreign = checkpoints.save(
            "task-foreign",
            "run-foreign",
            "alice",
            "completed",
            {
                "objective": "segredo de alice",
                "plan": {"thought": "x", "subtasks": [subtask("t1", "x", "code")]},
                "subtasks": [],
            },
            objective="segredo de alice",
        )
        result = supervisor.resume(
            foreign.checkpoint_id, ToolContext(username="bob")
        )
        assert result.state == "failed"
        assert "não encontrado" in result.error
        assert "segredo" not in result.content
        assert result.subtasks == []
        assert tool.calls == []
        assert fake.plan_calls == 0

        # Checkpoint inexistente.
        missing = Supervisor(registry, fake, checkpoints=checkpoints).resume(
            "nao-existe", ToolContext(username="alice")
        )
        assert missing.state == "failed"
        assert "não encontrado" in missing.error

        # Checkpoint inválido de autoria do próprio usuário.
        for bad_payload in (
            {"objective": "o"},
            {"plan": "nao-dict", "objective": "o"},
            {
                "plan": {"thought": "x", "subtasks": [subtask("t1", "o", "code")]},
                "subtasks": [{"id": "t1", "status": "status_invalido"}],
            },
            {
                "plan": {"thought": "x", "subtasks": [subtask("t1", "o", "code")]},
                "subtasks": [],
                "shared_memory": "nao-dict",
            },
        ):
            invalid = checkpoints.save(
                "task-invalid", "run-invalid", "alice", "running", bad_payload
            )
            bad = Supervisor(
                registry, fake, shared_memory=shared, checkpoints=checkpoints
            ).resume(invalid.checkpoint_id, ToolContext(username="alice"))
            assert bad.state == "failed"
            assert "Checkpoint inválido" in bad.error
            assert bad.checkpoints == []
            assert fake.plan_calls == 0
            assert tool.calls == []

    def test_resultado_clipado_na_memoria_e_nos_checkpoints(self):
        huge = "x" * 15_000
        tool = RecorderTool(
            "analyze_file",
            handler=lambda args, ctx: ToolResult(huge, "success"),
        )
        registry = make_registry(tool)
        shared = SharedMemoryStore(max_value_chars=13_000)
        checkpoints = CheckpointManager()
        fake = FakeSupervisorAI(
            plan_response=plan_json([subtask("t1", "gerar gigante", "code")]),
            objective_responses={
                "gerar gigante": [
                    action_plan("analyze_file", {}),
                    done_plan("final " + huge),
                ]
            },
            summary="resumo",
        )
        supervisor, _, _, _, _ = self._common(
            registry,
            ai_complete=fake,
            shared_memory=shared,
            checkpoints=checkpoints,
        )
        result = supervisor.run("saida grande", ToolContext(username="alice"))
        assert result.state == "completed"
        entries = shared.list(task_namespace(result.task_id), username="alice")
        assert len(entries) == 1
        stored_result = entries[0].value["result"]
        assert stored_result.endswith("[truncado]")
        assert len(stored_result) < len(huge)
        final = checkpoints.get(result.checkpoints[-1], username="alice")
        assert final is not None
        assert final.payload["result"] == "resumo"
        assert len(final.payload["subtasks"][0]["result"]) <= 12_000 + 50
        assert final.payload["subtasks"][0]["result"].endswith(
            "[truncado no checkpoint]"
        )

    def test_limites_e_validacao_do_supervisor(self):
        tool = RecorderTool("echo")
        registry = make_registry(tool)
        ai = scripted_ai([])
        with pytest.raises(ValueError):
            Supervisor(registry, ai, failure_policy="invalida")
        with pytest.raises(ValueError):
            Supervisor(registry, ai, subtask_timeout_seconds=0)
        sup = Supervisor(
            registry,
            ai,
            max_parallel=99,
            max_subtasks=99,
            subtask_timeout_seconds=None,
        )
        assert sup.max_parallel == HARD_MAX_PARALLEL
        assert sup.failure_policy == "continue"
        status = sup.get_status()
        assert status["state"] == "idle"
        assert status["task_id"] == ""
        assert status["plan"] is None
        assert status["subtasks"] == []
        assert status["max_parallel"] == HARD_MAX_PARALLEL
        assert sup.objective == ""
        assert sup.records == []
        assert sup.run(  # objetivo vazio ainda é responsabilidade do chamador/API
            "", ToolContext(username="alice", run_id="r", task_id="t")
        ).state == "failed"


# ---------------------------------------------------------------------------
# Integração no orquestrador
# ---------------------------------------------------------------------------
class TestOrchestratorIntegration:
    def _setup_orch(self, core_env, monkeypatch):
        orch = core_env.resolve("agent_orchestrator")
        analyze = RecorderTool("analyze_file")
        orch.registry.register(analyze)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "analisar", "code"),
                    subtask("t2", "consultar", "data", ["t1"]),
                ]
            ),
            objective_responses={
                "analisar": [
                    action_plan("analyze_file", {"msg": "a"}),
                    done_plan("analise ok"),
                ],
                "consultar": [
                    action_plan("analyze_file", {"msg": "b"}),
                    done_plan("consulta ok"),
                ],
            },
            summary="Resumo orquestrado",
        )
        monkeypatch.setattr(orch, "_get_ai_complete", lambda: fake)
        return orch, analyze, fake

    def test_servicos_registrados_e_persistencia_sqlite(self, core_env):
        assert core_env.has("shared_memory")
        assert core_env.has("shared_memory_store")
        assert core_env.has("checkpoint_manager")
        assert core_env.has("specialist_registry")
        assert core_env.has("agent_orchestrator")
        assert core_env.has("shared_memory_repository")
        assert core_env.has("checkpoint_repository")
        orch = core_env.resolve("agent_orchestrator")
        assert core_env.resolve("shared_memory") is core_env.resolve("shared_memory_store")
        assert core_env.resolve("shared_memory") is orch.shared_memory
        assert core_env.resolve("checkpoint_manager") is orch.checkpoints
        assert core_env.resolve("specialist_registry") is orch.specialists

    def test_run_supervisor_task_eventos_e_persistencia(self, core_env, monkeypatch):
        orch, analyze, fake = self._setup_orch(core_env, monkeypatch)
        events = []
        core_env.event_bus.subscribe(
            "supervisor.ran", lambda event: events.append(event)
        )
        task = orch.run_supervisor_task(
            "objetivo orquestrado",
            "alice",
            max_parallel=2,
        )
        assert task.username == "alice"
        assert task.state == TaskState.COMPLETED
        assert task.result == "Resumo orquestrado"
        assert task.objective == "objetivo orquestrado"
        assert task.metadata["kind"] == "supervisor"
        run_id = task.metadata["run_id"]
        assert run_id
        assert task.steps == 4
        assert len(analyze.calls) == 2
        assert orch.last_supervisor is not None
        assert orch.last_supervisor.state == SupervisorState.COMPLETED
        assert len(events) == 1
        event = events[0]
        assert event.name == "supervisor.ran"
        assert event.data["task_id"] == task.task_id
        assert event.data["run_id"] == run_id
        assert event.data["username"] == "alice"
        assert event.data["state"] == "completed"
        assert event.data["subtasks"] == 2
        assert event.data["content"] == "Resumo orquestrado"
        assert event.data["checkpoints"]
        assert event.data["resumed_from"] is None

        # Persistência real via repositórios SQLite registrados no container.
        memory_repo = core_env.resolve("shared_memory_repository")
        stored = SharedMemoryStore(memory_repo).list(
            task_namespace(task.task_id), username="alice"
        )
        assert [entry.key for entry in stored] == ["result:t1", "result:t2"]
        checkpoint_repo = core_env.resolve("checkpoint_repository")
        records = checkpoint_repo.list_for_task(task.task_id, "alice")
        assert records and records[0]["state"] == "completed"
        assert checkpoint_repo.list_for_task(task.task_id, "bob") == []
        assert orch.list_checkpoints(task.task_id, "alice")
        assert orch.list_checkpoints(task.task_id, "bob") == []
        checkpoint_id = orch.list_checkpoints(task.task_id, "alice")[0].checkpoint_id
        assert orch.get_checkpoint(checkpoint_id, "alice") is not None
        assert orch.get_checkpoint(checkpoint_id, "bob") is None
        runs = orch.history.all()
        assert len(runs) == 2
        assert {record.username for record in runs} == {"alice"}
        db_task = orch.get_task(task.task_id)
        assert db_task is task
        # Tarefa também persistida em agent_tasks pelo repository.
        from core.database.repository import BaseRepository

        assert BaseRepository().count(
            "agent_tasks", "id = ?", (task.task_id,)
        ) == 1

    def test_resume_supervisor_task_e_isolamento_de_dono(self, core_env, monkeypatch):
        orch, analyze, fake = self._setup_orch(core_env, monkeypatch)
        events = []
        core_env.event_bus.subscribe(
            "supervisor.ran", lambda event: events.append(event)
        )
        first = orch.run_supervisor_task("objetivo", "alice")
        assert first.state == TaskState.COMPLETED
        checkpoint_id = orch.list_checkpoints(first.task_id, "alice")[0].checkpoint_id
        calls_before = len(analyze.calls)
        plan_calls_before = fake.plan_calls

        resumed_task = orch.resume_supervisor_task(
            checkpoint_id, "alice", objective="ignorado"
        )
        assert resumed_task.state == TaskState.COMPLETED
        assert resumed_task.task_id != first.task_id
        assert resumed_task.result == first.result
        assert len(analyze.calls) == calls_before
        assert fake.plan_calls == plan_calls_before
        assert events[-1].data["resumed_from"] == checkpoint_id
        assert events[-1].data["task_id"] == resumed_task.task_id
        assert orch.list_checkpoints(resumed_task.task_id, "alice")

        # Outro usuário não consegue retomar o checkpoint de alice.
        foreign = orch.resume_supervisor(checkpoint_id, "bob")
        assert foreign.state == "failed"
        assert "não encontrado" in foreign.error
        assert len(analyze.calls) == calls_before
        assert events[-1].data["username"] == "bob"
        assert events[-1].data["state"] == "failed"

    def test_cancel_task_propaga_para_supervisor_ativo(self, core_env, monkeypatch):
        orch = core_env.resolve("agent_orchestrator")
        started = threading.Event()

        def wait_cancel(args, ctx):
            started.set()
            deadline = time.monotonic() + 3.0
            while not ctx.cancel_event.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
            return ToolResult("parou", "success")

        tool = RecorderTool("analyze_file", handler=wait_cancel)
        orch.registry.register(tool)
        fake = FakeSupervisorAI(
            plan_response=plan_json(
                [
                    subtask("t1", "esperar", "code"),
                    subtask("t2", "depois", "data", ["t1"]),
                ]
            ),
            objective_responses={
                "esperar": [action_plan("analyze_file", {}), done_plan("x")],
                "depois": [done_plan("y")],
            },
        )
        monkeypatch.setattr(orch, "_get_ai_complete", lambda: fake)
        events = []
        core_env.event_bus.subscribe(
            "supervisor.ran", lambda event: events.append(event)
        )
        holder: dict[str, Any] = {}

        def run():
            holder["result"] = orch.run_supervisor(
                "cancelar via orquestrador",
                "alice",
                run_id="run-cancel-orch",
                task_id="task-cancel-orch",
                max_parallel=1,
            )

        worker = threading.Thread(target=run)
        worker.start()
        assert started.wait(timeout=5)
        assert orch.cancel_task("task-cancel-orch") is True
        worker.join(timeout=5)
        assert not worker.is_alive()
        result = holder["result"]
        assert result.state == "cancelled"
        assert task_cancelled(result)
        task = orch.get_task("task-cancel-orch")
        assert task is not None
        assert task.state == TaskState.CANCELLED
        assert task.metadata["run_id"] == "run-cancel-orch"
        assert orch.cancellation_manager.is_cancelled("run-cancel-orch") is True
        assert events and events[-1].data["state"] == "cancelled"
        assert events[-1].data["task_id"] == "task-cancel-orch"
        assert result.subtasks[0]["status"] == "cancelled"
        assert result.subtasks[1]["status"] == "cancelled"
        assert orch.cancel_task("inexistente") is False

    def test_supervisor_exige_ferramentas_disponiveis(self, core_env, monkeypatch):
        orch = core_env.resolve("agent_orchestrator")
        from core.agent import legacy_adapter

        def sem_dependencias(registry):
            raise ImportError("dependencias ausentes")

        monkeypatch.setattr(legacy_adapter, "register_legacy_tools", sem_dependencias)
        assert len(orch.registry) == 0
        with pytest.raises(RuntimeError, match="Nenhuma ferramenta"):
            orch.run_supervisor("x", "alice")
        with pytest.raises(RuntimeError, match="Nenhuma ferramenta"):
            orch.resume_supervisor("cp", "alice")


def task_cancelled(result):
    return any(
        item.get("status") == "cancelled" for item in result.subtasks
    )


# ---------------------------------------------------------------------------
# API / SSE do supervisor
# ---------------------------------------------------------------------------
DESKTOP_TOKEN = "desktop-ephemeral-token-p3"


@pytest.fixture
def desktop_client(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "desktop_p3.sqlite3"))
    monkeypatch.setenv("RYO_DESKTOP_TOKEN", DESKTOP_TOKEN)
    monkeypatch.setenv("RYO_DESKTOP_USER", "desktop_p3")
    monkeypatch.setenv("SECRET_KEY", "test-secret-p3")

    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import database.sqlite.schema as legacy_schema

    legacy_schema._database_initialized_new = False
    import core

    core._core_container = None
    from api.server import app

    with TestClient(app) as client:
        yield client
    core._core_container = None
    reset_memory_connections()


try:
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    TestClient = None


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DESKTOP_TOKEN}"}


def _parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for block in text.strip().split("\n\n"):
        event = "message"
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event, json.loads("\n".join(data_lines))))
    return events


class TestSupervisorAPI:
    def _install_orch(self, monkeypatch, objective_responses=None, plan=None):
        from core import get_container

        orch = get_container().resolve("agent_orchestrator")
        tool = RecorderTool("analyze_file")
        orch.registry.register(tool)
        fake = FakeSupervisorAI(
            plan_response=plan
            or plan_json([subtask("t1", "analisar arquivo", "code")]),
            objective_responses=objective_responses
            or {
                "analisar arquivo": [
                    action_plan("analyze_file", {"msg": "app.py"}),
                    done_plan("codigo analisado"),
                ]
            },
            summary="Resumo via API",
        )
        monkeypatch.setattr(orch, "_get_ai_complete", lambda: fake)
        return orch, tool, fake

    def test_supervisor_stream_autenticacao_e_rbac(self, desktop_client):
        payload = {"objective": "testar"}
        assert desktop_client.post(
            "/api/v1/agent/supervisor/stream", json=payload
        ).status_code == 401

        registro = desktop_client.post(
            "/api/v1/auth/register",
            json={"username": "comum_p3", "password": "Senha@123"},
        )
        if registro.status_code != 200:
            # O primeiro usuário do banco temporário vira admin; garante que
            # exista um admin antes de criar o usuário comum.
            desktop_client.get("/api/v1/auth/me", headers=_auth())
            registro = desktop_client.post(
                "/api/v1/auth/register",
                json={"username": "comum_p3", "password": "Senha@123"},
            )
        assert registro.status_code == 200, registro.text
        login = desktop_client.post(
            "/api/v1/auth/login",
            json={"username": "comum_p3", "password": "Senha@123"},
        )
        assert login.status_code == 200, login.text
        token = login.json()["token"]
        assert desktop_client.post(
            "/api/v1/agent/supervisor/stream",
            headers={"Authorization": f"Bearer {token}"},
            json=payload,
        ).status_code == 403

    @pytest.mark.parametrize(
        "payload",
        [
            {},
            {"objective": ""},
            {"objective": "   "},
            {"objective": "x", "max_parallel": 0},
            {"objective": "x", "max_parallel": 9},
            {"objective": "x", "max_subtasks": 0},
            {"objective": "x", "max_subtasks": 13},
            {"objective": "x", "failure_policy": "outra"},
            {"objective": "x", "subtask_timeout_seconds": 0},
            {"objective": "x", "subtask_timeout_seconds": 3601},
            {"objective": "x" * 8001},
            {"checkpoint_id": "   "},
            {"checkpoint_id": "c" * 161},
        ],
    )
    def test_supervisor_request_validacao_422(self, desktop_client, payload):
        resposta = desktop_client.post(
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json=payload,
        )
        assert resposta.status_code == 422

    def test_supervisor_stream_executa_delega_e_persiste(self, monkeypatch, desktop_client):
        orch, tool, fake = self._install_orch(monkeypatch)
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={
                "objective": "  analisar projeto  ",
                "session_id": "sess-1",
                "max_parallel": 2,
                "max_subtasks": 5,
                "failure_policy": "continue",
                "subtask_timeout_seconds": 10,
            },
        ) as resposta:
            assert resposta.status_code == 200
            assert resposta.headers["content-type"].startswith("text/event-stream")
            eventos = _parse_sse("".join(resposta.iter_text()))

        assert eventos[0][0] == "start"
        assert eventos[0][1] == {
            "objective": "  analisar projeto  ",
            "session_id": "sess-1",
            "checkpoint_id": None,
        }
        assert eventos[-1][0] == "done"
        done = eventos[-1][1]
        assert done["state"] == "completed"
        assert done["content"] == "Resumo via API"
        assert done["objective"] == "analisar projeto"
        assert done["run_id"]
        assert done["error"] == ""
        assert done["resumed_from"] is None
        assert done["max_parallel"] == 2
        assert done["checkpoints"]
        assert len(done["subtasks"]) == 1
        item = done["subtasks"][0]
        assert item["id"] == "t1"
        assert item["agent"] == "code"
        assert item["status"] == "completed"
        assert item["result"] == "codigo analisado"
        assert item["task_id"] and item["run_id"]
        assert tool.calls == [{"msg": "app.py"}]
        assert fake.plan_calls == 1

        task = orch.get_task(done["task_id"])
        assert task is not None
        assert task.state == TaskState.COMPLETED
        assert task.username == "desktop_p3"
        assert task.metadata["kind"] == "supervisor"
        records = orch.history.list_for_run(item["run_id"])
        assert len(records) == 1
        assert records[0].tool_name == "analyze_file"
        assert records[0].username == "desktop_p3"
        from core import get_container

        container = get_container()
        stored = SharedMemoryStore(
            container.resolve("shared_memory_repository")
        ).list(task_namespace(done["task_id"]), username="desktop_p3")
        assert [entry.key for entry in stored] == ["result:t1"]
        checkpoints = orch.list_checkpoints(done["task_id"], "desktop_p3")
        assert checkpoints and checkpoints[0].state == "completed"

    def test_supervisor_stream_retoma_checkpoint_do_proprio_usuario_e_respeita_dono(
        self, monkeypatch, desktop_client
    ):
        orch, tool, fake = self._install_orch(monkeypatch)
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"objective": "analisar projeto"},
        ) as resposta:
            assert resposta.status_code == 200
            first_events = _parse_sse("".join(resposta.iter_text()))
        first_done = first_events[-1][1]
        assert first_events[-1][0] == "done"
        checkpoint_id = first_done["checkpoints"][-1]
        calls_after_first = len(tool.calls)
        plan_after_first = fake.plan_calls

        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"checkpoint_id": checkpoint_id},
        ) as resposta:
            assert resposta.status_code == 200
            resumed_events = _parse_sse("".join(resposta.iter_text()))
        assert resumed_events[0][0] == "start"
        assert resumed_events[0][1]["checkpoint_id"] == checkpoint_id
        assert resumed_events[-1][0] == "done"
        resumed_done = resumed_events[-1][1]
        assert resumed_done["state"] == "completed"
        assert resumed_done["content"] == "Resumo via API"
        assert resumed_done["resumed_from"] == checkpoint_id
        assert resumed_done["task_id"] != first_done["task_id"]
        assert len(tool.calls) == calls_after_first
        assert fake.plan_calls == plan_after_first

        # Checkpoint de outro usuário não é acessível pela API.
        foreign = orch.checkpoints.save(
            "task-alheia",
            "run-alheia",
            "alice",
            "completed",
            {"objective": "segredo alheio"},
            objective="segredo alheio",
        )
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"checkpoint_id": foreign.checkpoint_id},
        ) as resposta:
            assert resposta.status_code == 200
            foreign_events = _parse_sse("".join(resposta.iter_text()))
        assert foreign_events[-1][0] == "done"
        assert foreign_events[-1][1]["state"] == "failed"
        assert "não encontrado" in foreign_events[-1][1]["error"]
        assert "segredo alheio" not in foreign_events[-1][1]["content"]
        assert len(tool.calls) == calls_after_first

    def test_supervisor_stream_emite_approval_request(self, monkeypatch, desktop_client):
        from api.approvals import broker as approvals_broker
        from core import get_container

        orch = get_container().resolve("agent_orchestrator")
        sensitive = RecorderTool("execute_powershell", requires_confirmation=True)
        orch.registry.register(sensitive)
        fake = FakeSupervisorAI(
            plan_response=plan_json([subtask("t1", "rodar comando", "automation")]),
            objective_responses={
                "rodar comando": [
                    action_plan("execute_powershell", {"cmd": "echo ok"}),
                    done_plan("comando executado"),
                ]
            },
            summary="Resumo com aprovacao",
        )
        monkeypatch.setattr(orch, "_get_ai_complete", lambda: fake)
        monkeypatch.setattr(
            approvals_broker, "wait", lambda approval_id, timeout=120.0: True
        )

        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"objective": "rodar comando"},
        ) as resposta:
            assert resposta.status_code == 200
            eventos = _parse_sse("".join(resposta.iter_text()))

        nomes = [nome for nome, _ in eventos]
        assert nomes[0] == "start"
        assert "approval_request" in nomes
        assert nomes[-1] == "done"
        approval = next(data for nome, data in eventos if nome == "approval_request")
        assert approval["tool"] == "execute_powershell"
        assert approval["args"] == {"cmd": "echo ok"}
        assert approval["approval_id"]
        from api.routes.agent import APPROVAL_TIMEOUT_SECONDS
        assert approval["timeout_seconds"] == APPROVAL_TIMEOUT_SECONDS
        done = eventos[-1][1]
        assert done["state"] == "completed"
        assert done["content"] == "Resumo com aprovacao"
        assert sensitive.calls == [{"cmd": "echo ok"}]
        assert sensitive.contexts[0].approved_tools == {"execute_powershell"}

    def test_supervisor_stream_repassa_campos_e_trata_erro(self, monkeypatch, desktop_client):
        from core import get_container
        from core.agent import SupervisorResult

        orch = get_container().resolve("agent_orchestrator")
        captured: dict[str, Any] = {}

        def fake_run(objective, username, **kwargs):
            captured["objective"] = objective
            captured["username"] = username
            captured.update(kwargs)
            return SupervisorResult(
                content="ok sintetico",
                state="completed",
                task_id="task-sintetica",
                run_id="run-sintetico",
            )

        monkeypatch.setattr(orch, "run_supervisor", fake_run)
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={
                "objective": "  objetivo  ",
                "session_id": "s-9",
                "max_parallel": 3,
                "max_subtasks": 7,
                "failure_policy": "fail_fast",
                "subtask_timeout_seconds": 12.5,
            },
        ) as resposta:
            assert resposta.status_code == 200
            eventos = _parse_sse("".join(resposta.iter_text()))
        assert eventos[-1][0] == "done"
        assert eventos[-1][1]["content"] == "ok sintetico"
        assert captured["objective"] == "objetivo"
        assert captured["username"] == "desktop_p3"
        assert captured["session_id"] == "s-9"
        assert captured["max_parallel"] == 3
        assert captured["max_subtasks"] == 7
        assert captured["failure_policy"] == "fail_fast"
        assert captured["subtask_timeout_seconds"] == 12.5
        assert callable(captured["confirm_callback"])

        resumed_captured: dict[str, Any] = {}

        def fake_resume(checkpoint_id, username, **kwargs):
            resumed_captured["checkpoint_id"] = checkpoint_id
            resumed_captured["username"] = username
            resumed_captured.update(kwargs)
            return SupervisorResult(
                content="retomado sintetico",
                state="completed",
                task_id="task-retomada",
                run_id="run-retomada",
                resumed_from=checkpoint_id,
            )

        monkeypatch.setattr(orch, "resume_supervisor", fake_resume)
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"checkpoint_id": "cp-sintetico", "objective": "   "},
        ) as resposta:
            assert resposta.status_code == 200
            eventos = _parse_sse("".join(resposta.iter_text()))
        assert eventos[-1][0] == "done"
        assert eventos[-1][1]["resumed_from"] == "cp-sintetico"
        assert resumed_captured["checkpoint_id"] == "cp-sintetico"
        assert resumed_captured["username"] == "desktop_p3"
        assert resumed_captured["objective"] is None

        def broken(*args, **kwargs):
            raise RuntimeError("falha sintetica do supervisor")

        monkeypatch.setattr(orch, "run_supervisor", broken)
        with desktop_client.stream(
            "POST",
            "/api/v1/agent/supervisor/stream",
            headers=_auth(),
            json={"objective": "vai falhar"},
        ) as resposta:
            assert resposta.status_code == 200
            eventos = _parse_sse("".join(resposta.iter_text()))
        assert eventos[0][0] == "start"
        assert eventos[-1][0] == "error"
        assert "falha sintetica do supervisor" in eventos[-1][1]["detail"]
