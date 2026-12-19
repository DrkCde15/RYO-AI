"""Contratos OpenAPI (P2): exportação, respostas tipadas, SSE e tipos TS."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
OPENAPI_PATH = ROOT / "docs" / "openapi.json"
UI_DIR = ROOT / "desktop" / "ui"
SCHEMA_TS = UI_DIR / "src" / "api" / "schema.d.ts"
HTTP_METHODS = {"get", "post", "put", "patch", "delete"}

CANONICAL_ERROR_REFS = {
    "#/components/schemas/ErrorResponse",
    "#/components/schemas/ValidationErrorResponse",
}

EXPECTED_PATHS = {
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/api/v1/auth/me",
    "/api/v1/chat/stream",
    "/api/v1/agent/stream",
    "/api/v1/agent/supervisor/stream",
    "/api/v1/agent/approvals/{approval_id}",
    "/api/v1/permissions/roles",
    "/api/v1/rag/upload",
    "/api/v1/rag/search",
    "/api/v1/rag/search/context",
    "/api/v1/rag/stats",
    "/api/v1/rag/reindex",
    "/api/v1/rag/documents",
    "/api/v1/documents/docx",
    "/api/v1/documents/pdf",
    "/api/v1/documents/pptx",
    "/api/v1/github/repos",
    "/api/v1/gitlab/projects",
    "/health",
}


def _load_openapi() -> dict[str, Any]:
    return json.loads(OPENAPI_PATH.read_text(encoding="utf-8"))


def _operations(schema: dict[str, Any]):
    for path, path_item in schema["paths"].items():
        for method, operation in path_item.items():
            if method in HTTP_METHODS:
                yield path, method, operation


def _schema_ref(response: dict[str, Any]) -> str | None:
    content = response.get("content") or {}
    json_content = content.get("application/json") or {}
    return (json_content.get("schema") or {}).get("$ref")


def test_openapi_file_is_in_sync_with_app():
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "export_openapi.py"), "--check"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr or result.stdout
    assert "em sincronia" in result.stdout


def test_openapi_metadata_and_documented_paths():
    schema = _load_openapi()
    assert schema["openapi"] == "3.1.0"
    assert schema["info"]["title"] == "RYO Enterprise API"
    assert schema["info"]["version"] == "3.0.0"
    assert EXPECTED_PATHS <= set(schema["paths"])
    assert "/" not in schema["paths"], "redirect da raiz não deve poluir o contrato"
    assert len(schema["paths"]) >= 40


def test_all_api_operations_have_typed_success_and_errors():
    schema = _load_openapi()
    lax_success: list[tuple[str, str]] = []
    missing_errors: list[tuple[str, str]] = []
    unexpected_success_schemas: list[tuple[str, str, Any]] = []

    for path, method, operation in _operations(schema):
        responses = operation.get("responses", {})
        success = responses.get("200") or responses.get("201")
        assert success is not None, f"{method.upper()} {path} sem resposta de sucesso"
        content = success.get("content") or {}
        assert content, f"{method.upper()} {path} sem content"
        for media_type, media in content.items():
            if not media.get("schema"):
                lax_success.append((method, path))
            elif path.startswith("/api/v1"):
                ref = media["schema"].get("$ref")
                if ref and not ref.startswith("#/components/schemas/"):
                    unexpected_success_schemas.append((method, path, ref))

        if not path.startswith("/api/v1") or path in {
            "/api/v1/routes",
            "/api/v1/auth/login",
            "/api/v1/auth/register",
        }:
            # Rotas públicas/simples também precisam de erros de validação
            # quando recebem corpo, mas não exigimos 401/403.
            if path in {"/health", "/api/v1/routes"}:
                continue
        error_codes = [code for code in responses if code.startswith(("4", "5"))]
        if not error_codes:
            missing_errors.append((method, path))

    assert not lax_success, f"schemas de sucesso vazios: {lax_success}"
    assert not missing_errors, f"rotas sem respostas de erro documentadas: {missing_errors}"
    assert not unexpected_success_schemas


def test_error_responses_use_canonical_models():
    schema = _load_openapi()
    components = schema["components"]["schemas"]
    assert "HTTPValidationError" not in components
    assert "ValidationError" not in components
    assert "ErrorResponse" in components
    assert "ValidationErrorResponse" in components

    for path, method, operation in _operations(schema):
        for code, response in operation.get("responses", {}).items():
            if not code.startswith(("4", "5")):
                continue
            ref = _schema_ref(response)
            assert ref in CANONICAL_ERROR_REFS, (
                f"{method.upper()} {path} {code}: ref de erro inesperado {ref!r}"
            )
            if code == "422":
                assert ref == "#/components/schemas/ValidationErrorResponse"


def test_sse_routes_use_dedicated_event_stream_contract():
    schema = _load_openapi()
    paths = schema["paths"]
    components = schema["components"]["schemas"]

    chat = paths["/api/v1/chat/stream"]["post"]
    agent = paths["/api/v1/agent/stream"]["post"]
    supervisor = paths["/api/v1/agent/supervisor/stream"]["post"]

    for operation, expected_ref, request_ref in (
        (chat, "#/components/schemas/ChatStreamEvent", "#/components/schemas/ChatRequest"),
        (agent, "#/components/schemas/AgentStreamEvent", "#/components/schemas/AgentRequest"),
        (
            supervisor,
            "#/components/schemas/SupervisorStreamEvent",
            "#/components/schemas/SupervisorRequest",
        ),
    ):
        success = operation["responses"]["200"]
        assert list(success["content"]) == ["text/event-stream"]
        assert success["content"]["text/event-stream"]["schema"] == {"$ref": expected_ref}
        request_schema = operation["requestBody"]["content"]["application/json"]["schema"]
        assert request_schema == {"$ref": request_ref}
        for code in ("401", "403", "422", "503"):
            assert code in operation["responses"]
        assert operation.get("security") == [{"HTTPBearer": []}]

    def union_members(name: str) -> list[str]:
        return [
            ref["$ref"].rsplit("/", 1)[-1]
            for ref in components[name]["anyOf"]
        ]

    assert union_members("ChatStreamEvent") == [
        "ChatStreamStartEvent",
        "ChatStreamTokenEvent",
        "ChatStreamDoneEvent",
        "StreamErrorEvent",
    ]
    assert union_members("AgentStreamEvent") == [
        "AgentStreamStartEvent",
        "AgentApprovalRequestEvent",
        "AgentStreamDoneEvent",
        "StreamErrorEvent",
    ]
    assert union_members("SupervisorStreamEvent") == [
        "SupervisorStreamStartEvent",
        "AgentApprovalRequestEvent",
        "SupervisorStreamDoneEvent",
        "StreamErrorEvent",
    ]

    expected_fields = {
        "ChatStreamStartEvent": {"conversation_id", "provider", "model"},
        "ChatStreamTokenEvent": {"text"},
        "ChatStreamDoneEvent": {"content", "conversation_id"},
        "AgentStreamStartEvent": {"objective"},
        "AgentApprovalRequestEvent": {
            "approval_id",
            "tool",
            "args",
            "timeout_seconds",
        },
        "AgentStreamDoneEvent": {"content"},
        "SupervisorStreamStartEvent": {"objective"},
        "SupervisorStreamDoneEvent": {
            "content",
            "state",
            "task_id",
            "run_id",
        },
        "SupervisorSubtaskInfo": {"id"},
        "StreamErrorEvent": {"detail"},
    }
    for model, required in expected_fields.items():
        assert set(components[model]["required"]) == required, model
    assert set(components["SupervisorRequest"]["properties"]) == {
        "objective",
        "checkpoint_id",
        "session_id",
        "max_parallel",
        "max_subtasks",
        "failure_policy",
        "subtask_timeout_seconds",
    }
    assert not components["SupervisorRequest"].get("required")


def test_approval_and_auth_contract_models():
    schema = _load_openapi()
    components = schema["components"]["schemas"]
    approval = schema["paths"]["/api/v1/agent/approvals/{approval_id}"]["post"]
    assert approval["requestBody"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/ApprovalDecision"
    }
    assert set(components["ApprovalDecision"]["required"]) == {"approved"}
    assert set(components["ApprovalResponse"]["required"]) == {
        "approval_id",
        "approved",
    }
    assert set(components["TokenResponse"]["required"]) == {
        "token",
        "session_id",
        "username",
    }
    assert set(components["LoginRequest"]["required"]) == {"username", "password"}
    login_errors = approval["responses"]
    for code in ("401", "403", "404", "422"):
        assert code in login_errors


def test_generated_typescript_types_are_up_to_date():
    tool = UI_DIR / "node_modules" / ".bin" / "openapi-typescript"
    if not tool.exists():
        pytest.skip("openapi-typescript não instalado (rode npm install em desktop/ui)")

    result = subprocess.run(
        [
            str(tool),
            str(OPENAPI_PATH),
            "-o",
            str(SCHEMA_TS),
            "--check",
        ],
        cwd=UI_DIR,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr or result.stdout

    source = SCHEMA_TS.read_text(encoding="utf-8")
    assert "ChatStreamEvent:" in source
    assert "AgentStreamEvent:" in source
    assert "SupervisorStreamEvent:" in source
    assert "SupervisorRequest:" in source
    assert "SupervisorSubtaskInfo:" in source
    assert "ChatRequest:" in source
    assert "AgentApprovalRequestEvent:" in source
    assert '"/api/v1/agent/approvals/{approval_id}":' in source
    assert '"/api/v1/agent/supervisor/stream":' in source
    assert "HTTPValidationError" not in source

    # O cliente da UI deve consumir os tipos gerados, não cópias manuais.
    api_types = (UI_DIR / "src" / "api" / "types.ts").read_text(encoding="utf-8")
    for name in (
        "LoginRequest",
        "TokenResponse",
        "UserInfo",
        "ChatRequest",
        "AgentRequest",
        "ChatStreamStartEvent",
        "AgentApprovalRequestEvent",
        "SupervisorRequest",
        "SupervisorSubtaskInfo",
        "SupervisorStreamStartEvent",
        "SupervisorStreamDoneEvent",
    ):
        assert f'Schema["{name}"]' in api_types


def test_frontend_build_tooling_contract():
    package = json.loads((UI_DIR / "package.json").read_text(encoding="utf-8"))
    scripts = package["scripts"]
    assert scripts["build"] == "tsc --noEmit && vite build"
    assert scripts["test:run"] == "vitest run"
    assert "check:api" in scripts
    assert scripts["generate:api"].startswith("openapi-typescript ")

    deps = {**package.get("dependencies", {}), **package.get("devDependencies", {})}
    for name in (
        "react",
        "react-dom",
        "vite",
        "@vitejs/plugin-react",
        "tailwindcss",
        "@tailwindcss/vite",
        "typescript",
        "vitest",
        "@testing-library/react",
        "openapi-typescript",
    ):
        assert name in deps, f"dependência ausente: {name}"
    assert (UI_DIR / "package-lock.json").is_file()
    assert not (UI_DIR / "app.js").exists()
    assert not (UI_DIR / "styles.css").exists()
