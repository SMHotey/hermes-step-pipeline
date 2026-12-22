# -*- coding: utf-8 -*-
"""Дешёвые запросы панели: кэш и ETag `/api/step`, SQL диспетчера, SWR `/api/projects`,
gzip и ETag `/`, кэш `ui_sha` (план 25, шаг S4).

Шесть случаев договора шага:
T1 — второй `GET /api/step` без изменения источников даёт 304 и ноль новых `git show`;
T2 — правка отчёта ревью, реестра находок шага, кэш `git show` и `cycle_metrics`;
T3 — `/api/dispatcher` читает `task_runs` только активных карточек, кэши по `mtime`,
     холодная сборка укладывается в 300 мс;
T4 — `/api/projects` со старым кэшем отвечает сразу и обновляет одним фоновым потоком;
T5 — gzip и ETag для `/` и `/api/snapshot`, мелкий JSON не сжимается;
T6 — `ui_sha` не перечитывает файл при неизменном `mtime`.

Стенд — `install_project` из `tests/helpers.py`: проект с копией движка, планом и
бордой-заглушкой; сервер на свободном порту петли.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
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
import project  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

REQUEST_TIMEOUT = 120.0
NOW = 1_800_000_000.0

REVIEW_APPROVE = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: APPROVE

## Объект ревью
Объект ревью: коммит `{sha}` (HEAD, ветка main).

## Находки

### Блокирующие
— нет

### Значимые
- Обрезка длинного текста проверена, пометка есть
"""

FINDINGS_HEAD = (
    "# Реестр находок шага 1-S1\n"
    "\n"
    "| ID | Класс | Находка | Что сделать | Статус |\n"
    "|---|---|---|---|---|\n"
)
FINDING_ROW_1 = (
    "| F1 | значимая | F01 «правка вне объявленных файлов» — `a.py` "
    "| назвать объём шага | открыто |\n"
)
FINDING_ROW_2 = (
    "| F2 | блокирующая | F03 «гейт красный» — `t.py` "
    "| починить гейт | открыто |\n"
)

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

SESSIONS_SCHEMA = (
    "CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT, git_repo_root TEXT,"
    " started_at REAL, input_tokens INTEGER, output_tokens INTEGER,"
    " cache_read_tokens INTEGER, cache_write_tokens INTEGER, model TEXT);"
)


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка и диспетчера — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    dispatcher.clear_cache()
    yield
    snapshot.clear_cache()
    dispatcher.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "panel-cache-project", board="cacheboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    try:
        yield {"url": f"http://127.0.0.1:{port}", "port": port, "root": root,
               "httpd": httpd, "db": hermes_stub,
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


def write_step_sources(root: Path, sha: str = "abc1234") -> None:
    """Постановка и отчёт ревью шага 1-S1: без них экран шага пустой."""
    prompt = root / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md"
    prompt.write_text("# Постановка: план 1 / шаг S1\n\nСделать таблицу счетов.\n",
                      encoding="utf-8")
    review = root / "docs" / "reviews" / "1-S1.md"
    review.write_text(REVIEW_APPROVE.format(sha=sha), encoding="utf-8")


def test_step_second_request_is_304_and_no_new_git_show(server, monkeypatch):
    """T1: кэш по отпечатку, 304 при неизменных источниках, тёплый ответ < 80 мс."""
    url, root = server["url"], server["root"]
    write_step_sources(root)
    git_calls: list = []
    original_run = project.run

    def counting_run(cmd, *args, **kwargs):
        if "show" in cmd:
            git_calls.append(list(cmd))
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
    first = json.loads(first_body.decode("utf-8"))
    assert first["ok"] is True
    etag = heads["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert heads["cache-control"] == "no-cache"
    assert len(detail_calls) == 1
    git_calls_1 = len(git_calls)

    code, heads, body = raw_get(step_url, {"If-None-Match": etag})
    assert code == 304
    assert body == b""
    assert heads["etag"] == etag
    assert heads["cache-control"] == "no-cache"
    assert len(detail_calls) == 1
    assert len(git_calls) == git_calls_1

    code, heads, third_body = raw_get(step_url)
    assert code == 200
    assert third_body == first_body
    assert heads["etag"] == etag
    assert len(detail_calls) == 1
    assert len(git_calls) == git_calls_1

    times: list[float] = []
    for _ in range(5):
        started = time.perf_counter()
        code, heads, body = raw_get(step_url)
        times.append((time.perf_counter() - started) * 1000.0)
        assert code == 200
        assert heads["etag"] == etag
    print("T1 warm /api/step ms:", [round(item, 2) for item in times])
    assert min(times) < 80.0, f"тёплый /api/step медленный: {times}"


def test_review_change_resets_step_cache_and_cycle_metrics(server, monkeypatch):
    """T2: правка источников сбрасывает кэш шага, `git show` и `cycle_metrics`."""
    url, root = server["url"], server["root"]
    write_step_sources(root)
    step_url = url + "/api/step?plan=1&id=S1"

    # (а) правка отчёта ревью меняет отпечаток и ответ
    code, heads, body = raw_get(step_url)
    assert code == 200
    tag1 = heads["etag"]
    review = root / "docs" / "reviews" / "1-S1.md"
    with review.open("a", encoding="utf-8") as handle:
        handle.write("\nДописанная строка ревью.\n")
    code, heads, body = raw_get(step_url, {"If-None-Match": tag1})
    assert code == 200
    tag2 = heads["etag"]
    assert tag2 != tag1
    assert "Дописанная строка ревью" in json.loads(body.decode("utf-8"))["review"]["text"]

    # (б) кэш `_git_show` по (root, sha, limit)
    runs: list = []

    def fake_run(cmd, *args, **kwargs):
        runs.append(list(cmd))
        out = "--stat fake" if "--stat" in cmd else "+diff"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(project, "run", fake_run)
    snapshot.clear_cache()
    first = snapshot._git_show(root, "abc1234", 20)
    assert first["available"] is True
    assert len(runs) == 2
    second = snapshot._git_show(root, "abc1234", 20)
    assert second == first
    assert second["diff"] is not first["diff"]
    assert len(runs) == 2
    snapshot._git_show(root, "abc1234", 21)
    assert len(runs) == 4
    snapshot.clear_cache()
    snapshot._git_show(root, "abc1234", 20)
    assert len(runs) == 6

    # (в) cycle_metrics один раз на отпечаток (включая артефакты разведки)
    monkeypatch.setattr(snapshot, "_batch_snapshot",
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
    assert len(cycle_calls) == 1
    with review.open("a", encoding="utf-8") as handle:
        handle.write("Ещё одна строка.\n")
    snapshot._build_snapshot(root, None, False, None)
    assert len(cycle_calls) == 2
    research = root / "docs" / "research"
    research.mkdir(parents=True, exist_ok=True)
    (research / "1-prior-art.md").write_text("# Разведка\n", encoding="utf-8")
    snapshot._build_snapshot(root, None, False, None)
    assert len(cycle_calls) == 3

    # (г) реестр находок шага — источник ответа и часть отпечатка
    registry = root / "docs" / "reviews" / "step-1-S1-findings.md"
    registry.write_text(FINDINGS_HEAD + FINDING_ROW_1, encoding="utf-8")
    code, heads, body = raw_get(step_url)
    assert code == 200
    tag2 = heads["etag"]
    data = json.loads(body.decode("utf-8"))
    assert data["step_findings"]["exists"] is True
    assert data["step_findings"]["open"] == 1
    code, heads, _ = raw_get(step_url, {"If-None-Match": tag2})
    assert code == 304

    with registry.open("a", encoding="utf-8") as handle:
        handle.write(FINDING_ROW_2)
    code, heads, body = raw_get(step_url, {"If-None-Match": tag2})
    assert code == 200
    tag3 = heads["etag"]
    assert tag3 != tag2
    data = json.loads(body.decode("utf-8"))
    assert data["step_findings"]["open"] == 2
    assert any(str(row.get("id")) == "F2" for row in data["step_findings"]["rows"])
    code, _, _ = raw_get(step_url, {"If-None-Match": tag3})
    assert code == 304


def make_full_board(db: Path) -> None:
    """Борда с полной схемой `tasks` и `task_runs`, терминальными и активными карточками."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(FULL_TASKS_SCHEMA)
        cards = [("t_done", "done"), ("t_arch", "archived"), ("t_canc", "cancelled"),
                 ("t_run", "running"), ("t_ready", "ready")]
        for card_id, status in cards:
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key, created_at,"
                " started_at, last_heartbeat_at, max_runtime_seconds, last_failure_error,"
                " block_kind, consecutive_failures, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_id, status, "demo", f"planloop:1:S1:{card_id}",
                 int(NOW) - 600, int(NOW) - 500, None, 3600, "", "", 0, ""))
        for terminal in ("t_done", "t_arch", "t_canc"):
            for i in range(10):
                con.execute(
                    "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
                    " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
                    (terminal, "completed", "done", "", "старый прогон",
                     int(NOW) - 500 - i, int(NOW) - 400 - i))
        con.execute(
            "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
            " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
            ("t_run", "completed", "old", "", "первая попытка", int(NOW) - 300, int(NOW) - 200))
        con.execute(
            "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
            " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
            ("t_run", "running", "ok-run", "", "текущая попытка", int(NOW) - 100, None))
        con.commit()
    finally:
        con.close()


def test_dispatcher_reads_runs_only_for_active_cards(tmp_path: Path, monkeypatch):
    """T3: SQL по активным карточкам, кэши по mtime, холодная сборка < 300 мс."""
    home = tmp_path / "home"
    monkeypatch.setenv("LOCALAPPDATA", str(home))
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    monkeypatch.delenv("PIPELINE_KANBAN_DB", raising=False)
    root = install_project(tmp_path / "disp-project", board="cacheboard")
    db = project.board_db(root, "cacheboard")
    make_full_board(db)

    logged: list[tuple[str, tuple]] = []
    original_ro = dispatcher._ro

    class Proxy:
        def __init__(self, con):
            self._con = con

        def execute(self, sql, args=()):
            logged.append((sql, tuple(args)))
            return self._con.execute(sql, args)

        def close(self):
            self._con.close()

    def proxy_ro(path):
        con = original_ro(path)
        return Proxy(con) if con is not None else None

    monkeypatch.setattr(dispatcher, "_ro", proxy_ro)
    dispatcher.clear_cache()
    logged.clear()
    result = dispatcher.build([{"id": "p", "name": "Проект", "root": str(root)}], now=NOW)
    processes = {row["id"]: row for row in result["processes"]}
    assert set(processes) == {"t_run", "t_ready"}
    assert processes["t_run"]["run_status"] == "running"
    assert processes["t_run"]["run_outcome"] == "ok-run"

    run_queries = [(sql, args) for sql, args in logged if "FROM task_runs" in sql]
    assert len(run_queries) == 1, run_queries
    sql, args = run_queries[0]
    assert "task_id IN" in sql
    assert "MAX(id)" in sql and "GROUP BY task_id" in sql
    assert set(args) == {"t_run", "t_ready"}
    for terminal in ("t_done", "t_arch", "t_canc"):
        assert terminal not in args

    # Кэш `_cards` по (путь, mtime_ns, size) базы
    dispatcher.clear_cache()
    logged.clear()
    first = dispatcher._cards(db)
    first_sql = len(logged)
    assert first_sql > 0
    second = dispatcher._cards(db)
    assert len(logged) == first_sql
    assert second == first
    before = db.stat()
    con = sqlite3.connect(db)
    try:
        con.execute(
            "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
            " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
            ("t_run", "completed", "fresh", "", "новая попытка", int(NOW) - 10, int(NOW)))
        con.commit()
    finally:
        con.close()
    after = db.stat()
    if after.st_mtime_ns == before.st_mtime_ns and after.st_size == before.st_size:
        os.utime(db, ns=(after.st_atime_ns, after.st_mtime_ns + 2_000_000))
    third = dispatcher._cards(db)
    assert len(logged) > first_sql
    fresh = {row["id"]: row for row in third}
    assert fresh["t_run"]["run_status"] == "completed"
    assert fresh["t_run"]["run_outcome"] == "fresh"

    # Кэш `_token_stats` по mtime `state.db` и минутной корзине
    profile_db = project.profile_dir("demo") / "state.db"
    profile_db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(profile_db)
    try:
        con.executescript(SESSIONS_SCHEMA)
        con.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
                    ("s1", str(root), None, NOW - 100, 1500, 300, 200, 100, "test-model"))
        con.commit()
    finally:
        con.close()
    dispatcher.clear_cache()
    logged.clear()
    stats1 = dispatcher._token_stats("demo", root, NOW)
    assert stats1["input"] == 1500
    sessions_sql = len([item for item in logged if "sessions" in item[0]])
    assert sessions_sql > 0
    stats2 = dispatcher._token_stats("demo", root, NOW)
    assert stats2 == stats1
    assert len([item for item in logged if "sessions" in item[0]]) == sessions_sql
    dispatcher._token_stats("demo", root, NOW + 60)
    assert len([item for item in logged if "sessions" in item[0]]) > sessions_sql
    con = sqlite3.connect(profile_db)
    try:
        con.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
                    ("s2", str(root), None, NOW + 50, 50, 10, 0, 0, "test-model"))
        con.commit()
    finally:
        con.close()
    sessions_before = len([item for item in logged if "sessions" in item[0]])
    stats4 = dispatcher._token_stats("demo", root, NOW + 60)
    assert len([item for item in logged if "sessions" in item[0]]) > sessions_before
    assert stats4["input"] == 1550

    # Холодный замер: 200 терминальных карточек по 10 прогонов и 2 активных
    bench_root = tmp_path / "bench-project"
    bench_root.mkdir()
    (bench_root / "pipeline.json").write_text(
        json.dumps({"project": "bench", "board": "benchboard"}, ensure_ascii=False),
        encoding="utf-8")
    bench_db = project.board_db(bench_root, "benchboard")
    bench_db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(bench_db)
    try:
        con.executescript(FULL_TASKS_SCHEMA)
        for index in range(200):
            card_id = f"t_term_{index}"
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key, created_at,"
                " started_at, last_heartbeat_at, max_runtime_seconds, last_failure_error,"
                " block_kind, consecutive_failures, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_id, "done", "demo", "", int(NOW) - 1000, None, None,
                 3600, "", "", 0, ""))
            for run_index in range(10):
                con.execute(
                    "INSERT INTO task_runs (task_id, status, outcome, error, summary,"
                    " started_at, ended_at) VALUES (?,?,?,?,?,?,?)",
                    (card_id, "completed", "done", "", "старый", int(NOW) - 900,
                     int(NOW) - 800 + run_index))
        for card_id in ("t_active_1", "t_active_2"):
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key, created_at,"
                " started_at, last_heartbeat_at, max_runtime_seconds, last_failure_error,"
                " block_kind, consecutive_failures, result) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (card_id, card_id, "running", "demo", "", int(NOW) - 100, int(NOW) - 50,
                 None, 3600, "", "", 0, ""))
        con.commit()
    finally:
        con.close()
    bench_rows = [{"id": "bench", "name": "Стенд", "root": str(bench_root)}]
    times: list[float] = []
    for _ in range(3):
        dispatcher.clear_cache()
        started = time.perf_counter()
        payload = dispatcher.build(bench_rows, now=NOW)
        times.append((time.perf_counter() - started) * 1000.0)
        assert len(payload["processes"]) == 2
    print("T3 cold dispatcher.build ms:", [round(item, 2) for item in times])
    assert min(times) < 300.0, f"холодный диспетчер медленный: {times}"


def test_projects_stale_cache_answers_immediately_and_refreshes_once(server, monkeypatch):
    """T4: `/api/projects` отдаёт старый кэш сразу, свежий собирает один поток."""
    url, state = server["url"], server["state"]
    # Фоновая пересборка сводки поднимает движок (`gate.py --plans`): процесс на
    # секунды, а на медленной машине — дольше десяти. Предмет T4 — механика
    # stale-while-revalidate, а не скорость движка, поэтому строки планов пустые:
    # ожидания ниже перестают зависеть от часов машины.
    monkeypatch.setattr(ui_server.panel_pause, "plans", lambda root: [])
    old_payload = {"ok": True, "default": state.id, "preview": False,
                   "projects": [{"id": "stale"}]}
    state.projects_cache = (time.monotonic() - 1000.0, old_payload)
    started = threading.Event()
    release = threading.Event()
    calls = {"n": 0}
    original_summary = ui_server.Handler._project_summary

    def slow_summary(self, row):
        calls["n"] += 1
        started.set()
        release.wait(30.0)
        return original_summary(self, row)

    monkeypatch.setattr(ui_server.Handler, "_project_summary", slow_summary)
    t0 = time.monotonic()
    code, _, body = raw_get(url + "/api/projects")
    elapsed = time.monotonic() - t0
    assert code == 200
    assert elapsed < 2.0, f"старый ответ ждал пересборку: {elapsed:.2f} с"
    assert json.loads(body.decode("utf-8"))["projects"] == [{"id": "stale"}]
    assert started.wait(10.0), "фоновый поток обновления не начался"
    t0 = time.monotonic()
    code, _, body = raw_get(url + "/api/projects")
    elapsed = time.monotonic() - t0
    assert code == 200
    assert elapsed < 2.0
    assert json.loads(body.decode("utf-8"))["projects"] == [{"id": "stale"}]
    assert calls["n"] == 1, "второй поток обновления не должен подниматься"
    release.set()

    deadline = time.monotonic() + 10.0
    fresh = None
    while time.monotonic() < deadline:
        cached = state.projects_cache
        if cached is not None and not state.projects_refreshing:
            rows = cached[1].get("projects") or []
            if rows and rows[0].get("id") != "stale":
                fresh = cached[1]
                break
        time.sleep(0.02)
    assert fresh is not None, "свежий payload не появился в кэше"
    code, _, body = raw_get(url + "/api/projects")
    data = json.loads(body.decode("utf-8"))
    assert code == 200
    assert data["ok"] is True and "default" in data and "preview" in data
    assert data["projects"] and data["projects"][0]["id"] != "stale"

    # Доска изменилась после сборки: свежая занятость слотов считается сразу (дешёвый
    # SQL), а полная сборка (`_project_summary`) в запрос не входит — она в фоне.
    board_payload = {"ok": True, "default": state.id, "preview": False,
                     "projects": [{"id": state.id, "name": state.id, "installed": True,
                                   "capacity": {"occupied": 999, "limit": 0}}]}
    state.projects_cache = (time.monotonic() - 1000.0, board_payload, (("old", 0, 0),))
    hold = threading.Event()
    started2 = threading.Event()

    def hold_summary(self, row):
        started2.set()
        hold.wait(30.0)
        return original_summary(self, row)

    monkeypatch.setattr(ui_server.Handler, "_project_summary", hold_summary)
    t0 = time.monotonic()
    code, _, body = raw_get(url + "/api/projects")
    elapsed = time.monotonic() - t0
    assert code == 200
    assert elapsed < 2.0, f"изменившаяся доска ждала полную сборку: {elapsed:.2f} с"
    data = json.loads(body.decode("utf-8"))
    assert data["projects"][0]["capacity"] != {"occupied": 999, "limit": 0}
    assert state.projects_cache[2] != (("old", 0, 0),)
    assert started2.wait(10.0), "фоновый поток обновления не начался"
    hold.set()
    deadline = time.monotonic() + 10.0
    while state.projects_refreshing and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not state.projects_refreshing

    # Ветка ошибки: старый ответ остаётся, причина — в журнале состояния
    def boom_summary(self, row):
        raise RuntimeError("сбой сводки")

    monkeypatch.setattr(ui_server.Handler, "_project_summary", boom_summary)
    state.projects_cache = (time.monotonic() - 1000.0, old_payload)
    t0 = time.monotonic()
    code, _, body = raw_get(url + "/api/projects")
    elapsed = time.monotonic() - t0
    assert code == 200
    assert elapsed < 2.0
    assert json.loads(body.decode("utf-8"))["projects"] == [{"id": "stale"}]
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if not state.projects_refreshing and any("сводка проектов" in line
                                                for line in state.tail()):
            break
        time.sleep(0.02)
    assert not state.projects_refreshing
    assert any("сводка проектов" in line for line in state.tail())
    assert state.projects_cache[1]["projects"] == [{"id": "stale"}]


def test_gzip_for_index_and_snapshot_roundtrips(server, monkeypatch):
    """T5: gzip и ETag для `/` и `/api/snapshot`, мелкий JSON не сжимается."""
    url = server["url"]
    monkeypatch.setattr(ui_server, "METRICS_SLOW_MS", 10_000)

    code, heads, html = raw_get(url + "/")
    assert code == 200
    etag = heads["etag"]
    assert etag.startswith('"') and etag.endswith('"')
    assert heads["cache-control"] == "no-cache"
    assert "Accept-Encoding" in heads.get("vary", "")
    assert "content-encoding" not in heads
    assert "Конвейер шагов".encode("utf-8") in html

    code, heads, packed = raw_get(url + "/", {"Accept-Encoding": "gzip"})
    assert code == 200
    assert heads.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in heads.get("vary", "")
    assert len(packed) < len(html)
    assert gzip.decompress(packed) == html
    assert heads["etag"] == etag

    code, heads, body = raw_get(url + "/", {"If-None-Match": etag})
    assert code == 304
    assert body == b""
    assert heads["etag"] == etag

    snapshot_url = url + "/api/snapshot?plan=1"
    raw_get(snapshot_url)
    code, heads, plain = raw_get(snapshot_url)
    assert code == 200
    tag = heads["etag"]
    code, heads, packed = raw_get(snapshot_url, {"Accept-Encoding": "gzip"})
    assert code == 200
    assert heads.get("content-encoding") == "gzip"
    assert "Accept-Encoding" in heads.get("vary", "")
    assert len(packed) < len(plain)
    assert gzip.decompress(packed) == plain
    assert heads["etag"] == tag

    code, heads, small = raw_get(url + "/api/health", {"Accept-Encoding": "gzip"})
    assert code == 200
    assert "content-encoding" not in heads
    assert len(small) < 1024
    health = json.loads(small.decode("utf-8"))
    assert "version" in health and "ui_sha" in health


def test_ui_sha_not_reread_when_mtime_unchanged(tmp_path: Path, monkeypatch):
    """T6: `ui_sha` кэшируется по (путь, mtime_ns, size) и не перечитывает файл."""
    path = tmp_path / "index.html"
    path.write_bytes(b"page-v1")
    monkeypatch.setattr(ui_server, "UI_FILE", path)
    st = path.stat()
    first = ui_server.ui_sha()
    assert len(first) == 12
    assert first == hashlib.sha256(b"page-v1").hexdigest()[:12]

    path.write_bytes(b"page-v2")
    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert path.stat().st_mtime_ns == st.st_mtime_ns
    assert ui_server.ui_sha() == first

    os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000))
    second = ui_server.ui_sha()
    assert second == hashlib.sha256(b"page-v2").hexdigest()[:12]
    assert second != first
    assert ui_server.ui_sha() == second
