# -*- coding: utf-8 -*-
"""Перф-регрессия панели (план 25, шаг S6): сторож пяти механизмов S2/S4.

Пять случаев T1–T5 — по одному на механизм; каждый падает, если механизм откатить:
T1 — два reconnect `/api/events` с паузой больше `CACHE_TTL` и меньше `SNAPSHOT_MAX_AGE`
     не пересобирают снимок (кэш кадра SSE, S2);
T2 — повторный `GET /api/step` с `If-None-Match` даёт 304 без новых `git show` (кэш
     `_GIT_SHOW_CACHE` и ETag, S4);
T3 — gzip-ответ меньше исходного и разжимается в тот же JSON; мелкий JSON не сжимается (S4);
T4 — `dispatcher.build` на базе с 500 терминальными карточками читает `task_runs` только
     активных карточек (SQL по `task_id IN`, S4);
T5 — `cycle_metrics` вызывается один раз на отпечаток источников (кэш `_CYCLE_CACHE`, S4).

Порогов по миллисекундам в файле нет: утверждаются счётчики вызовов, коды ответов и
равенства тел (C5). Окружение изолировано на все случаи (Д11): `LOCALAPPDATA` → `tmp_path`,
`PIPELINE_KANBAN_DB`/`HERMES_KANBAN_DB` сняты, кэши процесса чистятся до и после случая.
"""
from __future__ import annotations

import gzip
import json
import sqlite3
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
from step_pipeline import dispatcher  # noqa: E402
import panel_pause  # noqa: E402
import project  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

REQUEST_TIMEOUT = 120.0
NOW = 1_800_000_000.0
#: Пауза между двумя открытиями `/api/events` в T1: больше `CACHE_TTL` (2.5 с) и
#: меньше `SNAPSHOT_MAX_AGE` (60 с), иначе откат `ttl=SNAPSHOT_MAX_AGE` не ловится (Д10).
RECONNECT_PAUSE = 3.0

REVIEW_APPROVE = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: APPROVE

## Объект ревью
Объект ревью: коммит `abc1234` (HEAD, ветка main).
"""

FULL_TASKS_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, title TEXT, status TEXT DEFAULT 'ready', assignee TEXT,
    idempotency_key TEXT, created_at INTEGER, started_at INTEGER,
    last_heartbeat_at INTEGER, max_runtime_seconds INTEGER, last_failure_error TEXT,
    block_kind TEXT, consecutive_failures INTEGER, result TEXT
);
CREATE TABLE IF NOT EXISTS task_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, status TEXT, outcome TEXT,
    error TEXT, summary TEXT, started_at INTEGER, ended_at INTEGER
);
"""


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка, диспетчера и планов — состояние процесса: обнуляем до и после (Д11)."""
    snapshot.clear_cache()
    dispatcher.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    dispatcher.clear_cache()
    panel_pause.clear_cache()


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch, hermes_stub: Path) -> Path:
    """Изоляция окружения одна на все пять случаев (Д11): профиль и борда — в `tmp_path`."""
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home"))
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.delenv("PIPELINE_KANBAN_DB", raising=False)
    return tmp_path


@pytest.fixture()
def project_root(isolated_env: Path) -> Path:
    return install_project(isolated_env / "perf-project", board="perfboard")


@pytest.fixture()
def server(project_root: Path):
    httpd = ui_server.make_server(project_root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True, name="perf-ui")
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"url": url, "root": project_root, "httpd": httpd,
               "state": httpd.RequestHandlerClass.state}
    finally:
        ui_server.close_server(httpd)


def raw_get(url: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """Сырой GET: заголовки в нижнем регистре, тело как пришло (без разжатия)."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return (response.status, {k.lower(): v for k, v in response.headers.items()},
                    response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def write_step_sources(root: Path) -> None:
    """Постановка и отчёт ревью шага 1-S1: без них экран шага пустой."""
    prompt = root / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md"
    prompt.write_text("# Постановка: план 1 / шаг S1\n\nСделать таблицу счетов.\n",
                      encoding="utf-8")
    review = root / "docs" / "reviews" / "1-S1.md"
    review.write_text(REVIEW_APPROVE, encoding="utf-8")


def open_events(url: str) -> dict:
    """Открыть `/api/events` в потоке-демоне и собрать разобранные кадры."""
    frames: list[dict] = []
    errors: list[BaseException] = []
    holder: dict = {}
    cond = threading.Condition()
    stop = threading.Event()
    done = threading.Event()

    def worker() -> None:
        try:
            response = urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT)
            holder["response"] = response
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

    threading.Thread(target=worker, daemon=True, name="perf-sse-reader").start()
    return {"frames": frames, "errors": errors, "stop": stop, "cond": cond,
            "done": done, "holder": holder}


def wait_first_frame(event: dict, limit: float = REQUEST_TIMEOUT) -> list[dict]:
    """Дождаться первого кадра потока (выход читателя или предел — тоже выход)."""
    deadline = time.monotonic() + limit
    with event["cond"]:
        while True:
            if event["frames"]:
                return list(event["frames"])
            if event["done"].is_set():
                return list(event["frames"])
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return list(event["frames"])
            event["cond"].wait(min(remaining, 0.5))


def close_events(event: dict) -> None:
    """Закрыть читателя и соединение: обработчик сервера получит закрытый сокет."""
    event["stop"].set()
    response = event["holder"].get("response")
    if response is not None:
        try:
            response.close()
        except OSError:
            pass


@pytest.mark.slow
def test_two_reconnects_within_ttl_do_not_rebuild_snapshot(server, monkeypatch):
    """T1: два reconnect в пределах `SNAPSHOT_MAX_AGE` дают одну сборку снимка."""
    calls: list = []
    original = snapshot._build_snapshot

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(snapshot, "_build_snapshot", counting)
    snapshot.clear_cache()
    url = server["url"] + "/api/events?plan=1"

    first = open_events(url)
    try:
        frames = wait_first_frame(first)
        assert frames, f"первый кадр не пришёл: {first['errors']}"
        assert frames[0]["ok"] is True
        assert [p["id"] for p in frames[0]["plans"]] == ["1"]
    finally:
        close_events(first)

    time.sleep(RECONNECT_PAUSE)

    second = open_events(url)
    try:
        frames = wait_first_frame(second)
        assert frames, f"второй первый кадр не пришёл: {second['errors']}"
        assert frames[0]["ok"] is True
        assert [p["id"] for p in frames[0]["plans"]] == ["1"]
    finally:
        close_events(second)

    assert len(calls) == 1, (
        f"два reconnect с паузой {RECONNECT_PAUSE} с дали {len(calls)} сборок снимка "
        "вместо одной")


def test_second_step_request_returns_304_without_git_show(server, monkeypatch):
    """T2: повторный `GET /api/step` с `If-None-Match` — 304 и ноль новых `git show`."""
    url, root = server["url"], server["root"]
    write_step_sources(root)
    git_calls: list = []
    original_run = project.run

    def counting_run(cmd, *args, **kwargs):
        if "show" in cmd:
            git_calls.append(list(cmd))
            out = "--stat fake" if "--stat" in cmd else "+diff"
            return subprocess.CompletedProcess(list(cmd), 0, out, "")
        return original_run(cmd, *args, **kwargs)

    monkeypatch.setattr(project, "run", counting_run)
    detail_calls: list = []
    original_detail = snapshot.step_detail

    def counting_detail(*args, **kwargs):
        detail_calls.append((args, kwargs))
        return original_detail(*args, **kwargs)

    monkeypatch.setattr(snapshot, "step_detail", counting_detail)
    step_url = url + "/api/step?plan=1&id=S1"

    code, heads, first_body = raw_get(step_url)
    assert code == 200, first_body[:300]
    data = json.loads(first_body.decode("utf-8"))
    assert data["ok"] is True
    etag = heads["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert len(detail_calls) == 1
    git_after_first = len(git_calls)

    code, heads, body = raw_get(step_url, {"If-None-Match": etag})
    assert code == 304
    assert body == b""
    assert heads["etag"] == etag
    assert len(detail_calls) == 1, f"второй запрос пересобрал экран: {len(detail_calls)}"
    assert len(git_calls) == git_after_first, (
        f"второй запрос вызвал git show: {len(git_calls) - git_after_first} новых вызовов")

    # Кэш `_GIT_SHOW_CACHE` по `(root, sha, limit)`: прямой повтор экрана шага не
    # зовёт `git show` заново. HTTP-путь выше до `_git_show` на 304 не доходит
    # (`state.step_cache`), поэтому откат кэша ловится здесь.
    snapshot.step_detail(root, "1", "S1")
    snapshot.step_detail(root, "1", "S1")
    assert len(git_calls) == git_after_first, (
        f"повтор экрана шага вызвал git show: {len(git_calls) - git_after_first} новых вызовов")


def test_gzip_response_is_smaller_and_unpacks_to_same_json(server, monkeypatch):
    """T3: gzip для `/` и `/api/snapshot`, разжатие в то же тело, мелкий JSON не жмётся."""
    url = server["url"]
    monkeypatch.setattr(ui_server, "METRICS_SLOW_MS", 10_000)

    code, heads, html = raw_get(url + "/")
    assert code == 200
    assert "content-encoding" not in heads
    code, heads, packed = raw_get(url + "/", {"Accept-Encoding": "gzip"})
    assert code == 200
    assert heads.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in heads.get("vary", "")
    assert len(packed) < len(html)
    assert gzip.decompress(packed) == html

    snapshot_url = url + "/api/snapshot?plan=1"
    raw_get(snapshot_url)
    code, heads, plain = raw_get(snapshot_url)
    assert code == 200
    assert "content-encoding" not in heads
    code, heads, packed = raw_get(snapshot_url, {"Accept-Encoding": "gzip"})
    assert code == 200
    assert heads.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in heads.get("vary", "")
    assert len(packed) < len(plain)
    assert gzip.decompress(packed) == plain
    assert json.loads(gzip.decompress(packed).decode("utf-8")) == \
        json.loads(plain.decode("utf-8"))

    code, heads, small = raw_get(url + "/api/health", {"Accept-Encoding": "gzip"})
    assert code == 200
    assert "content-encoding" not in heads
    assert len(small) < 1024


def make_large_board(db: Path) -> None:
    """Борда-стенд T4: 500 терминальных карточек по 5 прогонов и 2 активные с прогонами."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(FULL_TASKS_SCHEMA)
        statuses = ("done", "archived", "cancelled")
        for index in range(500):
            card_id = f"t_term_{index}"
            status = statuses[index % len(statuses)]
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key, created_at,"
                " started_at, last_heartbeat_at, max_runtime_seconds, last_failure_error,"
                " block_kind, consecutive_failures, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_id, status, "demo", f"planloop:1:S1:{card_id}",
                 int(NOW) - 1000, None, None, 3600, "", "", 0, ""))
            for run_index in range(5):
                con.execute(
                    "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
                    " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
                    (card_id, "completed", "done", "", "старый прогон",
                     int(NOW) - 900 - run_index, int(NOW) - 800 - run_index))
        for card_id, status in (("t_active_run", "running"), ("t_active_ready", "ready")):
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key, created_at,"
                " started_at, last_heartbeat_at, max_runtime_seconds, last_failure_error,"
                " block_kind, consecutive_failures, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_id, status, "demo", f"planloop:1:S1:{card_id}",
                 int(NOW) - 100, int(NOW) - 50, None, 3600, "", "", 0, ""))
            con.execute(
                "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
                " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
                (card_id, "running", "ok", "", "текущая попытка", int(NOW) - 30, None))
        con.commit()
    finally:
        con.close()


def test_dispatcher_reads_only_active_cards_on_large_board(project_root: Path, monkeypatch):
    """T4: на борде с 500 терминальными карточками `task_runs` читается только активными."""
    root = project_root
    db = project.board_db(root, "perfboard")
    make_large_board(db)

    logged: list[tuple[str, tuple]] = []
    rows_read = {"task_runs": 0}
    original_ro = dispatcher._ro

    class _Cursor:
        def __init__(self, cursor, sql: str):
            self._cursor = cursor
            self._sql = sql

        def fetchall(self):
            rows = self._cursor.fetchall()
            if "FROM task_runs" in self._sql:
                rows_read["task_runs"] += len(rows)
            return rows

    class _Proxy:
        def __init__(self, con):
            self._con = con

        def execute(self, sql, args=()):
            logged.append((sql, tuple(args)))
            return _Cursor(self._con.execute(sql, args), sql)

        def close(self):
            self._con.close()

    def proxy_ro(path):
        con = original_ro(path)
        return _Proxy(con) if con is not None else None

    monkeypatch.setattr(dispatcher, "_ro", proxy_ro)
    dispatcher.clear_cache()
    logged.clear()
    rows_read["task_runs"] = 0

    result = dispatcher.build([{"id": "bench", "name": "Стенд", "root": str(root)}], now=NOW)
    processes = {row["id"]: row for row in result["processes"]}
    assert set(processes) == {"t_active_run", "t_active_ready"}

    run_queries = [(sql, args) for sql, args in logged if "FROM task_runs" in sql]
    assert run_queries, "диспетчер не читал task_runs вовсе"
    for sql, args in run_queries:
        assert "task_id IN" in sql
        assert "MAX(id)" in sql and "GROUP BY task_id" in sql
        for terminal_index in range(500):
            assert f"t_term_{terminal_index}" not in args
    assert rows_read["task_runs"] <= 3, (
        f"из task_runs прочитано {rows_read['task_runs']} строк при 2 активных карточках")


def test_cycle_metrics_called_once_per_fingerprint(project_root: Path, monkeypatch):
    """T5: `cycle_metrics` зовётся один раз на отпечаток, правка источника — новый вызов."""
    root = project_root
    write_step_sources(root)
    monkeypatch.setattr(
        snapshot, "_batch_snapshot",
        lambda *a, **k: {"plans": [], "status": None, "next": None, "pause": {}})
    cycle_calls: list = []
    original_cycle = snapshot.stats.cycle_metrics

    def counting_cycle(*args, **kwargs):
        cycle_calls.append(args)
        return original_cycle(*args, **kwargs)

    monkeypatch.setattr(snapshot.stats, "cycle_metrics", counting_cycle)
    snapshot.clear_cache()
    snapshot._build_snapshot(root, None, False, None)
    snapshot._build_snapshot(root, None, False, None)
    assert len(cycle_calls) == 1, f"две сборки без правок дали {len(cycle_calls)} вызовов"

    review = root / "docs" / "reviews" / "1-S1.md"
    with review.open("a", encoding="utf-8") as handle:
        handle.write("\nДописанная строка ревью.\n")
    snapshot._build_snapshot(root, None, False, None)
    assert len(cycle_calls) == 2, f"правка источника не сбросила кэш: {len(cycle_calls)} вызовов"
