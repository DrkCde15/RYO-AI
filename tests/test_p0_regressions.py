"""Testes de regressao para as correcoes P0.

Os testes evitam importar as bibliotecas de desktop/Windows ausentes em
ambientes de CI: as verificacoes de `memory.py`, `tools.py`, Streamlit e
dependencias sao estaticas (AST/texto) e as ferramentas legadas sao
substituidas por um modulo `tools` falso via monkeypatch.
"""

from __future__ import annotations

import ast
import builtins
import sys
import tomllib
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _undefined_globals(path: Path) -> set[str]:
    """Retorna nomes usados mas nunca definidos/importados em um modulo."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    defined: set[str] = set()
    loaded: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                defined.add(alias.asname or alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                defined.add(alias.asname or alias.name)
        elif isinstance(node, ast.Name):
            if isinstance(node.ctx, ast.Store):
                defined.add(node.id)
            elif isinstance(node.ctx, ast.Load):
                loaded.add(node.id)
        elif isinstance(node, ast.arg):
            defined.add(node.arg)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            defined.add(node.name)

    ignorados = set(dir(builtins)) | {
        "__file__", "__name__", "__doc__", "__package__", "__builtins__",
    }
    return loaded - defined - ignorados


def _function_node(path: Path, name: str) -> ast.FunctionDef:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"funcao {name} nao encontrada em {path}")


def _calls(node: ast.AST) -> set[str]:
    result = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call) and isinstance(child.func, ast.Name):
            result.add(child.func.id)
    return result


@pytest.fixture
def fake_tools(monkeypatch):
    """Modulo `tools` minimo, com duas ferramentas e registro de chamadas."""
    calls: list[tuple] = []

    class FakeToolContext:
        def __init__(self, username, token=None, session_id=None, status=None):
            self.username = username
            self.token = token
            self.session_id = session_id
            self.status = status

    def execute_tool(name, args, context):
        calls.append((name, args, context))
        return f"{name}:{context.username}", "success"

    definitions = [
        types.SimpleNamespace(
            name="echo", description="Echo", parameters={"msg": "texto"},
            prompt_description=lambda: {},
        ),
        types.SimpleNamespace(
            name="sensitive", description="Sensitive", parameters={},
            prompt_description=lambda: {},
        ),
    ]
    module = types.ModuleType("tools")
    module.ToolContext = FakeToolContext
    module.execute_tool = execute_tool
    module.TOOLS = {d.name: d for d in definitions}

    monkeypatch.setitem(sys.modules, "tools", module)
    return module, calls


class TestCorrecoesEstaticas:
    def test_memory_e_tools_sem_nomes_indefinidos(self):
        # Cobre C1 (garantir_banco_sqlite) e C2 (gerar_resposta_ia).
        assert _undefined_globals(ROOT / "memory.py") == set()
        assert _undefined_globals(ROOT / "tools.py") == set()

    def test_garantir_banco_sqlite_delega_ao_schema(self):
        funcao = _function_node(ROOT / "memory.py", "garantir_banco_sqlite")
        # ensure_seed() cria o schema e semeia RBAC (antes: criar_tabelas()).
        assert "ensure_seed" in _calls(funcao)

        get_connection = _function_node(ROOT / "memory.py", "get_connection")
        assert "garantir_banco_sqlite" in _calls(get_connection)

    def test_streamlit_le_token_da_api(self):
        fonte = (ROOT / "streamlit_app.py").read_text(encoding="utf-8")
        assert 'data.get("token")' in fonte
        assert 'data["token"]' in fonte
        assert "access_token" not in fonte

    def test_dependencias_e_entry_point(self):
        pyproject = tomllib.loads(
            (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        )
        deps = pyproject["project"]["dependencies"]
        assert "pydantic-settings" in deps
        assert "streamlit" in deps
        assert pyproject["project"]["scripts"]["ryo-mcp"] == "mcps.server:main"

        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        assert "pydantic-settings" in requirements
        assert "streamlit" in requirements


class TestAdaptadorDeFerramentas:
    def test_adapter_delega_execucao_e_status(self, fake_tools):
        from core.agent.legacy_adapter import LegacyToolAdapter
        from core.agent.tool import ToolContext

        module, calls = fake_tools
        definition = module.TOOLS["echo"]
        adapter = LegacyToolAdapter(definition)

        assert adapter.spec.name == "echo"
        assert adapter.spec.parameters == {"msg": "texto"}
        # A confirmacao pertence a implementacao legada; nao duplicar.
        assert adapter.spec.requires_confirmation is False

        marker = object()
        resultado = adapter.execute(
            {"msg": "oi"},
            ToolContext(username="julio", extra={"status": marker}),
        )

        assert resultado.observation == "echo:julio"
        assert resultado.status == "success"
        assert len(calls) == 1
        nome, args, ctx = calls[0]
        assert nome == "echo"
        assert args == {"msg": "oi"}
        assert ctx.status is marker

    def test_registro_popula_registry(self, fake_tools):
        from core.agent.legacy_adapter import register_legacy_tools
        from core.agent.registry import ToolRegistry

        registry = ToolRegistry()
        total = register_legacy_tools(registry)

        assert total == 2
        assert registry.list_tools() == ["echo", "sensitive"]

    def test_orchestrator_registra_ferramentas_e_preserva_status(self, fake_tools, monkeypatch):
        from core.agent import orchestrator as orchestrator_module
        from core.agent.orchestrator import AgentOrchestratorModule
        from core.agent.registry import ToolRegistry

        class StubEventBus:
            def __init__(self):
                self.events = []

            def publish(self, event):
                self.events.append(event)

        class StubContainer:
            def __init__(self):
                self.event_bus = StubEventBus()

            def resolve(self, name):
                raise AssertionError("nao deve resolver servicos neste teste")

        class FakeAgent:
            ultimo_ctx = None

            def __init__(self, registry, ai_complete, confirm_callback=None):
                self.registry = registry

            def run(self, objective, ctx):
                FakeAgent.ultimo_ctx = ctx
                return "ok"

            def get_status(self):
                return {"task_id": "t1", "state": "completed", "result": "ok"}

            @property
            def task_id(self):
                return "t1"

            @property
            def state(self):
                return types.SimpleNamespace(value="completed")

            @property
            def steps(self):
                return 1

        monkeypatch.setattr(orchestrator_module, "Agent", FakeAgent)

        container = StubContainer()
        modulo = AgentOrchestratorModule(container)
        modulo._registry = ToolRegistry()
        monkeypatch.setattr(modulo, "_persist_task", lambda *a, **k: None)
        monkeypatch.setattr(modulo, "_get_ai_complete", lambda: lambda *a, **k: "ok")

        marker = object()
        resposta = modulo.run_agent("fazer algo", "julio", status=marker)

        assert resposta == "ok"
        assert len(modulo.registry) == 2
        assert FakeAgent.ultimo_ctx.extra["status"] is marker
        assert container.event_bus.events

    def test_orchestrator_falha_explicitamente_sem_ferramentas(self, monkeypatch):
        from core.agent import legacy_adapter
        from core.agent.orchestrator import AgentOrchestratorModule
        from core.agent.registry import ToolRegistry

        def sem_dependencias(registry):
            raise ImportError("dependencias de ferramentas ausentes")

        monkeypatch.setattr(
            legacy_adapter, "register_legacy_tools", sem_dependencias
        )
        modulo = AgentOrchestratorModule(None)
        modulo._registry = ToolRegistry()

        # O shim em agent.py captura RuntimeError e cai para o agente legado.
        with pytest.raises(RuntimeError, match="Nenhuma ferramenta"):
            modulo.run_agent("fazer algo", "julio")

    def test_orchestrator_registra_legadas_mesmo_com_plugin_registrado(self, fake_tools):
        from core.agent.orchestrator import AgentOrchestratorModule
        from core.agent.registry import ToolRegistry
        from core.agent.tool import BaseTool, ToolResult, ToolSpec

        class PluginTool(BaseTool):
            spec = ToolSpec(
                name="plugin.demo.word_count",
                description="Ferramenta de plugin",
                parameters={},
            )

            def execute(self, args, ctx):
                return ToolResult(observation="ok", status="success")

        modulo = AgentOrchestratorModule(None)
        modulo._registry = ToolRegistry()
        modulo.registry.register(PluginTool())

        assert modulo._ensure_tools_registered() is True
        assert modulo.registry.has("plugin.demo.word_count")
        assert modulo.registry.has("echo")
        assert modulo.registry.has("sensitive")
        assert len(modulo.registry) == 3


class TestFerramentasDeArquivo:
    def test_buscar_arquivo_aceita_caminho_absoluto(self, tmp_path):
        from commands.files import buscar_arquivo_por_nome

        arquivo = tmp_path / "sub" / "doc.pdf"
        arquivo.parent.mkdir()
        arquivo.write_bytes(b"%PDF-1.4")
        assert buscar_arquivo_por_nome(str(arquivo)) == arquivo.resolve()

    def test_listar_arquivos_aceita_pasta_absoluta(self, tmp_path):
        from commands.files import listar_arquivos

        pasta = tmp_path / "Music"
        pasta.mkdir()
        (pasta / "doc.pdf").write_bytes(b"%PDF")

        class Match:
            lastindex = 2

            def group(self, index=0):
                return {1: "pdf", 2: str(pasta)}.get(index, "")

        saida = listar_arquivos(Match(), "alice")
        assert "doc.pdf" in saida

    def test_analisar_arquivos_preapproved_nao_pede_confirmacao(
        self, tmp_path, monkeypatch
    ):
        from commands import files

        arquivo = tmp_path / "doc.txt"
        arquivo.write_text("conteudo", encoding="utf-8")
        monkeypatch.setattr(files, "buscar_arquivo_por_nome", lambda nome: arquivo)
        monkeypatch.setattr(
            files, "gerar_resposta_ia", lambda prompt, session_id, username: "analise ok"
        )

        def fail_confirm(*args, **kwargs):
            raise AssertionError("nao deveria pedir confirmacao")

        monkeypatch.setattr(files, "_confirmar_analise", fail_confirm)
        assert (
            files.analisar_arquivos("doc.txt", "alice", preapproved=True)
            == "analise ok"
        )
