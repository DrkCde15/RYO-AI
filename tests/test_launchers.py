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


def test_desktop_usa_tauri_quando_disponivel(monkeypatch, tmp_path):
    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_available", lambda root: True)
    calls = []

    def fake_call(cmd, cwd=None):
        calls.append((cmd, cwd))
        return 0

    monkeypatch.setattr(launcher.subprocess, "call", fake_call)
    assert launcher.desktop() == 0
    assert calls == [(["cargo", "tauri", "dev"], str(tmp_path / "desktop"))]


def test_desktop_fallback_sobe_backend_e_frontend(monkeypatch, tmp_path):
    (tmp_path / "desktop" / "ui" / "node_modules").mkdir(parents=True)
    state = {"backend": False, "ui": False, "opened": False}
    processes = []

    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_available", lambda root: False)
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name: "/usr/bin/npm" if name == "npm" else None,
    )
    monkeypatch.setattr(launcher, "_backend_ready", lambda: state["backend"])
    monkeypatch.setattr(launcher, "_ui_ready", lambda: state["ui"])

    def fake_wait_for(predicate, process=None, **kwargs):
        if kwargs.get("label") == "backend FastAPI":
            state["backend"] = True
        else:
            state["ui"] = True
        return True

    monkeypatch.setattr(launcher, "_wait_for", fake_wait_for)

    class FakeProcess:
        def __init__(self, cmd, **kwargs):
            self.cmd = cmd
            self.kwargs = kwargs
            self.returncode = None
            self.terminated = False
            processes.append(self)

        def poll(self):
            return self.returncode

        def terminate(self):
            self.terminated = True
            self.returncode = -15

        def wait(self, timeout=None):
            return self.returncode

        def kill(self):
            self.returncode = -9

    def fake_open(url):
        state["opened"] = True
        assert url == launcher.UI_URL
        return True

    def fake_sleep(_seconds):
        if state["opened"]:
            raise KeyboardInterrupt

    monkeypatch.setattr(launcher.subprocess, "Popen", FakeProcess)
    monkeypatch.setattr(launcher.webbrowser, "open", fake_open)
    monkeypatch.setattr(launcher.time, "sleep", fake_sleep)

    assert launcher.desktop() == 0
    assert state["opened"] is True
    assert len(processes) == 2

    backend, frontend = processes
    assert backend.cmd == [launcher._python_bin(tmp_path), "-m", "api.server"]
    assert backend.kwargs["cwd"] == str(tmp_path)
    assert backend.kwargs["env"]["RYO_API_HOST"] == "127.0.0.1"
    assert backend.kwargs["env"]["RYO_API_PORT"] == "8000"
    assert frontend.cmd == [
        "/usr/bin/npm",
        "run",
        "dev",
        "--",
        "--host",
        "127.0.0.1",
    ]
    assert frontend.kwargs["cwd"] == str(tmp_path / "desktop" / "ui")
    assert all(process.terminated for process in processes)


def test_desktop_reaproveita_servicos_ja_rodando(monkeypatch, tmp_path):
    (tmp_path / "desktop" / "ui" / "node_modules").mkdir(parents=True)
    opened = []
    monkeypatch.setattr(launcher, "_find_repo_root", lambda: tmp_path)
    monkeypatch.setattr(launcher, "_tauri_available", lambda root: False)
    monkeypatch.setattr(
        launcher.shutil,
        "which",
        lambda name: "/usr/bin/npm" if name == "npm" else None,
    )
    monkeypatch.setattr(launcher, "_backend_ready", lambda: True)
    monkeypatch.setattr(launcher, "_ui_ready", lambda: True)
    monkeypatch.setattr(
        launcher.webbrowser,
        "open",
        lambda url: opened.append(url) or True,
    )

    def fail_popen(*args, **kwargs):
        raise AssertionError("não deveria iniciar processos")

    monkeypatch.setattr(launcher.subprocess, "Popen", fail_popen)
    assert launcher.desktop() == 0
    assert opened == [launcher.UI_URL]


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
