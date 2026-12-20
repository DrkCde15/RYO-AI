"""Atalhos de linha de comando do RYO.

- ``ryo``: inicia o agente interativo no terminal (CLI).
- ``ryo-ai``: inicia a interface desktop nativa (Tauri + Rust + React).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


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


def _candidate_bin_dirs(root: Path) -> list[Path]:
    """Diretórios comuns de ferramentas instaladas pelo usuário."""
    del root  # mantido na assinatura para futuras ferramentas locais do projeto
    home = Path.home()
    dirs = [home / ".cargo" / "bin", home / ".local" / "bin"]

    if os.name == "nt":
        appdata = os.getenv("APPDATA")
        if appdata:
            dirs.append(Path(appdata) / "npm")
    else:
        nvm_root = home / ".nvm" / "versions" / "node"
        if nvm_root.is_dir():
            try:
                versions = sorted(
                    (path for path in nvm_root.iterdir() if path.is_dir()),
                    key=lambda path: path.name,
                    reverse=True,
                )
                dirs.extend(version / "bin" for version in versions)
            except OSError:
                pass

    return [path for path in dirs if path.is_dir()]


def _linux_sysroot(root: Path, env: dict[str, str]) -> Path | None:
    if os.name == "nt" or sys.platform != "linux":
        return None

    explicit = env.get("RYO_TAURI_SYSROOT")
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit).expanduser())
    candidates.append(root / "desktop" / ".tauri-sysroot")
    candidates.append(Path.home() / ".local" / "share" / "ryo-tauri" / "sysroot")

    for candidate in candidates:
        pkgconfig = candidate / "usr" / "lib" / "x86_64-linux-gnu" / "pkgconfig"
        if pkgconfig.is_dir():
            return candidate
    return None


def _system_pkgconfig_ready(env: dict[str, str]) -> bool:
    pkg_config = shutil.which("pkg-config", path=env.get("PATH"))
    if not pkg_config:
        return False
    try:
        result = subprocess.run(
            [pkg_config, "--exists", "webkit2gtk-4.1", "gtk+-3.0"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=5,
        )
    except Exception:
        return False
    return result.returncode == 0


def _tauri_env(root: Path) -> dict[str, str]:
    """ Ambiente do processo Tauri, incluindo Rust/Tauri instalados no usuário.

    Em Linux sem os pacotes ``-dev`` do sistema, usa o sysroot local preparado
    em ``~/.local/share/ryo-tauri/sysroot`` (ou ``RYO_TAURI_SYSROOT``) para
    pkg-config, compilador e carregador dinâmico.
    """
    env = os.environ.copy()

    bin_dirs = [str(path) for path in _candidate_bin_dirs(root)]
    current_path = env.get("PATH", "")
    if bin_dirs:
        parts = bin_dirs + ([current_path] if current_path else [])
        env["PATH"] = os.pathsep.join(parts)

    if os.name == "nt" or sys.platform != "linux":
        return env
    if env.get("PKG_CONFIG_SYSROOT_DIR") and env.get("PKG_CONFIG_PATH"):
        return env
    if _system_pkgconfig_ready(env):
        return env

    sysroot = _linux_sysroot(root, env)
    if sysroot is None:
        return env

    env["PKG_CONFIG_SYSROOT_DIR"] = str(sysroot)
    pkg_paths = [
        str(sysroot / "usr" / "lib" / "x86_64-linux-gnu" / "pkgconfig"),
        str(sysroot / "usr" / "share" / "pkgconfig"),
        str(sysroot / "usr" / "lib" / "pkgconfig"),
    ]
    existing_pkg_path = env.get("PKG_CONFIG_PATH")
    if existing_pkg_path:
        pkg_paths.append(existing_pkg_path)
    env["PKG_CONFIG_PATH"] = os.pathsep.join(pkg_paths)

    lib_dir = str(sysroot / "usr" / "lib" / "x86_64-linux-gnu")
    for name in ("LIBRARY_PATH", "LD_LIBRARY_PATH"):
        existing = env.get(name)
        env[name] = os.pathsep.join([lib_dir] + ([existing] if existing else []))

    return env


def _tauri_prefix(root: Path, env: dict[str, str]) -> list[str] | None:
    """Retorna o comando base do Tauri CLI (sem o subcomando ``dev``)."""
    local_cli = root / "desktop" / "ui" / "node_modules" / ".bin" / "tauri"
    if local_cli.is_file():
        return [str(local_cli)]

    tauri = shutil.which("tauri", path=env.get("PATH"))
    if tauri:
        return [tauri]

    cargo = shutil.which("cargo", path=env.get("PATH"))
    if not cargo:
        return None

    try:
        result = subprocess.run(
            [cargo, "tauri", "--version"],
            cwd=str(root / "desktop"),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
        )
    except Exception:
        return None
    if result.returncode == 0:
        return [cargo, "tauri"]
    return None


def cli() -> int:
    """Inicia o agente interativo no terminal."""
    from main import main as run_cli

    run_cli()
    return 0


def desktop() -> int:
    """Inicia a interface desktop nativa do RYO (Tauri)."""
    try:
        root = _find_repo_root()
    except RuntimeError as exc:
        print(f"ERRO: {exc}", file=sys.stderr)
        return 1

    desktop_dir = root / "desktop"
    ui_dir = desktop_dir / "ui"
    if not desktop_dir.is_dir() or not (desktop_dir / "src-tauri").is_dir():
        print(
            "ERRO: shell desktop (Tauri) não encontrado em desktop/src-tauri.",
            file=sys.stderr,
        )
        return 1

    env = _tauri_env(root)

    if not shutil.which("cargo", path=env.get("PATH")):
        print(
            "ERRO: Rust/Cargo não encontrado. Instale com "
            "`curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh` "
            "e abra um novo terminal.",
            file=sys.stderr,
        )
        return 1

    tauri_prefix = _tauri_prefix(root, env)
    if tauri_prefix is None:
        print(
            "ERRO: Tauri CLI não encontrado. Instale com "
            "`npm install -g @tauri-apps/cli@^2` e rode `ryo-ai` novamente.",
            file=sys.stderr,
        )
        return 1

    if not (ui_dir / "node_modules").exists():
        npm = shutil.which("npm", path=env.get("PATH"))
        if not npm:
            print(
                "ERRO: Node.js/npm não encontrado. Instale o Node.js para "
                "compilar a interface desktop.",
                file=sys.stderr,
            )
            return 1
        print("Instalando dependências do frontend (npm install)...")
        code = subprocess.call([npm, "install"], cwd=str(ui_dir), env=env)
        if code != 0:
            return code

    print("Abrindo RYO Desktop (Tauri)...")
    try:
        return subprocess.call(
            [*tauri_prefix, "dev"],
            cwd=str(desktop_dir),
            env=env,
        )
    except KeyboardInterrupt:
        print("\nEncerrando RYO Desktop...")
        return 0
    except OSError as exc:
        print(f"ERRO ao iniciar Tauri: {exc}", file=sys.stderr)
        return 1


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
