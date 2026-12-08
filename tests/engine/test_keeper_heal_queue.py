# -*- coding: utf-8 -*-
"""Смотритель лечит застрявшую очередь и протухший инцидентный стоп (план 22, S1).

Два новых действия белого списка:

* `queue_nudge` — поднять штатным диспетчером карточку, которая висит в `ready` без
  claim и без воркера. Перед действием борда перепроверяется, после — перечитывается:
  «код 0, но диспетчер карточку не взял» это `failed`, а не успех;
* `stop_clear` — снять протухший **инцидентный** стоп-флаг. Условие — последняя строка
  «Решение:» адресного `--status`: «стоп-причина снята» значит причина ушла,
  «инцидент ждёт устранения» — `reason_alive`; владельческий стоп (`kind: owner` либо
  `source: owner` без `kind`) не снимается никогда — `owner_stop`.

Стенд свой: поддельная борда в `tmp_path` со схемой живой базы (в `tasks` есть
`claim_lock`/`claim_expires`/`worker_pid` — без них перепроверка честно откажет
`board_unreadable`), фиксированное `NOW` и `PIPELINE_KANBAN_DB` на борду стенда **до**
`config.load`. Модули тестов движка друг друга не импортируют: помощники заведены здесь же.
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
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402
import registry  # noqa: E402

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

HOUR = 3600

#: Схема «живой» борды: у карточки есть claim и воркер — по ним решается, взяли ли её.
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, created_at INTEGER,
                    started_at INTEGER, last_heartbeat_at INTEGER, idempotency_key TEXT,
                    claim_lock TEXT, claim_expires INTEGER, worker_pid INTEGER);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT,
                        started_at INTEGER, ended_at INTEGER, last_heartbeat_at INTEGER);
"""

#: Ключ карточки ревью: роль `review` с лимитом 1 ч и надбавкой 15 мин из шаблона.
REVIEW_KEY = "planloop:22:S1:review"

#: Окружение конвейера, которое стенд обязан снять: прогон идёт внутри процесса стража
#: и наследует его переменные, а тест не имеет права читать живую борду.
ENV_PREFIX = "PIPELINE_"

#: Вывод `gate.py --plan 9 --status` целиком, как он печатается на живой машине 06.12.2026:
#: строка «СТОП-ФЛАГ» идёт из того самого файла, который действие удаляет, поэтому
#: условием быть не может; условие — последняя строка «Решение:».
STATUS_GONE = """План 9: «Смотритель чинит сам» · шаг S3 · журнал: 3 закрыто, 1 открыт
Тик: не идёт · карточек шага: нет
СТОП-ФЛАГ: сбой движка: TimeoutExpired: gate.py --run не ответил (с 06.12.2026 03:53)
Решение: idle — стоп-причина снята (было: сбой движка: TimeoutExpired: …); дальше — idle
"""

#: Тот же вывод, но причина жива: карточка шага держит инцидент.
STATUS_ALIVE = """План 21: «Чужой репозиторий» · шаг S6 · журнал: 5 закрыто, 1 открыт
Тик: не идёт · карточек шага: 1
СТОП-ФЛАГ: карточка шага t_f5c28245 в статусе blocked (с 06.12.2026 08:53)
Решение: idle — инцидент ждёт устранения: карточка шага t_f5c28245 в статусе blocked: stale_lock=t_true
"""


# ───────────────────────────── стенд ─────────────────────────────

class FakeRun:
    """Подмена `run`: команды запоминаются, код — по подстроке, колбэк — до возврата.

    `on_call` получает команду перед возвратом результата: им тест изображает работу
    диспетчера (борда меняется внутри вызова `dispatch`) либо её отсутствие.
    """

    def __init__(self, codes: dict | None = None, out: str = "", err: str = "",
                 on_call=None) -> None:
        self.codes = dict(codes or {})
        self.out = out
        self.err = err
        self.on_call = on_call
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        code = 0
        for marker, value in self.codes.items():
            if marker in cmd:
                code = value
        if self.on_call is not None:
            self.on_call(cmd)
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


def make_board(db: Path, cards: list[dict]) -> Path:
    """Записать поддельную борду: карточки с claim и воркером."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(BOARD_SCHEMA)
        for card in cards:
            row: dict = {"id": card["id"], "title": card.get("title", "карточка"),
                         "status": card.get("status", "ready"),
                         "created_at": card.get("created_at", int(NOW - 3 * HOUR)),
                         "started_at": card.get("started_at", 0),
                         "last_heartbeat_at": card.get("last_heartbeat_at", 0),
                         "idempotency_key": card.get("key", REVIEW_KEY),
                         "claim_lock": card.get("claim_lock", ""),
                         "claim_expires": card.get("claim_expires", 0),
                         "worker_pid": card.get("worker_pid", 0)}
            con.execute("INSERT INTO tasks (" + ", ".join(row) + ") VALUES ("
                        + ", ".join("?" * len(row)) + ")", tuple(row.values()))
        con.commit()
    finally:
        con.close()
    return db


def ready_board(db: Path, *, claim_lock: str = "", worker_pid: int = 0,
                age_hours: float = 3.0, status: str = "ready") -> Path:
    """Борда «карточка ревью в ready»: свободна или уже занята диспетчером."""
    card = {"id": "t_ready", "title": "Ревью шага S1", "status": status,
            "key": REVIEW_KEY,
            "created_at": int(NOW - age_hours * HOUR),
            "claim_lock": claim_lock, "worker_pid": worker_pid}
    return make_board(db, [card])


def taken_by_dispatcher(db: Path):
    """Колбэк `dispatch`: диспетчер берёт карточку — claim, воркер, статус `running`."""
    def apply(cmd: list[str]) -> None:
        if "dispatch" not in cmd:
            return
        con = sqlite3.connect(db)
        try:
            con.execute("UPDATE tasks SET status = 'running', claim_lock = 'dispatcher',"
                        " worker_pid = ? WHERE id = 't_ready'", (os.getpid(),))
            con.commit()
        finally:
            con.close()
    return apply


def card_row(db: Path, card_id: str = "t_ready") -> dict:
    """Строка карточки стенда — чтобы проверить эффект действия по борде."""
    con = sqlite3.connect(db)
    try:
        con.row_factory = sqlite3.Row
        row = con.execute("SELECT * FROM tasks WHERE id = ?", (card_id,)).fetchone()
    finally:
        con.close()
    return dict(row) if row is not None else {}


def stand(root: Path, monkeypatch, *, board: Path | None = None,
          confirm: bool = True) -> Path:
    """Собрать проект-стенд: своя борда, свой `pipeline.json`, свой каталог состояния."""
    root.mkdir(parents=True, exist_ok=True)
    target = board if board is not None else root / "kanban.db"
    isolate_env(monkeypatch, target)
    watchdog = {"heartbeat_fresh_minutes": 30, "card_deadline_hours": 12,
                "ready_stranded_minutes": 30, "run_deadline_grace_minutes": 15}
    project = make_project(root / "proj", watchdog=watchdog)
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


def write_stop(project: Path, plan: str, *, kind: str | None = "incident",
               source: str = "gate", code: str = "tick_error") -> Path:
    """Стоп-флаг плана тем же путём, что у движка (`registry.stop_file_for`)."""
    cfg = config_mod.load(project)
    path = registry.stop_file_for(cfg, plan)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"reason": "сбой движка: TimeoutExpired: gate.py --run не ответил",
               "code": code, "source": source, "at": NOW - 3.7 * HOUR}
    if kind is not None:
        payload["kind"] = kind
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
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


def by_kind(result: dict, kind: str) -> dict:
    return next(item for item in result["results"] if item["kind"] == kind)


def journal_lines(project: Path) -> list[dict]:
    return keeper_heal.read_journal(config_mod.load(project).state_dir)


# ───────────────────────────── T1–T2: очередь ─────────────────────────────

def test_ready_card_without_worker_is_nudged_once(tmp_path, monkeypatch) -> None:
    """T1: карточка в `ready` 3 ч без claim — ровно один `dispatch`, строка журнала."""
    board = ready_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun(out="Spawned: 1", on_call=taken_by_dispatcher(board))
    result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready",
                                        "карточка в ready висит 3.0 ч")], run=run)
    entry = single(result)
    commands = run.commands("dispatch")
    assert len(commands) == 1
    assert commands[0][:5] == ["hermes", "kanban", "--board", str(cfg.board), "dispatch"]
    assert entry["status"] == "ok" and entry["action"] == "queue_nudge"
    assert entry["returncode"] == 0
    assert card_row(board)["status"] == "running"
    lines = journal_lines(project)
    assert len(lines) == 1 and lines[0]["ran"] is True and lines[0]["result"] == "ok"
    assert lines[0]["kind"] == "ready_stranded" and lines[0]["action"] == "queue_nudge"


def test_claim_appeared_is_fresh_attempt(tmp_path, monkeypatch) -> None:
    """T2: карточку уже взяли (claim либо живой воркер) — `fresh_attempt`, ноль вызовов."""
    for claim, pid in (("dispatcher", 0), ("", os.getpid())):
        root = tmp_path / ("claim" if claim else "pid")
        board = ready_board(root / "kanban.db", claim_lock=claim, worker_pid=pid)
        project = stand(root, monkeypatch, board=board)
        cfg = config_mod.load(project)
        run = FakeRun()
        result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready")], run=run)
        entry = single(result)
        assert entry["status"] == "refused" and entry["reason"] == "fresh_attempt"
        assert entry["action"] == "" and run.calls == []
        assert journal_lines(project) == []


# ───────────────────────────── T3–T5: стоп-флаг ─────────────────────────────

def test_incident_stop_with_gone_reason_is_cleared(tmp_path, monkeypatch) -> None:
    """T3: инцидентный стоп, а `--status` говорит «стоп-причина снята» — флаг снят."""
    board = ready_board(tmp_path / "kanban.db", status="done")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    stop = write_stop(project, "9")
    run = FakeRun(out=STATUS_GONE)
    result = run_heal(project, [symptom(cfg, "stop_stale", "9",
                                        "стоп-флаг висит 3.7 ч")], run=run)
    entry = single(result)
    calls = run.commands("--status")
    assert len(calls) == 1
    assert calls[0][1].endswith("gate.py")
    assert calls[0][-3:] == ["--plan", "9", "--status"]
    assert entry["status"] == "ok" and entry["action"] == "stop_clear"
    assert not stop.exists()
    lines = journal_lines(project)
    assert len(lines) == 1 and lines[0]["ran"] is True and lines[0]["result"] == "ok"
    assert lines[0]["kind"] == "stop_stale" and lines[0]["action"] == "stop_clear"


def test_incident_stop_with_live_reason_is_kept(tmp_path, monkeypatch) -> None:
    """T4: инцидентный стоп, «инцидент ждёт устранения» — `reason_alive`, флаг на месте."""
    board = ready_board(tmp_path / "kanban.db", status="done")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    stop = write_stop(project, "21")
    run = FakeRun(out=STATUS_ALIVE)
    result = run_heal(project, [symptom(cfg, "stop_stale", "21")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "reason_alive"
    assert stop.exists()
    assert journal_lines(project) == []


def test_owner_stop_is_not_touched(tmp_path, monkeypatch) -> None:
    """T5: владельческий стоп (с `kind` и без него) — `owner_stop`, `--resume`, ноль вызовов."""
    for kind, source, name in (("owner", "owner", "kind"), (None, "owner", "source")):
        root = tmp_path / name
        project = stand(root, monkeypatch, board=ready_board(root / "kanban.db",
                                                            status="done"))
        cfg = config_mod.load(project)
        stop = write_stop(project, "17", kind=kind, source=source)
        run = FakeRun()
        result = run_heal(project, [symptom(cfg, "stop_stale", "17")], run=run)
        entry = single(result)
        assert entry["status"] == "refused" and entry["reason"] == "owner_stop"
        assert "--resume" in entry["detail"]
        assert stop.exists()
        assert run.calls == []
        assert journal_lines(project) == []


# ───────────────────────────── T6: dry-run ─────────────────────────────

def test_dry_run_without_marker_calls_nothing(tmp_path, monkeypatch) -> None:
    """T6: без `keeper.on` оба вида `planned`, команды названы, вызовов и журнала нет."""
    board = ready_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board, confirm=False)
    cfg = config_mod.load(project)
    stop = write_stop(project, "9")
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready"),
                                symptom(cfg, "stop_stale", "9")], run=run)
    queue = by_kind(result, "ready_stranded")
    flags = by_kind(result, "stop_stale")
    assert queue["status"] == "planned" and flags["status"] == "planned"
    assert "dispatch" in queue["command"]
    assert "--status" in flags["command"]
    assert run.calls == []
    assert journal_lines(project) == []
    assert stop.exists()


# ───────────────────────────── T7–T9: отказы после действия ─────────────────────────────

def test_dispatch_that_left_card_ready_is_failed(tmp_path, monkeypatch) -> None:
    """T7: код 0, но борда не изменилась — `failed`, а не мнимый успех."""
    board = ready_board(tmp_path / "kanban.db")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    run = FakeRun(out="Spawned: 0")
    result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready")], run=run)
    entry = single(result)
    assert entry["status"] == "failed" and entry["returncode"] == 0
    assert "не взял" in entry["detail"]
    lines = journal_lines(project)
    assert len(lines) == 1 and lines[0]["result"] == "failed"


def test_unreadable_status_keeps_flag(tmp_path, monkeypatch) -> None:
    """T8: `--status` вернул 3 и пустоту — `status_unreadable`, флаг на месте."""
    board = ready_board(tmp_path / "kanban.db", status="done")
    project = stand(tmp_path, monkeypatch, board=board)
    cfg = config_mod.load(project)
    stop = write_stop(project, "9")
    run = FakeRun(codes={"--status": 3}, out="")
    result = run_heal(project, [symptom(cfg, "stop_stale", "9")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "status_unreadable"
    assert stop.exists()
    assert journal_lines(project) == []


def test_missing_board_is_unreadable(tmp_path, monkeypatch) -> None:
    """T9: борды нет — `board_unreadable`, вызовов ноль, проход не падает."""
    project = stand(tmp_path, monkeypatch, board=tmp_path / "nope" / "kanban.db")
    cfg = config_mod.load(project)
    run = FakeRun()
    result = run_heal(project, [symptom(cfg, "ready_stranded", "t_ready")], run=run)
    entry = single(result)
    assert entry["status"] == "refused" and entry["reason"] == "board_unreadable"
    assert run.calls == []
    assert journal_lines(project) == []


# ───────────────────────────── T10: очередь уже не та ─────────────────────────────

def test_card_not_in_queue_is_nothing_to_reclaim(tmp_path, monkeypatch) -> None:
    """T10: симптом «слепой» — карточка уже не `ready` либо её нет на борде.

    Обе ветви `nothing_to_reclaim` из Д5 постановки (статус сменился между сканом и
    тиком; адреса на борде нет) — отказ без внешней команды: карточку могли взять или
    закрыть, и `dispatch` по такому симптому поднимал бы не то.
    """
    cases = (("blocked", "blocked", "t_ready", "в статусе blocked"),
             ("missing", "ready", "t_gone", "нет на борде"))
    for name, card_status, address, expected in cases:
        root = tmp_path / name
        board = ready_board(root / "kanban.db", status=card_status)
        project = stand(root, monkeypatch, board=board)
        cfg = config_mod.load(project)
        run = FakeRun()
        result = run_heal(project, [symptom(cfg, "ready_stranded", address)], run=run)
        entry = single(result)
        assert entry["status"] == "refused" and entry["reason"] == "nothing_to_reclaim"
        assert entry["action"] == ""
        assert expected in entry["detail"]
        assert run.calls == []
        assert journal_lines(project) == []
