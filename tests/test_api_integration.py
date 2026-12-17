"""Integracao da API (P1/P2). Requer fastapi/httpx instalados."""

from __future__ import annotations

import os
import tempfile

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402


@pytest.fixture
def client(monkeypatch):
    caminho = os.path.join(tempfile.gettempdir(), "ryo_api_test.sqlite3")
    if os.path.exists(caminho):
        os.remove(caminho)
    monkeypatch.setenv("SQLITE_DB_PATH", caminho)

    from core.database.connection import reset_memory_connections

    reset_memory_connections()

    from api.server import app

    with TestClient(app) as test_client:
        yield test_client

    reset_memory_connections()
    if os.path.exists(caminho):
        os.remove(caminho)


def _registrar(client, usuario: str) -> str:
    resposta = client.post(
        "/api/v1/auth/register",
        json={"username": usuario, "password": "Senha@123"},
    )
    assert resposta.status_code == 200, resposta.text
    login = client.post(
        "/api/v1/auth/login",
        json={"username": usuario, "password": "Senha@123"},
    )
    assert login.status_code == 200, login.text
    return login.json()["token"]


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def test_registro_login_e_me(client):
    token = _registrar(client, "admin_api")
    resposta = client.get("/api/v1/auth/me", headers=_auth(token))
    assert resposta.status_code == 200
    corpo = resposta.json()
    assert "admin" in corpo["roles"]
    assert "admin:roles" in corpo["permissions"]


def test_rota_protegida_sem_token(client):
    resposta = client.get("/api/v1/auth/me")
    assert resposta.status_code == 401


def test_usuario_comum_nao_acessa_template_de_admin(client):
    _registrar(client, "admin_api")
    token = _registrar(client, "comum_api")
    resposta = client.get(
        "/api/v1/documents/templates", headers=_auth(token)
    )
    assert resposta.status_code == 403


def test_documento_de_outro_usuario_nao_e_visivel(client):
    from core.database.repository import BaseRepository

    admin_token = _registrar(client, "admin_api")
    token = _registrar(client, "comum_api")
    repo = BaseRepository()
    repo.insert("documents", {
        "id": "doc-api", "filename": "f", "original_name": "f.pdf",
        "file_type": ".pdf", "username": "admin_api",
    })

    assert client.get(
        "/api/v1/rag/documents/doc-api", headers=_auth(token)
    ).status_code == 403
    resposta = client.get(
        "/api/v1/rag/documents/doc-api", headers=_auth(admin_token)
    )
    assert resposta.status_code == 200
    assert resposta.json()["original_name"] == "f.pdf"
