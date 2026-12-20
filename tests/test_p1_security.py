"""Testes de seguranca (P1): RBAC, propriedade, MCP e sandbox."""

from __future__ import annotations

import os
import tempfile

import pytest

from core.database.connection import reset_memory_connections


@pytest.fixture
def db(monkeypatch):
    caminho = os.path.join(tempfile.gettempdir(), "ryo_p1_test.sqlite3")
    if os.path.exists(caminho):
        os.remove(caminho)
    monkeypatch.setenv("SQLITE_DB_PATH", caminho)
    reset_memory_connections()

    from core.database.seed import ensure_seed

    ensure_seed()
    yield caminho
    reset_memory_connections()
    if os.path.exists(caminho):
        os.remove(caminho)


class TestSeedERBAC:
    def test_seed_cria_vinculos_e_e_idempotente(self, db):
        from core.database.repository import BaseRepository
        from core.database.seed import ensure_seed

        repo = BaseRepository()
        assert repo.count("roles") == 8
        assert repo.count("permissions") == 30
        assert repo.count("role_permissions") > 0

        ensure_seed()
        assert repo.count("role_permissions") == 137

    def test_permissoes_por_papel(self, db):
        from core.database.repository import BaseRepository
        from core.database.seed import role_has_permission

        repo = BaseRepository()
        assert role_has_permission(repo, "admin", "admin", "roles") is True
        assert role_has_permission(repo, "tech", "admin", "roles") is False
        assert role_has_permission(repo, "tech", "integrations", "github") is True
        assert role_has_permission(repo, "marketing", "documents", "generate") is True
        assert role_has_permission(repo, "marketing", "integrations", "github") is False

    def test_primeiro_usuario_vira_admin(self, db):
        from memory import criar_usuario
        from modules.permissions.rbac import user_has_permission, user_has_role

        criar_usuario("primeiro", "Senha@123")
        assert user_has_role("primeiro", "admin")
        assert user_has_permission("primeiro", "admin", "roles")

        criar_usuario("segundo", "Senha@123")
        assert not user_has_role("segundo", "admin")
        assert not user_has_permission("segundo", "admin", "roles")
        assert user_has_permission("segundo", "chat", "send")


class TestAutorizacaoDeRecursos:
    def test_propriedade_de_documento(self, db):
        from core.database.repository import BaseRepository
        from memory import criar_usuario
        from modules.rag.processor import pode_acessar_documento

        criar_usuario("dono", "Senha@123")
        criar_usuario("outro", "Senha@123")
        repo = BaseRepository()
        repo.insert("documents", {
            "id": "doc1", "filename": "a", "original_name": "a.pdf",
            "file_type": ".pdf", "username": "dono",
        })
        doc = repo.find_one("documents", "id = ?", ("doc1",))

        assert pode_acessar_documento("dono", doc)
        assert not pode_acessar_documento("outro", doc)
        assert not pode_acessar_documento("outro", None)

    def test_template_por_departamento(self, db):
        from core.database.repository import BaseRepository
        from memory import criar_usuario
        from modules.documents.template_engine import usuario_pode_usar_template
        from modules.permissions.rbac import assign_role_to_user

        for usuario in ("admin_user", "marketing_user", "comum"):
            criar_usuario(usuario, "Senha@123")
        repo = BaseRepository()
        marketing = repo.find_one("roles", "name = ?", ("marketing",))
        assign_role_to_user("marketing_user", marketing["id"])

        juridico = {"role": "legal", "name": "Contrato"}
        marketing_tmpl = {"role": "marketing", "name": "Release"}

        assert usuario_pode_usar_template("admin_user", juridico)
        assert usuario_pode_usar_template("comum", juridico)
        assert not usuario_pode_usar_template("marketing_user", juridico)
        assert usuario_pode_usar_template("marketing_user", marketing_tmpl)


class TestMCP:
    def test_username_do_cliente_e_ignorado(self, db, monkeypatch):
        from memory import criar_usuario, criar_token_acesso
        from mcps.server import resolve_mcp_user

        criar_usuario("real", "Senha@123")
        token = criar_token_acesso("real")
        monkeypatch.setenv("RYO_MCP_TOKEN", token)
        monkeypatch.delenv("MCP_ALLOW_ANONYMOUS", raising=False)

        assert resolve_mcp_user("intruso") == "real"
        assert resolve_mcp_user(None) == "real"

    def test_sem_token_exige_configuracao_explicita(self, monkeypatch):
        from mcps.server import resolve_mcp_user

        monkeypatch.delenv("RYO_MCP_TOKEN", raising=False)
        monkeypatch.delenv("API_TOKEN", raising=False)
        monkeypatch.delenv("MCP_ALLOW_ANONYMOUS", raising=False)
        with pytest.raises(PermissionError, match="RYO_MCP_TOKEN"):
            resolve_mcp_user("intruso")

        monkeypatch.setenv("MCP_ALLOW_ANONYMOUS", "true")
        assert resolve_mcp_user("dev") == "dev"

    def test_require_respeita_rbac(self, db):
        from memory import criar_usuario
        from mcps.server import _require

        criar_usuario("admin_inicial", "Senha@123")
        criar_usuario("sem_permissao", "Senha@123")
        with pytest.raises(PermissionError, match="Permissão negada"):
            _require("sem_permissao", "integrations", "github")

        from core.database.repository import BaseRepository
        from modules.permissions.rbac import assign_role_to_user

        admin = BaseRepository().find_one("roles", "name = ?", ("admin",))
        assign_role_to_user("sem_permissao", admin["id"])
        _require("sem_permissao", "integrations", "github")


class TestSandbox:
    def test_docker_roda_com_isolamento(self, monkeypatch):
        import modules.sandbox as sandbox

        comandos = []

        class FakeResult:
            stdout = "ok"
            stderr = ""
            returncode = 0

        def fake_run(cmd, **kwargs):
            comandos.append(cmd)
            return FakeResult()

        monkeypatch.setattr(sandbox.subprocess, "run", fake_run)
        monkeypatch.setattr(sandbox, "docker_disponivel", lambda: True)

        resultado = sandbox.executar_codigo("python", "print(1)")

        assert resultado["success"] is True
        assert resultado["mode"] == "docker"
        cmd = comandos[0]
        assert cmd[0:3] == ["docker", "run", "--rm"]
        for flag in ("--network", "--memory", "--cpus", "--pids-limit",
                     "--security-opt", "--cap-drop"):
            assert flag in cmd
        assert cmd[cmd.index("--network") + 1] == "none"

    def test_local_exige_opt_in(self, monkeypatch):
        import modules.sandbox as sandbox

        monkeypatch.setattr(sandbox, "docker_disponivel", lambda: False)
        monkeypatch.delenv("SANDBOX_ALLOW_LOCAL", raising=False)
        resultado = sandbox.executar_codigo("python", "print(1)")
        assert resultado["success"] is False
        assert "SANDBOX_ALLOW_LOCAL" in resultado["output"]
