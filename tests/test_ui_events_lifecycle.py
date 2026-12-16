# -*- coding: utf-8 -*-
"""Жизненный цикл потока событий панели (план 25 S2): кэш кадра, watcher, скрытая вкладка."""
from __future__ import annotations

import json
import math
import os
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

#: Терпение клиента к ответу панели, секунды (образец — tests/test_ui_server.py).
REQUEST_TIMEOUT = 120.0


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
    """Сервер панели на стенде проекта: свой порт, свой поток, закрытие в finally."""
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


def open_events(url: str, timeout: float = REQUEST_TIMEOUT) -> dict:
    """Открыть поток событий в потоке-демоне и копить разобранные кадры (строки `data:`)."""
    frames: list[dict] = []
    headers: dict = {}
    errors: list[BaseException] = []
    holder: dict = {}
    cond = threading.Condition()
    stop = threading.Event()
    done = threading.Event()

    def worker() -> None:
        try:
            response = urllib.request.urlopen(url, timeout=timeout)
            holder["response"] = response
            headers.update({k.lower(): v for k, v in response.headers.items()})
            for raw in response:
                line = raw.decode("utf-8", "replace").rstrip()
                if line.startswith("data:"):
                    frame = json.loads(line[5:].strip())
                    with cond:
                        frames.append(frame)
                        cond.notify_all()
                if stop.is_set():
                    break
        except BaseException as exc:            # noqa: BLE001 — поток не должен ронять прогон
            errors.append(exc)
        finally:
            with cond:
                done.set()
                cond.notify_all()

    thread = threading.Thread(target=worker, daemon=True, name="sse-reader")
    thread.start()
    return {"frames": frames, "headers": headers, "errors": errors, "stop": stop,
            "cond": cond, "done": done, "thread": thread, "holder": holder}


def _wait_stream(event: dict, enough, limit: float) -> list[dict]:
    """Ждать кадры, пока не сбудется `enough(frames)`, читатель не выйдет или не выйдет срок."""
    deadline = time.monotonic() + float(limit)
    with event["cond"]:
        while True:
            frames = list(event["frames"])
            if enough(frames):
                return frames
            if event["done"].is_set():
                return frames
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return frames
            event["cond"].wait(min(remaining, 0.5))


def wait_frames(event: dict, count: int, limit: float = REQUEST_TIMEOUT) -> list[dict]:
    """Дождаться count кадров: возврат сразу по приходу кадра, предел — против зависания."""
    return _wait_stream(event, lambda frames: len(frames) >= count, limit)


def wait_event_frame(event: dict, predicate, limit: float = REQUEST_TIMEOUT):
    """Дождаться кадра (кроме первого), который удовлетворяет предикату. None — не дождались."""
    def enough(frames: list[dict]) -> bool:
        return any(predicate(frame) for frame in frames[1:])

    for frame in _wait_stream(event, enough, limit)[1:]:
        if predicate(frame):
            return frame
    return None


def write_atomic(path: Path, text: str) -> Path:
    """Записать файл через временный сосед и `os.replace`: наблюдатель видит один переход."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def close_events(event: dict) -> None:
    """Закрыть читателя и соединение: обработчик сервера получит закрытый сокет и выйдет."""
    event["stop"].set()
    response = event["holder"].get("response")
    if response is not None:
        try:
            response.close()
        except OSError:
            pass


@pytest.mark.slow
def test_reconnect_within_ttl_reuses_snapshot(server, monkeypatch):
    """T1: переподключение в пределах SNAPSHOT_MAX_AGE не пересобирает снимок."""
    calls: list = []
    original = snapshot._build_snapshot

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(snapshot, "_build_snapshot", counting)
    first_event = open_events(server["url"] + "/api/events?plan=1")
    try:
        frames = wait_frames(first_event, 1)
        assert frames, f"первый кадр не пришёл: {first_event['errors']}"
        assert frames[0]["ok"] is True
        assert [p["id"] for p in frames[0]["plans"]] == ["1"]
    finally:
        close_events(first_event)
    second_event = open_events(server["url"] + "/api/events?plan=1")
    try:
        frames = wait_frames(second_event, 1)
        assert frames, f"второй первый кадр не пришёл: {second_event['errors']}"
        assert frames[0]["ok"] is True
        assert [p["id"] for p in frames[0]["plans"]] == ["1"]
    finally:
        close_events(second_event)
    assert len(calls) == 1, f"два открытия потока дали {len(calls)} сборок снимка вместо одной"


def test_file_change_arrives_as_frame_within_five_seconds(server, monkeypatch):
    """T2: изменение файла приходит кадром с новыми данными не позже 5 с (сборка — заглушка)."""
    builds: list = []

    def stub(root, plan, preview, board):
        builds.append((root, plan))
        return {"marker": len(builds), "plans": []}

    monkeypatch.setattr(snapshot, "_build_snapshot", stub)
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        frames = wait_frames(event, 1)
        assert frames, f"первый кадр не пришёл: {event['errors']}"
        assert frames[0]["marker"] == 1
        stop_file = server["root"] / ".pipeline" / "state" / "plan_1_stop.json"
        wrote = time.monotonic()
        write_atomic(stop_file, json.dumps({"kind": "owner", "reason": "тест"},
                                           ensure_ascii=False))
        pushed = wait_event_frame(event, lambda frame: frame.get("marker") == 2, limit=5.0)
        elapsed_ms = int(round((time.monotonic() - wrote) * 1000))
        print(f"T2: кадр изменения через {elapsed_ms} мс после записи файла")
        assert pushed is not None, (
            f"кадр с новыми данными не пришёл за 5 с (прошло {elapsed_ms} мс): {event['errors']}")
        assert elapsed_ms <= 5000, f"кадр изменения пришёл через {elapsed_ms} мс, предел 5000 мс"
    finally:
        close_events(event)


@pytest.mark.slow
def test_two_subscribers_share_one_fingerprint_watch(server, monkeypatch):
    """T3: два подписчика делят один watcher — один вызов отпечатка на тик, из его потока."""
    calls: list[tuple[str, float]] = []
    original = snapshot.fingerprint

    def counting(*args, **kwargs):
        calls.append((threading.current_thread().name, time.monotonic()))
        return original(*args, **kwargs)

    monkeypatch.setattr(snapshot, "fingerprint", counting)
    first_event = open_events(server["url"] + "/api/events?plan=1")
    second_event = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(first_event, 1), f"первый кадр не пришёл: {first_event['errors']}"
        assert wait_frames(second_event, 1), f"второй кадр не пришёл: {second_event['errors']}"
        mark = len(calls)
        started = time.monotonic()
        window = 2 * ui_server.FINGERPRINT_WATCH_SECONDS + 0.2
        time.sleep(window)
        elapsed = time.monotonic() - started
        window_calls = calls[mark:]
        names = {name for name, _ in window_calls}
        assert names <= {"pipeline-fingerprint"}, (
            f"отпечаток в простое считают потоки соединений: {sorted(names)}")
        limit = math.ceil(elapsed / ui_server.FINGERPRINT_WATCH_SECONDS) + 1
        assert 1 <= len(window_calls) <= limit, (
            f"за {elapsed:.2f} с watcher сделал {len(window_calls)} вызовов, предел {limit}")
    finally:
        close_events(first_event)
        close_events(second_event)


def test_events_max_seconds_is_five_minutes():
    """T4: поток живёт 5 минут, пинг остаётся 10 с."""
    assert ui_server.EVENTS_MAX_SECONDS >= 300
    assert ui_server.EVENTS_PING_SECONDS == 10


def test_hidden_tab_closes_stream():
    """T5: скрытая вкладка закрывает поток, видимая — открывает после отложенного рендера."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    text = re.sub(r"\s+", " ", html)
    start = text.index("function startEvents() {")
    open_at = text.index("new EventSource", start)
    body = text[start:open_at]
    assert "if (document.hidden) return;" in body, "startEvents() не выходит при скрытой вкладке"
    handler = text[text.index('addEventListener("visibilitychange"'):]
    hidden_branch = ("if (document.hidden) { if (stream) { stream.close(); stream = null; } return; }")
    assert hidden_branch in handler, "ветка скрытой вкладки не закрывает поток"
    assert "startEvents" not in hidden_branch
    visible_at = handler.index("if (!document.hidden)")
    visible = handler[visible_at:]
    assert "flushPendingRender()" in visible
    assert "startEvents()" in visible
    assert visible.index("flushPendingRender()") < visible.index("startEvents()"), (
        "flushPendingRender() обязан идти до startEvents() (шаг 26-S1)")
    assert "refresh()" in visible
    assert text.count("visibilitychange") >= 1
