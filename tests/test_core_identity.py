import os
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _db_env():
    db_path = os.path.join(tempfile.gettempdir(), "ryo_test_id.sqlite3")
    os.environ["SQLITE_DB_PATH"] = db_path
    yield
    if os.path.exists(db_path):
        os.remove(db_path)


class TestTenantContext:
    def test_set_and_get(self):
        from core.identity.tenant import TenantContext

        TenantContext.set("tenant-123")
        assert TenantContext.get() == "tenant-123"

    def test_clear(self):
        from core.identity.tenant import TenantContext

        TenantContext.set("tenant-123")
        TenantContext.clear()
        assert TenantContext.get() is None

    def test_where_clause_no_tenant(self):
        from core.identity.tenant import TenantContext

        TenantContext.clear()
        clause, params = TenantContext.where_clause()
        assert clause == ""
        assert params == []

    def test_where_clause_with_tenant(self):
        from core.identity.tenant import TenantContext

        TenantContext.set("t1")
        clause, params = TenantContext.where_clause("u")
        assert "tenant_id" in clause
        assert params == ["t1"]

    def test_filter_kwargs(self):
        from core.identity.tenant import TenantContext

        TenantContext.set("t1")
        result = TenantContext.filter_kwargs(name="test")
        assert result["tenant_id"] == "t1"
        assert result["name"] == "test"

    def test_thread_isolation(self):
        from core.identity.tenant import TenantContext
        import threading

        results = []

        def worker():
            TenantContext.set("from-thread")
            results.append(TenantContext.get())

        TenantContext.set("main")
        t = threading.Thread(target=worker)
        t.start()
        t.join()
        assert TenantContext.get() == "main"
        assert results[0] == "from-thread"


class TestPasswordPolicy:
    def test_min_length(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("Ab1@")
        assert not ok
        assert "8" in msg

    def test_requires_upper(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("senha123@")
        assert not ok
        assert "maiuscula" in msg

    def test_requires_lower(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("SENHA123@")
        assert not ok
        assert "minuscula" in msg

    def test_requires_digit(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("SenhaForte@")
        assert not ok
        assert "numero" in msg

    def test_requires_special(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("SenhaForte1")
        assert not ok
        assert "especial" in msg

    def test_valid_password(self):
        from core.identity.password import PasswordPolicy

        ok, msg = PasswordPolicy.validate("SenhaForte1@")
        assert ok
        assert msg == ""

    def test_strength_weak(self):
        from core.identity.password import PasswordPolicy

        assert PasswordPolicy.strength("abc") == "fraca"

    def test_strength_strong(self):
        from core.identity.password import PasswordPolicy

        assert PasswordPolicy.strength("SenhaForte1@xyz") == "forte"


class TestIdentityModule:
    def test_init_core(self):
        from core import init_core

        c = init_core(reload_config=True)
        assert c.has("tenant_context")
        assert c.has("identity_module")

    def test_tenant_tables_exist(self):
        from core import init_core

        c = init_core(reload_config=True)
        from core.database.connection import get_connection, release_connection

        conn = get_connection()
        try:
            tables = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
            ).fetchall()
            names = {r["name"] for r in tables}
            assert "tenants" in names
            assert "tenant_members" in names
        finally:
            release_connection(conn)


class TestIntegrationRegistry:
    def test_register_and_list(self):
        from core.integrations.registry import IntegrationRegistry

        reg = IntegrationRegistry()
        assert reg.list_services() == []

        from core.integrations.github import GitHubIntegration

        reg.register("github", GitHubIntegration)
        assert "github" in reg.list_services()

    def test_create_unknown(self):
        from core.integrations.registry import IntegrationRegistry

        reg = IntegrationRegistry()
        result = reg.create("unknown", "token")
        assert result is None

    def test_create_known(self):
        from core.integrations.registry import IntegrationRegistry
        from core.integrations.github import GitHubIntegration

        reg = IntegrationRegistry()
        reg.register("github", GitHubIntegration)
        integration = reg.create("github", "ghp_test")
        assert integration is not None
        assert integration.name == "github"

    def test_health_check_fake(self):
        from core.integrations.registry import IntegrationRegistry
        from core.integrations.github import GitHubIntegration

        reg = IntegrationRegistry()
        reg.register("github", GitHubIntegration)
        integration = reg.create("github", "fake-token")
        assert integration.health_check() is False


class TestIntegrationModule:
    def test_init_core(self):
        from core import init_core

        c = init_core(reload_config=True)
        assert c.has("integration_registry")
        assert c.has("integration_module")

    def test_registry_has_services(self):
        from core import init_core

        c = init_core(reload_config=True)
        reg = c.resolve("integration_registry")
        services = reg.list_services()
        assert "github" in services
        assert "gitlab" in services


class TestGitHubIntegration:
    def test_create(self):
        from core.integrations.github import GitHubIntegration
        from core.integrations.base import IntegrationConfig

        config = IntegrationConfig(service="github", token="test", username="user")
        gh = GitHubIntegration(config)
        assert gh.name == "github"
        assert gh.health_check() is False


class TestGitLabIntegration:
    def test_create(self):
        from core.integrations.github import GitLabIntegration
        from core.integrations.base import IntegrationConfig

        config = IntegrationConfig(service="gitlab", token="test", url="https://gitlab.com", username="user")
        gl = GitLabIntegration(config)
        assert gl.name == "gitlab"
        assert gl.health_check() is False
