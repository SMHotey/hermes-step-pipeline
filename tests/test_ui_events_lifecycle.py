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
    handler_start = text.index('addEventListener("visibilitychange"')
    handler_end = text.index("});", handler_start) + len("});")
    handler = text[handler_start:handler_end]
    hidden_branch = "if (document.hidden) { if (stream) { stream.close(); stream = null; } return; }"
    assert hidden_branch in handler, "ветка скрытой вкладки не закрывает поток"
    visible_at = handler.index("if (!document.hidden)")
    hidden = handler[handler.index("if (document.hidden)"):visible_at]
    assert "stream.close()" in hidden and "startEvents" not in hidden
    visible = handler[visible_at:]
    assert "flushPendingRender()" in visible
    assert "startEvents()" in visible
    assert visible.index("flushPendingRender()") < visible.index("startEvents()"), (
        "flushPendingRender() обязан идти до startEvents() (шаг 26-S1)")
    assert "refresh()" in visible
    assert text.count("visibilitychange") >= 1


def test_two_subscribers_both_receive_change_frame(server, monkeypatch):
    """T6 (F1 реестра 25-S2): два подписчика и одно изменение — кадр с новыми данными у обоих.

    Чужая сборка по ключу в момент изменения не должна отдать одному из подписчиков
    прошлую запись кэша кадром: отпечаток уже сдвинут, следующий тик watcher-а его не
    меняет, и изменение терялось насовсем.

    Роли заданы порядком захода в `fingerprint` (позиция 0 — сборщик, 1 — второй
    подписчик, он отвечает прошлым снимком), а не номером вызова
    `_snapshot_with_version`: между этими двумя точками поток может быть вытеснен, и
    счётчик вызовов расходился с порядком координации («второй подписчик не дошёл до
    снимка» под нагрузкой хоста). Тик watcher-а и минимальный интервал сборки сведены
    к нулю — тест не ждёт реальные секунды, стороны встречаются на событиях.
    """
    guard = 30.0
    monkeypatch.setattr(ui_server, "FINGERPRINT_WATCH_SECONDS", 0.05)
    monkeypatch.setattr(ui_server, "EVENTS_MIN_BUILD", 0.0)
    builds: list[int] = []
    coordinating = {"on": False}
    both_entered = threading.Event()
    build_started = threading.Event()
    second_returned = threading.Event()
    release_build = threading.Event()
    stop_file = server["root"] / ".pipeline" / "state" / "plan_1_stop.json"
    probe_calls: list[int] = []
    probe_threads: list[int] = []
    probe_lock = threading.Lock()

    def stub_build(root, plan, preview, board):
        number = len(builds) + 1
        builds.append(number)
        if coordinating["on"] and number == 2:
            build_started.set()
            release_build.wait(timeout=guard)
        return {"marker": number, "plans": [], "stop": stop_file.exists()}

    original_probe = snapshot.fingerprint

    def coordinated_probe(*args, **kwargs):
        if coordinating["on"] and threading.current_thread().name != "pipeline-fingerprint":
            with probe_lock:
                position = len(probe_calls)
                probe_calls.append(position)
                probe_threads.append(threading.get_ident())
            if position == 0:
                both_entered.wait(timeout=guard)
            else:
                both_entered.set()
                build_started.wait(timeout=guard)
        return original_probe(*args, **kwargs)

    original_snapshot = ui_server.Handler._snapshot_with_version

    def coordinated_snapshot(self, plan, state=None, ttl=ui_server.SNAPSHOT_MAX_AGE):
        body = original_snapshot(self, plan, state, ttl=ttl)
        with probe_lock:
            observer = probe_threads[1] if len(probe_threads) >= 2 else None
        if coordinating["on"] and observer is not None and threading.get_ident() == observer:
            second_returned.set()
        return body

    monkeypatch.setattr(snapshot, "_build_snapshot", stub_build)
    monkeypatch.setattr(snapshot, "fingerprint", coordinated_probe)
    monkeypatch.setattr(ui_server.Handler, "_snapshot_with_version", coordinated_snapshot)
    first = open_events(server["url"] + "/api/events?plan=1")
    second = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(first, 1), f"первый кадр не пришёл: {first['errors']}"
        assert wait_frames(second, 1), f"первый кадр не пришёл: {second['errors']}"
        assert first["frames"][0].get("stop") is False
        assert second["frames"][0].get("stop") is False
        coordinating["on"] = True
        write_atomic(stop_file, json.dumps({"kind": "owner", "reason": "тест"},
                                           ensure_ascii=False))
        assert build_started.wait(timeout=guard), "сборка по изменению не стартовала"
        assert second_returned.wait(timeout=guard), "второй подписчик не дошёл до снимка"
        release_build.set()
        for name, event in (("первый", first), ("второй", second)):
            pushed = wait_event_frame(event, lambda frame: frame.get("stop") is True, limit=guard)
            assert pushed is not None, (
                f"{name} подписчик не дождался изменения: {event['errors']}")
            tail = event["frames"][1:]
            assert tail and tail[0].get("stop") is True, (
                f"{name} подписчик получил кадром прошлую запись кэша: {tail[:1]}")
        assert len(builds) == 2, f"изменение собрано {len(builds)} раз вместо одного"
    finally:
        release_build.set()
        both_entered.set()
        close_events(first)
        close_events(second)
