# -*- coding: utf-8 -*-
"""Снятие зависшей попытки смотрителем: предохранители, отчёт и политика (план 20, S2).

Шаг делает необратимое действие безопасным и наблюдаемым: `reclaim` идёт только при
явном `watchdog.reclaim_stalled: enforce`, только по перепроверенному по борде возрасту
попытки, а строка отчёта несёт id карточки, возраст, код возврата и хвост вывода.

Стенд свой: поддельная борда в `tmp_path` со схемой живой базы (`tasks` с
`idempotency_key`, `task_runs` с `id`/`started_at`/`ended_at`), фиксированное `NOW` и
`PIPELINE_KANBAN_DB` на борду стенда **до** `config.load`. Модули тестов движка друг
друга не импортируют: помощники заведены здесь же.
"""
from __future__ import annotations

import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE, make_project  # noqa: F401 - `make_project` через себя

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

HOUR = 3600

#: Схема «живой» борды: у попытки есть `id` (порядок попыток) и свои метки времени;
#: у карточки — ключ идемпотентности, из которого выводится роль.
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, created_at INTEGER,
                    started_at INTEGER, last_heartbeat_at INTEGER, idempotency_key TEXT);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT,
                        started_at INTEGER, ended_at INTEGER, last_heartbeat_at INTEGER);
"""

#: Ключ карточки шага: роль `step` с лимитом 3 ч и надбавкой 15 мин из шаблона.
STEP_KEY = "planloop:20:S1:step"

#: Окружение конвейера, которое стенд обязан снять: прогон идёт внутри процесса стража
#: и наследует его переменные, а тест не имеет права читать живую борду.
ENV_PREFIX = "PIPELINE_"


# ───────────────────────────── стенд ─────────────────────────────

class FakeRun:
    """Подмена `run`: команды запоминаются, код возврата — по подстроке команды."""

    def __init__(self, codes: dict | None = None, out: str = "", err: str = "") -> None:
        self.codes = dict(codes or {})
        self.out = out
        self.err = err
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        code = 0
        for marker, value in self.codes.items():
            if marker in cmd:
                code = value
        return SimpleNamespace(returncode=code, stdout=self.out, stderr=self.err)

    def commands(self, marker: str) -> list[list[str]]:
        """Запущенные команды, в которых встречается подстрока (git — не в счёт)."""
        return [cmd for cmd in self.calls if marker in cmd and "rev-parse" not in cmd]


def isolate_env(monkeypatch, board: Path) -> None:
    """Снять все `PIPELINE_*` и оставить только борду стенда."""
    for name in sorted(os.environ):
        if name.startswith(ENV_PREFIX):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(board))


def make_board(db: Path, cards: list[dict], runs: list[dict] | None = None) -> Path:
    """Записать поддельную борду: карточки и попытки."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(BOARD_SCHEMA)
        for card in cards:
            row: dict = {"id": card["id"], "title": card.get("title", "карточка"),
                         "status": card.get("status", "running"),
                         "created_at": card.get("created_at", int(NOW - 6 * HOUR)),
                         "started_at": card.get("started_at", 0),
                         "last_heartbeat_at": card.get("last_heartbeat_at", 0),
                         "idempotency_key": card.get("key", STEP_KEY)}
            con.execute("INSERT INTO tasks (" + ", ".join(row) + ") VALUES ("
                        + ", ".join("?" * len(row)) + ")", tuple(row.values()))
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


def zombie_board(db: Path, *, age_hours: float = 5.0, card_status: str = "running",
                 ended: int | None = None, with_runs: bool = True) -> Path:
    """Борда «карточка шага с одной попыткой»: незавершённая, завершённая или без строк."""
    card = {"id": "t_zombie", "title": "Сборка отчёта", "status": card_status,
            "key": STEP_KEY,
            "created_at": int(NOW - (age_hours + 1) * HOUR),
            "started_at": int(NOW - age_hours * HOUR)}
    runs = None
    if with_runs:
        runs = [{"id": 1, "task_id": "t_zombie", "status": "running",
                 "started_at": int(NOW - age_hours * HOUR), "ended_at": ended}]
    return make_board(db, [card], runs)


def stand(root: Path, monkeypatch, *, reclaim: str | None = "enforce",
          board: Path | None = None, max_actions: object = "unset",
          confirm: bool = True) -> Path:
    """Собрать проект-стенд: своя борда, свой `pipeline.json`, свой каталог состояния."""
    root.mkdir(parents=True, exist_ok=True)
    target = board if board is not None else root / "kanban.db"
    isolate_env(monkeypatch, target)
    watchdog = {"heartbeat_fresh_minutes": 30, "card_deadline_hours": 12,
                "ready_stranded_minutes": 30, "run_deadline_grace_minutes": 15}
    if reclaim is not None:
        watchdog["reclaim_stalled"] = reclaim
    overrides: dict = {"watchdog": watchdog}
    if max_actions != "unset":
        overrides["max_actions"] = max_actions
    project = make_project(root / "proj", **overrides)
    if confirm:
        confirm_marker(project)
    return project


def confirm_marker(project: Path) -> Path:
    """Подтверждение владельца: `state/keeper.on` — право чинить."""
    state_dir = config_mod.load(project).state_dir
    path = keeper_heal.marker_path(state_dir, keeper_heal.ON_MARKER)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("подтверждено владельцем\n", encoding="utf-8")
    return path


def symptom(cfg, kind: str, address: str, evidence: str = "признак") -> dict:
    return keeper_scan.make_symptom(cfg, kind, address, evidence)


def run_heal(project: Path, symptoms: list[dict], *, run: FakeRun | None = None,
             probe=None, dry_run=None, now: float = NOW) -> dict:
    cfg = config_mod.load(project)
    return keeper_heal.heal(cfg, symptoms, now=now,
                            run=run if run is not None else FakeRun(),
                            probe=probe if probe is not None else (lambda host, port: True),
                            hermes="hermes", dry_run=dry_run)


def single(result: dict) -> dict:
    assert len(result["results"]) == 1, result["results"]
    return result["results"][0]


def journal_lines(project: Path) -> list[dict]:
    return keeper_heal.read_journal(config_mod.load(project).state_dir)


# ───────────────────────────── T1–T4: одно действие и его предохранители ─────────────────────────────

def test_enforce_reclaims_stalled_attempt_once(tmp_path, monkeypatch) -> None:
    """T1: `enforce` и попытка 5 ч при пределе 3 ч 15 мин — ровно один `reclaim`."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun(out="reclaimed t_zombie")
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie",
                                        "попытка идёт 5 ч при лимите 3 ч")], run=run)
    entry = single(result)
    commands = run.commands("reclaim")
    assert len(commands) == 1
    assert commands[0][:6] == ["hermes", "kanban", "--board", str(cfg.board),
                               "reclaim", "t_zombie"]
    assert "--reason" in commands[0]
    assert "5.0 ч" in commands[0][commands[0].index("--reason") + 1]
    assert entry["status"] == "ok" and entry["action"] == "reclaim_card"
    assert entry["returncode"] == 0
    assert "5.0 ч" in entry["detail"] and "код 0" in entry["detail"]
    assert "reclaimed" in entry["detail"]
    lines = journal_lines(project)
    assert len(lines) == 1 and lines[0]["ran"] is True and lines[0]["result"] == "ok"


def test_dry_run_prints_reclaim_and_does_not_call(tmp_path, monkeypatch) -> None:
    """T2: без `keeper.on` — режим dry-run: команда видна, вызовов ноль."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board, confirm=False)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "planned"
    assert "reclaim" in entry["command"] and "t_zombie" in entry["command"]
    assert run.commands("reclaim") == []
    assert journal_lines(project) == []


def test_fresh_attempt_is_not_reclaimed(tmp_path, monkeypatch) -> None:
    """T3: попытка в пределах предела — отказ `fresh_attempt`, вызовов ноль."""
    board = zombie_board(tmp_path / "kanban.db", age_hours=1.0)
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "fresh_attempt"
    assert "1.0 ч" in entry["detail"]
    assert run.commands("reclaim") == []
    assert journal_lines(project) == []


def test_second_pass_in_the_same_hour_hits_cooldown(tmp_path, monkeypatch) -> None:
    """T4: второй проход в тот же час — `cooldown` и ноль новых вызовов."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    first = FakeRun()
    run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=first)
    assert len(first.commands("reclaim")) == 1
    second = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")],
                      run=second, now=NOW + 600)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "cooldown"
    assert second.commands("reclaim") == []


# ───────────────────────────── T5: ready_stranded — уведомление, не действие ─────────────────────────────

def test_ready_stranded_names_gateway_restart_without_reclaim(tmp_path, monkeypatch) -> None:
    """T5: карточке в `ready` снимать нечего — строка с `hermes gateway restart`."""
    board = make_board(tmp_path / "kanban.db",
                       [{"id": "t_ready", "title": "Ревью шага", "status": "ready",
                         "key": "planloop:20:S1:review",
                         "created_at": int(NOW - 3 * HOUR)}])
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready",
                                        "карточка в ready висит 3.0 ч")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "not_in_whitelist"
    assert "hermes gateway restart" in entry["detail"]
    assert run.commands("reclaim") == []


# ───────────────────────────── T6: ошибка команды не роняет проход ─────────────────────────────

def test_command_error_keeps_rest_of_pass(tmp_path, monkeypatch) -> None:
    """T6: код 2 у `reclaim` — строка `failed` с кодом и хвостом, второй симптом живёт."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun(codes={"reclaim": 2}, err="no such card")
    symptoms = [symptom(cfg, "run_no_heartbeat", "t_zombie"),
                symptom(cfg, "panel_down", "ui", "панель не отвечает")]
    result = run_heal(project, symptoms, run=run)
    broken = next(item for item in result["results"] if item["kind"] == "run_no_heartbeat")
    alive = next(item for item in result["results"] if item["kind"] == "panel_down")
    assert broken["status"] == "failed" and broken["returncode"] == 2
    assert "2" in broken["detail"] and "no such card" in broken["detail"]
    assert alive["status"] == "ok"


# ───────────────────────────── T7: max_actions: 0 выключает починки ─────────────────────────────

def test_max_actions_zero_disables_heals(tmp_path, monkeypatch) -> None:
    """T7: явный ноль — каждый симптом белого списка `refused`/`limit`, вызовов ноль."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board, max_actions=0)
    cfg = config_mod.load(project)
    run = FakeRun()
    symptoms = [symptom(cfg, "run_no_heartbeat", "t_zombie"),
                symptom(cfg, "panel_down", "ui"),
                symptom(cfg, "tick_lock_dead", "tick.lock")]
    result = run_heal(project, symptoms, run=run)
    assert [item["status"] for item in result["results"]] == ["refused"] * 3
    assert {item["reason"] for item in result["results"]} == {"limit"}
    assert run.calls == []


# ───────────────────────────── T8–T9: перепроверка по борде ─────────────────────────────

def test_finished_attempt_gives_nothing_to_reclaim(tmp_path, monkeypatch) -> None:
    """T8: попытка завершена, карточка не `running` — снимать нечего."""
    board = zombie_board(tmp_path / "kanban.db", card_status="ready",
                         age_hours=6.0, ended=int(NOW - 3 * HOUR))
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "nothing_to_reclaim"
    assert run.commands("reclaim") == []


def test_missing_board_is_unreadable_not_a_crash(tmp_path, monkeypatch) -> None:
    """T9: борды нет — `board_unreadable`, вызовов ноль, проход не падает."""
    project = stand(tmp_path, monkeypatch, board=tmp_path / "nope" / "kanban.db")
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "board_unreadable"
    assert run.commands("reclaim") == []


# ───────────────────────────── T10–T11: умолчание и третье состояние ─────────────────────────────

def test_default_policy_only_notifies(tmp_path, monkeypatch) -> None:
    """T10: ключа нет (умолчание `warn`) — `reclaim_disabled`, команда в `detail`."""
    board = zombie_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board, reclaim=None)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "reclaim_disabled"
    assert "reclaim" in entry["detail"] and "t_zombie" in entry["detail"]
    assert run.commands("reclaim") == []


def test_card_without_run_rows_uses_card_start(tmp_path, monkeypatch) -> None:
    """T11: строк попыток нет, карточка `running` 5 ч — возраст от старта карточки."""
    board = zombie_board(tmp_path / "kanban.db", with_runs=False)
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "run_no_heartbeat", "t_zombie")], run=run)
    entry = single(result)
    assert entry["status"] == "ok" and entry["returncode"] == 0
    assert "5.0 ч" in entry["detail"]
    assert len(run.commands("reclaim")) == 1
