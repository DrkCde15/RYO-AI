"""Validação estática da expansão Rust/Tauri e do frontend (Phase 2.3).

Não há toolchain Rust/WebKitGTK neste ambiente; estes testes garantem que o
contrato de configuração, comandos Tauri, CSP e hooks de build permanecem
consistentes sem compilar o binário nativo.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DESKTOP = ROOT / "desktop"
TAURI_DIR = DESKTOP / "src-tauri"
CONFIG_PATH = TAURI_DIR / "tauri.conf.json"
MAIN_RS = TAURI_DIR / "src" / "main.rs"
CAPABILITIES = TAURI_DIR / "capabilities" / "default.json"
UI_DIR = DESKTOP / "ui"


def _config() -> dict:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def _parse_csp(value: str) -> dict[str, list[str]]:
    directives: dict[str, list[str]] = {}
    for part in value.split(";"):
        tokens = part.strip().split()
        if tokens:
            directives[tokens[0]] = tokens[1:]
    return directives


def _strip_rust_noise(source: str) -> str:
    """Remove comentários e literais Rust para permitir checar delimitadores."""
    out: list[str] = []
    i = 0
    n = len(source)
    while i < n:
        ch = source[i]
        nxt = source[i + 1] if i + 1 < n else ""

        # Comentário de linha
        if ch == "/" and nxt == "/":
            i += 2
            while i < n and source[i] != "\n":
                i += 1
            continue

        # Comentário de bloco (Rust permite aninhamento)
        if ch == "/" and nxt == "*":
            depth = 1
            i += 2
            while i < n and depth:
                if source.startswith("/*", i):
                    depth += 1
                    i += 2
                elif source.startswith("*/", i):
                    depth -= 1
                    i += 2
                else:
                    i += 1
            continue

        # Raw string: r"...", r#"..."#, br#"..."#
        raw_match = re.match(r"(?:br|r)(#*)\"", source[i:])
        if raw_match and (i == 0 or not (source[i - 1].isalnum() or source[i - 1] == "_")):
            hashes = raw_match.group(1)
            start = i + len(raw_match.group(0))
            end_marker = '"' + hashes
            end = source.find(end_marker, start)
            i = n if end == -1 else end + len(end_marker)
            out.append('""')
            continue

        # Byte string ou string normal
        if (ch == "b" and nxt == '"') or ch == '"':
            start = i + (2 if ch == "b" else 1)
            i = start
            while i < n:
                if source[i] == "\\":
                    i += 2
                    continue
                if source[i] == '"':
                    i += 1
                    break
                i += 1
            out.append('""')
            continue

        # Char literal (não confundir com lifetime 'a)
        if ch == "'":
            if nxt == "\\":
                j = i + 2
                while j < n and source[j] != "'":
                    j += 1
                if j < n:
                    i = j + 1
                    out.append("''")
                    continue
            elif i + 2 < n and source[i + 2] == "'":
                i += 3
                out.append("''")
                continue

        out.append(ch)
        i += 1
    return "".join(out)


def test_rust_source_delimiters_are_balanced():
    source = MAIN_RS.read_text(encoding="utf-8")
    stripped = _strip_rust_noise(source)
    pairs = {"}": "{", ")": "(", "]": "["}
    stack: list[str] = []
    for ch in stripped:
        if ch in "([{":
            stack.append(ch)
        elif ch in ")]}":
            assert stack, f"delimitador {ch!r} sem abertura"
            assert stack.pop() == pairs[ch], f"delimitador {ch!r} desbalanceado"
    assert stack == [], f"delimitadores abertos: {stack}"


def test_rust_commands_are_registered_and_minimal():
    source = MAIN_RS.read_text(encoding="utf-8")
    commands = set(
        re.findall(
            r"#\[tauri::command(?:\([^)]*\))?\]\s*(?:pub\s+)?(?:async\s+)?fn\s+(\w+)",
            source,
        )
    )
    handler_match = re.search(r"tauri::generate_handler!\[(.*?)\]", source, re.S)
    assert handler_match, "generate_handler! não encontrado"
    registered = set(re.findall(r"\b(\w+)\b", handler_match.group(1)))

    assert commands == registered
    assert {"backend_info", "backend_status", "app_info", "confirm_tool", "select_files"} <= commands

    # Comandos de diagnóstico não podem expor o token efêmero do sidecar.
    status_block = re.search(
        r"struct BackendStatus \{(?P<body>.*?)\n\}", source, re.S
    )
    assert status_block is not None
    status_fields = set(
        re.findall(r"^\s*(\w+):", status_block.group("body"), re.M)
    )
    assert status_fields == {"managed", "process_alive", "base_url"}
    assert "token" not in status_block.group("body")

    app_info_block = re.search(r"struct AppInfo \{(?P<body>.*?)\n\}", source, re.S)
    assert app_info_block is not None
    assert set(re.findall(r"^\s*(\w+):", app_info_block.group("body"), re.M)) == {
        "name",
        "version",
        "os",
        "arch",
    }

    # A aprovação nativa deve continuar usando diálogo bloqueante do SO,
    # com botões explícitos Permitir/Negar.
    assert "MessageDialogKind::Warning" in source
    assert "MessageDialogButtons::OkCancelCustom" in source
    assert '"Permitir"' in source and '"Negar"' in source
    assert "blocking_show()" in source
    assert "confirm_tool" in source and "tool: String" in source


def test_tauri_build_hooks_point_to_react_ui():
    config = _config()
    build = config["build"]
    assert build["frontendDist"] == "../ui/dist"
    assert build["devUrl"] == "http://localhost:5173"

    before_dev = build["beforeDevCommand"]
    assert isinstance(before_dev, dict)
    assert before_dev["script"] == "npm run dev"
    assert before_dev["cwd"] == "../ui"
    assert before_dev.get("wait") is False

    before_build = build["beforeBuildCommand"]
    assert isinstance(before_build, dict)
    assert before_build["script"] == "npm run build"
    assert before_build["cwd"] == "../ui"

    assert (UI_DIR / "package.json").is_file()
    assert (TAURI_DIR / build["frontendDist"]).resolve() == (UI_DIR / "dist").resolve()

    index = (UI_DIR / "index.html").read_text(encoding="utf-8")
    assert 'src="/src/main.tsx"' in index
    vite = (UI_DIR / "vite.config.ts").read_text(encoding="utf-8")
    assert 'base: "./"' in vite
    assert 'outDir: "dist"' in vite
    styles = (UI_DIR / "src" / "styles.css").read_text(encoding="utf-8")
    assert '@import "tailwindcss"' in styles


def test_tauri_security_csp_is_restricted():
    config = _config()
    app = config["app"]
    assert app["withGlobalTauri"] is True

    security = app["security"]
    assert security["freezePrototype"] is True

    csp = security["csp"]
    assert isinstance(csp, str) and csp.strip()
    directives = _parse_csp(csp)
    assert directives["default-src"] == ["'self'"]
    assert directives["script-src"] == ["'self'"]
    assert "unsafe-inline" not in directives["script-src"]
    assert "unsafe-eval" not in csp
    assert directives["object-src"] == ["'none'"]
    assert directives["base-uri"] == ["'self'"]
    assert directives["form-action"] == ["'self'"]
    assert "'self'" in directives["style-src"]
    assert "'self'" in directives["img-src"]
    assert "data:" in directives["img-src"]
    assert "blob:" in directives["img-src"]
    assert "'self'" in directives["connect-src"]
    assert "ipc:" in directives["connect-src"]
    assert "http://ipc.localhost" in directives["connect-src"]
    assert "http://127.0.0.1:*" in directives["connect-src"]
    assert not any(token == "*" or token.startswith("http://*") for token in directives["connect-src"])

    dev_csp = security.get("devCsp")
    assert isinstance(dev_csp, str) and dev_csp.strip()
    dev_directives = _parse_csp(dev_csp)
    assert "blob:" in dev_directives["img-src"]
    assert "unsafe-eval" not in dev_csp
    assert dev_directives["default-src"] == ["'self'"]
    assert "ws://localhost:*" in dev_directives["connect-src"]
    assert "http://localhost:*" in dev_directives["connect-src"]


def test_tauri_window_bundle_and_capabilities_are_consistent():
    config = _config()
    assert config["$schema"] == "https://schema.tauri.app/config/2"
    assert config["productName"] == "RYO Desktop"
    assert config["identifier"] == "ai.ryo.desktop"

    windows = config["app"]["windows"]
    main = next(window for window in windows if window["label"] == "main")
    assert main["resizable"] is True
    assert main["minWidth"] >= 640
    assert main["minHeight"] >= 480

    for icon in config["bundle"]["icon"]:
        assert (TAURI_DIR / icon).is_file(), f"ícone ausente: {icon}"

    capabilities = json.loads(CAPABILITIES.read_text(encoding="utf-8"))
    assert capabilities["windows"] == ["main"]
    assert "core:default" in capabilities["permissions"]
    assert "dialog:default" in capabilities["permissions"]
    # Sem permissões amplas de shell/fs para o frontend.
    assert not any(
        permission.startswith(("shell:", "fs:", "process:"))
        for permission in capabilities["permissions"]
    )


def test_frontend_bridge_knows_new_tauri_commands():
    bridge = (UI_DIR / "src" / "desktop" / "bridge.ts").read_text(encoding="utf-8")
    assert 'invoke("backend_info")' in bridge
    assert 'invoke("backend_status")' in bridge
    assert 'invoke("app_info")' in bridge
    assert 'invoke("confirm_tool"' in bridge

    # O diagnóstico não pode depender do token no tipo público.
    status_interface = re.search(
        r"export interface BackendStatus \{(?P<body>.*?)\}", bridge, re.S
    )
    assert status_interface is not None
    assert "token" not in status_interface.group("body")
    assert "process_alive" in status_interface.group("body")


def test_desktop_readme_documents_new_stack_and_limits():
    readme = (DESKTOP / "README.md").read_text(encoding="utf-8")
    assert "React" in readme
    assert "Vite" in readme
    assert "Tailwind" in readme
    assert "npm run test:run" in readme
    assert "csp" in readme.lower() or "CSP" in readme
    assert "backend_status" in readme
