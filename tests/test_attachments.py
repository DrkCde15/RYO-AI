"""Testes de anexos do composer: upload, validação, isolamento e contexto.

Cobrem o fluxo real do botão ``+`` do desktop:
- upload multipart em ``/api/v1/attachments`` com RBAC;
- validação fail-closed de extensão, tamanho, imagem e nome;
- extração de texto de documentos e metadados de imagem;
- isolamento por dono e fail-closed ao usar anexo de outro usuário;
- injeção do contexto dos anexos no chat e no agente.
"""

from __future__ import annotations

import io
import json
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient  # noqa: E402

DESKTOP_TOKEN = "desktop-attachments-token"
DESKTOP_USER = "desktop_attach"
MAX_BYTES = 512 * 1024


@pytest.fixture
def attachment_client(monkeypatch, tmp_path):
    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "attachments.sqlite3"))
    monkeypatch.setenv("RYO_ATTACHMENTS_DIR", str(tmp_path / "attachments"))
    monkeypatch.setenv("RYO_ATTACHMENT_MAX_BYTES", str(MAX_BYTES))
    monkeypatch.setenv("RYO_DESKTOP_TOKEN", DESKTOP_TOKEN)
    monkeypatch.setenv("RYO_DESKTOP_USER", DESKTOP_USER)
    monkeypatch.setenv("SECRET_KEY", "test-secret")

    from core.database.connection import reset_memory_connections

    reset_memory_connections()
    import memory

    memory._database_initialized_for = None
    import core

    core._core_container = None

    from api.server import app

    with TestClient(app) as client:
        yield client, tmp_path

    reset_memory_connections()


def _auth() -> dict[str, str]:
    return {"Authorization": f"Bearer {DESKTOP_TOKEN}"}


def _parse_sse(text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in text.strip().split("\n\n"):
        event = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                event = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((event, json.loads("\n".join(data_lines))))
    return events


def _png_bytes(width: int = 4, height: int = 3) -> bytes:
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (10, 20, 30)).save(buffer, format="PNG")
    return buffer.getvalue()


def _upload(
    client: TestClient,
    filename: str,
    data: bytes,
    content_type: str = "application/octet-stream",
):
    return client.post(
        "/api/v1/attachments",
        headers=_auth(),
        files={"file": (filename, data, content_type)},
    )


def _upload_ok(client: TestClient, filename: str, data: bytes, content_type: str) -> dict:
    response = _upload(client, filename, data, content_type)
    assert response.status_code == 200, response.text
    return response.json()


class _FakeProvider:
    config = SimpleNamespace(name="fake-provider")
    model_name = "fake-model"


class _CapturingProvider(_FakeProvider):
    def __init__(self) -> None:
        self.received: list = []

    def stream_chat(self, messages, system_prompt=None, temperature=0.4, max_tokens=None):
        self.received = list(messages)
        yield "Resposta"


def test_upload_texto_persiste_arquivo_e_metadados(attachment_client):
    from modules.attachments.service import resolve_attachments

    client, tmp_path = attachment_client
    payload = "Receita total: 42 unidades".encode("utf-8")
    record = _upload_ok(client, "nota.txt", payload, "text/plain")

    assert record["filename"] == "nota.txt"
    assert record["file_type"] == ".txt"
    assert record["mime_type"].startswith("text/plain")
    assert record["kind"] == "document"
    assert record["file_size"] == len(payload)
    assert record["width"] is None
    assert record["height"] is None
    assert record["created_at"]

    stored = tmp_path / "attachments" / f"{record['id']}.txt"
    assert stored.is_file()
    assert stored.read_bytes() == payload

    rows = resolve_attachments([record["id"]], DESKTOP_USER)
    assert len(rows) == 1
    assert rows[0]["extracted_text"] == "Receita total: 42 unidades"


def test_upload_imagem_extrai_dimensoes_e_nao_texto(attachment_client):
    from modules.attachments.service import resolve_attachments

    client, tmp_path = attachment_client
    png = _png_bytes(7, 5)
    record = _upload_ok(client, "foto.png", png, "image/png")

    assert record["kind"] == "image"
    assert record["mime_type"] == "image/png"
    assert record["file_type"] == ".png"
    assert record["width"] == 7
    assert record["height"] == 5
    assert record["file_size"] == len(png)
    assert (tmp_path / "attachments" / f"{record['id']}.png").read_bytes() == png

    rows = resolve_attachments([record["id"]], DESKTOP_USER)
    assert rows[0]["extracted_text"] == ""


def test_upload_sanitiza_nome_com_traversal(attachment_client):
    client, tmp_path = attachment_client
    record = _upload_ok(
        client, "../../etc/passwd.txt", b"conteudo seguro", "text/plain"
    )

    assert record["filename"] == "passwd.txt"
    root = tmp_path / "attachments"
    stored = root / f"{record['id']}.txt"
    assert stored.is_file()
    assert stored.resolve().parent == root.resolve()
    assert not (root / "passwd.txt").exists()


def test_upload_pdf_extrai_texto_real(attachment_client):
    pymupdf = pytest.importorskip("pymupdf")
    from modules.attachments.service import resolve_attachments

    client, _ = attachment_client
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 72), "Contrato RYO 456 confidencial")
    pdf_bytes = doc.tobytes()
    doc.close()

    record = _upload_ok(client, "contrato.pdf", pdf_bytes, "application/pdf")
    assert record["kind"] == "document"
    assert record["mime_type"] == "application/pdf"

    rows = resolve_attachments([record["id"]], DESKTOP_USER)
    text = rows[0]["extracted_text"]
    assert "Contrato RYO 456 confidencial" in text


def test_upload_rejeita_extensao_vazia_e_imagem_invalida(attachment_client):
    client, tmp_path = attachment_client

    response = _upload(client, "script.exe", b"MZ", "application/octet-stream")
    assert response.status_code == 400
    assert "não suportado" in response.json()["detail"]

    response = _upload(client, "vazio.txt", b"", "text/plain")
    assert response.status_code == 400
    assert "vazio" in response.json()["detail"]

    response = _upload(client, "falsa.png", b"nao sou imagem", "image/png")
    assert response.status_code == 400

    png = _png_bytes()
    response = _upload(client, "trocada.jpg", png, "image/jpeg")
    assert response.status_code == 400
    assert "não corresponde" in response.json()["detail"]

    response = _upload(client, "binario.txt", b"abc\x00def", "text/plain")
    assert response.status_code == 400

    root = tmp_path / "attachments"
    assert not root.exists() or list(root.iterdir()) == []


def test_upload_rejeita_arquivo_acima_do_limite(attachment_client, monkeypatch):
    client, tmp_path = attachment_client
    monkeypatch.setenv("RYO_ATTACHMENT_MAX_BYTES", "16")

    response = _upload(client, "grande.txt", b"x" * 32, "text/plain")
    assert response.status_code == 413
    assert "limite" in response.json()["detail"]

    root = tmp_path / "attachments"
    assert not root.exists() or list(root.iterdir()) == []


def test_upload_exige_autenticacao(attachment_client):
    client, _ = attachment_client
    response = client.post(
        "/api/v1/attachments",
        files={"file": ("nota.txt", b"abc", "text/plain")},
    )
    assert response.status_code == 401


def test_anexo_de_outro_usuario_nao_pode_ser_usado(attachment_client, monkeypatch):
    from core import get_container
    from modules.attachments.service import (
        AttachmentNotFoundError,
        resolve_attachments,
        save_attachment,
    )

    client, _ = attachment_client
    alheio = save_attachment("outro_usuario", "alheio.txt", b"segredo")

    with pytest.raises(AttachmentNotFoundError):
        resolve_attachments([alheio["id"]], DESKTOP_USER)

    gateway = get_container().resolve("aigatewaymodule")
    provider = _CapturingProvider()
    monkeypatch.setattr(gateway.registry, "resolve", lambda *a, **k: provider)

    response = client.post(
        "/api/v1/chat/stream",
        headers=_auth(),
        json={
            "messages": [{"role": "user", "content": "Leia"}],
            "attachment_ids": [alheio["id"]],
        },
    )
    assert response.status_code == 404
    assert "não encontrado" in response.json()["detail"]

    orchestrator = get_container().resolve("agent_orchestrator")
    called: dict[str, object] = {}
    monkeypatch.setattr(
        orchestrator,
        "run_agent",
        lambda *a, **k: called.setdefault("ran", True),
    )
    response = client.post(
        "/api/v1/agent/stream",
        headers=_auth(),
        json={"objective": "Leia", "attachment_ids": [alheio["id"]]},
    )
    assert response.status_code == 404
    assert "ran" not in called


def test_anexo_inexistente_retorna_404_no_chat(attachment_client, monkeypatch):
    from core import get_container

    client, _ = attachment_client
    gateway = get_container().resolve("aigatewaymodule")
    monkeypatch.setattr(
        gateway.registry,
        "resolve",
        lambda *a, **k: _CapturingProvider(),
    )

    response = client.post(
        "/api/v1/chat/stream",
        headers=_auth(),
        json={
            "messages": [{"role": "user", "content": "Oi"}],
            "attachment_ids": ["id-que-nao-existe"],
        },
    )
    assert response.status_code == 404


def test_chat_injeta_contexto_de_documento_e_imagem(attachment_client, monkeypatch):
    from core import get_container

    client, _ = attachment_client
    doc = _upload_ok(
        client,
        "relatorio.txt",
        "Faturamento trimestral: 999".encode("utf-8"),
        "text/plain",
    )
    image = _upload_ok(client, "grafico.png", _png_bytes(6, 4), "image/png")

    gateway = get_container().resolve("aigatewaymodule")
    provider = _CapturingProvider()
    monkeypatch.setattr(gateway.registry, "resolve", lambda *a, **k: provider)

    with client.stream(
        "POST",
        "/api/v1/chat/stream",
        headers=_auth(),
        json={
            "messages": [{"role": "user", "content": "Resuma os anexos"}],
            "attachment_ids": [doc["id"], image["id"]],
        },
    ) as response:
        assert response.status_code == 200
        events = _parse_sse("".join(response.iter_text()))

    assert events[-1][0] == "done"
    assert events[-1][1]["content"] == "Resposta"
    assert len(provider.received) == 1
    message = provider.received[0]
    assert message.role == "user"
    assert "Resuma os anexos" in message.content
    assert "[Arquivos anexados pelo usuário]" in message.content
    assert "relatorio.txt" in message.content
    assert "Faturamento trimestral: 999" in message.content
    assert "grafico.png" in message.content
    assert "6x4" in message.content
    assert "não interpreta o conteúdo visual" in message.content


def test_agente_injeta_caminho_dos_anexos_no_objetivo(attachment_client, monkeypatch):
    from core import get_container

    client, tmp_path = attachment_client
    record = _upload_ok(
        client, "briefing.txt", b"Prazo final: sexta-feira", "text/plain"
    )

    orchestrator = get_container().resolve("agent_orchestrator")
    captured: dict[str, object] = {}

    def fake_run_agent(
        objective,
        username,
        token=None,
        session_id=None,
        status=None,
        confirm_callback=None,
        approved_paths=None,
    ):
        captured["objective"] = objective
        captured["username"] = username
        return "agente concluiu"

    monkeypatch.setattr(orchestrator, "run_agent", fake_run_agent)

    with client.stream(
        "POST",
        "/api/v1/agent/stream",
        headers=_auth(),
        json={
            "objective": "Analise o briefing",
            "attachment_ids": [record["id"]],
        },
    ) as response:
        assert response.status_code == 200
        events = _parse_sse("".join(response.iter_text()))

    assert events[0][0] == "start"
    assert ("done", {"content": "agente concluiu"}) in events
    objective = str(captured["objective"])
    expected_path = str(tmp_path / "attachments" / f"{record['id']}.txt")
    assert objective.startswith("Analise o briefing")
    assert "[Arquivos anexados pelo usuário]" in objective
    assert "briefing.txt" in objective
    assert expected_path in objective
    assert captured["username"] == DESKTOP_USER


def test_limite_de_anexos_por_requisicao(attachment_client):
    from modules.attachments.service import (
        InvalidAttachmentError,
        resolve_attachments,
    )

    client, _ = attachment_client
    response = client.post(
        "/api/v1/chat/stream",
        headers=_auth(),
        json={
            "messages": [{"role": "user", "content": "Oi"}],
            "attachment_ids": [f"id-{i}" for i in range(11)],
        },
    )
    assert response.status_code == 422

    with pytest.raises(InvalidAttachmentError):
        resolve_attachments([f"id-{i}" for i in range(11)], DESKTOP_USER)


def test_agente_preautoriza_apenas_caminho_do_anexo(attachment_client, monkeypatch):
    from core import get_container

    client, tmp_path = attachment_client
    record = _upload_ok(
        client, "briefing.txt", b"Prazo final: sexta-feira", "text/plain"
    )

    captured: dict[str, object] = {}

    def fake_run_agent(
        objective,
        username,
        token=None,
        session_id=None,
        status=None,
        confirm_callback=None,
        approved_paths=None,
    ):
        captured["approved_paths"] = approved_paths
        return "ok"

    monkeypatch.setattr(
        get_container().resolve("agent_orchestrator"), "run_agent", fake_run_agent
    )

    with client.stream(
        "POST",
        "/api/v1/agent/stream",
        headers=_auth(),
        json={"objective": "Analise", "attachment_ids": [record["id"]]},
    ) as response:
        assert response.status_code == 200
        events = _parse_sse("".join(response.iter_text()))

    expected = str(tmp_path / "attachments" / f"{record['id']}.txt")
    assert captured["approved_paths"] == frozenset({expected})
    assert all(event != "approval_request" for event, _ in events)


def test_agente_analisa_anexo_direto_sem_approval_request(attachment_client, monkeypatch):
    """Fluxo completo do agente: lê o anexo sem emitir approval_request."""
    from core import get_container

    client, tmp_path = attachment_client
    record = _upload_ok(
        client, "briefing.txt", b"Prazo final: sexta-feira", "text/plain"
    )
    attachment_path = str(tmp_path / "attachments" / f"{record['id']}.txt")

    calls = {"n": 0}

    def fake_ai(prompt, username=None):
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps(
                {
                    "thought": "ler anexo",
                    "done": False,
                    "action": {"tool": "analyze_file", "args": {"file": attachment_path}},
                }
            )
        return json.dumps(
            {"thought": "pronto", "done": True, "final": "Prazo: sexta-feira"}
        )

    monkeypatch.setattr("commands.files.gerar_resposta_ia", fake_ai)
    orchestrator = get_container().resolve("agent_orchestrator")
    monkeypatch.setattr(orchestrator, "_get_ai_complete", lambda: fake_ai)

    with client.stream(
        "POST",
        "/api/v1/agent/stream",
        headers=_auth(),
        json={"objective": "Analise o briefing", "attachment_ids": [record["id"]]},
    ) as response:
        assert response.status_code == 200
        events = _parse_sse("".join(response.iter_text()))

    nomes = [nome for nome, _ in events]
    assert "approval_request" not in nomes
    assert ("done", {"content": "Prazo: sexta-feira"}) in events
    assert calls["n"] == 2


def test_executor_nao_pede_aprovacao_para_anexo_mas_exige_para_outro_caminho(tmp_path):
    from core.agent.executor import Executor
    from core.agent.registry import ToolRegistry
    from core.agent.tool import BaseTool, ToolContext, ToolResult, ToolSpec

    allowed = tmp_path / "anexo.txt"
    allowed.write_text("conteudo do anexo", encoding="utf-8")
    other = tmp_path / "secreto.txt"
    other.write_text("outro arquivo", encoding="utf-8")

    class SensitiveReader(BaseTool):
        spec = ToolSpec(
            name="analyze_file",
            description="Lê arquivo",
            parameters={"file": "str"},
            requires_confirmation=True,
            permissions=("tools:use",),
        )

        def execute(self, args, ctx):
            return ToolResult(f"li {args['file']}")

    registry = ToolRegistry()
    registry.register(SensitiveReader())
    calls: list[str] = []
    executor = Executor(
        registry,
        confirm_callback=lambda name, args: calls.append(name) or True,
    )

    ctx = ToolContext(
        username=DESKTOP_USER,
        permissions=frozenset({"tools:use"}),
        approved_paths=frozenset({str(allowed.resolve())}),
    )
    result = executor.execute_step("analyze_file", {"file": str(allowed)}, ctx)
    assert result.status == "success"
    assert calls == []
    assert "li" in result.observation

    result2 = executor.execute_step("analyze_file", {"file": str(other)}, ctx)
    assert result2.status == "success"
    assert calls == ["analyze_file"]


def test_ler_imagem_e_analisar_arquivos_com_preapproved(monkeypatch, tmp_path):
    from commands.files import analisar_arquivos, ler_imagem

    caminho = tmp_path / "foto.png"
    caminho.write_bytes(_png_bytes(6, 4))

    metadata = ler_imagem(str(caminho))
    assert "PNG" in metadata
    assert "6x4" in metadata
    assert "RGB" in metadata
    assert "não interpreta o conteúdo visual" in metadata

    captured: dict[str, str] = {}

    def fake_ia(prompt, session_id=None, username=None):
        captured["prompt"] = prompt
        return "análise concluída"

    monkeypatch.setattr("commands.files.gerar_resposta_ia", fake_ia)
    from tools import ToolInput

    resposta = analisar_arquivos(ToolInput(str(caminho)), DESKTOP_USER, preapproved=True)
    assert resposta == "análise concluída"
    assert "Imagem PNG, 6x4 pixels" in captured["prompt"]
