# -*- coding: utf-8 -*-
"""Источник `worker` сканера: молчащий воркер при живом heartbeat (план 23, S5).

Воркер держит heartbeat, но не зовёт модель и не завершает инструментов: борда
считает карточку живой, а работа стоит. Источник читает хвост журнала профиля
(`profiles/<профиль>/logs/agent.log`) и поднимает `silent_worker`, только если
heartbeat моложе трёх минут, а последнее событие воркера старше десяти.

Шесть случаев постановки: тишина 11 мин при живом heartbeat → симптом; тишина
11 мин при мёртвом heartbeat → `card_stuck`, а не новый вид; тишина 5 мин →
симптома нет; журнала нет → `worker=skipped` и скан возвращает результат; правило
сессии Д3 (legacy-`session_id`, чужая метка, строка без тега); карточка без
единого события в хвосте — тишина не измерена и симптома нет.
"""
from __future__ import annotations

import datetime as dt
import os
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE, make_project  # noqa: F401 - `make_project` через себя

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import keeper_scan  # noqa: E402

#: Фиксированный момент скана: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

MINUTE = 60
HOUR = 3600

#: Схема «живой» борды с колонками, которых нет в стендах соседей.
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, created_at INTEGER,
                    started_at INTEGER, last_heartbeat_at INTEGER, assignee TEXT,
                    worker_pid INTEGER, session_id TEXT);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
"""


# ───────────────────────────── стенд ─────────────────────────────

class FakeRun:
    """Подмена `run`: внешних команд нет, любой вызов — пустой успех."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def isolate_env(monkeypatch, board: Path) -> None:
    """Снять окружение конвейера целиком и оставить борду стенда."""
    for name in sorted(os.environ):
        if name.startswith("PIPELINE_"):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(board))


def hermes_home() -> Path:
    """Дом Hermes из окружения: его ставит автофикстура `isolated_hermes_home`."""
    return Path(os.environ["HERMES_HOME"])


def make_board(db: Path, cards: list[dict]) -> Path:
    """Поддельная борда с колонками `assignee`/`worker_pid`/`session_id`."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(BOARD_SCHEMA)
        for card in cards:
            row = {
                "id": card["id"],
                "title": card.get("title", "идущая карточка"),
                "status": card.get("status", "running"),
                "created_at": card.get("created_at", int(NOW)),
                "started_at": card.get("started_at", 0),
                "last_heartbeat_at": card.get("last_heartbeat_at", 0),
                "assignee": card.get("assignee", "worker"),
                "worker_pid": card.get("worker_pid", 4242),
                "session_id": card.get("session_id"),
            }
            con.execute("INSERT INTO tasks (" + ", ".join(row) + ") VALUES ("
                        + ", ".join("?" * len(row)) + ")", tuple(row.values()))
        con.commit()
    finally:
        con.close()
    return db


def log_line(minutes_ago: float, text: str, *, session: str | None = None) -> str:
    """Строка журнала профиля в формате F5: тег `[local-…]` между уровнем и логгером."""
    moment = dt.datetime.fromtimestamp(NOW - minutes_ago * MINUTE)
    tag = f" [{session}]" if session else ""
    return (f"{moment:%Y-%m-%d %H:%M:%S},{moment.microsecond // 1000:03d}"
            f" INFO{tag} {text}")


def api_call(minutes_ago: float, *, session: str | None = None, n: int = 1) -> str:
    """Строка вызова модели воркером."""
    return log_line(minutes_ago,
                    f"agent.conversation_loop: API call #{n}: model=test provider=test",
                    session=session)


def tool_done(minutes_ago: float, *, session: str | None = None) -> str:
    """Строка завершённого инструмента воркером."""
    return log_line(minutes_ago,
                    "agent.tool_executor: tool terminal completed (1.24s, 2285 chars)",
                    session=session)


def write_profile_log(profile: str, lines: list[str]) -> Path:
    """Журнал профиля в доме стенда: `profiles/<профиль>/logs/agent.log`."""
    logs = hermes_home() / "profiles" / profile / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "agent.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def scan_stand(tmp_path: Path, monkeypatch, cards: list[dict]) -> dict:
    """Собрать стенд и просканировать его настоящим `Config` и сканером."""
    board = make_board(tmp_path / "board.db", cards)
    isolate_env(monkeypatch, board)
    project = make_project(tmp_path / "proj")
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, now=NOW, run=FakeRun(),
                            probe=lambda host, port: False, hermes="hermes")


def of_kind(result: dict, kind: str) -> list[dict]:
    return [item for item in result["symptoms"] if item["kind"] == kind]


def source_line(result: dict, name: str = "worker") -> dict:
    return next(item for item in result["sources"] if item["name"] == name)


def running_card(**overrides) -> dict:
    """Идущая карточка с живым heartbeat по умолчанию."""
    card = {"id": "t_silent", "title": "идущий шаг", "status": "running",
            "created_at": int(NOW - HOUR), "started_at": int(NOW - HOUR),
            "last_heartbeat_at": int(NOW - MINUTE), "assignee": "prompter",
            "worker_pid": 4242, "session_id": "local-aaa"}
    card.update(overrides)
    return card


# ───────────────────────────── кейсы гейта 1 ─────────────────────────────

def test_silence_11_minutes_with_live_heartbeat_gives_silent_worker(tmp_path, monkeypatch) -> None:
    """Кейс 1: heartbeat моложе 3 мин, событие 11 мин назад → ровно один `silent_worker`."""
    write_profile_log("prompter", [api_call(11, session="local-aaa")])
    result = scan_stand(tmp_path, monkeypatch, [running_card()])
    found = of_kind(result, "silent_worker")
    assert len(found) == 1
    item = found[0]
    assert item["severity"] == "high"
    assert item["healable"] is False
    assert item["address"] == "t_silent"
    assert "11" in item["evidence"]
    assert "мин" in item["evidence"]
    assert "prompter" in item["evidence"]
    assert "4242" in item["evidence"]


def test_dead_heartbeat_stays_card_stuck(tmp_path, monkeypatch) -> None:
    """Кейс 2: heartbeat 13 часов назад → `card_stuck` есть, `silent_worker` нет."""
    write_profile_log("prompter", [api_call(11, session="local-aaa")])
    card = running_card(created_at=int(NOW - 13 * HOUR),
                        started_at=int(NOW - 13 * HOUR),
                        last_heartbeat_at=int(NOW - 13 * HOUR))
    result = scan_stand(tmp_path, monkeypatch, [card])
    assert of_kind(result, "silent_worker") == []
    assert len(of_kind(result, "card_stuck")) == 1


def test_silence_5_minutes_gives_no_symptom(tmp_path, monkeypatch) -> None:
    """Кейс 3: heartbeat моложе 3 мин, событие 5 мин назад → симптома нет."""
    write_profile_log("prompter", [api_call(5, session="local-aaa")])
    result = scan_stand(tmp_path, monkeypatch, [running_card()])
    assert of_kind(result, "silent_worker") == []
    assert source_line(result)["status"] == "ok"


def test_missing_profile_log_is_skipped_and_scan_survives(tmp_path, monkeypatch) -> None:
    """Кейс 4: журнала профиля нет → `worker` в `skipped` с причиной, скан жив."""
    result = scan_stand(tmp_path, monkeypatch, [running_card()])
    line = source_line(result)
    assert line["status"] == "skipped"
    assert "agent.log" in line["detail"]
    assert isinstance(result["symptoms"], list)


def test_session_filter_rule_covers_legacy_foreign_and_untagged(tmp_path, monkeypatch) -> None:
    """Кейс 5: правило сессии Д3 — три карточки на одном стенде."""
    # а) legacy-`session_id` — сессия неизвестна: строка чужого тега 5 мин назад
    #    считается, симптома нет; чтение «известна = непусто» дало бы 20 мин и симптом.
    write_profile_log("prof_a", [api_call(5, session="local-other", n=2),
                                 api_call(20)])
    # б) известная сессия: чужая метка 1 мин назад карточку живой не держит.
    write_profile_log("prof_b", [api_call(12, session="local-bbb"),
                                 api_call(1, session="local-foreign", n=2)])
    # в) известная сессия: строка без тега считается всегда.
    write_profile_log("prof_c", [api_call(30, session="local-ccc"),
                                 tool_done(3)])
    cards = [
        running_card(id="t_legacy", assignee="prof_a", session_id="20261112_195120_04c82c"),
        running_card(id="t_foreign", assignee="prof_b", session_id="local-bbb"),
        running_card(id="t_untagged", assignee="prof_c", session_id="local-ccc"),
    ]
    result = scan_stand(tmp_path, monkeypatch, cards)
    silent = {item["address"]: item for item in of_kind(result, "silent_worker")}
    assert "t_legacy" not in silent
    assert "t_untagged" not in silent
    assert "t_foreign" in silent
    assert "12 мин" in silent["t_foreign"]["evidence"]
    assert "1 мин" not in silent["t_foreign"]["evidence"]


def test_card_without_events_is_counted_not_flagged(tmp_path, monkeypatch) -> None:
    """Кейс 6: в хвосте только чужая сессия → симптома нет, «без событий 1» в detail."""
    write_profile_log("prompter", [api_call(30, session="local-other"),
                                   api_call(40, session="local-other", n=2)])
    result = scan_stand(tmp_path, monkeypatch, [running_card(session_id="local-ddd")])
    assert of_kind(result, "silent_worker") == []
    line = source_line(result)
    assert line["status"] == "ok"
    assert "без событий 1" in line["detail"]
