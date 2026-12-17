import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Optional

SANDBOX_TIMEOUT = 30
SANDBOX_MEMORY = "512m"
SANDBOX_CPUS = "1"

# Isolamento minimo para codigo nao confiavel. `--read-only` nao e usado
# porque compiladores (go/rust) precisam escrever em /code.
DOCKER_ISOLATION_ARGS = [
    "--network", "none",
    "--memory", SANDBOX_MEMORY,
    "--cpus", SANDBOX_CPUS,
    "--pids-limit", "128",
    "--security-opt", "no-new-privileges",
    "--cap-drop", "ALL",
]

# {codigo} e substituido pelo codigo do usuario; {arquivo} pelo caminho do
# arquivo fonte montado em /code.
LINGUAGENS = {
    ".py":  {"image": "python:3.12-slim",      "cmd": ["python", "-c", "{codigo}"]},
    ".js":  {"image": "node:20-slim",          "cmd": ["node", "-e", "{codigo}"]},
    ".ts":  {"image": "node:20-slim",          "cmd": ["npx", "tsx", "-e", "{codigo}"]},
    ".go":  {"image": "golang:1.22-alpine",    "cmd": ["go", "run", "{arquivo}"]},
    ".rs":  {"image": "rust:1.78-slim",        "cmd": ["sh", "-c", "rustc {arquivo} -o /code/main && /code/main"]},
    ".rb":  {"image": "ruby:3.3-slim",         "cmd": ["ruby", "{arquivo}"]},
    ".php": {"image": "php:8.3-cli",           "cmd": ["php", "{arquivo}"]},
}


def docker_disponivel() -> bool:
    try:
        result = subprocess.run(
            ["docker", "--version"],
            capture_output=True, text=True, timeout=5,
        )
        return result.returncode == 0
    except Exception:
        return False


def _executar_docker(linguagem: str, codigo: str) -> tuple[str, float]:
    info = LINGUAGENS.get(linguagem)
    if not info:
        raise ValueError(f"Linguagem nao suportada: {linguagem}")

    with tempfile.TemporaryDirectory() as tmpdir:
        src = Path(tmpdir) / f"main{linguagem}"
        src.write_text(codigo, encoding="utf-8")

        cmd = [
            parte.replace("{arquivo}", f"/code/main{linguagem}")
                 .replace("{codigo}", codigo)
            for parte in info["cmd"]
        ]

        inicio = time.time()
        result = subprocess.run(
            [
                "docker", "run", "--rm",
                *DOCKER_ISOLATION_ARGS,
                "-v", f"{tmpdir}:/code",
                info["image"],
                *cmd,
            ],
            capture_output=True, text=True, timeout=SANDBOX_TIMEOUT,
        )
        duracao = time.time() - inicio

        saida = result.stdout.strip()
        if result.stderr.strip():
            saida = (saida + "\n" + result.stderr.strip()).strip()
        return saida or "(sem saida)", duracao


def _executar_local(linguagem: str, codigo: str) -> tuple[str, float]:
    cmds = {
        ".py": ["python", "-c", codigo],
        ".js": ["node", "-e", codigo],
        ".rb": ["ruby", "-e", codigo],
        ".php": ["php", "-r", codigo],
        ".go": None,
        ".rs": None,
        ".ts": None,
    }
    cmd = cmds.get(linguagem)
    if not cmd:
        raise ValueError(
            f"Execucao local nao disponivel para {linguagem} "
            f"(sem interpretador ou Docker necessario)"
        )

    inicio = time.time()
    result = subprocess.run(
        cmd, capture_output=True, text=True, timeout=SANDBOX_TIMEOUT,
    )
    duracao = time.time() - inicio

    saida = result.stdout.strip()
    if result.stderr.strip():
        saida = (saida + "\n" + result.stderr.strip()).strip()
    return saida or "(sem saida)", duracao


def executar_codigo(linguagem: str, codigo: str, usar_docker: bool = True) -> dict:
    linguagem = linguagem.lower().lstrip(".")
    ext_map = {
        "python": ".py", "py": ".py",
        "javascript": ".js", "js": ".js",
        "typescript": ".ts", "ts": ".ts",
        "go": ".go", "golang": ".go",
        "rust": ".rs", "rs": ".rs",
        "ruby": ".rb", "rb": ".rb",
        "php": ".php",
    }
    ext = ext_map.get(linguagem)
    if not ext:
        return {"success": False, "output": f"Linguagem nao suportada: {linguagem}", "duration": 0}

    usar_docker = usar_docker and docker_disponivel()

    if not usar_docker:
        permitido = os.getenv("SANDBOX_ALLOW_LOCAL", "").strip().lower() in {
            "1", "true", "yes", "sim", "on",
        }
        if not permitido:
            return {
                "success": False,
                "output": (
                    "Docker indisponivel e execucao local desabilitada. "
                    "Defina SANDBOX_ALLOW_LOCAL=true no .env para permitir "
                    "execucao local (arriscado: roda na maquina host)."
                ),
                "duration": 0,
            }

    try:
        if usar_docker:
            output, duracao = _executar_docker(ext, codigo)
            modo = "docker"
        else:
            output, duracao = _executar_local(ext, codigo)
            modo = "local"
        return {"success": True, "output": output, "duration": round(duracao, 2), "mode": modo}
    except subprocess.TimeoutExpired:
        return {"success": False, "output": f"Tempo limite de {SANDBOX_TIMEOUT}s excedido", "duration": SANDBOX_TIMEOUT}
    except FileNotFoundError as e:
        return {"success": False, "output": f"Executavel nao encontrado: {e}", "duration": 0}
    except Exception as e:
        return {"success": False, "output": str(e), "duration": 0}
