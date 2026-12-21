# -*- coding: utf-8 -*-
"""Фоновые задания панели (план 25, шаг S3): 202/job_id, снимок, дубль 409, мастер.

Шесть случаев T1–T6 постановки 25-S3. Движок на стенде — обёртка над
`project.run_engine`: вызовы действия (`--run`, `--stop`, `--resume`) ждут
`threading.Event`, остальные (сборка снимка) идут настоящим путём, чтобы снимок
собирался штатно.
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import project  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

#: Терпение клиента к ответу панели, секунды (как в tests/test_ui_server.py).
REQUEST_TIMEOUT = 120.0
#: Предел страховки ожидания события (Д16), секунды.
WAIT_LIMIT = 30.0
#: Токен бота для проверки редакции в мастере (не настоящий).
TOKEN = "123456:AAH-test-token-for-redaction"


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка и планов — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "ui-project", board="uiboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"url": url, "root": root, "db": hermes_stub, "httpd": httpd,
               "state": httpd.RequestHandlerClass.state}
    finally:
        ui_server.close_server(httpd)


def get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def _post(url: str, path: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{url}{path}", data=data,
                                     headers={"Content-Type": "application/json",
                                              **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def post_action(url: str, payload: dict) -> tuple[int, dict]:
    return _post(url, "/api/action", payload)


def post_setup(url: str, payload: dict) -> tuple[int, dict]:
    return _post(url, "/api/setup", payload, headers={"X-Pipeline-Panel": "1"})


def wait_job(url: str, job_id: str, status: str, limit: float = WAIT_LIMIT) -> dict:
    """Дождаться задания в `/api/snapshot?plan=1` с нужным статусом (опрос ≤ 0.05 с)."""
    deadline = time.monotonic() + limit
    seen = None
    while time.monotonic() < deadline:
        code, data = get(f"{url}/api/snapshot?plan=1")
        if code == 200:
            seen = data.get("jobs") or []
            for job in seen:
                if job.get("id") == job_id and job.get("status") == status:
                    return job
        time.sleep(0.05)
    raise AssertionError(f"задание {job_id} не дошло до {status}: jobs={seen!r}")


def make_slow_engine(monkeypatch, release: threading.Event) -> list:
    """Заглушка движка (Д17): вызовы действия ждут `release`, снимок — настоящий."""
    calls: list = []
    original = project.run_engine

    def wrapped(root, name, *args, **kwargs):
        calls.append((root, name, *args))
        if any(arg in ("--run", "--stop", "--resume") for arg in args):
            release.wait(WAIT_LIMIT)
            return subprocess.CompletedProcess([name, *args], 0, "тик выполнен", "")
        return original(root, name, *args, **kwargs)

    monkeypatch.setattr(project, "run_engine", wrapped)
    return calls


def make_fast_engine(monkeypatch) -> list:
    """Быстрая заглушка движка (T6): `--run` сразу отвечает, снимок — настоящий."""
    calls: list = []
    original = project.run_engine

    def wrapped(root, name, *args, **kwargs):
        calls.append((root, name, *args))
        if any(arg in ("--run", "--stop", "--resume") for arg in args):
            return subprocess.CompletedProcess([name, *args], 0, "строка движка", "")
        return original(root, name, *args, **kwargs)

    monkeypatch.setattr(project, "run_engine", wrapped)
    return calls


def test_tick_async_answers_202_with_job_id_under_two_seconds(server, monkeypatch):
    """T1: `tick` с `async` отвечает 202 и `job_id` меньше чем за 2 с."""
    release = threading.Event()
    make_slow_engine(monkeypatch, release)
    try:
        started = time.monotonic()
        status, data = post_action(server["url"],
                                   {"action": "tick", "plan": "1", "async": True})
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"ответ на async-тик занял {elapsed:.2f} с"
        assert status == 202, f"код {status}, тело: {data}"
        assert data["ok"] is True and data["started"] is True
        job_id = data["job_id"]
        assert isinstance(job_id, str) and job_id
        release.set()
        job = wait_job(server["url"], job_id, "done")
        assert job["status"] == "done"
    finally:
        release.set()


def test_job_visible_in_snapshot_running_then_done(server, monkeypatch):
    """T2: задание видно в `/api/snapshot` как `running`, затем `done`."""
    release = threading.Event()
    make_slow_engine(monkeypatch, release)
    try:
        status, data = post_action(server["url"],
                                   {"action": "tick", "plan": "1", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        job_id = data["job_id"]
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        running = [j for j in snap.get("jobs") or [] if j.get("id") == job_id]
        assert running, f"задания {job_id} нет в снимке: {snap.get('jobs')}"
        job = running[0]
        assert job["status"] == "running"
        assert job.get("label") and job.get("progress") and job.get("started_at")
        assert isinstance(job.get("log"), list)
        release.set()
        done = wait_job(server["url"], job_id, "done")
        assert done["error"] == ""
        assert isinstance(done.get("result"), str) and done["result"]
        assert isinstance(done.get("log"), list) and len(done["log"]) <= 50
        assert any("тик выполнен" in line for line in done["log"])
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        in_snap = [j for j in snap.get("jobs") or [] if j.get("id") == job_id]
        assert in_snap and in_snap[0]["status"] == "done"
    finally:
        release.set()


def test_second_async_tick_of_same_project_gets_409(server, monkeypatch):
    """T3: второй `async`-тик того же проекта получает 409 с id активного задания."""
    release = threading.Event()
    make_slow_engine(monkeypatch, release)
    try:
        status, data = post_action(server["url"],
                                   {"action": "tick", "plan": "1", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        first = data["job_id"]
        status, data = post_action(server["url"],
                                   {"action": "tick", "plan": "1", "async": True})
        assert status == 409, f"код {status}, тело: {data}"
        assert data["ok"] is False
        assert data["job_id"] == first
        assert data.get("error")
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        assert len(snap.get("jobs") or []) == 1, f"409 завёл новую запись: {snap.get('jobs')}"
        release.set()
        wait_job(server["url"], first, "done")
        status, data = post_action(server["url"],
                                   {"action": "tick", "plan": "1", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        second = data["job_id"]
        assert second != first
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        assert len(snap.get("jobs") or []) == 2
        wait_job(server["url"], second, "done")
    finally:
        release.set()


def test_dispatcher_and_update_use_job_registry(server, monkeypatch):
    """T4: `dispatcher` и `update` идут через тот же реестр заданий."""
    release = threading.Event()
    make_slow_engine(monkeypatch, release)
    update_release = threading.Event()

    def fake_update(tag=""):
        update_release.wait(WAIT_LIMIT)
        return {"ok": True, "message": "плагин обновлён", "to": "0.67.0"}

    monkeypatch.setattr(ui_server.rollout, "update_plugin", fake_update)
    try:
        # (а) диспетчер: пауза плана идёт движком в фоне
        status, data = post_action(server["url"],
                                   {"action": "dispatcher", "op": "pause",
                                    "plan": "1", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        disp_id = data["job_id"]
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        found = [j for j in snap.get("jobs") or [] if j.get("id") == disp_id]
        assert found and found[0]["action"] == "dispatcher"
        assert found[0]["status"] == "running"
        status, data = post_action(server["url"],
                                   {"action": "dispatcher", "op": "pause",
                                    "plan": "1", "async": True})
        assert status == 409, f"код {status}, тело: {data}"
        assert data["job_id"] == disp_id
        release.set()
        wait_job(server["url"], disp_id, "done")

        # (б) обновление плагина: заглушка `rollout.update_plugin`
        status, data = post_action(server["url"], {"action": "update", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        upd_id = data["job_id"]
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        found = [j for j in snap.get("jobs") or [] if j.get("id") == upd_id]
        assert found and found[0]["action"] == "update"
        assert found[0]["status"] == "running"
        status, data = post_action(server["url"], {"action": "update", "async": True})
        assert status == 409, f"код {status}, тело: {data}"
        assert data["job_id"] == upd_id
        update_release.set()
        job = wait_job(server["url"], upd_id, "done")
        assert job["error"] == ""
        assert job.get("result") and "плагин обновлён" in job["result"]
    finally:
        release.set()
        update_release.set()


def test_setup_heavy_step_async_answers_202_and_gives_log(server, monkeypatch):
    """T5: шаг мастера с `async` отвечает 202, лог — в задании, токен отредактирован."""
    release = threading.Event()

    def fake_step(project_root, step, values=None, **kwargs):
        release.wait(WAIT_LIMIT)
        return {"ok": True, "step": step, "already": False,
                "log": ["шаг выполнен", "token=" + TOKEN], "next": None}

    monkeypatch.setattr(ui_server.setup_flow, "run_setup_step", fake_step)
    try:
        started = time.monotonic()
        status, data = post_setup(server["url"],
                                  {"step": "telegram",
                                   "values": {"token": TOKEN, "chat": "42"},
                                   "async": True})
        elapsed = time.monotonic() - started
        assert elapsed < 2.0, f"ответ на шаг мастера занял {elapsed:.2f} с"
        assert status == 202, f"код {status}, тело: {data}"
        job_id = data["job_id"]
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        found = [j for j in snap.get("jobs") or [] if j.get("id") == job_id]
        assert found and found[0]["action"] == "setup:telegram"
        assert found[0]["status"] == "running"
        release.set()
        job = wait_job(server["url"], job_id, "done")
        assert any("шаг выполнен" in line for line in job["log"])
        assert len(job["log"]) <= 50
        assert job["error"] == ""
        assert TOKEN not in json.dumps(job, ensure_ascii=False)
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        assert TOKEN not in json.dumps(snap, ensure_ascii=False)

        # detect остаётся синхронным: 200, без job_id, запись задания не создаётся
        status, data = post_setup(server["url"],
                                  {"step": "telegram",
                                   "values": {"token": TOKEN, "detect": "1"},
                                   "async": True})
        assert status == 200, f"код {status}, тело: {data}"
        assert "job_id" not in data
        assert "log" in data
        assert TOKEN not in json.dumps(data, ensure_ascii=False)
        code, snap = get(server["url"] + "/api/snapshot?plan=1")
        assert code == 200
        records = [j for j in snap.get("jobs") or [] if j.get("action") == "setup:telegram"]
        assert len(records) == 1, f"detect создал запись задания: {records}"
        assert records[0]["id"] == job_id and records[0]["status"] == "done"
        assert not any(j.get("action") == "setup:telegram" and j.get("status") == "running"
                       for j in snap.get("jobs") or [])
    finally:
        release.set()


def test_sync_action_without_async_keeps_stdout_contract(server, monkeypatch):
    """T6: POST без `async` возвращает прежний синхронный ответ с `stdout`."""
    make_fast_engine(monkeypatch)
    status, data = post_action(server["url"], {"action": "tick"})
    assert status == 200, f"код {status}, тело: {data}"
    assert data["ok"] is True
    assert "строка движка" in data.get("stdout", "")
    assert "job_id" not in data
    code, snap = get(server["url"] + "/api/snapshot?plan=1")
    assert code == 200
    assert snap.get("jobs") == []

    status, data = post_action(server["url"], {"action": "tick", "async": False})
    assert status == 200, f"код {status}, тело: {data}"
    assert data["ok"] is True
    assert "строка движка" in data.get("stdout", "")
    code, snap = get(server["url"] + "/api/snapshot?plan=1")
    assert code == 200
    assert snap.get("jobs") == []
