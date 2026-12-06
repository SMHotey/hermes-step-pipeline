# -*- coding: utf-8 -*-
"""Тесты сканера: зависшая попытка и готовая карточка без воркера (план 20, S1).

Два новых вида простоя считаются по своей основе возраста, а не по «последнему
событию» карточки: возраст попытки — от `task_runs.started_at`, возраст `ready` —
от последнего события. Поэтому `claim_extended` и `heartbeat` диспетчера зависшую
попытку не прячут, и это проверяется отдельным тестом (T3).

Стенд свой: проект с копией движка, поддельная борда в `tmp_path` со схемой живой
базы (`task_runs.id`, `tasks.idempotency_key`). Время — фиксированное `NOW`, а не
текущие часы: иначе тест флакует на границе суток. Окружение конвейера (`PIPELINE_*`)
стенд снимает целиком: прогон объявлен в плане и идёт из процесса стража, поэтому
живой `tick.lock` и чужой `pipeline.json` в тест попадать не должны.
"""
from __future__ import annotations

import json
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE, make_project  # noqa: F401 - `make_project` через себя

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import gate  # noqa: E402 - эталон карты «вид → роль»
import keeper_heal  # noqa: E402 - паритет `healable` и `ACTIONS`
import keeper_scan  # noqa: E402

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

HOUR = 3600
MINUTE = 60

#: Схема «живой» борды: у попытки есть `id` (порядок попыток) и её собственные
#: `started_at`/`ended_at`; у карточки — ключ идемпотентности, из которого берётся роль.
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, created_at INTEGER,
                    started_at INTEGER, last_heartbeat_at INTEGER, idempotency_key TEXT);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT,
                        started_at INTEGER, ended_at INTEGER, last_heartbeat_at INTEGER);
"""


# ───────────────────────────── стенд ─────────────────────────────

class FakeRun:
    """Подмена `run`: внешних команд нет, любой вызов — пустой успех."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


#: Префикс переменных, которыми страж задаёт окружение прогона шага. Прогон идёт ВНУТРИ
#: процесса стража и наследует их, поэтому стенд обязан снять их все: иначе тот же тест
#: читает живой `tick.lock` и чужой `pipeline.json` и в тике идёт не тем путём, что руками.
ENV_PREFIX = "PIPELINE_"


def isolate_env(monkeypatch, board: Path | None = None) -> None:
    """Снять окружение конвейера целиком и оставить только борду стенда.

    Перечень, а не список ключей: новый `PIPELINE_*` в движке не должен протекать в стенд
    молча — именно так живое состояние стража попало в прогон (tick.lock, чужой конфиг).
    """
    for name in sorted(os.environ):
        if name.startswith(ENV_PREFIX):
            monkeypatch.delenv(name, raising=False)
    if board is not None:
        monkeypatch.setenv("PIPELINE_KANBAN_DB", str(board))


def make_board(db: Path, cards: list[dict], events: list[dict] | None = None,
               runs: list[dict] | None = None) -> Path:
    """Записать поддельную борду: карточки, события и попытки."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(BOARD_SCHEMA)
        for card in cards:
            row = {"id": card["id"], "title": card.get("title", "карточка"),
                   "status": card.get("status", "todo"),
                   "created_at": card.get("created_at", int(NOW)),
                   "started_at": card.get("started_at", 0),
                   "last_heartbeat_at": card.get("last_heartbeat_at", 0),
                   "idempotency_key": card.get("key", "")}
            con.execute("INSERT INTO tasks (" + ", ".join(row) + ") VALUES ("
                        + ", ".join("?" * len(row)) + ")", tuple(row.values()))
        for event in events or []:
            con.execute("INSERT INTO task_events (task_id, run_id, kind, payload, created_at)"
                        " VALUES (?,?,?,?,?)",
                        (event["task_id"], event.get("run_id", "r1"),
                         event.get("kind", "heartbeat"), "", event["created_at"]))
        for run in runs or []:
            con.execute("INSERT INTO task_runs (id, task_id, status, started_at, ended_at,"
                        " last_heartbeat_at) VALUES (?,?,?,?,?,?)",
                        (run.get("id"), run["task_id"], run.get("status", "running"),
                         run["started_at"], run.get("ended_at"),
                         run.get("last_heartbeat_at", 0)))
        con.commit()
    finally:
        con.close()
    return db


def scan_stand(stand: Path, monkeypatch, *, cards: list[dict],
               events: list[dict] | None = None, runs: list[dict] | None = None,
               watchdog: dict | None = None, runtimes: dict | None = None) -> dict:
    """Собрать стенд в `stand` и просканировать его настоящим `Config` и сканером."""
    stand.mkdir(parents=True, exist_ok=True)
    board = make_board(stand / "board.db", cards, events, runs)
    isolate_env(monkeypatch, board)
    overrides: dict = {}
    if watchdog is not None:
        overrides["watchdog"] = watchdog
    if runtimes is not None:
        overrides["runtimes"] = runtimes
    project = make_project(stand / "proj", **overrides)
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, now=NOW, run=FakeRun(),
                            probe=lambda host, port: False, hermes="hermes")


def zombie_stand(stand: Path, monkeypatch, *, age_hours: float = 5.0,
                 **kwargs) -> dict:
    """Стенд «карточка шага в running с одной незавершённой попыткой»."""
    cards = [{"id": "t_zombie", "title": "Сборка отчёта", "status": "running",
              "key": "planloop:20:S1:step",
              "created_at": int(NOW - (age_hours + 1) * HOUR),
              "started_at": int(NOW - age_hours * HOUR)}]
    runs = [{"id": 1, "task_id": "t_zombie", "status": "running",
             "started_at": int(NOW - age_hours * HOUR), "ended_at": None}]
    return scan_stand(stand, monkeypatch, cards=cards, runs=runs, **kwargs)


def ready_stand(stand: Path, monkeypatch, *, age_minutes: float,
                **kwargs) -> dict:
    """Стенд «карточка ревью в ready без попыток и событий»."""
    cards = [{"id": "t_ready", "title": "Ревью шага 9 S5", "status": "ready",
              "key": "planloop:20:S1:review",
              "created_at": int(NOW - age_minutes * MINUTE)}]
    return scan_stand(stand, monkeypatch, cards=cards, **kwargs)


def noruns_board(db: Path) -> Path:
    """Борда без таблицы `task_runs`: карточка есть, попыток нет — источник `skipped`."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript("""
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, created_at INTEGER,
                    started_at INTEGER, last_heartbeat_at INTEGER, idempotency_key TEXT);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
""")
        con.execute("INSERT INTO tasks (id, title, status, created_at, started_at,"
                    " last_heartbeat_at, idempotency_key) VALUES (?,?,?,?,?,?,?)",
                    ("t_zombie", "Сборка отчёта", "running", int(NOW - 6 * HOUR),
                     int(NOW - 5 * HOUR), 0, "planloop:20:S1:step"))
        con.commit()
    finally:
        con.close()
    return db


def noruns_stand(stand: Path, monkeypatch) -> dict:
    """Стенд «борда без `task_runs`»: свой проект, своя борда."""
    stand.mkdir(parents=True, exist_ok=True)
    db = noruns_board(stand / "noruns.db")
    isolate_env(monkeypatch, db)
    project = make_project(stand / "proj")
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, now=NOW, run=FakeRun(),
                            probe=lambda host, port: False, hermes="hermes")


def of_kind(result: dict, kind: str) -> list[dict]:
    return [item for item in result["symptoms"] if item["kind"] == kind]


def source_line(result: dict, name: str) -> dict:
    return next(item for item in result["sources"] if item["name"] == name)


# ───────────────────────────── T1–T3: зависшая попытка ─────────────────────────────

def test_run_over_role_limit_is_a_symptom(tmp_path, monkeypatch) -> None:
    """T1: попытка 5 ч при лимите роли 3 ч — `run_no_heartbeat` с id и числами."""
    result = zombie_stand(tmp_path, monkeypatch)
    found = of_kind(result, "run_no_heartbeat")
    assert len(found) == 1
    symptom = found[0]
    assert symptom["severity"] == "high"
    # `healable` — предварительная пометка «у вида известна команда починки» (Д5), поэтому
    # она держится равенством с `keeper_heal.ACTIONS`, а не литералом: план 20 ставит виду
    # `healable: True` (S1), само действие `reclaim_card` заводит S2. Литерал `True` краснеет
    # на любом коммите, где действие ещё не доехало, `False` — наоборот; правило то же, что
    # у `test_actions_cover_every_healable_kind`.
    assert symptom["healable"] is ("run_no_heartbeat" in keeper_heal.ACTIONS)
    assert symptom["address"] == "t_zombie"
    for part in ("роль step", "попытка 1", "5.0 ч", "3.0 ч", "15 мин"):
        assert part in symptom["evidence"], part
    assert symptom["evidence"].startswith("попытка 1")


def test_run_within_role_limit_is_silent(tmp_path, monkeypatch) -> None:
    """T2: попытка 2 ч при лимите 3 ч — ни симптома, источник `ok` с числами."""
    result = zombie_stand(tmp_path, monkeypatch, age_hours=2.0)
    assert of_kind(result, "run_no_heartbeat") == []
    source = source_line(result, "attempts")
    assert source["status"] == "ok"
    assert "зависших 0" in source["detail"]


def test_fresh_claim_extended_does_not_hide_run(tmp_path, monkeypatch) -> None:
    """T3: свежие `claim_extended` и `heartbeat` симптом не снимают и `card_stuck` не дают."""
    cards = [{"id": "t_zombie", "title": "Сборка отчёта", "status": "running",
              "key": "planloop:20:S1:step", "created_at": int(NOW - 6 * HOUR),
              "started_at": int(NOW - 5 * HOUR)}]
    runs = [{"id": 1, "task_id": "t_zombie", "status": "running",
             "started_at": int(NOW - 5 * HOUR), "ended_at": None}]
    events = [{"task_id": "t_zombie", "kind": "claim_extended", "created_at": int(NOW - 60)},
              {"task_id": "t_zombie", "kind": "heartbeat", "created_at": int(NOW - 60)}]
    result = scan_stand(tmp_path, monkeypatch, cards=cards, runs=runs, events=events)
    assert [item["address"] for item in of_kind(result, "run_no_heartbeat")] == ["t_zombie"]
    assert [item for item in of_kind(result, "card_stuck")
            if item["address"] == "t_zombie"] == []


# ───────────────────────────── T4–T6, T14: карточка в ready ─────────────────────────────

def test_ready_card_without_worker_is_a_symptom(tmp_path, monkeypatch) -> None:
    """T4: `ready` 5 ч — `ready_stranded` с возрастом и порогом."""
    result = ready_stand(tmp_path, monkeypatch, age_minutes=5 * 60)
    found = of_kind(result, "ready_stranded")
    assert len(found) == 1
    symptom = found[0]
    assert symptom["severity"] == "high"
    # План 22, S1: вид лечится — `queue_nudge` поднимает карточку штатным диспетчером;
    # прежде здесь стоял отказ (`healable is False`, «снимать нечего»).
    assert symptom["healable"] is True
    assert symptom["address"] == "t_ready"
    assert "5.0 ч" in symptom["evidence"]
    assert "30 мин" in symptom["evidence"]


def test_fresh_ready_card_is_silent(tmp_path, monkeypatch) -> None:
    """T5: `ready` 5 мин — тишина."""
    result = ready_stand(tmp_path, monkeypatch, age_minutes=5)
    assert of_kind(result, "ready_stranded") == []


def test_zero_minutes_switches_ready_kind_off(tmp_path, monkeypatch) -> None:
    """T6: `ready_stranded_minutes: 0` выключает вид и не трогает зависшую попытку."""
    off = ready_stand(tmp_path / "off", monkeypatch, age_minutes=5 * 60,
                      watchdog={"ready_stranded_minutes": 0})
    assert of_kind(off, "ready_stranded") == []
    assert "выключено" in source_line(off, "attempts")["detail"]
    zombie = zombie_stand(tmp_path / "zombie", monkeypatch,
                          watchdog={"ready_stranded_minutes": 0})
    assert len(of_kind(zombie, "run_no_heartbeat")) == 1


def test_ready_age_counts_from_last_event(tmp_path, monkeypatch) -> None:
    """T14: `ready` 6 ч по созданию, но попытка завершилась 10 мин назад — тишина."""
    cards = [{"id": "t_ready", "title": "Ревью шага 9 S5", "status": "ready",
              "key": "planloop:20:S1:review", "created_at": int(NOW - 6 * HOUR)}]
    runs = [{"id": 1, "task_id": "t_ready", "status": "done",
             "started_at": int(NOW - 7 * HOUR), "ended_at": int(NOW - 10 * MINUTE)}]
    result = scan_stand(tmp_path, monkeypatch, cards=cards, runs=runs)
    assert of_kind(result, "ready_stranded") == []


# ───────────────────────────── T7, T9, T13: формула и основа возраста ─────────────────────────────

def test_grace_minutes_are_read_and_zero_is_legal(tmp_path, monkeypatch) -> None:
    """T7: попытка 3 ч 10 мин — при надбавке 15 мин тишина, при 0 — симптом."""
    quiet = zombie_stand(tmp_path / "quiet", monkeypatch, age_hours=3 + 10 / 60)
    assert of_kind(quiet, "run_no_heartbeat") == []          # 190 мин < 195
    loud = zombie_stand(tmp_path / "loud", monkeypatch, age_hours=3 + 10 / 60,
                        watchdog={"run_deadline_grace_minutes": 0})
    assert len(of_kind(loud, "run_no_heartbeat")) == 1       # 190 мин > 180


def test_role_map_matches_gate() -> None:
    """T8: карта «вид карточки → роль» одна и та же у сканера и у стража."""
    assert config_mod.CARD_ROLE_BY_KIND == gate.BUDGET_CARD_ROLES


def test_deadline_formula_lives_in_config(tmp_path, monkeypatch) -> None:
    """T9: формула одна — предел роли плюс надбавка; сканер зовёт её, а не свою копию."""
    assert config_mod.run_deadline_seconds({"step": 10800}, "step", 15) == 10800 + 900
    assert config_mod.run_deadline_seconds({"step": 10800}, "step", 0) == 10800
    assert config_mod.run_deadline_seconds({}, "keeper", 15) == 0
    monkeypatch.setattr(config_mod, "run_deadline_seconds", lambda *args, **kwargs: 0)
    result = zombie_stand(tmp_path, monkeypatch)
    assert of_kind(result, "run_no_heartbeat") == []


def test_resumed_card_counts_from_current_attempt(tmp_path, monkeypatch) -> None:
    """T13: возобновлённая карточка — возраст от текущей попытки, а не от `tasks.started_at`."""
    cards = [{"id": "t_review", "title": "Ревью шага", "status": "running",
              "key": "planloop:20:S1:review", "created_at": int(NOW - 10 * HOUR),
              "started_at": int(NOW - 9 * HOUR)}]
    runs = [{"id": 1, "task_id": "t_review", "status": "crashed",
             "started_at": int(NOW - 9 * HOUR), "ended_at": int(NOW - 8 * HOUR)},
            {"id": 2, "task_id": "t_review", "status": "running",
             "started_at": int(NOW - 1 * HOUR), "ended_at": None}]
    result = scan_stand(tmp_path, monkeypatch, cards=cards, runs=runs)
    assert of_kind(result, "run_no_heartbeat") == []


# ───────────────────────────── T10–T12: пропуски и источник ─────────────────────────────

def test_unknown_role_is_skipped_with_counter(tmp_path, monkeypatch) -> None:
    """T10: чужой ключ карточки — не считаем, но говорим счётчиком в `detail`."""
    cards = [{"id": "t_keeper", "title": "Смотритель", "status": "running",
              "key": "keeper:demo:abc", "created_at": int(NOW - 10 * HOUR),
              "started_at": int(NOW - 9 * HOUR)}]
    runs = [{"id": 1, "task_id": "t_keeper", "status": "running",
             "started_at": int(NOW - 9 * HOUR), "ended_at": None}]
    result = scan_stand(tmp_path, monkeypatch, cards=cards, runs=runs)
    assert of_kind(result, "run_no_heartbeat") == []
    assert "роль не определена 1" in source_line(result, "attempts")["detail"]


def test_source_is_registered_and_visible(tmp_path, monkeypatch) -> None:
    """T11: источник `attempts` стоит сразу после `board` и виден в выводе обоих форматов."""
    names = list(keeper_scan.SOURCE_NAMES)
    assert "attempts" in names
    assert names.index("attempts") == names.index("board") + 1
    result = zombie_stand(tmp_path, monkeypatch)
    assert [item["name"] for item in result["sources"]] == names
    assert "attempts=" in keeper_scan.format_human(result)
    assert json.dumps(result, ensure_ascii=False)  # схема сериализуема


def test_board_without_runs_table_is_skipped(tmp_path, monkeypatch) -> None:
    """T12b: борда без таблицы `task_runs` — `skipped` с причиной, а не `error`."""
    result = noruns_stand(tmp_path, monkeypatch)
    source = source_line(result, "attempts")
    assert source["status"] == "skipped"
    assert "task_runs" in source["detail"]
    assert of_kind(result, "run_no_heartbeat") == []


def test_stand_ignores_caller_pipeline_env(tmp_path, monkeypatch) -> None:
    """T15: прогон под стражем не читает живое окружение конвейера.

    Страж исполняет прогон шага из своего процесса, где заданы `PIPELINE_REPO`,
    `PIPELINE_STATE_DIR`, `PIPELINE_CONFIG`, `PIPELINE_BOARD` и `PIPELINE_PLANS`.
    Стенды, которые строятся не через `scan_stand`, до правки эти переменные не снимали:
    сканер брал живой `tick.lock` и чужой `pipeline.json`, то есть один и тот же прогон
    в тике и в оболочке разработчика шёл по разным файлам. Цена такой разницы — прогон,
    который в тике краснеет или виснет, а руками зелёный.
    """
    live = tmp_path / "live"
    live.mkdir()
    (live / "tick.lock").write_text(json.dumps({"pid": 999999, "at": 0}), encoding="utf-8")
    (live / "pipeline.json").write_text('{"board": "live-board"}', encoding="utf-8")
    for name, value in (("PIPELINE_REPO", live), ("PIPELINE_STATE_DIR", live),
                        ("PIPELINE_CONFIG", live / "pipeline.json"),
                        ("PIPELINE_BOARD", "live-board"), ("PIPELINE_PLANS", "9")):
        monkeypatch.setenv(name, str(value))

    result = noruns_stand(tmp_path / "stand", monkeypatch)
    tick = source_line(result, "tick_lock")
    assert tick["status"] == "skipped", tick
    assert of_kind(result, "tick_lock_dead") == []
    assert "task_runs" in source_line(result, "attempts")["detail"]


def test_missing_and_broken_board_are_not_crashes(tmp_path, monkeypatch) -> None:
    """T12: нет борды — `skipped`; битая база — `error`; симптомов нет в обоих случаях."""
    project = make_project(tmp_path / "proj")
    missing = tmp_path / "proj" / "no-board.db"
    isolate_env(monkeypatch, missing)
    cfg = config_mod.load(project)
    result = keeper_scan.scan(cfg, now=NOW, run=FakeRun(),
                              probe=lambda host, port: False, hermes="hermes")
    assert source_line(result, "attempts")["status"] == "skipped"
    assert of_kind(result, "run_no_heartbeat") == []
    assert of_kind(result, "ready_stranded") == []

    broken = tmp_path / "broken.db"
    broken.write_bytes(b"")
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(broken))
    cfg = config_mod.load(project)
    result = keeper_scan.scan(cfg, now=NOW, run=FakeRun(),
                              probe=lambda host, port: False, hermes="hermes")
    assert source_line(result, "attempts")["status"] == "error"
    assert of_kind(result, "run_no_heartbeat") == []
