# -*- coding: utf-8 -*-
"""E2E каркаса: пустой каталог -> проект, где pytest и сервер зелёные (план 21, S2).

Машинная проверка «Готово =»: создаёт каркас той же командой CLI, какой пойдёт новичок,
поднимает в проекте venv, ставит `requirements.txt`, гоняет `python -m pytest` и ждёт
200 от `/healthz`. Нужна сеть, поэтому по умолчанию тест пропускается:
`RUN_SCAFFOLD_E2E=1 python -m pytest tests/test_scaffold_e2e.py`.
"""
from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli

pytestmark = pytest.mark.slow

ENABLED = os.environ.get("RUN_SCAFFOLD_E2E") == "1"


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _venv_python(venv: Path) -> Path:
    """Интерпретатор venv: на Windows `Scripts/python.exe`, иначе `bin/python`."""
    windows = venv / "Scripts" / "python.exe"
    return windows if windows.exists() else venv / "bin" / "python"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_healthz(url: str, timeout: float = 60.0) -> int:
    deadline = time.monotonic() + timeout
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2) as response:
                return int(response.status)
        except OSError as exc:  # сервер ещё поднимается
            last = exc
            time.sleep(0.5)
    raise AssertionError(f"/healthz не ответил за {timeout} с: {last}")


@pytest.mark.skipif(not ENABLED, reason="E2E требует сеть: RUN_SCAFFOLD_E2E=1")
def test_scaffolded_project_is_green(tmp_path: Path, monkeypatch, capsys) -> None:
    project = tmp_path / "demo"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(cli.proj, "configured_project_root", lambda: None)
    for key in ("PIPELINE_PROJECT_ROOT", "PIPELINE_REPO"):
        monkeypatch.delenv(key, raising=False)
    assert cli.run(_parse(["start", "--scaffold", str(project), "--name", "demo"])) == 0
    capsys.readouterr()

    venv = project / ".venv"
    subprocess.run([sys.executable, "-m", "venv", str(venv)], check=True, timeout=300,
                   capture_output=True)
    python = str(_venv_python(venv))
    install = subprocess.run(
        [python, "-m", "pip", "install", "--disable-pip-version-check", "-r", "requirements.txt"],
        cwd=str(project), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=600)
    assert install.returncode == 0, (install.stdout + install.stderr)[-2000:]

    tests = subprocess.run([python, "-m", "pytest"], cwd=str(project), capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=300)
    assert tests.returncode == 0, (tests.stdout + tests.stderr)[-2000:]
    assert "failed" not in tests.stdout

    port = _free_port()
    env = dict(os.environ, PORT=str(port))
    server = subprocess.Popen([python, "run.py"], cwd=str(project), env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        assert _wait_healthz(f"http://127.0.0.1:{port}/healthz") == 200
    finally:
        server.terminate()
        try:
            server.wait(timeout=15)
        except subprocess.TimeoutExpired:
            server.kill()
