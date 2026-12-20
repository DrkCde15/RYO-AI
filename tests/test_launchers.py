"""Testes dos comandos simples ryo (CLI) e ryo-ai (interface desktop)."""

from __future__ import annotations

import os
import sys
import tomllib
from pathlib import Path

import launcher
import main as main_module

ROOT = Path(__file__).resolve().parent.parent


def test_entry_points_e_scripts_apontam_para_launcher():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    scripts = data["project"]["scripts"]
    assert scripts["ryo"] == "launcher:cli"
    assert scripts["ryo-ai"] == "launcher:desktop"
    assert "launcher" in data["tool"]["setuptools"]["py-modules"]

    for name in ("ryo", "ryo-ai"):
        path = ROOT / name
        assert path.is_file()
        assert os.access(path, os.X_OK), f"{name} deveria ser executável"
        assert "launcher.py" in path.read_text(encoding="utf-8")
    assert (ROOT / "ryo-ai.cmd").is_file()
    assert "launcher.py" in (ROOT / "ryo-ai.cmd").read_text(encoding="utf-8")


def test_cli_delega_para_main(monkeypatch):
    called = []
    monkeypatch.setattr(main_module, "main", lambda: called.append(True))
    assert launcher.cli() == 0
    assert called == [True]


def test_desktop_abre_tauri_nativo_com_env(capsys, monkeypatch, tmp_path):
    (tmp_path / "desktop" / "src-tauri").mkdir(parents=True)
    (tmp_path / "desktop" / "ui" / "node_modules").mkdir(parents=True)
    calls = []
    env = {"PATH": "/usr/bin"}

    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_env", lambda root: env)
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name, path=None: "/usr/bin/cargo" if name == "cargo" else None,
    )
    monkeypatch.setattr(
        launcher, "_tauri_prefix", lambda root, child_env: ["/usr/bin/tauri"]
    )

    def fake_call(cmd, cwd=None, env=None):
        calls.append((cmd, cwd, env))
        return 0

    monkeypatch.setattr(launcher.subprocess, "call", fake_call)
    assert launcher.desktop() == 0
    assert calls == [
        (["/usr/bin/tauri", "dev"], str(tmp_path / "desktop"), env)
    ]
    assert "Abrindo RYO Desktop (Tauri)" in capsys.readouterr().out


def test_desktop_sem_tauri_falha_fechado_sem_navegador(monkeypatch, tmp_path, capsys):
    (tmp_path / "desktop" / "src-tauri").mkdir(parents=True)
    (tmp_path / "desktop" / "ui" / "node_modules").mkdir(parents=True)
    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_env", lambda root: {"PATH": "/usr/bin"})
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name, path=None: "/usr/bin/cargo" if name == "cargo" else None,
    )
    monkeypatch.setattr(launcher, "_tauri_prefix", lambda root, env: None)

    def fail_call(*args, **kwargs):
        raise AssertionError("não deveria abrir navegador nem subir serviços")

    monkeypatch.setattr(launcher.subprocess, "call", fail_call)
    assert launcher.desktop() == 1
    err = capsys.readouterr().err
    assert "Tauri CLI não encontrado" in err
    assert "navegador" not in err.lower()


def test_desktop_sem_rust_falha_fechado(monkeypatch, tmp_path, capsys):
    (tmp_path / "desktop" / "src-tauri").mkdir(parents=True)
    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_env", lambda root: {"PATH": "/usr/bin"})
    monkeypatch.setattr(launcher.shutil, "which", lambda name, path=None: None)
    assert launcher.desktop() == 1
    assert "Rust/Cargo não encontrado" in capsys.readouterr().err


def test_desktop_instala_node_modules_antes_do_tauri(monkeypatch, tmp_path):
    (tmp_path / "desktop" / "src-tauri").mkdir(parents=True)
    (tmp_path / "desktop" / "ui").mkdir(parents=True)
    calls = []
    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_env", lambda root: {"PATH": "/usr/bin"})
    monkeypatch.setattr(launcher, "_tauri_prefix", lambda root, env: ["/usr/bin/tauri"])

    def fake_which(name, path=None):
        return {
            "cargo": "/usr/bin/cargo",
            "npm": "/usr/bin/npm",
        }.get(name)

    def fake_call(cmd, cwd=None, env=None):
        calls.append(cmd)
        return 0

    monkeypatch.setattr(launcher.shutil, "which", fake_which)
    monkeypatch.setattr(launcher.subprocess, "call", fake_call)
    assert launcher.desktop() == 0
    assert calls == [
        ["/usr/bin/npm", "install"],
        ["/usr/bin/tauri", "dev"],
    ]


def test_tauri_prefix_prefere_cli_global_depois_cargo(monkeypatch, tmp_path):
    (tmp_path / "desktop").mkdir()
    (tmp_path / "desktop" / "ui").mkdir()
    env = {"PATH": "/usr/bin"}

    monkeypatch.setattr(launcher.shutil, "which", lambda name, path=None: None)
    assert launcher._tauri_prefix(tmp_path, env) is None

    def only_cargo(name, path=None):
        return "/usr/bin/cargo" if name == "cargo" else None

    class OkResult:
        returncode = 0

    monkeypatch.setattr(launcher.shutil, "which", only_cargo)
    monkeypatch.setattr(
        launcher.subprocess, "run", lambda *args, **kwargs: OkResult()
    )
    assert launcher._tauri_prefix(tmp_path, env) == ["/usr/bin/cargo", "tauri"]

    def tauri_global(name, path=None):
        return {"tauri": "/opt/bin/tauri", "cargo": "/usr/bin/cargo"}.get(name)

    monkeypatch.setattr(launcher.shutil, "which", tauri_global)
    assert launcher._tauri_prefix(tmp_path, env) == ["/opt/bin/tauri"]

    local = tmp_path / "desktop" / "ui" / "node_modules" / ".bin" / "tauri"
    local.parent.mkdir(parents=True)
    local.write_text("#!/bin/sh\n", encoding="utf-8")
    assert launcher._tauri_prefix(tmp_path, env) == [str(local)]


def test_tauri_env_usa_sysroot_local_quando_sistema_nao_tem_dev(monkeypatch, tmp_path):
    sysroot = tmp_path / "sysroot"
    (sysroot / "usr" / "lib" / "x86_64-linux-gnu" / "pkgconfig").mkdir(parents=True)
    monkeypatch.setenv("RYO_TAURI_SYSROOT", str(sysroot))
    for name in ("PKG_CONFIG_SYSROOT_DIR", "PKG_CONFIG_PATH", "LIBRARY_PATH", "LD_LIBRARY_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(launcher, "_candidate_bin_dirs", lambda root: [])
    monkeypatch.setattr(launcher, "_system_pkgconfig_ready", lambda env: False)

    env = launcher._tauri_env(tmp_path)
    assert env["PKG_CONFIG_SYSROOT_DIR"] == str(sysroot)
    assert str(sysroot / "usr" / "lib" / "x86_64-linux-gnu" / "pkgconfig") in env["PKG_CONFIG_PATH"]
    lib_dir = str(sysroot / "usr" / "lib" / "x86_64-linux-gnu")
    assert env["LIBRARY_PATH"].startswith(lib_dir)
    assert env["LD_LIBRARY_PATH"].startswith(lib_dir)


def test_tauri_env_mantem_sistema_quando_pkgconfig_funciona(monkeypatch, tmp_path):
    for name in ("PKG_CONFIG_SYSROOT_DIR", "PKG_CONFIG_PATH"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(launcher, "_candidate_bin_dirs", lambda root: [])
    monkeypatch.setattr(launcher, "_system_pkgconfig_ready", lambda env: True)

    env = launcher._tauri_env(tmp_path)
    assert "PKG_CONFIG_SYSROOT_DIR" not in env
    assert "LD_LIBRARY_PATH" not in env or env["LD_LIBRARY_PATH"] == os.environ.get("LD_LIBRARY_PATH", "")


def test_find_repo_root_encontra_projeto_atual():
    root = launcher._find_repo_root()
    assert (root / "api" / "server.py").is_file()
    assert (root / "desktop" / "ui").is_dir()
    assert launcher._python_bin(root)


def test_python_bin_usa_venv_quando_existe(monkeypatch, tmp_path):
    venv_python = tmp_path / ".venv" / "bin" / "python"
    venv_python.parent.mkdir(parents=True)
    venv_python.write_text("#!/bin/sh\n", encoding="utf-8")
    assert launcher._python_bin(tmp_path) == str(venv_python)
    assert launcher._python_bin(tmp_path / "sem-venv") == sys.executable
