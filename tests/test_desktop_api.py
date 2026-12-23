"""Testes da fatia desktop: auth por token efêmero, SSE de chat e aprovações."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

DESKTOP_TOKEN = "desktop-ephemeral-token"


@pytest.fixture
def desktop_client(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "desktop.sqlite3"))
    monkeypatch.setenv("RYO_DESKTOP_TOKEN", DESKTOP_TOKEN)
    monkeypatch.setenv("RYO_DESKTOP_USER", "desktop_test")
    monkeypatch.setenv("SECRET_KEY", "test-secret")

    from core.database.connection import reset_memory_connections

    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import core

    core._core_container = None

    from api.server import app

    with TestClient(app) as client:
        yield client

    reset_memory_connections()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DESKTOP_TOKEN}"}


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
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


class _FakeProvider:
    config = SimpleNamespace(name="fake-provider")
    model_name = "fake-model"

    def stream_chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
        yield "Olá"
        yield " mundo"


def test_desktop_token_autentica_e_cria_usuario_admin(desktop_client):
    resposta = desktop_client.get("/api/v1/auth/me", headers=_auth())
    assert resposta.status_code == 200, resposta.text
    corpo = resposta.json()
    assert corpo["username"] == "desktop_test"
    assert "admin" in corpo["roles"]


def test_cors_aceita_origens_do_tauri_e_vite_dev(desktop_client):
    for origin in (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ):
        resposta = desktop_client.options(
            "/api/v1/auth/me",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "GET",
                "Access-Control-Request-Headers": "Authorization",
            },
        )
        assert resposta.status_code == 200, (origin, resposta.text)
        assert resposta.headers.get("access-control-allow-origin") == origin

    bloqueada = desktop_client.options(
        "/api/v1/auth/me",
        headers={
            "Origin": "https://exemplo.invalid",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert bloqueada.status_code == 400


def test_chat_stream_emite_tokens_e_done(desktop_client, monkeypatch):
    from core import get_container

    gateway = get_container().resolve("aigatewaymodule")
    monkeypatch.setattr(
        gateway.registry,
        "resolve",
        lambda username=None, task="chat": _FakeProvider(),
    )

    with desktop_client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=_auth(),
        json={
            "messages": [{"role": "user", "content": "Oi"}],
            "conversation_id": None,
        },
    ) as resposta:
        assert resposta.status_code == 200
        assert resposta.headers["content-type"].startswith("text/event-stream")
        eventos = _parse_sse("".join(resposta.iter_text()))

    nomes = [nome for nome, _ in eventos]
    assert nomes[0] == "start"
    assert nomes[-1] == "done"
    assert [payload["text"] for nome, payload in eventos if nome == "token"] == ["Olá", " mundo"]
    assert eventos[-1][1]["content"] == "Olá mundo"
    assert eventos[0][1]["conversation_id"]


def test_chat_stream_exige_token(desktop_client):
    resposta = desktop_client.post(
        "/api/v1/chat/stream",
        json={"messages": [{"role": "user", "content": "Oi"}]},
    )
    assert resposta.status_code == 401


def test_chat_stream_sem_provedor_retorna_503(desktop_client, monkeypatch):
    from core import get_container

    gateway = get_container().resolve("aigatewaymodule")
    monkeypatch.setattr(
        gateway.registry,
        "resolve",
        lambda username=None, task="chat": None,
    )

    resposta = desktop_client.post(
        "/api/v1/chat/stream",
        headers=_auth(),
        json={"messages": [{"role": "user", "content": "Oi"}]},
    )
    assert resposta.status_code == 503


def test_approval_broker_libera_thread_bloqueada():
    from api.approvals import ApprovalBroker

    broker = ApprovalBroker()
    approval_id = broker.create("alice", "shell", {"cmd": "ls"})
    resultado: dict[str, bool] = {}

    def aguardar():
        resultado["approved"] = broker.wait(approval_id, timeout=5)

    thread = threading.Thread(target=aguardar)
    thread.start()
    assert broker.resolve(approval_id, True, username="alice") is True
    thread.join(timeout=5)
    assert resultado["approved"] is True
    assert broker.resolve(approval_id, True) is False


def test_approval_broker_respeita_dono():
    from api.approvals import ApprovalBroker

    broker = ApprovalBroker()
    approval_id = broker.create("alice", "shell", {})
    assert broker.resolve(approval_id, True, username="bob") is False
    assert broker.pending_ids() == [approval_id]
    assert broker.resolve(approval_id, False, username="alice") is True


def test_agent_stream_emite_approval_request_e_done(desktop_client, monkeypatch):
    from api.approvals import broker as approvals_broker
    from core import get_container

    orchestrator = get_container().resolve("agent_orchestrator")

    def fake_run_agent(objective, username, token=None, session_id=None, status=None,
                       confirm_callback=None, approved_paths=None):
        assert confirm_callback is not None
        liberado = confirm_callback("demo_tool", {"x": 1})
        return f"resultado:{liberado}"

    monkeypatch.setattr(orchestrator, "run_agent", fake_run_agent)
    monkeypatch.setattr(approvals_broker, "wait", lambda approval_id, timeout=120.0: True)

    with desktop_client.stream(
        "POST",
        "/api/v1/agent/stream",
        headers=_auth(),
        json={"objective": "testar aprovacao"},
    ) as resposta:
        assert resposta.status_code == 200
        eventos = _parse_sse("".join(resposta.iter_text()))

    por_nome = {nome: payload for nome, payload in eventos}
    assert "approval_request" in por_nome
    assert por_nome["approval_request"]["tool"] == "demo_tool"
    assert por_nome["approval_request"]["args"] == {"x": 1}
    assert por_nome["approval_request"]["approval_id"]
    assert por_nome["done"]["content"] == "resultado:True"


class _FakeStreamResponse:
    status_code = 200
    headers: dict[str, str] = {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        return None

    def iter_lines(self, decode_unicode=False):
        yield b'data: {"choices":[{"delta":{"content":"Oi"}}]}'
        yield b""
        yield b'data: {"choices":[{"delta":{"content":"!"}}]}'
        yield b"data: [DONE]"


def test_openai_compatible_stream_interpreta_sse(monkeypatch):
    from core.ai.openai_compatible import OpenAICompatibleProvider
    from core.ai.provider import ChatMessage, ProviderConfig

    provider = OpenAICompatibleProvider(
        ProviderConfig(
            name="fake",
            base_url="http://localhost:9999/v1",
            default_model="fake-model",
            api_key_env="FAKE_KEY",
        ),
        "fake-key",
    )
    monkeypatch.setattr(
        "core.ai.openai_compatible.requests.post",
        lambda *args, **kwargs: _FakeStreamResponse(),
    )

    chunks = list(provider.stream_chat([ChatMessage(role="user", content="oi")]))
    assert chunks == ["Oi", "!"]


def test_resolve_approval_inexistente_retorna_404(desktop_client):
    resposta = desktop_client.post(
        "/api/v1/agent/approvals/nao-existe",
        headers=_auth(),
        json={"approved": True},
    )
    assert resposta.status_code == 404
