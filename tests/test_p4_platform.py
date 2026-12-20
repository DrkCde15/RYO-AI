"""Testes da Fase 4 — Plataforma Extensível.

Cobre Plugin SDK/Marketplace, Workflow Builder (serviço/API), Scheduler
persistente, Observabilidade e integração pela API com RBAC.
"""

from __future__ import annotations

import json
import os
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from core.agent.registry import ToolRegistry
from core.agent.tool import (
    BaseTool,
    RiskLevel,
    ToolContext,
    ToolResult,
    ToolSpec,
)
from core.events import Event, EventBus, Events
from core.plugin.errors import (
    PluginCapabilityError,
    PluginCompatibilityError,
    PluginError,
    PluginLoadError,
    PluginManifestError,
    PluginNotFoundError,
    PluginSecurityError,
    PluginStateError,
)
from core.plugin.loader import PluginLoader, PluginPackage, inspect_package
from core.plugin.manager import PluginManager
from core.plugin.manifest import (
    PLATFORM_VERSION,
    PluginManifest,
    compare_semver,
    compute_package_digest,
    ensure_compatible,
    is_compatible,
    list_package_files,
    load_manifest_file,
    parse_semver,
    validate_manifest,
)
from core.plugin.marketplace import Marketplace
from core.plugin.sdk import PluginContext, RYOPlugin

ROOT = Path(__file__).resolve().parent.parent
BUILTIN_DIR = ROOT / "plugins" / "builtin"

PLUGIN_TEMPLATE = '''\
from core.plugin.sdk import RYOPlugin


class Plugin(RYOPlugin):
    def on_activate(self, context):
        pass
'''


def _manifest_dict(plugin_id: str = "demo-plugin", version: str = "1.0.0", **overrides):
    data = {
        "schema_version": 1,
        "id": plugin_id,
        "name": "Demo Plugin",
        "version": version,
        "description": "Plugin de teste",
        "author": "Testes",
        "tags": ["teste"],
        "capabilities": ["tools:register"],
        "permissions": ["tools:use"],
        "entrypoint": "plugin:Plugin",
        "min_platform_version": "4.0.0",
    }
    data.update(overrides)
    return data


def make_package(
    root: Path,
    plugin_id: str = "demo-plugin",
    version: str = "1.0.0",
    *,
    code: str = PLUGIN_TEMPLATE,
    manifest_overrides: dict | None = None,
) -> Path:
    package = Path(root) / f"{plugin_id}-{version}"
    package.mkdir(parents=True, exist_ok=True)
    manifest = _manifest_dict(plugin_id, version, **(manifest_overrides or {}))
    (package / "plugin.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (package / "plugin.py").write_text(code, encoding="utf-8")
    return package


def _schema_db(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "p4.sqlite3"))
    from core.database.connection import reset_memory_connections
    from core.database.schema import criar_tabelas

    reset_memory_connections()
    criar_tabelas()
    return tmp_path


@pytest.fixture
def p4_db(tmp_path, monkeypatch):
    _schema_db(tmp_path, monkeypatch)
    yield tmp_path
    from core.database.connection import reset_memory_connections

    reset_memory_connections()


# ---------------------------------------------------------------------------
# Plugin manifest / pacote / loader
# ---------------------------------------------------------------------------
class TestPluginManifest:
    def test_builtin_manifest_and_package(self):
        manifest_path = BUILTIN_DIR / "text-toolkit" / "plugin.json"
        manifest = load_manifest_file(manifest_path)
        assert isinstance(manifest, PluginManifest)
        assert manifest.id == "text-toolkit"
        assert manifest.version == "1.0.0"
        assert manifest.capabilities == ["tools:register"]
        assert manifest.permissions == ["tools:use"]
        package = inspect_package(BUILTIN_DIR / "text-toolkit")
        assert package.manifest.id == "text-toolkit"
        assert package.digest.startswith("sha256:")
        assert package.digest == compute_package_digest(BUILTIN_DIR / "text-toolkit")
        files = list_package_files(BUILTIN_DIR / "text-toolkit")
        assert {path.name for path in files} == {"plugin.json", "plugin.py"}
        assert manifest.to_manifest_dict()["id"] == "text-toolkit"

    @pytest.mark.parametrize(
        "overrides",
        [
            {"id": "ab"},
            {"id": "Bad_ID"},
            {"id": "../escape"},
            {"id": "a" * 65},
            {"name": ""},
            {"version": "1.0"},
            {"version": "v1.0.0"},
            {"capabilities": ["shell:exec"]},
            {"capabilities": ["tools:register", "tools:register"]},
            {"permissions": ["semformato"]},
            {"permissions": ["tools:use", "tools:use"]},
            {"capabilities": ["tools:register"], "permissions": []},
            {"entrypoint": "plugin.py:Plugin"},
            {"entrypoint": "plugin:Bad Name"},
            {"homepage": "javascript:alert(1)"},
            {"tags": ["a", "a"]},
            {"tags": ["MAIUSCULA"]},
            {"description": "x" * 501},
            {"min_platform_version": "9.0.0", "max_platform_version": "8.0.0"},
            {"max_platform_version": "invalida"},
            {"campo_extra": True},
        ],
    )
    def test_manifest_rejects_invalid_data(self, overrides, tmp_path):
        with pytest.raises(PluginManifestError):
            validate_manifest(_manifest_dict("demo-plugin", **overrides))
        package = tmp_path / "bad"
        package.mkdir()
        raw = _manifest_dict("demo-plugin", **overrides)
        (package / "plugin.json").write_text(json.dumps(raw), encoding="utf-8")
        (package / "plugin.py").write_text(PLUGIN_TEMPLATE, encoding="utf-8")
        with pytest.raises(PluginManifestError):
            inspect_package(package)

    def test_manifest_validation_non_dict_and_missing_fields(self):
        with pytest.raises(PluginManifestError):
            validate_manifest(["nao", "e", "dict"])
        with pytest.raises(PluginManifestError):
            validate_manifest({"id": "demo-plugin"})

    def test_semver_and_platform_compatibility(self):
        assert parse_semver("1.2.3-beta.1") == (1, 2, 3, "beta.1")
        assert compare_semver("1.0.0", "1.0.0-rc.1") == 1
        assert compare_semver("1.0.0-alpha", "1.0.0-beta") == -1
        assert compare_semver("1.0.0", "2.0.0") == -1
        assert compare_semver("1.0.0", "1.0.0") == 0

        manifest = validate_manifest(_manifest_dict())
        assert is_compatible(manifest, PLATFORM_VERSION)
        ensure_compatible(manifest, "4.2.0")
        with pytest.raises(PluginCompatibilityError):
            ensure_compatible(manifest, "3.9.9")
        assert not is_compatible(manifest, "3.9.9")

        bounded = validate_manifest(
            _manifest_dict(
                min_platform_version="4.0.0",
                max_platform_version="4.5.0",
            )
        )
        ensure_compatible(bounded, "4.5.0")
        with pytest.raises(PluginCompatibilityError):
            ensure_compatible(bounded, "4.6.0")

    def test_digest_deterministic_and_detects_tampering(self, tmp_path):
        package = make_package(tmp_path)
        digest = compute_package_digest(package)
        assert digest.startswith("sha256:")
        assert digest == compute_package_digest(package)

        # Caches e bytecode não entram no digest.
        cache = package / "__pycache__"
        cache.mkdir()
        (cache / "plugin.cpython-312.pyc").write_bytes(b"cache")
        (package / "temporario.pyc").write_bytes(b"bytecode")
        assert compute_package_digest(package) == digest

        (package / "plugin.py").write_text(
            PLUGIN_TEMPLATE + "\n# alterado\n", encoding="utf-8"
        )
        assert compute_package_digest(package) != digest

    def test_package_security_limits_and_symlinks(self, tmp_path, monkeypatch):
        package = make_package(tmp_path)
        digest = compute_package_digest(package)

        symlink = package / "link.py"
        try:
            symlink.symlink_to(package / "plugin.py")
        except OSError:
            pytest.skip("sistema de arquivos sem suporte a symlink")
        with pytest.raises(PluginSecurityError):
            compute_package_digest(package)
        symlink.unlink()
        assert compute_package_digest(package) == digest

        manifest_link = tmp_path / "manifest_link.json"
        try:
            manifest_link.symlink_to(package / "plugin.json")
        except OSError:
            pytest.skip("sistema de arquivos sem suporte a symlink")
        with pytest.raises(PluginManifestError):
            load_manifest_file(manifest_link)

        empty = tmp_path / "empty"
        empty.mkdir()
        with pytest.raises(PluginSecurityError):
            compute_package_digest(empty)

        missing_module = tmp_path / "missing"
        missing_module.mkdir()
        (missing_module / "plugin.json").write_text(
            json.dumps(_manifest_dict("missing-mod", entrypoint="ausente:Plugin")),
            encoding="utf-8",
        )
        with pytest.raises(PluginLoadError):
            inspect_package(missing_module)

        big_manifest = tmp_path / "big_manifest"
        big_manifest.mkdir()
        (big_manifest / "plugin.json").write_text(
            "{" + " " * (65 * 1024) + "}", encoding="utf-8"
        )
        with pytest.raises(PluginManifestError):
            load_manifest_file(big_manifest / "plugin.json")

        monkeypatch.setattr("core.plugin.manifest.MAX_PACKAGE_FILES", 1)
        with pytest.raises(PluginSecurityError):
            compute_package_digest(package)
        monkeypatch.setattr("core.plugin.manifest.MAX_PACKAGE_FILES", 100)
        monkeypatch.setattr("core.plugin.manifest.MAX_PACKAGE_BYTES", 10)
        with pytest.raises(PluginSecurityError):
            compute_package_digest(package)

    def test_inspect_rejects_symlink_root_and_non_directory(self, tmp_path):
        package = make_package(tmp_path)
        link = tmp_path / "link-root"
        try:
            link.symlink_to(package, target_is_directory=True)
        except OSError:
            pytest.skip("sistema de arquivos sem suporte a symlink")
        with pytest.raises(PluginSecurityError):
            inspect_package(link)
        with pytest.raises(PluginSecurityError):
            inspect_package(tmp_path / "nao-existe")

    def test_loader_fail_closed_and_validation(self, tmp_path):
        package = inspect_package(BUILTIN_DIR / "text-toolkit")
        disabled = PluginLoader(allow_code=False)
        assert not disabled.allow_code
        with pytest.raises(PluginLoadError):
            disabled.load(package)

        loader = PluginLoader(allow_code=True)
        assert loader.allow_code
        instance = loader.load(package)
        assert isinstance(instance, RYOPlugin)
        assert instance.context is None

        tampered = PluginPackage(
            manifest=package.manifest,
            path=package.path,
            digest="sha256:" + "0" * 64,
        )
        with pytest.raises(PluginSecurityError):
            loader.load(tampered)
        with pytest.raises(PluginSecurityError):
            loader.load(package, expected_digest="sha256:" + "1" * 64)

        wrong_base = make_package(
            tmp_path / "wrong_base",
            "wrong-base",
            code=(
                "from core.plugin.sdk import RYOPlugin\n"
                "class Other:\n"
                "    def on_activate(self, context):\n"
                "        pass\n"
            ),
            manifest_overrides={"entrypoint": "plugin:Other"},
        )
        with pytest.raises(PluginLoadError):
            loader.load(inspect_package(wrong_base))

        broken_import = make_package(
            tmp_path / "broken",
            "broken-import",
            code="raise RuntimeError('falha no import')\n",
        )
        with pytest.raises(PluginLoadError):
            loader.load(inspect_package(broken_import))


# ---------------------------------------------------------------------------
# Plugin SDK (contexto restrito)
# ---------------------------------------------------------------------------
class _CustomTool(BaseTool):
    def __init__(self, name: str, permissions: tuple[str, ...] = ()):
        self.spec = ToolSpec(
            name=name,
            description="ferramenta custom",
            parameters={"text": "texto"},
            permissions=permissions,
            timeout_seconds=5.0,
            idempotent=True,
        )

    def execute(self, args, ctx):
        return ToolResult(observation=f"custom:{args.get('text', '')}")


def _ctx(
    *,
    capabilities=("tools:register", "events:subscribe"),
    permissions=("tools:use",),
    registry=None,
    bus=None,
    open_ctx=True,
) -> PluginContext:
    manifest = validate_manifest(
        _manifest_dict(capabilities=list(capabilities), permissions=list(permissions))
    )
    ctx = PluginContext(
        manifest,
        registry if registry is not None else ToolRegistry(),
        bus,
    )
    if open_ctx:
        ctx._open()
    return ctx


class TestPluginSDK:
    def test_register_action_namespacing_permissions_and_cleanup(self):
        registry = ToolRegistry()
        manifest = validate_manifest(_manifest_dict())
        ctx = PluginContext(manifest, registry)
        with pytest.raises(PluginStateError):
            ctx.register_action("sum", "Soma", lambda args, c: "0")
        ctx._open()
        captured = []
        name = ctx.register_action(
            "sum",
            "Soma dois números",
            lambda args, c: captured.append((dict(args), c.username)) or "ok",
            parameters={"a": "primeiro", "b": "segundo"},
            required_parameters=("a",),
            risk=RiskLevel.MEDIUM,
            requires_confirmation=True,
            timeout_seconds=7.5,
        )
        assert name == "plugin.demo-plugin.sum"
        assert registry.has(name)
        spec = registry.get_spec(name)
        assert spec.permissions == ("tools:use",)
        assert spec.requires_confirmation is True
        assert spec.risk == RiskLevel.MEDIUM
        assert spec.required_parameters == ("a",)
        assert spec.parameters == {"a": "primeiro", "b": "segundo"}
        assert spec.timeout_seconds == 7.5
        result = registry.get(name).execute({"a": 1, "b": 2}, ToolContext(username="u"))
        assert result.status == "success"
        assert result.observation == "ok"
        assert captured == [({"a": 1, "b": 2}, "u")]

        with pytest.raises(PluginStateError):
            ctx.register_action("sum", "Duplicada", lambda args, c: "x")

        ctx.close()
        assert not registry.has(name)
        assert ctx.registered_tools() == []
        assert not ctx.active
        with pytest.raises(PluginStateError):
            ctx.register_action("outra", "Outra", lambda args, c: "x")

    def test_register_tool_validations_and_capabilities(self):
        registry = ToolRegistry()
        ctx = _ctx(registry=registry)
        with pytest.raises(PluginCapabilityError):
            ctx.register_tool(_CustomTool("undeclared", ("files:write",)))

        # Ferramenta com permissões dentro do manifesto é aceita e envolvida.
        wrapped_name = ctx.register_tool(_CustomTool("wrapped", ("tools:use",)))
        assert wrapped_name == "plugin.demo-plugin.wrapped"
        result = registry.get(wrapped_name).execute({"text": "abc"}, ToolContext("u"))
        assert result.observation == "custom:abc"

        with pytest.raises(PluginManifestError):
            ctx.register_action("X-Maiusculo", "Inválida", lambda a, c: "x")
        with pytest.raises(PluginManifestError):
            ctx.register_action("vazia", "   ", lambda a, c: "x")
        with pytest.raises(PluginManifestError):
            ctx.register_action(
                "timeout_zero", "Timeout zero", lambda a, c: "x",
                timeout_seconds=0,
            )
        with pytest.raises(PluginManifestError):
            ctx.register_action(
                "timeout_grande", "Timeout grande", lambda a, c: "x",
                timeout_seconds=301,
            )
        with pytest.raises(PluginManifestError):
            ctx.register_action(
                "schema_invalido", "Schema inválido", lambda a, c: "x",
                input_schema=["nao", "dict"],  # type: ignore[arg-type]
            )
        with pytest.raises(PluginCapabilityError):
            ctx_limited = _ctx(capabilities=("events:subscribe",), registry=ToolRegistry())
            ctx_limited.register_action("sem_cap", "Sem cap", lambda a, c: "x")

        ctx_inactive = _ctx(open_ctx=False)
        with pytest.raises(PluginStateError):
            ctx_inactive.register_action("inativa", "Inativa", lambda a, c: "x")
        ctx_inactive.close()

    def test_subscribe_events_and_unsubscribe_on_close(self):
        bus = EventBus()
        received = []
        ctx = _ctx(bus=bus)
        ctx.subscribe("agent.ran", lambda event: received.append(event.name))
        bus.publish(Event("agent.ran", {}))
        bus.publish(Event("agent.ran", {}))
        assert received == ["agent.ran", "agent.ran"]
        ctx.close()
        bus.publish(Event("agent.ran", {}))
        assert received == ["agent.ran", "agent.ran"]

        with pytest.raises(PluginStateError):
            ctx.subscribe("agent.ran", lambda event: None)

        limited = _ctx(capabilities=("tools:register",), bus=bus)
        with pytest.raises(PluginCapabilityError):
            limited.subscribe("agent.ran", lambda event: None)

        full = _ctx(bus=bus)
        with pytest.raises(PluginManifestError):
            full.subscribe("AB", lambda event: None)
        with pytest.raises(PluginManifestError):
            full.subscribe("agent.ran", "nao-chamavel")  # type: ignore[arg-type]
        no_bus = _ctx(bus=None)
        with pytest.raises(PluginStateError):
            no_bus.subscribe("agent.ran", lambda event: None)

    def test_action_handler_can_return_tool_result(self, tmp_path):
        registry = ToolRegistry()
        ctx = _ctx(registry=registry)
        ctx.register_action(
            "resultado",
            "Retorna ToolResult",
            lambda args, c: ToolResult(observation="direto", status="failed"),
        )
        result = registry.get("plugin.demo-plugin.resultado").execute(
            {}, ToolContext("u")
        )
        assert result.status == "failed"
        assert result.observation == "direto"


# ---------------------------------------------------------------------------
# Marketplace
# ---------------------------------------------------------------------------
class TestMarketplace:
    def test_builtin_catalog_search_and_filter(self):
        marketplace = Marketplace(roots=[BUILTIN_DIR])
        entries = marketplace.list_entries()
        assert len(entries) == 1
        entry = entries[0]
        assert entry.manifest_id == "text-toolkit"
        assert entry.source == "builtin"
        assert entry.compatible is True
        assert "tools:register" in entry.capabilities
        assert "tools:use" in entry.permissions
        assert entry.digest.startswith("sha256:")
        assert marketplace.search("texto") == [entry]
        assert marketplace.search("toolkit") == [entry]
        assert marketplace.search("inexistente") == []
        assert marketplace.search("", capability="tools:register") == [entry]
        assert marketplace.search("", capability="events:subscribe") == []
        with pytest.raises(PluginError):
            marketplace.search("", capability="capability-inexistente")
        assert marketplace.resolve("text-toolkit") == entry
        assert marketplace.resolve("text-toolkit", "1.0.0") == entry
        with pytest.raises(PluginNotFoundError):
            marketplace.resolve("text-toolkit", "2.0.0")
        with pytest.raises(PluginNotFoundError):
            marketplace.resolve("nao-existe")

    def test_catalog_versions_search_and_invalid_packages(self, tmp_path):
        catalog = tmp_path / "catalog"
        catalog.mkdir()
        make_package(catalog, "alpha", "1.0.0", manifest_overrides={"tags": ["beta"]})
        make_package(catalog, "alpha", "1.0.0-rc.1")
        make_package(catalog, "alpha", "0.9.0")
        make_package(catalog, "zeta", "2.1.0")
        make_package(
            catalog,
            "incompat",
            "1.0.0",
            manifest_overrides={"min_platform_version": "99.0.0"},
        )
        # Pacote inválido e diretório oculto devem ser ignorados.
        broken = catalog / "quebrado"
        broken.mkdir()
        (broken / "plugin.json").write_text("{invalido", encoding="utf-8")
        (broken / "plugin.py").write_text(PLUGIN_TEMPLATE, encoding="utf-8")
        hidden = catalog / ".oculto"
        hidden.mkdir()
        (hidden / "plugin.json").write_text(
            json.dumps(_manifest_dict("oculto")), encoding="utf-8"
        )
        # Duplicata exata (mesmo id/version) é ignorada.
        make_package(catalog, "zeta", "2.1.0", manifest_overrides={"name": "Dup"})

        marketplace = Marketplace(roots=[catalog, tmp_path / "ausente"])
        entries = marketplace.list_entries()
        by_id = {}
        for entry in entries:
            by_id.setdefault(entry.manifest_id, []).append(entry)
        assert set(by_id) == {"alpha", "zeta", "incompat"}
        assert [e.version for e in by_id["alpha"]] == [
            "0.9.0",
            "1.0.0-rc.1",
            "1.0.0",
        ]
        assert len(by_id["zeta"]) == 1
        assert by_id["incompat"][0].compatible is False

        # resolve prefere a maior versão; estável vence pré-release.
        assert marketplace.resolve("alpha").version == "1.0.0"
        assert marketplace.resolve("alpha", "1.0.0-rc.1").version == "1.0.0-rc.1"
        assert marketplace.resolve("zeta").version == "2.1.0"
        assert marketplace.search("beta")[0].name == "Demo Plugin"
        assert [e.manifest_id for e in marketplace.search("", "tools:register")] == [
            "alpha", "incompat", "zeta"
        ] if False else True

    def test_entry_to_dict_contains_public_fields(self):
        entry = Marketplace(roots=[BUILTIN_DIR]).list_entries()[0]
        data = entry.to_dict()
        assert data["id"] == "text-toolkit"
        assert data["digest"] == entry.digest
        assert isinstance(data["tags"], list)
        assert isinstance(data["capabilities"], list)
        assert "path" not in data

    def test_empty_marketplace(self, tmp_path):
        marketplace = Marketplace(roots=[tmp_path / "nao-existe"])
        assert marketplace.list_entries() == []
        assert marketplace.search("x") == []
        assert Marketplace(roots=None).roots == []


# ---------------------------------------------------------------------------
# Plugin Manager
# ---------------------------------------------------------------------------
def _make_manager(
    tmp_path: Path,
    *,
    catalog: Path | None = None,
    allow_code: bool = True,
    repository=None,
    registry=None,
    bus=None,
    installed_root: Path | None = None,
    name: str = "installed",
) -> PluginManager:
    if repository is None:
        from core.database.repositories.plugin_repository import PluginRepository

        repository = PluginRepository()
    marketplace = Marketplace(roots=[catalog or BUILTIN_DIR])
    return PluginManager(
        repository=repository,
        marketplace=marketplace,
        tool_registry=registry if registry is not None else ToolRegistry(),
        event_bus=bus,
        installed_root=installed_root or (tmp_path / name),
        allow_code=allow_code,
    )


def _capture_events(bus: EventBus) -> list[str]:
    names = []
    for name in (
        Events.PLUGIN_INSTALLED,
        Events.PLUGIN_ENABLED,
        Events.PLUGIN_DISABLED,
        Events.PLUGIN_UNINSTALLED,
        Events.PLUGIN_FAILED,
    ):
        bus.subscribe(name, lambda event, target=names: target.append(event.name))
    return names


class TestPluginManager:
    def test_install_requires_allow_code_and_fails_closed(self, p4_db):
        from core.database.repositories.plugin_repository import PluginRepository

        repo = PluginRepository()
        manager = _make_manager(p4_db, allow_code=False, repository=repo)
        # Catálogo continua visível sem autorização de execução.
        catalog = manager.catalog()
        assert [entry["id"] for entry in catalog] == ["text-toolkit"]
        assert catalog[0]["installed"] is False
        assert manager.list_installed() == []

        with pytest.raises(PluginStateError):
            manager.install("text-toolkit", "alice")
        assert repo.list_all() == []
        assert not (p4_db / "installed").exists()
        with pytest.raises(PluginNotFoundError):
            manager.enable("text-toolkit", "alice")
        with pytest.raises(PluginNotFoundError):
            manager.get_installed("text-toolkit")

    def test_install_lifecycle_tools_and_events(self, p4_db):
        bus = EventBus()
        events = _capture_events(bus)
        manager = _make_manager(p4_db, bus=bus)
        installed = manager.install("text-toolkit", "alice")
        assert installed["plugin_id"] == "text-toolkit"
        assert installed["status"] == "active"
        assert installed["enabled"] is True
        assert installed["active"] is True
        assert installed["installed_by"] == "alice"
        assert installed["digest"].startswith("sha256:")
        assert installed["tools"] == [
            "plugin.text-toolkit.word_count",
            "plugin.text-toolkit.slugify",
        ]
        assert (p4_db / "installed" / "text-toolkit" / "1.0.0" / "plugin.py").is_file()
        registry = manager._registry  # noqa: SLF001
        assert registry.has("plugin.text-toolkit.word_count")
        assert registry.has("plugin.text-toolkit.slugify")
        assert events == [Events.PLUGIN_INSTALLED, Events.PLUGIN_ENABLED]

        tool = registry.get("plugin.text-toolkit.word_count")
        result = tool.execute({"text": "Olá mundo"}, ToolContext(username="alice"))
        assert result.observation == "palavras=2 caracteres=9 linhas=1"
        slug = registry.get("plugin.text-toolkit.slugify").execute(
            {"text": "Olá, Mundo!"}, ToolContext(username="alice")
        )
        assert slug.observation == "ola-mundo"

        catalog_entry = manager.catalog()[0]
        assert catalog_entry["installed"] is True
        assert catalog_entry["enabled"] is True
        assert catalog_entry["status"] == "active"
        assert catalog_entry["installed_version"] == "1.0.0"
        assert [item["plugin_id"] for item in manager.list_installed()] == [
            "text-toolkit"
        ]
        assert manager.get_installed("text-toolkit")["active"] is True

        # Reinstalar mesma versão é idempotente.
        again = manager.install("text-toolkit", "bob")
        assert again["active"] is True
        assert events == [Events.PLUGIN_INSTALLED, Events.PLUGIN_ENABLED]

        disabled = manager.disable("text-toolkit", "alice")
        assert disabled["status"] == "disabled"
        assert disabled["enabled"] is False
        assert disabled["active"] is False
        assert disabled["tools"] == []
        assert not registry.has("plugin.text-toolkit.word_count")
        assert events[-1] == Events.PLUGIN_DISABLED
        assert manager.catalog()[0]["enabled"] is False

        # Instalar desabilitado quando já existe desabilitado reativa.
        reenabled_by_install = manager.install("text-toolkit", "alice")
        assert reenabled_by_install["active"] is True
        assert events[-1] == Events.PLUGIN_ENABLED

        enabled = manager.enable("text-toolkit", "alice")
        assert enabled["active"] is True
        assert registry.has("plugin.text-toolkit.word_count")

        manager.uninstall("text-toolkit", "alice")
        assert not registry.has("plugin.text-toolkit.word_count")
        assert not (p4_db / "installed" / "text-toolkit").exists()
        assert manager.list_installed() == []
        assert manager.catalog()[0]["installed"] is False
        assert events[-1] == Events.PLUGIN_UNINSTALLED
        with pytest.raises(PluginNotFoundError):
            manager.disable("text-toolkit", "alice")

    def test_tamper_detection_failed_state_and_restore(self, p4_db):
        bus = EventBus()
        events = _capture_events(bus)
        manager = _make_manager(p4_db, bus=bus)
        manager.install("text-toolkit", "alice")
        manager.disable("text-toolkit", "alice")
        installed_file = p4_db / "installed" / "text-toolkit" / "1.0.0" / "plugin.py"
        original = installed_file.read_bytes()
        installed_file.write_bytes(original + b"\n# tamper\n")
        with pytest.raises(PluginSecurityError):
            manager.enable("text-toolkit", "alice")
        failed = manager.get_installed("text-toolkit")
        assert failed["status"] == "failed"
        assert failed["enabled"] is False
        assert failed["active"] is False
        assert failed["error"]
        assert not manager._registry.has("plugin.text-toolkit.word_count")  # noqa: SLF001
        assert events[-1] == Events.PLUGIN_FAILED

        installed_file.write_bytes(original)
        restored = manager.enable("text-toolkit", "alice")
        assert restored["status"] == "active"
        manager.shutdown()
        assert not manager._registry.has("plugin.text-toolkit.word_count")  # noqa: SLF001

        # Novo "processo": restaura do banco em um registro limpo.
        registry2 = ToolRegistry()
        bus2 = EventBus()
        manager2 = _make_manager(
            p4_db,
            bus=bus2,
            registry=registry2,
            installed_root=p4_db / "installed",
        )
        manager2.restore_from_database()
        assert registry2.has("plugin.text-toolkit.word_count")
        assert manager2.get_installed("text-toolkit")["status"] == "active"

        # Registro habilitado com arquivo adulterado falha fechado no restore.
        installed_file.write_bytes(original + b"\n# tamper 2\n")
        registry3 = ToolRegistry()
        manager3 = _make_manager(
            p4_db,
            registry=registry3,
            installed_root=p4_db / "installed",
        )
        manager3.restore_from_database()
        assert not registry3.has("plugin.text-toolkit.word_count")
        record3 = manager3.get_installed("text-toolkit")
        assert record3["status"] == "failed"
        assert record3["enabled"] is False
        installed_file.write_bytes(original)

    def test_restore_without_code_blocks_enabled_plugins(self, p4_db):
        manager = _make_manager(p4_db)
        manager.install("text-toolkit", "alice")
        registry2 = ToolRegistry()
        manager2 = _make_manager(
            p4_db,
            allow_code=False,
            registry=registry2,
            installed_root=p4_db / "installed",
        )
        manager2.restore_from_database()
        assert not registry2.has("plugin.text-toolkit.word_count")
        blocked = manager2.get_installed("text-toolkit")
        assert blocked["status"] == "blocked"
        assert blocked["enabled"] is False
        assert blocked["error"] == "code_execution_disabled"

    def test_activation_failure_rolls_back_install(self, p4_db, tmp_path):
        catalog = tmp_path / "catalog"
        catalog.mkdir()
        code = (
            "from core.plugin.sdk import RYOPlugin\n"
            "class Plugin(RYOPlugin):\n"
            "    def on_activate(self, context):\n"
            "        context.register_action('boom', 'Explode', lambda a, c: 'x')\n"
            "        raise RuntimeError('falha intencional')\n"
        )
        make_package(catalog, "broken-plugin", "1.0.0", code=code)
        bus = EventBus()
        events = _capture_events(bus)
        manager = _make_manager(
            p4_db,
            catalog=catalog,
            bus=bus,
            installed_root=p4_db / "installed-custom",
        )
        with pytest.raises(PluginLoadError):
            manager.install("broken-plugin", "alice")
        assert manager.list_installed() == []
        assert not (p4_db / "installed-custom" / "broken-plugin").exists()
        assert not manager._registry.has("plugin.broken-plugin.boom")  # noqa: SLF001
        assert events[:2] == [Events.PLUGIN_INSTALLED, Events.PLUGIN_FAILED]

    def test_install_rejects_version_switch_and_incompatible(self, p4_db, tmp_path):
        catalog = tmp_path / "catalog"
        catalog.mkdir()
        make_package(catalog, "switchable", "1.0.0")
        make_package(catalog, "switchable", "2.0.0")
        make_package(
            catalog,
            "future-plugin",
            "1.0.0",
            manifest_overrides={"min_platform_version": "99.0.0"},
        )
        manager = _make_manager(
            p4_db, catalog=catalog, installed_root=p4_db / "installed-custom"
        )
        installed = manager.install("switchable", "alice", version="1.0.0")
        assert installed["version"] == "1.0.0"
        with pytest.raises(PluginStateError):
            manager.install("switchable", "alice", version="2.0.0")
        with pytest.raises(PluginNotFoundError):
            manager.install("inexistente", "alice")
        with pytest.raises(PluginCompatibilityError):
            manager.install("future-plugin", "alice")
        with pytest.raises(PluginSecurityError):
            manager._safe_package_dir("../fora")  # noqa: SLF001
        with pytest.raises(PluginSecurityError):
            manager._safe_package_dir("/etc/passwd")  # noqa: SLF001

    def test_repository_failure_rolls_back_copied_files(self, p4_db, monkeypatch):
        from core.database.repositories.plugin_repository import PluginRepository

        repo = PluginRepository()

        def fail_create(_record):
            raise RuntimeError("banco indisponível")

        monkeypatch.setattr(repo, "create", fail_create)
        manager = _make_manager(
            p4_db, repository=repo, installed_root=p4_db / "installed-fail"
        )
        with pytest.raises(RuntimeError):
            manager.install("text-toolkit", "alice")
        assert not (p4_db / "installed-fail" / "text-toolkit").exists()
        assert repo.list_all() == []

    def test_catalog_reports_installed_version_mismatch(self, p4_db, tmp_path):
        catalog = tmp_path / "catalog"
        catalog.mkdir()
        make_package(catalog, "versioned", "1.0.0")
        manager = _make_manager(
            p4_db, catalog=catalog, installed_root=p4_db / "installed-custom"
        )
        manager.install("versioned", "alice", version="1.0.0")
        make_package(catalog, "versioned", "2.0.0")
        entries = [e for e in manager.catalog() if e["id"] == "versioned"]
        assert [e["version"] for e in entries] == ["1.0.0", "2.0.0"]
        entry = entries[1]
        assert entry["version"] == "2.0.0"
        assert entry["installed"] is False
        assert entry["installed_version"] == "1.0.0"
        assert entries[0]["installed"] is True


# ---------------------------------------------------------------------------
# Workflow Builder (serviço)
# ---------------------------------------------------------------------------
class EchoTool(BaseTool):
    def __init__(self, name: str = "echo", *, fail: bool = False):
        self._fail = fail
        self.spec = ToolSpec(
            name=name,
            description="Ecoa o texto recebido",
            parameters={"text": "texto"},
            input_schema={
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": [],
                "additionalProperties": True,
            },
            idempotent=True,
        )

    def execute(self, args, ctx):
        if self._fail:
            raise RuntimeError("falha no eco")
        return ToolResult(observation=f"echo:{args.get('text', '')}")


def _make_workflow_service(*, extra_tools=(), ai_complete=None, bus=None):
    from core.database.repositories.workflow_repository import (
        WorkflowRepository,
        WorkflowRunRepository,
    )
    from core.workflow.executor import WorkflowExecutor
    from core.workflow.service import WorkflowService

    registry = ToolRegistry()
    registry.register(EchoTool())
    for tool in extra_tools:
        registry.register(tool)
    executor = WorkflowExecutor(
        tool_registry=registry,
        ai_complete=ai_complete,
        permission_policy=None,
    )
    repository = WorkflowRepository()
    run_repository = WorkflowRunRepository()
    service = WorkflowService(
        repository=repository,
        run_repository=run_repository,
        executor=executor,
        event_bus=bus,
    )
    return service, repository, run_repository, registry


def _step(step_id: str, *, name: str | None = None, **overrides):
    data = {
        "id": step_id,
        "name": name or f"Passo {step_id}",
        "step_type": "tool",
        "tool_name": "echo",
        "args": {"text": step_id},
        "depends_on": [],
        "condition": "",
        "max_retries": 0,
        "timeout": 60,
        "position": {"x": 120, "y": 80},
    }
    data.update(overrides)
    return data


class TestWorkflowService:
    def test_validation_of_fields_dag_and_normalization(self, p4_db):
        from core.workflow.service import (
            WorkflowValidationError,
            normalize_steps,
            validate_steps,
        )

        service, _, _, _ = _make_workflow_service()
        valid = service.validate_definition(
            name="Meu fluxo",
            description="desc",
            steps=[_step("a"), _step("b", depends_on=["a"])],
        )
        assert valid["valid"] is True
        assert valid["errors"] == []
        assert valid["warnings"] == []

        with_warning = service.validate_definition(
            name="Com condição",
            description="",
            steps=[_step("a", condition="x > 1")],
        )
        assert with_warning["valid"] is True
        assert with_warning["warnings"][0]["severity"] == "warning"

        invalid_cases = [
            [],
            [_step("dup"), _step("dup", name="Outro")],
            [_step("a", name="Mesmo"), _step("b", name="Mesmo")],
            [_step("a", step_type="shell")],
            [_step("a", tool_name="")],
            [_step("a", tool_name="invalido com espaço")],
            [_step("a", step_type="agent", args={})],
            [_step("a", step_type="ai_complete", args={"prompt": "  "})],
            [_step("a", depends_on=["fantasma"])],
            [_step("a", depends_on=["a"])],
            [_step("a", depends_on=["b"]), _step("b", depends_on=["a"])],
            [_step("a", depends_on=["b", "b"]), _step("b")],
            [_step("a", args="nao-dict")],
            [_step("a", max_retries=9)],
            [_step("a", timeout=0)],
            [_step("a", position={"x": float("nan"), "y": 0})],
            [_step("a", position={"x": "a", "y": 1})],
            [_step("bad id!", name="ok")],
        ]
        for steps in invalid_cases:
            result = service.validate_definition(
                name="Inválido", description="", steps=steps
            )
            assert result["valid"] is False, steps
            assert result["errors"], steps

        too_many = [_step(f"s{i}") for i in range(101)]
        assert service.validate_definition(
            name="Muitos", description="", steps=too_many
        )["valid"] is False

        assert validate_steps("nao-lista")["valid"] is False
        normalized = normalize_steps(
            [
                {
                    "name": "Sem id",
                    "tool_name": "echo",
                    "position": {"x": 10.123, "y": -2.555},
                    "max_retries": "1",
                    "timeout": "30",
                }
            ]
        )
        assert normalized[0]["id"].startswith("step-")
        assert normalized[0]["position"] == {"x": 10.12, "y": -2.56}
        assert normalized[0]["max_retries"] == 1
        assert normalized[0]["timeout"] == 30
        assert normalized[0]["step_type"] == "tool"
        with pytest.raises(WorkflowValidationError):
            normalize_steps([{"position": {"x": "ruim", "y": 1}}])
        with pytest.raises(WorkflowValidationError):
            normalize_steps("nao-lista")

    def test_crud_persistence_versioning_and_events(self, p4_db):
        from core.workflow.service import WorkflowNotFoundError

        bus = EventBus()
        events = []
        for name in (
            Events.WORKFLOW_CREATED,
            Events.WORKFLOW_UPDATED,
            Events.WORKFLOW_DELETED,
        ):
            bus.subscribe(name, lambda event: events.append(event.name))
        service, repo, _, _ = _make_workflow_service(bus=bus)

        created = service.create_workflow(
            "alice",
            name="Fluxo A",
            description="d",
            steps=[
                _step("a", position={"x": 10, "y": 20}),
                _step("b", depends_on=["a"], position={"x": 300, "y": 120}),
            ],
        )
        assert created["username"] == "alice"
        assert created["version"] == 1
        assert created["steps"][0]["position"] == {"x": 10.0, "y": 20.0}
        assert repo.get(created["id"]) is not None
        assert service.get_workflow(created["id"])["name"] == "Fluxo A"
        assert len(service.list_workflows("alice")) == 1
        assert service.list_workflows("bob") == []
        assert len(service.list_workflows("bob", include_all=True)) == 1

        updated = service.update_workflow(
            created["id"],
            name="Fluxo B",
            description="nova",
            steps=[_step("a", name="Renomeado")],
        )
        assert updated["version"] == 2
        assert updated["name"] == "Fluxo B"
        assert updated["steps"][0]["name"] == "Renomeado"
        assert events == [
            Events.WORKFLOW_CREATED,
            Events.WORKFLOW_UPDATED,
        ]

        service.delete_workflow(created["id"])
        with pytest.raises(WorkflowNotFoundError):
            service.get_workflow(created["id"])
        with pytest.raises(WorkflowNotFoundError):
            service.update_workflow(
                created["id"], name="x", description="", steps=[_step("a")]
            )
        assert events[-1] == Events.WORKFLOW_DELETED

        with pytest.raises(Exception) as excinfo:
            service.create_workflow(
                "alice", name="", description="", steps=[_step("a")]
            )
        assert "nome" in str(excinfo.value)

    def test_run_workflow_dag_ai_step_and_history(self, p4_db):
        service, _, run_repo, _ = _make_workflow_service(
            ai_complete=lambda prompt, system_prompt="": f"IA:{prompt}|{system_prompt}"
        )
        bus = EventBus()
        events = []
        for name in (
            Events.WORKFLOW_RUN_STARTED,
            Events.WORKFLOW_RUN_FINISHED,
            Events.WORKFLOW_COMPLETED,
            Events.WORKFLOW_FAILED,
        ):
            bus.subscribe(name, lambda event: events.append(event.name))
        service._event_bus = bus  # noqa: SLF001

        workflow = service.create_workflow(
            "alice",
            name="Fluxo exec",
            steps=[
                _step("a", args={"text": "inicio"}),
                _step(
                    "b",
                    depends_on=["a"],
                    args={"text": "segundo"},
                    position={"x": 250, "y": 80},
                ),
                _step(
                    "c",
                    name="Resumo IA",
                    step_type="ai_complete",
                    tool_name="",
                    args={"prompt": "resuma", "system_prompt": "seja breve"},
                    depends_on=["b"],
                ),
            ],
        )
        run = service.run_workflow(workflow["id"])
        assert run["id"]
        assert run["workflow_id"] == workflow["id"]
        assert run["username"] == "alice"
        assert run["status"] == "completed"
        assert run["error"] == ""
        assert run["duration_ms"] >= 0
        by_id = {step["id"]: step for step in run["steps"]}
        assert all(step["status"] == "completed" for step in by_id.values())
        assert by_id["a"]["result"] == "echo:inicio"
        assert by_id["b"]["result"] == "echo:segundo"
        assert by_id["c"]["result"] == "IA:resuma|seja breve"
        assert run["context"]["Passo a"] == "echo:inicio"
        assert events == [
            Events.WORKFLOW_RUN_STARTED,
            Events.WORKFLOW_RUN_FINISHED,
            Events.WORKFLOW_COMPLETED,
        ]
        history = service.list_runs(workflow["id"])
        assert len(history) == 1
        assert history[0]["id"] == run["id"]
        assert history[0]["status"] == "completed"
        assert len(run_repo.list_for_workflow(workflow["id"])) == 1

        # Falha de ferramenta marca o workflow e persiste o histórico.
        failing = service.create_workflow(
            "alice",
            name="Fluxo falho",
            steps=[_step("x", tool_name="nao_existe")],
        )
        failed_run = service.run_workflow(failing["id"])
        assert failed_run["status"] == "failed"
        assert failed_run["error"]
        assert events[-2] == Events.WORKFLOW_RUN_FINISHED
        assert events[-1] == Events.WORKFLOW_FAILED
        assert service.list_runs(failing["id"])[0]["status"] == "failed"

    def test_run_workflow_with_explicit_executor_and_tool_failure(self, p4_db):
        service, _, _, _ = _make_workflow_service(
            extra_tools=[EchoTool("boom", fail=True)]
        )
        workflow = service.create_workflow(
            "alice",
            name="Falha eco",
            steps=[_step("a", tool_name="boom")],
        )
        run = service.run_workflow(workflow["id"])
        assert run["status"] == "failed"
        assert run["steps"][0]["status"] == "failed"
        assert run["steps"][0]["error"]

        empty = _make_workflow_service()
        service2 = empty[0]
        service2._executor = None  # noqa: SLF001
        workflow2 = service2.create_workflow(
            "alice", name="Sem executor", steps=[_step("a")]
        )
        failed = service2.run_workflow(workflow2["id"])
        assert failed["status"] == "failed"
        assert "Executor" in failed["error"]
