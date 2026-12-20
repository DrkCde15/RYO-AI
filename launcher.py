"""Atalhos de linha de comando do RYO.

- ``ryo``: inicia o agente interativo no terminal (CLI).
- ``ryo-ai``: inicia a interface desktop (Tauri quando disponível; caso
  contrário, sobe backend FastAPI + frontend Vite e abre no navegador).
"""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path
from typing import Callable

API_PORT = 8000
UI_PORT = 5173
BACKEND_URL = f"http://127.0.0.1:{API_PORT}"
UI_URL = f"http://127.0.0.1:{UI_PORT}"


def _find_repo_root() -> Path:
    explicit = os.getenv("RYO_REPO_ROOT")
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())

    here = Path(__file__).resolve().parent
    candidates.append(here)
    candidates.extend(here.parents)

    cwd = Path.cwd().resolve()
    candidates.append(cwd)
    candidates.extend(cwd.parents)

    for candidate in candidates:
        if (candidate / "api" / "server.py").is_file() and (
            candidate / "main.py"
        ).is_file():
            return candidate
    raise RuntimeError(
        "Não encontrei a raiz do projeto RYO. Execute o comando de dentro do "
        "repositório ou defina RYO_REPO_ROOT."
    )


def _python_bin(root: Path) -> str:
    candidates = [
        root / ".venv" / "bin" / "python",
        root / ".venv" / "Scripts" / "python.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _http_ok(url: str, timeout: float = 0.6) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            status = getattr(response, "status", 200)
            return 200 <= int(status) < 500
    except Exception:
        return False


def _backend_ready() -> bool:
    try:
        with urllib.request.urlopen(f"{BACKEND_URL}/health", timeout=0.6) as response:
            if getattr(response, "status", 200) != 200:
                return False
            payload = json.loads(response.read().decode("utf-8"))
            return payload.get("status") == "ok"
    except Exception:
        return False


def _ui_ready() -> bool:
    return _http_ok(f"{UI_URL}/")


def _tauri_available(root: Path) -> bool:
    cargo = shutil.which("cargo")
    if not cargo:
        return False
    desktop_dir = root / "desktop"
    if not desktop_dir.is_dir():
        return False
    try:
        result = subprocess.run(
            [cargo, "tauri", "--version"],
            cwd=str(desktop_dir),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=10,
        )
    except Exception:
        return False
    return result.returncode == 0


def _wait_for(
    predicate: Callable[[], bool],
    process: subprocess.Popen | None = None,
    *,
    timeout: float = 30.0,
    label: str = "serviço",
) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        if process is not None and process.poll() is not None:
            raise RuntimeError(
                f"{label} encerrou antes de ficar pronto (código {process.returncode})."
            )
        time.sleep(0.2)
    raise RuntimeError(f"Tempo esgotado aguardando {label}.")


def _terminate(processes: list[subprocess.Popen]) -> None:
    for process in processes:
        if process.poll() is None:
            try:
                process.terminate()
            except Exception:
                pass
    for process in processes:
        if process.poll() is None:
            try:
                process.wait(timeout=5)
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass


def cli() -> int:
    """Inicia o agente interativo no terminal."""
    from main import main as run_cli

    run_cli()
    return 0


def _run_browser_ui(root: Path) -> int:
    npm = shutil.which("npm")
    if not npm:
        print(
            "ERRO: Node.js/npm não encontrado. Instale o Node.js para abrir a "
            "interface desktop no navegador.",
            file=sys.stderr,
        )
        return 1

    ui_dir = root / "desktop" / "ui"
    if not (ui_dir / "node_modules").exists():
        print("Instalando dependências do frontend (npm install)...")
        code = subprocess.call([npm, "install"], cwd=str(ui_dir))
        if code != 0:
            return code

    backend_running = _backend_ready()
    ui_running = _ui_ready()
    if backend_running and ui_running:
        print(f"RYO já está rodando em {UI_URL}")
        webbrowser.open(UI_URL)
        return 0

    processes: list[subprocess.Popen] = []
    previous_handlers: dict[int, object] = {}

    def _interrupt(_signum, _frame):
        raise KeyboardInterrupt

    try:
        for sig_name in ("SIGINT", "SIGTERM"):
            sig = getattr(signal, sig_name, None)
            if sig is None:
                continue
            previous_handlers[sig] = signal.getsignal(sig)
            signal.signal(sig, _interrupt)
    except ValueError:
        # Fora da thread principal (ex.: chamado por testes/embeddings).
        previous_handlers.clear()

    try:
        backend: subprocess.Popen | None = None
        frontend: subprocess.Popen | None = None

        if not backend_running:
            env = os.environ.copy()
            env["RYO_API_HOST"] = "127.0.0.1"
            env["RYO_API_PORT"] = str(API_PORT)
            backend = subprocess.Popen(
                [_python_bin(root), "-m", "api.server"],
                cwd=str(root),
                env=env,
            )
            processes.append(backend)

        if not ui_running:
            frontend = subprocess.Popen(
                [npm, "run", "dev", "--", "--host", "127.0.0.1"],
                cwd=str(ui_dir),
            )
            processes.append(frontend)

        if backend is not None:
            _wait_for(_backend_ready, backend, label="backend FastAPI")
        if frontend is not None:
            _wait_for(_ui_ready, frontend, label="frontend Vite")

        print(f"RYO disponível em {UI_URL}")
        webbrowser.open(UI_URL)
        print("Pressione Ctrl+C para encerrar.")

        while True:
            time.sleep(0.5)
            for process in processes:
                code = process.poll()
                if code is not None:
                    if code != 0:
                        print(
                            f"Processo encerrado com código {code}.",
                            file=sys.stderr,
                        )
                    return code
    except KeyboardInterrupt:
        print("\nEncerrando RYO...")
        return 0
    except Exception as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1
    finally:
        _terminate(processes)
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)
            except Exception:
                pass


def desktop() -> int:
    """Inicia a interface desktop do RYO."""
    root = _find_repo_root()

    if _tauri_available(root):
        print("Abrindo RYO Desktop (Tauri)...")
        try:
            return subprocess.call(
                ["cargo", "tauri", "dev"],
                cwd=str(root / "desktop"),
            )
        except KeyboardInterrupt:
            return 0

    print(
        "Tauri/Rust não está disponível neste ambiente; "
        "abrindo a interface desktop no navegador."
    )
    return _run_browser_ui(root)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command = args[0] if args else "cli"
    if command == "cli":
        return cli()
    if command == "desktop":
        return desktop()
    print("Uso: launcher.py [cli|desktop]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
