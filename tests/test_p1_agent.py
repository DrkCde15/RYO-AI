"""Testes da Fase 1.1/1.2 — Agent Runtime seguro, executor, permissões e workflows.

Cobre:
- Validação de argumentos (JSON Schema e parâmetros legados);
- Política de permissão RBAC fail-closed;
- Aprovação de ferramentas sensíveis (negar por padrão, risco, override);
- Máquina de estados de tarefas e execuções;
- Histórico de execuções, persistência SQLite e idempotência;
- Cancelamento cooperativo, timeout e erros de ferramenta;
- AgentRuntime oficial (planejamento, execução, resumo, aprovação, falhas);
- Execução segura de workflows e persistência/isolamento por usuário.
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid

import pytest

from core.agent import (
    Agent,
    AgentRuntime,
    AgentState,
    BaseTool,
    CancellationManager,
    ExecutionHistory,
    ExecutionRecord,
    Executor,
    InvalidTaskTransitionError,
    RiskLevel,
    TaskManager,
    TaskRecord,
    TaskState,
    ToolContext,
    ToolExecutionState,
    ToolPermissionPolicy,
    ToolRegistry,
    ToolResult,
    ToolSpec,
    validate_tool_args,
)
from core.agent.errors import ToolValidationError
from core.agent.validation import schema_from_parameters
from core.database.connection import reset_memory_connections


@pytest.fixture
def db(monkeypatch):
    caminho = os.path.join(
        tempfile.gettempdir(), f"ryo_p1_agent_{uuid.uuid4().hex}.sqlite3"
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

    criar_usuario("admin_agent", "Senha@123")  # primeiro usuário => admin
    criar_usuario("alice", "Senha@123")
    criar_usuario("bob", "Senha@123")
    return {"admin": "admin_agent", "alice": "alice", "bob": "bob"}


class RecorderTool(BaseTool):
    def __init__(
        self,
        name: str = "echo",
        *,
        parameters: dict[str, str] | None = None,
        requires_confirmation: bool = False,
        risk: RiskLevel = RiskLevel.SAFE,
        permissions: tuple[str, ...] = (),
        input_schema: dict | None = None,
        required_parameters: tuple[str, ...] = (),
        timeout_seconds: float = 30.0,
        idempotent: bool = False,
        handler=None,
        raises: Exception | None = None,
    ) -> None:
        self.spec = ToolSpec(
            name=name,
            description=f"Ferramenta de teste {name}",
            parameters=dict(parameters or {"msg": "mensagem"}),
            requires_confirmation=requires_confirmation,
            risk=risk,
            input_schema=input_schema,
            required_parameters=required_parameters,
            permissions=permissions,
            timeout_seconds=timeout_seconds,
            idempotent=idempotent,
        )
        self.calls: list[dict] = []
        self.contexts: list[ToolContext] = []
        self._handler = handler
        self._raises = raises

    def execute(self, args: dict, ctx: ToolContext) -> ToolResult:
        self.calls.append(dict(args))
        self.contexts.append(ctx)
        if self._raises is not None:
            raise self._raises
        if self._handler is not None:
            return self._handler(args, ctx)
        text = args.get("msg", f"{self.spec.name}-ok")
        return ToolResult(observation=str(text), status="success")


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
            raise AssertionError("planejador chamado além do esperado")
        return queue.pop(0)

    return complete


def done_plan(final: str) -> str:
    return json.dumps({"thought": "pronto", "done": True, "final": final})


def action_plan(tool: str, args: dict | None = None) -> str:
    return json.dumps({
        "thought": "executar",
        "done": False,
        "action": {"tool": tool, "args": args or {}},
    })


# ---------------------------------------------------------------------------
# Validação de argumentos
# ---------------------------------------------------------------------------
class TestValidation:
    def test_schema_from_parameters(self):
        schema = schema_from_parameters({"q": "consulta", "limit": "limite"}, ("q",))
        assert schema["type"] == "object"
        assert schema["properties"]["q"]["type"] == "string"
        assert schema["required"] == ["q"]
        assert schema["additionalProperties"] is True

    def test_argumentos_legados_obrigatorios(self):
        spec = ToolSpec(
            name="legado",
            description="",
            parameters={"q": "consulta"},
            required_parameters=("q",),
        )
        optional = ToolSpec(name="opcional", description="", parameters={})
        assert validate_tool_args(optional, None) == {}
        assert validate_tool_args(spec, {"q": "python", "x": 1}) == {
            "q": "python", "x": 1
        }
        with pytest.raises(ToolValidationError, match="obrigatorio"):
            validate_tool_args(spec, None)
        with pytest.raises(ToolValidationError, match="obrigatorio"):
            validate_tool_args(spec, {})
        with pytest.raises(ToolValidationError, match="obrigatorio"):
            validate_tool_args(spec, {"q": ""})
        with pytest.raises(ToolValidationError, match="obrigatorio"):
            validate_tool_args(spec, {"q": None})
        with pytest.raises(ToolValidationError, match="objeto JSON"):
            validate_tool_args(spec, ["q"])  # type: ignore[arg-type]

    def test_json_schema_completo(self):
        schema = {
            "type": "object",
            "properties": {
                "count": {"type": "integer", "minimum": 1},
                "mode": {"enum": ["fast", "safe"]},
            },
            "required": ["count"],
            "additionalProperties": False,
        }
        spec = ToolSpec(
            name="tipada", description="", parameters={}, input_schema=schema
        )
        valid = {"count": 2, "mode": "safe"}
        assert validate_tool_args(spec, valid) is valid
        with pytest.raises(ToolValidationError, match="count"):
            validate_tool_args(spec, {"count": "dois"})
        with pytest.raises(ToolValidationError, match="minimum|1"):
            validate_tool_args(spec, {"count": 0})
        with pytest.raises(ToolValidationError):
            validate_tool_args(spec, {"mode": "safe"})
        with pytest.raises(ToolValidationError, match="extra"):
            validate_tool_args(spec, {"count": 1, "extra": True})

    def test_executor_rejeita_argumentos_invalidos_sem_executar(self):
        tool = RecorderTool(
            "tipada",
            input_schema={
                "type": "object",
                "properties": {"count": {"type": "integer"}},
                "required": ["count"],
                "additionalProperties": False,
            },
        )
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        result = executor.execute_step(
            "tipada", {"count": "x"}, ToolContext(username="alice"),
            step_index=1, run_id="run-val",
        )
        assert result.status == "error"
        assert result.state == ToolExecutionState.FAILED
        assert result.error and "count" in result.error
        assert tool.calls == []
        records = history.list_for_run("run-val")
        assert len(records) == 1
        assert records[0].state == ToolExecutionState.FAILED
        assert records[0].transitions == ["failed"]
        assert records[0].finished_at is not None
        assert records[0].args == {"count": "x"}
        assert result.execution_id == records[0].execution_id


# ---------------------------------------------------------------------------
# Política de permissões
# ---------------------------------------------------------------------------
class TestPermissionPolicy:
    def _spec(self, permissions=()):
        return ToolSpec(
            name="protegida",
            description="",
            parameters={},
            permissions=tuple(permissions),
        )

    def test_sem_permissoes_declaradas_nao_exige_rbac(self):
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: False,
        )
        decision = policy.check(self._spec(), "")
        assert decision.allowed is True

    def test_sem_usuario_nega_ferramenta_protegida(self):
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: True,
            admin_checker=lambda *_: True,
        )
        decision = policy.check(self._spec(("documents:write",)), "")
        assert decision.allowed is False
        assert "autenticado" in decision.reason.lower()

    def test_permissoes_concedidas_precisam_conter_todas(self):
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: False,
        )
        spec = self._spec(("documents:write", "files:read"))
        assert policy.check(spec, "alice", frozenset({"*"})).allowed is True
        assert policy.check(
            spec, "alice", frozenset({"documents:write", "files:read"})
        ).allowed is True
        denied = policy.check(spec, "alice", frozenset({"documents:write"}))
        assert denied.allowed is False
        assert "files:read" in denied.reason
        assert policy.check(spec, "alice", frozenset()).allowed is False

    def test_admin_tem_bypass_e_allow_admin_false_desliga(self):
        spec = self._spec(("admin:roles",))
        calls = []

        def checker(username, resource, action):
            calls.append((username, resource, action))
            return False

        policy = ToolPermissionPolicy(
            permission_checker=checker,
            admin_checker=lambda username: username == "admin",
        )
        assert policy.check(spec, "admin").allowed is True
        assert calls == []  # bypass não chama checker granular

        denied = policy.check(spec, "alice")
        assert denied.allowed is False
        assert "admin:roles" in denied.reason
        assert calls == [("alice", "admin", "roles")]

        strict = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: True,
            allow_admin=False,
        )
        assert strict.check(spec, "admin").allowed is False

    def test_falha_no_rbac_nega_fail_closed(self):
        spec = self._spec(("documents:read",))

        def broken(*_):
            raise RuntimeError("banco fora do ar")

        policy = ToolPermissionPolicy(
            permission_checker=broken, admin_checker=lambda *_: False
        )
        decision = policy.check(spec, "alice")
        assert decision.allowed is False
        assert "Falha ao verificar permiss" in decision.reason

        # Se admin_checker falha mas checker granular autoriza, segue o RBAC.
        policy2 = ToolPermissionPolicy(
            permission_checker=lambda *_: True, admin_checker=broken
        )
        assert policy2.check(spec, "alice").allowed is True

        policy3 = ToolPermissionPolicy(
            permission_checker=broken, admin_checker=broken
        )
        assert policy3.check(spec, "alice").allowed is False

    def test_rbac_padrao_com_banco(self, users):
        policy = ToolPermissionPolicy()
        spec = self._spec(("admin:roles",))
        assert policy.check(spec, users["admin"]).allowed is True
        denied = policy.check(spec, users["alice"])
        assert denied.allowed is False
        assert "admin:roles" in denied.reason
        allowed_spec = self._spec(("chat:send",))
        assert policy.check(allowed_spec, users["alice"]).allowed is True

    def test_executor_nega_e_registra_rejeicao(self):
        tool = RecorderTool(
            "protegida", permissions=("admin:roles",)
        )
        history = ExecutionHistory()
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: False,
        )
        executor = Executor(
            make_registry(tool), history=history, permission_policy=policy
        )
        result = executor.execute_step(
            "protegida", {"msg": "x"}, ToolContext(username="alice"),
            step_index=1, run_id="run-perm",
        )
        assert result.status == "denied"
        assert result.state == ToolExecutionState.REJECTED
        assert "admin:roles" in (result.error or "")
        assert tool.calls == []
        record = history.list_for_run("run-perm")[0]
        assert record.state == ToolExecutionState.REJECTED
        assert record.status == "denied"
        assert record.transitions == ["rejected"]

    def test_executor_usa_permissoes_do_contexto_sem_rbac(self):
        tool = RecorderTool("protegida", permissions=("tools:use",))
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: False,
        )
        executor = Executor(
            make_registry(tool), permission_policy=policy
        )
        denied = executor.execute_step(
            "protegida", {}, ToolContext(username="alice", permissions=frozenset()),
            run_id="r-deny",
        )
        assert denied.status == "denied"
        allowed = executor.execute_step(
            "protegida", {},
            ToolContext(username="alice", permissions=frozenset({"tools:use"})),
            run_id="r-allow",
        )
        assert allowed.status == "success"
        wildcard = executor.execute_step(
            "protegida", {},
            ToolContext(username="alice", permissions=frozenset({"*"})),
            run_id="r-wild",
        )
        assert wildcard.status == "success"
        assert len(tool.calls) == 2


# ---------------------------------------------------------------------------
# Aprovação de ferramentas sensíveis
# ---------------------------------------------------------------------------
class TestApprovals:
    def test_sem_callback_nega_por_padrao(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        result = executor.execute_step(
            "sensivel", {"msg": "a"}, ToolContext(username="alice"),
            step_index=1, run_id="run-aprov",
        )
        assert result.status == "cancelled"
        assert result.state == ToolExecutionState.REJECTED
        assert result.error == "approval_callback_missing"
        assert "aprovacao obrigatoria ausente" in result.observation
        assert tool.calls == []
        record = history.list_for_run("run-aprov")[0]
        assert record.transitions == ["pending_approval", "rejected"]
        assert record.state == ToolExecutionState.REJECTED

    def test_callback_negado_ou_com_excecao(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)

        denied = Executor(
            make_registry(tool), confirm_callback=lambda name, args: False
        ).execute_step("sensivel", {"msg": "a"}, ToolContext(username="alice"))
        assert denied.status == "cancelled"
        assert denied.error == "approval_denied"
        assert tool.calls == []

        def broken(name, args):
            raise RuntimeError("diálogo fechou")

        failed = Executor(
            make_registry(tool), confirm_callback=broken
        ).execute_step("sensivel", {"msg": "a"}, ToolContext(username="alice"))
        assert failed.status == "cancelled"
        assert failed.error == "approval_denied"
        assert tool.calls == []

    def test_callback_aprovado_executa_e_registra_transicoes(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)
        received = []
        history = ExecutionHistory()
        executor = Executor(
            make_registry(tool),
            confirm_callback=lambda name, args: (
                received.append((name, args)) or True
            ),
            history=history,
        )
        ctx = ToolContext(username="alice")
        result = executor.execute_step(
            "sensivel", {"msg": "confirmado"}, ctx,
            step_index=2, run_id="run-ok",
        )
        assert received == [("sensivel", {"msg": "confirmado"})]
        assert result.status == "success"
        assert result.observation == "confirmado"
        assert result.state == ToolExecutionState.COMPLETED
        assert tool.calls == [{"msg": "confirmado"}]
        assert "sensivel" in tool.contexts[0].approved_tools
        assert "sensivel" not in ctx.approved_tools  # cópia isolada
        record = history.get(result.execution_id)
        assert record is not None
        assert record.transitions == [
            "pending_approval", "approved", "executing", "completed"
        ]
        assert record.finished_at is not None

    def test_approval_callback_do_contexto_tem_precedencia(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)
        denied = Executor(
            make_registry(tool), confirm_callback=lambda *_: True
        ).execute_step(
            "sensivel", {"msg": "x"},
            ToolContext(username="alice", approval_callback=lambda *_: False),
        )
        assert denied.status == "cancelled"
        assert denied.error == "approval_denied"
        assert tool.calls == []

        allowed = Executor(
            make_registry(tool), confirm_callback=lambda *_: False
        ).execute_step(
            "sensivel", {"msg": "ok"},
            ToolContext(username="alice", approval_callback=lambda *_: True),
        )
        assert allowed.status == "success"
        assert tool.calls == [{"msg": "ok"}]

    @pytest.mark.parametrize(
        "risk", [RiskLevel.HIGH, RiskLevel.CRITICAL]
    )
    def test_risco_alto_e_critico_exige_aprovacao_mesmo_sem_flag(self, risk):
        tool = RecorderTool("risco", risk=risk)
        calls = []

        def confirm(name, args):
            calls.append(name)
            return False

        result = Executor(
            make_registry(tool), confirm_callback=confirm
        ).execute_step("risco", {"msg": "x"}, ToolContext(username="alice"))
        assert result.status == "cancelled"
        assert result.error == "approval_denied"
        assert calls == ["risco"]
        assert tool.calls == []

    def test_risco_medio_baixo_safe_nao_exigem_aprovacao(self):
        for risk in (RiskLevel.SAFE, RiskLevel.LOW, RiskLevel.MEDIUM):
            tool = RecorderTool(f"t_{risk.value}", risk=risk)
            calls = []
            result = Executor(
                make_registry(tool),
                confirm_callback=lambda n, a: calls.append(n) or False,
            ).execute_step(
                f"t_{risk.value}", {"msg": "ok"}, ToolContext(username="alice")
            )
            assert result.status == "success"
            assert calls == []
            assert len(tool.calls) == 1


# ---------------------------------------------------------------------------
# Estados, tarefas e histórico
# ---------------------------------------------------------------------------
class TestTaskStatesAndManager:
    def test_transicoes_formais_de_task_record(self):
        task = TaskRecord("t1", "alice", "objetivo")
        assert task.state == TaskState.PENDING
        task.transition(TaskState.PLANNING)
        task.transition(TaskState.PLANNING)  # idempotente
        task.transition(TaskState.WAITING_APPROVAL)
        task.transition(TaskState.EXECUTING)
        task.transition(TaskState.PLANNING)
        task.transition(TaskState.COMPLETED)
        assert task.transitions == [
            "planning", "waiting_approval", "executing", "planning", "completed"
        ]
        assert task.state.terminal is True
        with pytest.raises(InvalidTaskTransitionError):
            task.transition(TaskState.FAILED)
        with pytest.raises(InvalidTaskTransitionError):
            task.transition(TaskState.PLANNING)

        other = TaskRecord("t2", "alice", "outro")
        other.transition(TaskState.PLANNING)
        other.transition(TaskState.WAITING_APPROVAL)
        other.transition(TaskState.COMPLETED)
        assert other.state == TaskState.COMPLETED

        cancelled = TaskRecord("t3", "alice", "cancelar")
        cancelled.transition(TaskState.PLANNING)
        cancelled.transition(TaskState.CANCELLED)
        with pytest.raises(InvalidTaskTransitionError):
            cancelled.transition(TaskState.FAILED)
        data = cancelled.to_dict()
        assert data["state"] == "cancelled"
        assert data["transitions"] == ["planning", "cancelled"]

    def test_task_manager_crud_e_isolamento(self):
        manager = TaskManager(max_tasks=10)
        t_alice = manager.create("obj alice", "alice", task_id="ta")
        t_bob = manager.create("obj bob", "bob", task_id="tb")
        assert manager.get("ta") is t_alice
        assert manager.get("inexistente") is None
        assert manager.list_active() == [t_alice, t_bob]

        manager.transition("ta", TaskState.PLANNING)
        manager.transition("ta", TaskState.EXECUTING, steps=1)
        completed = manager.complete("ta", "resultado", steps=2)
        assert completed is t_alice
        assert t_alice.state == TaskState.COMPLETED
        assert t_alice.result == "resultado"
        assert t_alice.steps == 2
        assert manager.list_active() == [t_bob]
        assert manager.list_for_user("alice") == [t_alice]
        assert manager.list_for_user("bob") == [t_bob]
        assert manager.transition("nao-existe", TaskState.COMPLETED) is None

        manager.transition("tb", TaskState.PLANNING)
        assert manager.cancel("tb").state == TaskState.CANCELLED
        assert manager.cancel("tb").state == TaskState.CANCELLED  # terminal
        assert manager.list_active() == []

        failed = manager.create("falha", "alice", task_id="tf")
        manager.transition("tf", TaskState.PLANNING)
        with pytest.raises(InvalidTaskTransitionError):
            manager.transition("tf", TaskState.PENDING)
        assert manager.fail("tf", "erro fatal", steps=3).state == TaskState.FAILED
        assert failed.error == "erro fatal"
        assert manager.fail("nao-existe", "x") is None
        assert manager.complete("nao-existe") is None

    def test_execution_record_transicoes_e_roundtrip(self):
        record = ExecutionRecord(
            execution_id="e1",
            run_id="r1",
            task_id="t1",
            username="alice",
            step_index=1,
            tool_name="echo",
            args={"msg": "oi"},
            idempotency_key="k",
        )
        assert record.state == ToolExecutionState.PENDING_APPROVAL
        record.transition(ToolExecutionState.PENDING_APPROVAL, status="pending")
        assert record.finished_at is None
        record.transition(ToolExecutionState.APPROVED, status="approved")
        record.transition(ToolExecutionState.EXECUTING, status="executing")
        record.transition(
            ToolExecutionState.COMPLETED,
            status="success", observation="oi", duration_ms=1.5,
        )
        assert record.finished_at is not None
        assert record.transitions == [
            "pending_approval", "approved", "executing", "completed"
        ]
        restored = ExecutionRecord.from_dict(record.to_dict())
        assert restored.to_dict() == record.to_dict()
        with pytest.raises(ValueError):
            ExecutionRecord.from_dict({**record.to_dict(), "state": "invalido"})

    def test_execution_history_merge_ordem_busca_e_limite(self):
        history = ExecutionHistory(max_memory=2)
        record = ExecutionRecord(
            "e1", "r1", "t1", "alice", 1, "echo", {"a": 1},
            idempotency_key="key-1",
        )
        history.record(record)
        record.transition(ToolExecutionState.EXECUTING, status="executing")
        history.record(record)
        updated = ExecutionRecord.from_dict(record.to_dict())
        updated.transition(
            ToolExecutionState.COMPLETED, status="success", observation="ok"
        )
        history.record(updated)
        stored = history.get("e1")
        assert stored.state == ToolExecutionState.COMPLETED
        assert stored.transitions == ["executing", "completed"]
        assert history.find_by_key("key-1").execution_id == "e1"
        assert history.find_by_key("") is None
        assert history.find_by_key("inexistente") is None
        assert len(history.list_for_run("r1")) == 1

        rec2 = ExecutionRecord(
            "e2", "r2", "t2", "alice", 1, "echo",
            idempotency_key="key-2",
        )
        rec3 = ExecutionRecord(
            "e3", "r3", "t3", "bob", 1, "echo",
            idempotency_key="key-1",
        )
        history.record(rec2)
        history.record(rec3)
        assert history.get("e1") is None  # limite de memória
        assert [r.execution_id for r in history.all()] == ["e2", "e3"]
        assert history.find_by_key("key-1").execution_id == "e3"
        history.clear()
        assert history.all() == []


class TestIdempotencyAndHistoryEvents:
    def test_ferramenta_idempotente_deduplica_mesma_chave(self):
        tool = RecorderTool(
            "idem",
            idempotent=True,
            handler=lambda args, ctx: ToolResult(
                observation=f"valor={args['x']}", status="success",
                data={"x": args["x"]},
            ),
        )
        history = ExecutionHistory()
        events = []
        executor = Executor(
            make_registry(tool), history=history,
            on_event=lambda name, data: events.append((name, data)),
        )
        ctx = ToolContext(username="alice")
        first = executor.execute_step(
            "idem", {"x": 1}, ctx, step_index=1, run_id="run-idem"
        )
        second = executor.execute_step(
            "idem", {"x": 1}, ctx, step_index=1, run_id="run-idem"
        )
        assert first.status == "success"
        assert first.data == {"x": 1}
        assert second.status == "success"
        assert second.observation == first.observation
        assert second.data["deduplicated"] is True
        assert second.execution_id == first.execution_id
        assert len(tool.calls) == 1
        assert len(history.all()) == 1
        dedup_events = [e for e in events if e[0] == "tool.execution.deduplicated"]
        assert len(dedup_events) == 1
        assert dedup_events[0][1]["tool"] == "idem"

        # Argumentos diferentes executam de novo.
        third = executor.execute_step(
            "idem", {"x": 2}, ctx, step_index=1, run_id="run-idem"
        )
        assert third.observation == "valor=2"
        assert len(tool.calls) == 2
        # Outro passo executa de novo.
        fourth = executor.execute_step(
            "idem", {"x": 1}, ctx, step_index=2, run_id="run-idem"
        )
        assert len(tool.calls) == 3
        assert fourth.observation == "valor=1"

    def test_ferramenta_nao_idempotente_executa_sempre(self):
        tool = RecorderTool("nao_idem", idempotent=False)
        executor = Executor(make_registry(tool))
        ctx = ToolContext(username="alice")
        first = executor.execute_step("nao_idem", {"msg": "a"}, ctx, step_index=1, run_id="r")
        second = executor.execute_step("nao_idem", {"msg": "a"}, ctx, step_index=1, run_id="r")
        assert len(tool.calls) == 2
        assert first.execution_id != second.execution_id

    def test_dedup_nao_contorna_permissao(self):
        allowed = {"value": True}
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: allowed["value"],
            admin_checker=lambda *_: False,
        )
        tool = RecorderTool(
            "idem_protegida",
            idempotent=True,
            permissions=("tools:use",),
            handler=lambda args, ctx: ToolResult("feito", "success"),
        )
        executor = Executor(
            make_registry(tool), permission_policy=policy
        )
        ctx = ToolContext(username="alice")
        first = executor.execute_step(
            "idem_protegida", {"msg": "x"}, ctx, step_index=1, run_id="run-sec"
        )
        assert first.status == "success"
        allowed["value"] = False
        second = executor.execute_step(
            "idem_protegida", {"msg": "x"}, ctx, step_index=1, run_id="run-sec"
        )
        assert second.status == "denied"
        assert len(tool.calls) == 1

    def test_dedup_isola_usuarios_com_mesmo_run_id(self):
        tool = RecorderTool(
            "idem_user", idempotent=True,
            handler=lambda args, ctx: ToolResult(
                f"segredo de {ctx.username}", "success"
            ),
        )
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        r_alice = executor.execute_step(
            "idem_user", {}, ToolContext(username="alice"),
            step_index=1, run_id="run-compartilhado",
        )
        r_bob = executor.execute_step(
            "idem_user", {}, ToolContext(username="bob"),
            step_index=1, run_id="run-compartilhado",
        )
        assert r_alice.observation != r_bob.observation
        assert r_bob.observation == "segredo de bob"
        assert len(tool.calls) == 2
        assert len(history.all()) == 2


# ---------------------------------------------------------------------------
# Cancelamento, timeout e erros
# ---------------------------------------------------------------------------
class TestCancellationAndFailures:
    def test_cancelamento_antes_de_executar(self):
        tool = RecorderTool("echo")
        events = []
        executor = Executor(
            make_registry(tool),
            on_event=lambda name, data: events.append(name),
        )
        event = threading.Event()
        event.set()
        result = executor.execute_step(
            "echo", {"msg": "x"},
            ToolContext(username="alice", cancel_event=event),
            step_index=1, run_id="run-cancel",
        )
        assert result.status == "cancelled"
        assert result.state == ToolExecutionState.CANCELLED
        assert result.error == "cancelled"
        assert tool.calls == []
        assert any("cancelada" in result.observation.lower() for _ in [0])

    def test_cancelamento_via_manager_por_run_id(self):
        tool = RecorderTool("echo")
        manager = CancellationManager()
        manager.create("run-mgr")
        manager.cancel("run-mgr")
        executor = Executor(
            make_registry(tool), cancellation_manager=manager
        )
        result = executor.execute_step(
            "echo", {"msg": "x"}, ToolContext(username="alice", run_id="run-mgr")
        )
        assert result.status == "cancelled"
        assert tool.calls == []
        # run inexistente não cancela
        assert manager.cancel("nao-existe") is False
        assert manager.is_cancelled("nao-existe") is False
        assert manager.get("run-mgr") is not None
        manager.remove("run-mgr")
        assert manager.get("run-mgr") is None

    def test_cancelamento_cooperativo_durante_execucao(self):
        def handler(args, ctx):
            ctx.cancel_event.set()
            return ToolResult("terminou antes de perceber", "success")

        tool = RecorderTool("coop", handler=handler)
        event = threading.Event()
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        result = executor.execute_step(
            "coop", {}, ToolContext(username="alice", cancel_event=event),
            step_index=1, run_id="run-coop",
        )
        assert result.status == "cancelled"
        assert result.state == ToolExecutionState.CANCELLED
        assert result.error == "cancelled"
        assert "cancelada" in result.observation
        record = history.list_for_run("run-coop")[0]
        assert record.transitions == ["executing", "cancelled"]
        assert len(tool.calls) == 1

    def test_timeout_de_ferramenta(self):
        def slow(args, ctx):
            time.sleep(0.15)
            return ToolResult("tarde demais", "success")

        tool = RecorderTool("lenta", timeout_seconds=0.02, handler=slow)
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        started = time.monotonic()
        result = executor.execute_step(
            "lenta", {}, ToolContext(username="alice"),
            step_index=1, run_id="run-timeout",
        )
        elapsed = time.monotonic() - started
        assert elapsed < 0.15
        assert result.status == "timeout"
        assert result.state == ToolExecutionState.FAILED
        assert "timeout" in (result.error or "").lower()
        assert len(tool.calls) == 1
        record = history.list_for_run("run-timeout")[0]
        assert record.state == ToolExecutionState.FAILED
        assert record.transitions == ["executing", "failed"]

    def test_erro_de_ferramenta_e_ferramenta_inexistente(self):
        tool = RecorderTool("explode", raises=RuntimeError("falha proposital"))
        history = ExecutionHistory()
        executor = Executor(make_registry(tool), history=history)
        result = executor.execute_step(
            "explode", {}, ToolContext(username="alice"),
            step_index=1, run_id="run-err",
        )
        assert result.status == "error"
        assert result.state == ToolExecutionState.FAILED
        assert "falha proposital" in (result.error or "")
        assert "falha proposital" in result.observation
        assert history.list_for_run("run-err")[0].transitions == [
            "executing", "failed"
        ]

        missing = executor.execute_step(
            "inexistente", {}, ToolContext(username="alice"),
            step_index=2, run_id="run-err",
        )
        assert missing.status == "error"
        assert "Unknown tool" in (missing.error or "")
        assert len(history.list_for_run("run-err")) == 2

    def test_cancel_manager_metodos(self):
        manager = CancellationManager()
        token = manager.create("r1")
        assert token.cancelled is False
        assert manager.is_cancelled("r1") is False
        token.cancel()
        assert token.is_set() is True
        assert manager.is_cancelled("r1") is True
        assert manager.active_run_ids() == ["r1"]
        from core.agent.errors import ToolCancelledError

        with pytest.raises(ToolCancelledError):
            token.raise_if_cancelled()


# ---------------------------------------------------------------------------
# AgentRuntime
# ---------------------------------------------------------------------------
class TestAgentRuntime:
    def test_plano_final_imediato_conclui_tarefa(self):
        tool = RecorderTool("echo")
        task_manager = TaskManager()
        events = []
        agent = Agent(
            make_registry(tool),
            scripted_ai([done_plan("pronto")]),
            task_manager=task_manager,
            on_event=lambda name, data: events.append(name),
        )
        ctx = ToolContext(username="alice", run_id="run-final", task_id="task-final")
        result = agent.run("objetivo", ctx)
        assert result == "pronto"
        assert agent.state == AgentState.COMPLETED
        assert agent.run_id == "run-final"
        assert agent.task_id == "task-final"
        assert agent.steps == 1
        assert agent.error == ""
        assert tool.calls == []
        task = agent.task
        assert task is not None
        assert task.task_id == "task-final"
        assert task.state == TaskState.COMPLETED
        assert task.result == "pronto"
        assert task.transitions == ["planning", "completed"]
        assert task.metadata["run_id"] == "run-final"
        status = agent.get_status()
        assert status["state"] == "completed"
        assert status["objective"] == "objetivo"
        assert status["username"] == "alice"
        assert status["history_size"] == 0
        assert status["duration_ms"] >= 0

    def test_plano_com_acao_e_final_apos_observacao(self):
        tool = RecorderTool(
            "echo",
            handler=lambda args, ctx: ToolResult(f"eco:{args['msg']}", "success"),
        )
        prompts = []
        agent = AgentRuntime(
            make_registry(tool),
            scripted_ai(
                [action_plan("echo", {"msg": "oi"}), done_plan("concluido")],
                prompts,
            ),
            task_manager=TaskManager(),
        )
        result = agent.run(
            "ecoar mensagem", ToolContext(username="alice")
        )
        assert result == "concluido"
        assert agent.state == AgentState.COMPLETED
        assert agent.steps == 2
        assert tool.calls == [{"msg": "oi"}]
        assert len(prompts) == 2
        assert "ecoar mensagem" in prompts[0]
        assert "1. echo [success]: eco:oi" in prompts[1]
        assert agent.task.state == TaskState.COMPLETED
        assert agent.task.transitions == [
            "planning", "executing", "planning", "completed"
        ]
        history = agent.history.all()
        assert len(history) == 1
        assert history[0].username == "alice"
        assert history[0].observation == "eco:oi"
        assert history[0].transitions == ["executing", "completed"]

    def test_json_invalido_plano_invalido_e_planejador_com_erro(self):
        tool = RecorderTool("echo")

        invalid = Agent(make_registry(tool), scripted_ai(["texto qualquer"]))
        result = invalid.run("x", ToolContext(username="alice"))
        assert invalid.state == AgentState.FAILED
        assert "JSON valido" in result
        assert "JSON valido" in invalid.error

        no_action = Agent(
            make_registry(tool),
            scripted_ai([json.dumps({"thought": "x", "done": False})]),
        )
        result2 = no_action.run("x", ToolContext(username="alice"))
        assert no_action.state == AgentState.FAILED
        assert result2.startswith("Plano invalido:")
        assert "action" in no_action.error

        unknown = Agent(
            make_registry(tool),
            scripted_ai([action_plan("ferramenta_que_nao_existe")]),
        )
        result3 = unknown.run("x", ToolContext(username="alice"))
        assert unknown.state == AgentState.FAILED
        assert "Plano invalido:" in result3
        assert "desconhecida" in unknown.error
        assert unknown.history.all() == []

        def broken(prompt, username=None):
            raise RuntimeError("IA fora do ar")

        down = Agent(make_registry(tool), broken, task_manager=TaskManager())
        result4 = down.run("x", ToolContext(username="alice"))
        assert down.state == AgentState.FAILED
        assert "IA fora do ar" in result4
        assert down.task.state == TaskState.FAILED
        assert down.error == "IA fora do ar"

    def test_limite_de_passos_resume_ou_usa_ultima_observacao(self):
        tool = RecorderTool("echo")
        prompts = []
        agent = Agent(
            make_registry(tool),
            scripted_ai(
                [
                    action_plan("echo", {"msg": "a"}),
                    action_plan("echo", {"msg": "b"}),
                    "resumo final",
                ],
                prompts,
            ),
            max_steps=2,
            task_manager=TaskManager(),
        )
        result = agent.run("muitas acoes", ToolContext(username="alice"))
        assert result == "resumo final"
        assert agent.state == AgentState.COMPLETED
        assert agent.steps == 2
        assert len(tool.calls) == 2
        assert "Resumo:" in prompts[-1]
        assert agent.task.state == TaskState.COMPLETED

        calls = {"n": 0}

        def summary_fails(prompt, username=None):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("resumo indisponivel")
            return action_plan("echo", {"msg": "unica"})

        fallback = Agent(
            make_registry(tool), summary_fails, max_steps=1,
            task_manager=TaskManager(),
        )
        result2 = fallback.run("uma acao", ToolContext(username="alice"))
        assert result2 == "1. echo [success]: unica"
        assert fallback.state == AgentState.COMPLETED
        assert fallback.error == ""

    def test_aprovacao_no_runtime_estados_e_transicoes(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)
        seen = {}
        holder = {}
        task_manager = TaskManager()

        def confirm(name, args):
            seen["agent_state"] = holder["agent"].state
            seen["task_state"] = holder["agent"].task.state
            return True

        agent = Agent(
            make_registry(tool),
            scripted_ai(
                [action_plan("sensivel", {"msg": "ok"}), done_plan("feito")]
            ),
            confirm_callback=confirm,
            task_manager=task_manager,
            on_event=lambda name, data: seen.setdefault("events", []).append(name),
        )
        holder["agent"] = agent
        result = agent.run("executar sensivel", ToolContext(username="alice"))
        assert result == "feito"
        assert seen["agent_state"] == AgentState.WAITING_APPROVAL
        assert seen["task_state"] == TaskState.WAITING_APPROVAL
        assert "tool.approval_required" in seen["events"]
        assert "tool.execution.started" in seen["events"]
        assert tool.calls == [{"msg": "ok"}]
        assert agent.state == AgentState.COMPLETED
        assert agent.task.state == TaskState.COMPLETED
        assert agent.task.transitions == [
            "planning",
            "executing",
            "waiting_approval",
            "executing",
            "planning",
            "completed",
        ]
        record = agent.history.all()[0]
        assert record.transitions == [
            "pending_approval", "approved", "executing", "completed"
        ]

    def test_aprovacao_negada_cancela_runtime(self):
        tool = RecorderTool("sensivel", requires_confirmation=True)
        task_manager = TaskManager()
        agent = Agent(
            make_registry(tool),
            scripted_ai([action_plan("sensivel", {"msg": "x"})]),
            confirm_callback=lambda name, args: False,
            task_manager=task_manager,
        )
        result = agent.run("executar", ToolContext(username="alice"))
        assert "cancelada" in result
        assert agent.state == AgentState.CANCELLED
        assert agent.error == "approval_denied"
        assert tool.calls == []
        assert agent.task.state == TaskState.CANCELLED
        assert agent.task.transitions == [
            "planning", "executing", "waiting_approval", "cancelled"
        ]
        record = agent.history.all()[0]
        assert record.state == ToolExecutionState.REJECTED
        assert record.error == "approval_denied"

    def test_cancelamento_antes_e_durante_planejamento(self):
        tool = RecorderTool("echo")
        event = threading.Event()
        event.set()
        task_manager = TaskManager()
        agent = Agent(make_registry(tool), scripted_ai([done_plan("x")]),
                      task_manager=task_manager)
        result = agent.run(
            "cancelado", ToolContext(username="alice", cancel_event=event)
        )
        assert result == "Execucao cancelada."
        assert agent.state == AgentState.CANCELLED
        assert agent.steps == 0
        assert agent.task.state == TaskState.CANCELLED
        assert agent.task.transitions == ["planning", "cancelled"]

        manager = CancellationManager()
        holder = {}

        def cancel_during_plan(prompt, username=None):
            assert holder["agent"].state == AgentState.PLANNING
            assert manager.cancel("run-cancel") is True
            return done_plan("nao deveria concluir")

        agent2 = Agent(
            make_registry(tool), cancel_during_plan,
            cancellation_manager=manager, task_manager=TaskManager(),
        )
        holder["agent"] = agent2
        ctx2 = ToolContext(username="alice", run_id="run-cancel")
        result2 = agent2.run("cancelar no plano", ctx2)
        assert result2 == "Execucao cancelada."
        assert agent2.state == AgentState.CANCELLED
        assert agent2.task.state == TaskState.CANCELLED
        assert agent2.task.transitions == ["planning", "cancelled"]

    def test_cancelamento_apos_planejamento_impede_execucao(self):
        tool = RecorderTool("echo")
        manager = CancellationManager()
        holder = {}
        task_manager = TaskManager()

        def plan_and_cancel(prompt, username=None):
            manager.cancel("run-apos-plano")
            return action_plan("echo", {"msg": "x"})

        agent = Agent(
            make_registry(tool), plan_and_cancel,
            cancellation_manager=manager, task_manager=task_manager,
        )
        holder["agent"] = agent
        result = agent.run(
            "nao executar",
            ToolContext(username="alice", run_id="run-apos-plano"),
        )
        assert result == "Execucao cancelada."
        assert tool.calls == []
        assert agent.state == AgentState.CANCELLED
        assert agent.task.state == TaskState.CANCELLED

    def test_cancel_publico_marca_tarefa(self):
        tool = RecorderTool("echo")
        task_manager = TaskManager()
        holder = {}

        def plan_then_noop(prompt, username=None):
            holder["agent"].cancel()
            return done_plan("x")

        manager = CancellationManager()
        agent = Agent(
            make_registry(tool), plan_then_noop,
            cancellation_manager=manager, task_manager=task_manager,
        )
        holder["agent"] = agent
        result = agent.run(
            "cancelar", ToolContext(username="alice", run_id="run-pub")
        )
        assert result == "Execucao cancelada."
        assert agent.state == AgentState.CANCELLED
        assert agent.task.state == TaskState.CANCELLED

        # Sem run ativo, cancel devolve False.
        assert Agent(make_registry(tool), scripted_ai([])).cancel() is False

    def test_no_task_manager_continua_funcionando(self):
        tool = RecorderTool(
            "sensivel", requires_confirmation=True, risk=RiskLevel.HIGH
        )
        agent = Agent(
            make_registry(tool),
            scripted_ai([action_plan("sensivel", {}), done_plan("ok")]),
            confirm_callback=lambda n, a: True,
        )
        assert agent.run("x", ToolContext(username="alice")) == "ok"
        assert agent.state == AgentState.COMPLETED
        assert agent.task is None
        assert agent.task_id
        assert agent.run_id
        assert agent.history.all()[0].status == "success"


# ---------------------------------------------------------------------------
# Workflows seguros
# ---------------------------------------------------------------------------
class TestWorkflowSecure:
    def _workflow(self, tool_name: str, args: dict | None = None):
        from core.workflow.definition import Workflow, WorkflowStep

        wf = Workflow(name="wf-teste", username="alice")
        wf.add_step(WorkflowStep(
            name="passo1", tool_name=tool_name, args=args or {"msg": "x"}
        ))
        return wf

    def test_negacao_de_permissao_falha_workflow_sem_executar(self):
        from core.workflow.definition import WorkflowStatus
        from core.workflow.executor import WorkflowExecutor

        tool = RecorderTool("protegida", permissions=("admin:roles",))
        policy = ToolPermissionPolicy(
            permission_checker=lambda *_: False,
            admin_checker=lambda *_: False,
        )
        executor = WorkflowExecutor(
            make_registry(tool), permission_policy=policy
        )
        wf = executor.execute(self._workflow("protegida"))
        assert wf.status == WorkflowStatus.FAILED
        step = wf.steps[0]
        assert step.status == WorkflowStatus.FAILED
        assert "Permissao negada" in step.result
        assert "admin:roles" in step.error
        assert tool.calls == []
        records = executor._history.all()
        assert len(records) == 1
        assert records[0].state == ToolExecutionState.REJECTED
        assert records[0].username == "alice"

    def test_aprovacao_aprovada_conclui_workflow(self):
        from core.workflow.definition import WorkflowStatus
        from core.workflow.executor import WorkflowExecutor

        tool = RecorderTool("sensivel", requires_confirmation=True)
        approvals = []
        executor = WorkflowExecutor(
            make_registry(tool),
            confirm_callback=lambda n, a: approvals.append((n, a)) or True,
        )
        wf = executor.execute(self._workflow("sensivel", {"msg": "ok"}))
        assert wf.status == WorkflowStatus.COMPLETED
        step = wf.steps[0]
        assert step.status == WorkflowStatus.COMPLETED
        assert step.result == "ok"
        assert wf.context["passo1"] == "ok"
        assert approvals == [("sensivel", {"msg": "ok"})]
        assert tool.calls == [{"msg": "ok"}]
        record = executor._history.all()[0]
        assert record.transitions == [
            "pending_approval", "approved", "executing", "completed"
        ]

    def test_aprovacao_negada_ou_ausente_falha_workflow(self):
        from core.workflow.definition import WorkflowStatus
        from core.workflow.executor import WorkflowExecutor

        tool = RecorderTool("sensivel", requires_confirmation=True)
        denied = WorkflowExecutor(
            make_registry(tool), confirm_callback=lambda n, a: False
        ).execute(self._workflow("sensivel"))
        assert denied.status == WorkflowStatus.FAILED
        assert denied.steps[0].status == WorkflowStatus.FAILED
        assert denied.steps[0].error == "approval_denied"
        assert "cancelada" in denied.steps[0].result
        assert tool.calls == []

        missing = WorkflowExecutor(make_registry(tool)).execute(
            self._workflow("sensivel")
        )
        assert missing.status == WorkflowStatus.FAILED
        assert missing.steps[0].error == "approval_callback_missing"

    def test_validacao_e_erro_falham_workflow(self):
        from core.workflow.definition import WorkflowStatus
        from core.workflow.executor import WorkflowExecutor

        tool = RecorderTool(
            "tipada",
            input_schema={
                "type": "object",
                "properties": {"n": {"type": "integer"}},
                "required": ["n"],
            },
        )
        wf = WorkflowExecutor(make_registry(tool)).execute(
            self._workflow("tipada", {"n": "texto"})
        )
        assert wf.status == WorkflowStatus.FAILED
        assert wf.steps[0].status == WorkflowStatus.FAILED
        assert "n" in wf.steps[0].error
        assert tool.calls == []
        assert "invalid" in wf.steps[0].result.lower()

    def test_workflow_agent_step_usa_runtime_seguro(self):
        from core.workflow.definition import StepType, Workflow, WorkflowStatus, WorkflowStep
        from core.workflow.executor import WorkflowExecutor

        tool = RecorderTool("sensivel", requires_confirmation=True)
        wf = Workflow(name="wf-agent", username="alice")
        wf.add_step(WorkflowStep(
            name="agente",
            step_type=StepType.AGENT,
            args={"objective": "executar"},
        ))
        executor = WorkflowExecutor(
            make_registry(tool),
            ai_complete=scripted_ai(
                [action_plan("sensivel", {"msg": "ok"}), done_plan("feito")]
            ),
            confirm_callback=lambda n, a: True,
        )
        executor.execute(wf)
        assert wf.status == WorkflowStatus.COMPLETED
        assert wf.steps[0].result == "feito"
        assert tool.calls == [{"msg": "ok"}]
        assert executor._history.all()[0].username == "alice"


# ---------------------------------------------------------------------------
# Persistência SQLite e isolamento por usuário
# ---------------------------------------------------------------------------
class TestPersistence:
    def test_execucoes_persistem_transicoes_e_isolam_usuarios(self, users):
        from core.database.repositories.tool_execution_repository import (
            ToolExecutionRepository,
        )

        repo = ToolExecutionRepository()
        history = ExecutionHistory(repository=repo)
        echo = RecorderTool(
            "echo", handler=lambda a, c: ToolResult(a["msg"], "success")
        )
        sensitive = RecorderTool(
            "sensivel",
            requires_confirmation=True,
            handler=lambda a, c: ToolResult("aprovado", "success"),
        )
        executor = Executor(
            make_registry(echo, sensitive),
            confirm_callback=lambda n, a: True,
            history=history,
        )

        success = executor.execute_step(
            "echo", {"msg": "oi"}, ToolContext(username=users["alice"]),
            step_index=1, task_id="task-a", run_id="run-a",
        )
        row = repo.get(success.execution_id)
        assert row is not None
        assert row["username"] == users["alice"]
        assert row["state"] == "completed"
        assert row["status"] == "success"
        assert row["observation"] == "oi"
        assert row["args"] == {"msg": "oi"}
        assert row["transitions"] == ["executing", "completed"]
        assert row["finished_at"]
        assert repo.count("tool_executions", "execution_id = ?",
                          (success.execution_id,)) == 1

        approved = executor.execute_step(
            "sensivel", {"msg": "x"}, ToolContext(username=users["alice"]),
            step_index=2, task_id="task-a", run_id="run-a",
        )
        approved_row = repo.get(approved.execution_id)
        assert approved_row["transitions"] == [
            "pending_approval", "approved", "executing", "completed"
        ]
        assert approved_row["observation"] == "aprovado"

        denied_exec = Executor(
            make_registry(sensitive), history=history
        )
        denied = denied_exec.execute_step(
            "sensivel", {"msg": "x"}, ToolContext(username=users["bob"]),
            step_index=1, task_id="task-b", run_id="run-b",
        )
        denied_row = repo.get(denied.execution_id)
        assert denied_row["username"] == users["bob"]
        assert denied_row["state"] == "rejected"
        assert denied_row["error"] == "approval_callback_missing"
        assert denied_row["transitions"] == ["pending_approval", "rejected"]

        assert [r["execution_id"] for r in repo.list_for_run("run-a")] == [
            success.execution_id, approved.execution_id
        ]
        alice_recent = repo.list_recent(users["alice"])
        assert {r["username"] for r in alice_recent} == {users["alice"]}
        bob_recent = repo.list_recent(users["bob"])
        assert [r["execution_id"] for r in bob_recent] == [denied.execution_id]
        assert len(repo.list_recent()) == 3

    def test_task_manager_persiste_e_runtime_com_repositorio(self, users):
        from core.database.repositories.user_repository import AgentTaskRepository

        task_repo = AgentTaskRepository()
        manager = TaskManager(repository=task_repo)
        task = manager.create("objetivo manual", users["alice"], task_id="manual-1")
        manager.transition(task.task_id, TaskState.PLANNING)
        manager.complete(task.task_id, "feito", steps=1)
        row = task_repo.find_one("agent_tasks", "id = ?", ("manual-1",))
        assert row["username"] == users["alice"]
        assert row["status"] == "completed"
        assert row["result"] == "feito"

        tool = RecorderTool("echo")
        runtime = Agent(
            make_registry(tool),
            scripted_ai([action_plan("echo", {"msg": "x"}), done_plan("fim")]),
            task_manager=manager,
        )
        ctx = ToolContext(
            username=users["alice"], task_id="auto-1", run_id="auto-run-1"
        )
        assert runtime.run("automatico", ctx) == "fim"
        row2 = task_repo.find_one("agent_tasks", "id = ?", ("auto-1",))
        assert row2["status"] == "completed"
        assert row2["result"] == "fim"

        failed = Agent(
            make_registry(tool),
            scripted_ai(["invalido"]),
            task_manager=manager,
        )
        failed.run(
            "falhar",
            ToolContext(username=users["alice"], task_id="auto-2", run_id="auto-run-2"),
        )
        row3 = task_repo.find_one("agent_tasks", "id = ?", ("auto-2",))
        assert row3["status"] == "failed"
        assert "JSON valido" in row3["result"]

        bob_task = manager.create("bob", users["bob"], task_id="bob-1")
        manager.transition(bob_task.task_id, TaskState.PLANNING)
        alice_tasks = [
            r["id"]
            for r in task_repo.find_all(
                "agent_tasks", "username = ?", (users["alice"],), order="id ASC"
            )
        ]
        assert alice_tasks == ["auto-1", "auto-2", "manual-1"]
        assert [t.task_id for t in manager.list_for_user(users["alice"])] == [
            "manual-1", "auto-1", "auto-2"
        ]
        assert [t.task_id for t in manager.list_for_user(users["bob"])] == ["bob-1"]

    def test_historico_sobrevive_a_falha_do_repositorio(self):
        class BrokenRepo:
            def upsert(self, record):
                raise RuntimeError("sqlite indisponível")

        tool = RecorderTool("echo")
        history = ExecutionHistory(repository=BrokenRepo())
        result = Executor(make_registry(tool), history=history).execute_step(
            "echo", {"msg": "ok"}, ToolContext(username="alice"),
            step_index=1, run_id="run-broken-db",
        )
        assert result.status == "success"
        assert len(history.list_for_run("run-broken-db")) == 1
