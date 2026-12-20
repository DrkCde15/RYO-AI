"""Testes de integração da API da Fase 4 (plugins, workflows, scheduler, observabilidade)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

from core.agent.tool import ToolContext  # noqa: E402
from core.observability.metrics import get_metrics, set_default_metrics  # noqa: E402
from core.observability.tracing import get_tracer, set_default_tracer  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DESKTOP_TOKEN = "desktop-p4-token"


@pytest.fixture
def api(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "p4_api.sqlite3"))
    monkeypatch.setenv("RYO_DESKTOP_TOKEN", DESKTOP_TOKEN)
    monkeypatch.setenv("RYO_DESKTOP_USER", "desktop_p4")
    monkeypatch.setenv("SECRET_KEY", "test-secret-p4")
    monkeypatch.setenv("PLUGINS_ALLOW_CODE", "true")
    monkeypatch.setenv("PLUGINS_DIR", str(tmp_path / "plugins_installed"))
    monkeypatch.setenv("PLUGINS_BUILTIN_DIR", str(ROOT / "plugins" / "builtin"))
    monkeypatch.setenv("SCHEDULER_POLL_INTERVAL_SECONDS", "0.5")
    monkeypatch.setenv("SCHEDULER_MAX_WORKERS", "2")
    monkeypatch.setenv("OBSERVABILITY_ENABLED", "true")
    monkeypatch.setenv("OBSERVABILITY_EXPORTER", "memory")
    monkeypatch.delenv("OBSERVABILITY_JSONL_PATH", raising=False)
    monkeypatch.delenv("OBSERVABILITY_OTLP_ENDPOINT", raising=False)

    from core.database.connection import reset_memory_connections

    reset_memory_connections()
    import memory
    import database.sqlite.schema as legacy_schema
    import core
    import core.config
    from core.observability.metrics import MetricsRegistry
    from core.observability.tracing import MemorySpanExporter, Tracer

    memory._database_initialized_for = None
    legacy_schema._database_initialized_new = False
    previous_tracer = get_tracer()
    previous_metrics = get_metrics()
    monkeypatch.setattr(core.config, "_settings", None)
    core._core_container = None

    from api.server import app

    try:
        with TestClient(app) as client:
            yield client
    finally:
        core._core_container = None
        reset_memory_connections()
        set_default_tracer(previous_tracer)
        set_default_metrics(previous_metrics)


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DESKTOP_TOKEN}"}


def _register_and_login(client, username: str = "comum_p4") -> str:
    response = client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "Senha@123"},
    )
    assert response.status_code == 200, response.text
    login = client.post(
        "/api/v1/auth/login",
        json={"username": username, "password": "Senha@123"},
    )
    assert login.status_code == 200, login.text
    return login.json()["token"]


def _bearer_user(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _step(
    step_id: str,
    *,
    tool_name: str = "echo",
    args: dict | None = None,
    depends_on: list[str] | None = None,
    name: str | None = None,
    step_type: str = "tool",
    position: dict | None = None,
) -> dict:
    return {
        "id": step_id,
        "name": name or f"Passo {step_id}",
        "step_type": step_type,
        "tool_name": tool_name,
        "args": args or {},
        "depends_on": depends_on or [],
        "condition": "",
        "max_retries": 0,
        "timeout": 30,
        "position": position or {"x": 100, "y": 100},
    }


def _install_plugin(client) -> None:
    response = client.post(
        "/api/v1/plugins/install",
        json={"plugin_id": "text-toolkit"},
        headers=_auth(),
    )
    assert response.status_code == 200, response.text


def _create_workflow(client, *, name: str = "Fluxo API", steps: list[dict] | None = None):
    response = client.post(
        "/api/v1/workflows",
        json={
            "name": name,
            "description": "workflow de teste",
            "steps": steps
            or [
                _step(
                    "contar",
                    tool_name="plugin.text-toolkit.word_count",
                    args={"text": "Olá mundo"},
                )
            ],
        },
        headers=_auth(),
    )
    assert response.status_code == 200, response.text
    return response.json()


class TestApiAuthAndRbac:
    def test_unauth_and_user_permissions(self, api):
        assert api.get("/api/v1/plugins/catalog").status_code == 401
        assert api.get("/api/v1/plugins/installed").status_code == 401
        assert api.post(
            "/api/v1/plugins/install", json={"plugin_id": "text-toolkit"}
        ).status_code == 401
        assert api.get("/api/v1/workflows").status_code == 401
        assert api.post("/api/v1/workflows/validate", json={}).status_code == 401
        assert api.get("/api/v1/scheduler/jobs").status_code == 401
        assert api.get("/api/v1/scheduler/health").status_code == 401
        assert api.get("/api/v1/observability/summary").status_code == 401
        assert api.get("/api/v1/observability/traces").status_code == 401
        assert api.get("/api/v1/observability/metrics").status_code == 401

        catalog = api.get("/api/v1/plugins/catalog", headers=_auth())
        assert catalog.status_code == 200
        assert any(entry["id"] == "text-toolkit" for entry in catalog.json())

        token = _register_and_login(api)
        user = _bearer_user(token)

        # user tem plugins:read, workflows:*; não tem manage/scheduler/observability.
        assert api.get("/api/v1/plugins/catalog", headers=user).status_code == 200
        assert api.get("/api/v1/plugins/installed", headers=user).status_code == 200
        denied = api.post(
            "/api/v1/plugins/install",
            json={"plugin_id": "text-toolkit"},
            headers=user,
        )
        assert denied.status_code == 403
        assert api.post(
            "/api/v1/plugins/text-toolkit/enable", headers=user
        ).status_code == 403
        assert api.post(
            "/api/v1/plugins/text-toolkit/disable", headers=user
        ).status_code == 403
        assert api.delete("/api/v1/plugins/text-toolkit", headers=user).status_code == 403

        assert api.get("/api/v1/scheduler/jobs", headers=user).status_code == 403
        assert api.get("/api/v1/scheduler/health", headers=user).status_code == 403
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "x",
                "job_type": "workflow",
                "workflow_id": "wf",
                "schedule_kind": "interval",
                "interval_seconds": 60,
            },
            headers=user,
        ).status_code == 403
        assert api.get("/api/v1/observability/summary", headers=user).status_code == 403
        assert api.get("/api/v1/observability/traces", headers=user).status_code == 403
        assert api.get("/api/v1/observability/metrics", headers=user).status_code == 403

        assert api.get("/api/v1/workflows", headers=user).status_code == 200


class TestPluginsApi:
    def test_plugin_lifecycle_catalog_and_tool_execution(self, api):
        catalog = api.get("/api/v1/plugins/catalog", headers=_auth()).json()
        entry = [item for item in catalog if item["id"] == "text-toolkit"][0]
        assert entry["installed"] is False
        assert entry["compatible"] is True
        assert entry["digest"].startswith("sha256:")

        installed = api.post(
            "/api/v1/plugins/install",
            json={"plugin_id": "text-toolkit"},
            headers=_auth(),
        )
        assert installed.status_code == 200, installed.text
        body = installed.json()
        assert body["plugin_id"] == "text-toolkit"
        assert body["status"] == "active"
        assert body["enabled"] is True
        assert body["active"] is True
        assert body["installed_by"] == "desktop_p4"
        assert body["tools"] == [
            "plugin.text-toolkit.word_count",
            "plugin.text-toolkit.slugify",
        ]

        catalog = api.get("/api/v1/plugins/catalog", headers=_auth()).json()
        entry = [item for item in catalog if item["id"] == "text-toolkit"][0]
        assert entry["installed"] is True
        assert entry["enabled"] is True
        assert entry["status"] == "active"
        assert entry["installed_version"] == "1.0.0"

        listing = api.get("/api/v1/plugins/installed", headers=_auth())
        assert listing.status_code == 200
        assert [item["plugin_id"] for item in listing.json()] == ["text-toolkit"]
        detail = api.get(
            "/api/v1/plugins/installed/text-toolkit", headers=_auth()
        )
        assert detail.status_code == 200
        assert detail.json()["active"] is True

        # Ferramenta registrada no ToolRegistry do container e executável.
        from core import get_container

        registry = get_container().resolve("tool_registry")
        assert registry.has("plugin.text-toolkit.word_count")
        result = registry.get("plugin.text-toolkit.word_count").execute(
            {"text": "Olá mundo"}, ToolContext(username="desktop_p4")
        )
        assert result.status == "success"
        assert result.observation == "palavras=2 caracteres=9 linhas=1"
        slug = registry.get("plugin.text-toolkit.slugify").execute(
            {"text": "Olá, Mundo!"}, ToolContext(username="desktop_p4")
        )
        assert slug.observation == "ola-mundo"

        # Reinstalar é idempotente.
        again = api.post(
            "/api/v1/plugins/install",
            json={"plugin_id": "text-toolkit"},
            headers=_auth(),
        )
        assert again.status_code == 200
        assert again.json()["active"] is True

        disabled = api.post(
            "/api/v1/plugins/text-toolkit/disable", headers=_auth()
        )
        assert disabled.status_code == 200
        assert disabled.json()["status"] == "disabled"
        assert disabled.json()["enabled"] is False
        assert disabled.json()["active"] is False
        assert disabled.json()["tools"] == []
        assert not registry.has("plugin.text-toolkit.word_count")

        enabled = api.post(
            "/api/v1/plugins/text-toolkit/enable", headers=_auth()
        )
        assert enabled.status_code == 200
        assert enabled.json()["status"] == "active"
        assert registry.has("plugin.text-toolkit.word_count")

        removed = api.delete("/api/v1/plugins/text-toolkit", headers=_auth())
        assert removed.status_code == 200
        assert removed.json() == {"message": "Plugin desinstalado"}
        assert not registry.has("plugin.text-toolkit.word_count")
        assert api.get(
            "/api/v1/plugins/installed/text-toolkit", headers=_auth()
        ).status_code == 404
        assert api.delete(
            "/api/v1/plugins/text-toolkit", headers=_auth()
        ).status_code == 404

    def test_plugin_errors_and_validation(self, api):
        assert api.post(
            "/api/v1/plugins/install",
            json={"plugin_id": "inexistente"},
            headers=_auth(),
        ).status_code == 404
        assert api.post(
            "/api/v1/plugins/install",
            json={},
            headers=_auth(),
        ).status_code == 422
        assert api.post(
            "/api/v1/plugins/install",
            json={"plugin_id": "text-toolkit", "campo_extra": 1},
            headers=_auth(),
        ).status_code == 422
        assert api.get(
            "/api/v1/plugins/installed/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.post(
            "/api/v1/plugins/nao-existe/enable", headers=_auth()
        ).status_code == 404
        assert api.post(
            "/api/v1/plugins/nao-existe/disable", headers=_auth()
        ).status_code == 404
        assert api.delete(
            "/api/v1/plugins/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.get(
            "/api/v1/plugins/catalog",
            params={"capability": "inexistente"},
            headers=_auth(),
        ).status_code == 400
        search = api.get(
            "/api/v1/plugins/catalog",
            params={"query": "inexistente"},
            headers=_auth(),
        )
        assert search.status_code == 200
        assert search.json() == []


class TestWorkflowsApi:
    def test_workflow_crud_validation_run_history_and_ownership(self, api):
        _install_plugin(api)
        steps = [
            _step(
                "a",
                tool_name="plugin.text-toolkit.word_count",
                args={"text": "Olá mundo"},
                name="Contar",
                position={"x": 10, "y": 20},
            ),
            _step(
                "b",
                tool_name="plugin.text-toolkit.slugify",
                args={"text": "Olá Mundo"},
                depends_on=["a"],
                name="Slug",
                position={"x": 300, "y": 120},
            ),
        ]

        valid = api.post(
            "/api/v1/workflows/validate",
            json={"name": "Fluxo", "description": "", "steps": steps},
            headers=_auth(),
        )
        assert valid.status_code == 200
        assert valid.json() == {"valid": True, "errors": [], "warnings": []}

        cyclic = api.post(
            "/api/v1/workflows/validate",
            json={
                "name": "Ciclo",
                "steps": [
                    _step("a", depends_on=["b"]),
                    _step("b", depends_on=["a"]),
                ],
            },
            headers=_auth(),
        )
        assert cyclic.status_code == 200
        assert cyclic.json()["valid"] is False
        assert any("ciclo" in issue["message"].lower() for issue in cyclic.json()["errors"])

        bad_response = api.post(
            "/api/v1/workflows",
            json={
                "name": "Ciclo",
                "steps": [
                    _step("a", depends_on=["b"]),
                    _step("b", depends_on=["a"]),
                ],
            },
            headers=_auth(),
        )
        assert bad_response.status_code == 400
        assert api.post(
            "/api/v1/workflows",
            json={"name": "Incompleto", "steps": [{"id": "a"}]},
            headers=_auth(),
        ).status_code == 422

        created = api.post(
            "/api/v1/workflows",
            json={"name": "Fluxo", "description": "desc", "steps": steps},
            headers=_auth(),
        )
        assert created.status_code == 200, created.text
        workflow = created.json()
        workflow_id = workflow["id"]
        assert workflow["username"] == "desktop_p4"
        assert workflow["version"] == 1
        assert workflow["steps"][0]["position"] == {"x": 10.0, "y": 20.0}

        assert api.get(
            f"/api/v1/workflows/{workflow_id}", headers=_auth()
        ).json()["name"] == "Fluxo"
        listing = api.get("/api/v1/workflows", headers=_auth()).json()
        assert [item["id"] for item in listing] == [workflow_id]

        updated = api.put(
            f"/api/v1/workflows/{workflow_id}",
            json={
                "name": "Fluxo v2",
                "description": "nova",
                "steps": steps,
            },
            headers=_auth(),
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["version"] == 2
        assert updated.json()["name"] == "Fluxo v2"

        run = api.post(
            f"/api/v1/workflows/{workflow_id}/run", headers=_auth()
        )
        assert run.status_code == 200, run.text
        run_body = run.json()
        assert run_body["status"] == "completed"
        assert run_body["workflow_id"] == workflow_id
        assert run_body["error"] == ""
        by_id = {step["id"]: step for step in run_body["steps"]}
        assert by_id["a"]["status"] == "completed"
        assert by_id["a"]["result"] == "palavras=2 caracteres=9 linhas=1"
        assert by_id["b"]["status"] == "completed"
        assert by_id["b"]["result"] == "ola-mundo"
        assert run_body["context"]["Contar"] == "palavras=2 caracteres=9 linhas=1"

        runs = api.get(
            f"/api/v1/workflows/{workflow_id}/runs", headers=_auth()
        )
        assert runs.status_code == 200
        assert len(runs.json()) == 1
        assert runs.json()[0]["id"] == run_body["id"]

        # A execução gerou trace e métrica de workflow.
        traces = api.get(
            "/api/v1/observability/traces",
            params={"name": "workflow.execute"},
            headers=_auth(),
        )
        assert traces.status_code == 200
        assert traces.json()["count"] >= 1
        metrics = api.get(
            "/api/v1/observability/metrics", headers=_auth()
        ).json()["metrics"]
        assert any(
            item["name"] == "workflow_executions_total"
            and item["labels"].get("status") == "completed"
            for item in metrics
        )

        failing = api.post(
            "/api/v1/workflows",
            json={
                "name": "Fluxo falho",
                "steps": [_step("x", tool_name="nao_existe")],
            },
            headers=_auth(),
        )
        assert failing.status_code == 200
        failing_id = failing.json()["id"]
        failed_run = api.post(
            f"/api/v1/workflows/{failing_id}/run", headers=_auth()
        )
        assert failed_run.status_code == 200
        assert failed_run.json()["status"] == "failed"
        assert failed_run.json()["error"]
        assert failed_run.json()["steps"][0]["status"] == "failed"

        # Outro usuário não acessa workflow alheio, mas admin vê tudo.
        user_token = _register_and_login(api)
        user = _bearer_user(user_token)
        user_workflow = api.post(
            "/api/v1/workflows",
            json={
                "name": "Fluxo usuário",
                "steps": [_step("a", tool_name="nao_existe")],
            },
            headers=user,
        )
        assert user_workflow.status_code == 200
        user_workflow_id = user_workflow.json()["id"]
        assert user_workflow.json()["username"] == "comum_p4"

        for method, path in (
            ("get", f"/api/v1/workflows/{workflow_id}"),
            ("put", f"/api/v1/workflows/{workflow_id}"),
            ("delete", f"/api/v1/workflows/{workflow_id}"),
            ("post", f"/api/v1/workflows/{workflow_id}/run"),
            ("get", f"/api/v1/workflows/{workflow_id}/runs"),
        ):
            kwargs = {"headers": user}
            if method == "put":
                kwargs["json"] = {
                    "name": "hack",
                    "description": "",
                    "steps": steps,
                }
            response = getattr(api, method)(path, **kwargs)
            assert response.status_code == 403, (method, path, response.text)

        assert api.get(
            f"/api/v1/workflows/{user_workflow_id}", headers=_auth()
        ).status_code == 200
        assert {
            item["id"] for item in api.get("/api/v1/workflows", headers=_auth()).json()
        } == {workflow_id, failing_id, user_workflow_id}
        assert {
            item["id"]
            for item in api.get("/api/v1/workflows", headers=user).json()
        } == {user_workflow_id}

        assert api.get(
            "/api/v1/workflows/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.put(
            "/api/v1/workflows/nao-existe",
            json={"name": "x", "steps": steps},
            headers=_auth(),
        ).status_code == 404
        assert api.delete(
            "/api/v1/workflows/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.post(
            "/api/v1/workflows/nao-existe/run", headers=_auth()
        ).status_code == 404
        assert api.get(
            "/api/v1/workflows/nao-existe/runs", headers=_auth()
        ).status_code == 404

        assert api.delete(
            f"/api/v1/workflows/{workflow_id}", headers=_auth()
        ).status_code == 200
        assert api.get(
            f"/api/v1/workflows/{workflow_id}", headers=_auth()
        ).status_code == 404


class TestSchedulerApi:
    def test_scheduler_job_lifecycle_run_and_validation(self, api):
        _install_plugin(api)
        workflow = _create_workflow(api, name="Fluxo agendado")
        workflow_id = workflow["id"]

        created = api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Job API",
                "job_type": "workflow",
                "workflow_id": workflow_id,
                "schedule_kind": "interval",
                "interval_seconds": 3600,
                "enabled": True,
            },
            headers=_auth(),
        )
        assert created.status_code == 200, created.text
        job = created.json()
        job_id = job["id"]
        assert job["name"] == "Job API"
        assert job["username"] == "desktop_p4"
        assert job["job_type"] == "workflow"
        assert job["payload"] == {"workflow_id": workflow_id}
        assert job["schedule_kind"] == "interval"
        assert job["interval_seconds"] == 3600
        assert job["enabled"] is True
        assert job["status"] == "active"
        assert job["next_run_at"]
        assert job["run_count"] == 0

        jobs = api.get("/api/v1/scheduler/jobs", headers=_auth())
        assert jobs.status_code == 200
        assert [item["id"] for item in jobs.json()] == [job_id]
        assert api.get(
            f"/api/v1/scheduler/jobs/{job_id}", headers=_auth()
        ).json()["name"] == "Job API"

        updated = api.patch(
            f"/api/v1/scheduler/jobs/{job_id}",
            json={"name": "Job renomeado", "enabled": False},
            headers=_auth(),
        )
        assert updated.status_code == 200, updated.text
        assert updated.json()["name"] == "Job renomeado"
        assert updated.json()["status"] == "disabled"
        assert updated.json()["enabled"] is False

        reenabled = api.patch(
            f"/api/v1/scheduler/jobs/{job_id}",
            json={"enabled": True, "schedule_kind": "cron", "cron_expression": "0 8 * * *"},
            headers=_auth(),
        )
        assert reenabled.status_code == 200
        assert reenabled.json()["status"] == "active"
        assert reenabled.json()["schedule_kind"] == "cron"
        assert reenabled.json()["cron_expression"] == "0 8 * * *"

        run = api.post(
            f"/api/v1/scheduler/jobs/{job_id}/run", headers=_auth()
        )
        assert run.status_code == 200, run.text
        run_body = run.json()
        assert run_body["job_id"] == job_id
        assert run_body["username"] == "desktop_p4"
        assert run_body["status"] == "success"
        assert '"workflow_id": "' + workflow_id + '"' in run_body["result"]
        assert run_body["error"] == ""

        runs = api.get(
            f"/api/v1/scheduler/jobs/{job_id}/runs", headers=_auth()
        )
        assert runs.status_code == 200
        assert len(runs.json()) == 1
        assert runs.json()[0]["id"] == run_body["id"]

        job_after = api.get(
            f"/api/v1/scheduler/jobs/{job_id}", headers=_auth()
        ).json()
        assert job_after["run_count"] == 1
        assert job_after["failure_count"] == 0
        assert job_after["last_status"] == "success"

        health = api.get("/api/v1/scheduler/health", headers=_auth())
        assert health.status_code == 200
        health_body = health.json()
        assert health_body["jobs"] == 1
        assert health_body["active_jobs"] == 1
        assert health_body["running_jobs"] == 0
        assert health_body["max_workers"] == 2

        # Validações de entrada e erros de recurso.
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Sem workflow",
                "job_type": "workflow",
                "schedule_kind": "interval",
                "interval_seconds": 60,
            },
            headers=_auth(),
        ).status_code == 400
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Workflow inexistente",
                "job_type": "workflow",
                "workflow_id": "nao-existe",
                "schedule_kind": "interval",
                "interval_seconds": 60,
            },
            headers=_auth(),
        ).status_code == 404
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Intervalo zero",
                "job_type": "workflow",
                "workflow_id": workflow_id,
                "schedule_kind": "interval",
                "interval_seconds": 0,
            },
            headers=_auth(),
        ).status_code == 400
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Cron inválido",
                "job_type": "workflow",
                "workflow_id": workflow_id,
                "schedule_kind": "cron",
                "cron_expression": "invalida",
            },
            headers=_auth(),
        ).status_code == 400
        assert api.post(
            "/api/v1/scheduler/jobs",
            json={
                "name": "Tipo inválido",
                "job_type": "workflow",
                "workflow_id": workflow_id,
                "schedule_kind": "mensal",
            },
            headers=_auth(),
        ).status_code == 422
        assert api.get(
            "/api/v1/scheduler/jobs/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.patch(
            "/api/v1/scheduler/jobs/nao-existe",
            json={"name": "x"},
            headers=_auth(),
        ).status_code == 404
        assert api.post(
            "/api/v1/scheduler/jobs/nao-existe/run", headers=_auth()
        ).status_code == 404
        assert api.get(
            "/api/v1/scheduler/jobs/nao-existe/runs", headers=_auth()
        ).status_code == 404

        # PATCH com workflow de outro usuário: admin pode; usuário não tem manage.
        assert api.patch(
            f"/api/v1/scheduler/jobs/{job_id}",
            json={"workflow_id": "nao-existe"},
            headers=_auth(),
        ).status_code == 404

        removed = api.delete(
            f"/api/v1/scheduler/jobs/{job_id}", headers=_auth()
        )
        assert removed.status_code == 200
        assert removed.json() == {"message": "Job removido"}
        assert api.get(
            f"/api/v1/scheduler/jobs/{job_id}", headers=_auth()
        ).status_code == 404
        assert api.delete(
            f"/api/v1/scheduler/jobs/{job_id}", headers=_auth()
        ).status_code == 404


class TestObservabilityApi:
    def test_headers_trace_context_queries_metrics_and_rbac(self, api):
        summary = api.get("/api/v1/observability/summary", headers=_auth())
        assert summary.status_code == 200
        summary_body = summary.json()
        assert summary_body["enabled"] is True
        assert summary_body["service_name"] == "ryo-api"
        assert summary_body["exporters"] == "memory"

        health = api.get("/health")
        assert health.status_code == 200
        trace_id = health.headers["x-trace-id"]
        traceparent = health.headers["traceparent"]
        assert len(trace_id) == 32
        assert traceparent.startswith(f"00-{trace_id}-")
        assert traceparent.endswith("-01")

        trace = api.get(
            f"/api/v1/observability/traces/{trace_id}", headers=_auth()
        )
        assert trace.status_code == 200, trace.text
        trace_body = trace.json()
        assert trace_body["trace_id"] == trace_id
        assert trace_body["count"] >= 1
        assert any(span["name"] == "GET /health" for span in trace_body["spans"])

        incoming_trace = "0123456789abcdef0123456789abcdef"
        incoming_span = "0123456789abcdef"
        propagated = api.get(
            "/health",
            headers={"traceparent": f"00-{incoming_trace}-{incoming_span}-01"},
        )
        assert propagated.status_code == 200
        assert propagated.headers["x-trace-id"] == incoming_trace
        trace2 = api.get(
            f"/api/v1/observability/traces/{incoming_trace}", headers=_auth()
        )
        assert trace2.status_code == 200
        spans = trace2.json()["spans"]
        assert spans
        health_span = [s for s in spans if s["name"] == "GET /health"][0]
        assert health_span["parent_span_id"] == incoming_span
        assert health_span["status"] == "ok"
        assert health_span["attributes"]["http.status_code"] == 200

        listed = api.get(
            "/api/v1/observability/traces",
            params={"name": "GET /health", "limit": 1},
            headers=_auth(),
        )
        assert listed.status_code == 200
        assert listed.json()["count"] == 1
        assert listed.json()["spans"][0]["name"] == "GET /health"
        filtered = api.get(
            "/api/v1/observability/traces",
            params={"trace_id": incoming_trace, "status": "ok"},
            headers=_auth(),
        )
        assert filtered.status_code == 200
        assert filtered.json()["count"] >= 1

        assert api.get(
            "/api/v1/observability/traces/nao-existe", headers=_auth()
        ).status_code == 404
        assert api.get(
            "/api/v1/observability/traces",
            params={"limit": 0},
            headers=_auth(),
        ).status_code == 422

        metrics = api.get("/api/v1/observability/metrics", headers=_auth())
        assert metrics.status_code == 200
        metric_body = metrics.json()
        assert metric_body["count"] == len(metric_body["metrics"])
        assert any(
            item["name"] == "http_server_requests_total"
            and item["labels"].get("status") == "200"
            for item in metric_body["metrics"]
        )
        assert any(
            item["name"] == "http_server_request_duration_seconds"
            for item in metric_body["metrics"]
        )

        user_token = _register_and_login(api)
        user = _bearer_user(user_token)
        assert api.get(
            "/api/v1/observability/summary", headers=user
        ).status_code == 403
        assert api.get(
            "/api/v1/observability/traces", headers=user
        ).status_code == 403
        assert api.get(
            "/api/v1/observability/metrics", headers=user
        ).status_code == 403
