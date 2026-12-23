"""Testes da configuração de IA (provedor/chave/modelo) via Settings."""

from __future__ import annotations

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

DESKTOP_TOKEN = "desktop-ai-settings-token"
DESKTOP_USER = "desktop_ai_settings"


@pytest.fixture
def settings_client(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "ai-settings.sqlite3"))
    monkeypatch.setenv("RYO_DESKTOP_TOKEN", DESKTOP_TOKEN)
    monkeypatch.setenv("RYO_DESKTOP_USER", DESKTOP_USER)
    monkeypatch.setenv("SECRET_KEY", "test-secret")
    monkeypatch.delenv("API_GROQ", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("API_KEY", raising=False)

    from core.database.connection import reset_memory_connections

    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import core

    core._core_container = None

    from api.server import app

    # api.server carrega .env no import; limpa após o import para isolar o teste.
    for env_name in ("API_GROQ", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "API_KEY"):
        monkeypatch.delenv(env_name, raising=False)

    with TestClient(app) as client:
        yield client

    reset_memory_connections()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DESKTOP_TOKEN}"}


def test_get_ai_settings_lista_provedores_e_sem_chave(settings_client):
    response = settings_client.get("/api/v1/settings/ai", headers=_auth())
    assert response.status_code == 200
    data = response.json()
    names = {item["name"] for item in data["providers"]}
    assert {"groq", "openai", "openrouter", "custom"} <= names
    assert all(item["configured"] is False for item in data["providers"])
    assert data["active"]["source"] == "env"
    assert data["active"]["has_api_key"] is False


def test_save_get_e_delete_nao_expom_chave(settings_client):
    payload = {
        "provider": "openai",
        "api_key": "sk-teste-1234",
        "model_name": "gpt-4o-mini",
    }
    saved = settings_client.put("/api/v1/settings/ai", json=payload, headers=_auth())
    assert saved.status_code == 200, saved.text
    body = saved.json()
    assert body["provider"] == "openai"
    assert body["model_name"] == "gpt-4o-mini"
    assert body["has_api_key"] is True
    assert body["api_key_masked"] == "••••1234"
    assert "sk-teste-1234" not in saved.text

    fetched = settings_client.get("/api/v1/settings/ai", headers=_auth())
    assert fetched.status_code == 200
    assert fetched.json()["active"]["source"] == "user"
    assert fetched.json()["active"]["provider"] == "openai"
    assert "sk-teste-1234" not in fetched.text
    providers = {p["name"]: p for p in fetched.json()["providers"]}
    assert providers["openai"]["configured"] is True

    # A preferência do usuário tem precedência no resolvedor de provedores.
    from core.ai.registry import ProviderRegistry

    registry = ProviderRegistry(None)
    resolved = registry.resolve(DESKTOP_USER)
    assert resolved is not None
    assert resolved.config.name == "openai"
    assert resolved.model_name == "gpt-4o-mini"
    assert resolved.api_key == "sk-teste-1234"

    deleted = settings_client.delete("/api/v1/settings/ai", headers=_auth())
    assert deleted.status_code == 200
    after = settings_client.get("/api/v1/settings/ai", headers=_auth())
    assert after.json()["active"]["source"] == "env"


def test_validacoes_de_provedor_e_base_url(settings_client):
    bad_provider = settings_client.put(
        "/api/v1/settings/ai",
        json={"provider": "inexistente", "api_key": "abc", "model_name": "m"},
        headers=_auth(),
    )
    assert bad_provider.status_code == 400

    bad_url = settings_client.put(
        "/api/v1/settings/ai",
        json={
            "provider": "custom",
            "api_key": "abc",
            "model_name": "m",
            "base_url": "file:///etc/passwd",
        },
        headers=_auth(),
    )
    assert bad_url.status_code == 422

    no_url = settings_client.put(
        "/api/v1/settings/ai",
        json={"provider": "custom", "api_key": "abc", "model_name": "m"},
        headers=_auth(),
    )
    assert no_url.status_code == 400

    custom = settings_client.put(
        "/api/v1/settings/ai",
        json={
            "provider": "custom",
            "api_key": "abc",
            "model_name": "local-model",
            "base_url": "http://127.0.0.1:11434/v1",
        },
        headers=_auth(),
    )
    assert custom.status_code == 200
    assert custom.json()["base_url"] == "http://127.0.0.1:11434/v1"


def test_ai_settings_exige_autenticacao(settings_client):
    assert settings_client.get("/api/v1/settings/ai").status_code == 401
    assert (
        settings_client.put(
            "/api/v1/settings/ai",
            json={"provider": "groq", "api_key": "x", "model_name": "m"},
        ).status_code
        == 401
    )
