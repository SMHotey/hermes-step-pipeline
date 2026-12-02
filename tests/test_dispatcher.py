# -*- coding: utf-8 -*-
"""Диспетчер задач: профили, процессы, проблемы и токены (0.47.0).

Экран собирается из четырёх источников: `pipeline.json`, база борды, стоп-флаги
планов и `state.db` профиля роли. Тесты проверяют каждый и то, что чужие проекты
того же профиля в счёт не попадают.

Стенд — `install_project` из `tests/helpers.py`: проект с копией движка, планом и
бордой-заглушкой. `LOCALAPPDATA` подменяется на `tmp_path`, иначе токены читались бы
из живого профиля этой машины.
"""
from __future__ import annotations

import json
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import KANBAN_SCHEMA, install_project  # noqa: E402
from step_pipeline import dispatcher  # noqa: E402
from step_pipeline import project  # noqa: E402
from step_pipeline import ui_server  # noqa: E402

NOW = 1_800_000_000.0


def make_board(db: Path, cards: list[dict]) -> None:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
        for card in cards:
            con.execute(
                "INSERT INTO tasks (id, title, status, assignee, idempotency_key,"
                " created_at, result, last_failure_error) VALUES (?,?,?,?,?,?,?,?)",
                (card["id"], card.get("title", ""), card.get("status", "ready"),
                 card.get("assignee", ""), card.get("key", ""), NOW - card.get("age", 60),
                 card.get("result", ""), card.get("error", "")))
        con.commit()
    finally:
        con.close()


def make_profile(profiles_root: Path, name: str, rows: list[dict]) -> Path:
    db = profiles_root / name / "state.db"
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(
            "CREATE TABLE sessions (id TEXT PRIMARY KEY, cwd TEXT, git_repo_root TEXT,"
            " started_at REAL, input_tokens INTEGER, output_tokens INTEGER,"
            " cache_read_tokens INTEGER, cache_write_tokens INTEGER, model TEXT);")
        for i, row in enumerate(rows):
            con.execute("INSERT INTO sessions VALUES (?,?,?,?,?,?,?,?,?)",
                        (f"s{i}", row["cwd"], row.get("git_repo_root"), row.get("at", NOW - 3600),
                         row.get("input", 0), row.get("output", 0),
                         row.get("cache_read", 0), row.get("cache_write", 0),
                         row.get("model", "test-model")))
        con.commit()
    finally:
        con.close()
    return db


@pytest.fixture()
def stand(tmp_path: Path, monkeypatch) -> dict:
    home = tmp_path / "home"
    monkeypatch.setenv("LOCALAPPDATA", str(home))
    root = install_project(tmp_path / "project", board="dispboard")
    db = project.board_db(root, "dispboard")
    monkeypatch.delenv("HERMES_KANBAN_DB", raising=False)
    make_board(db, [
        {"id": "t_run", "title": "шаг S1", "status": "running", "assignee": "demo",
         "key": "planloop:1:S1:step", "age": 120},
        {"id": "t_block", "title": "ревью S1", "status": "blocked", "assignee": "reviewer",
         "key": "planloop:1:S1:review:1", "error": "managed worker lost",
         "age": 600},
    ])
    make_profile(tmp_path / "profiles", "demo", [
        {"cwd": str(root), "input": 1000, "output": 200, "cache_read": 5000},
        {"cwd": str(root), "input": 500, "output": 100, "cache_read": 2500},
        {"cwd": str(tmp_path / "other"), "input": 9999, "output": 9999, "cache_read": 9999},
    ])
    stop = root / ".pipeline" / "state" / "plan_1_stop.json"
    stop.parent.mkdir(parents=True, exist_ok=True)
    stop.write_text(json.dumps({"reason": "тесты упали", "code": "runs_red",
                                "kind": "incident", "at": "02.12.2026 10:00:00"},
                               ensure_ascii=False), encoding="utf-8")
    dispatcher.clear_cache()
    return {"root": root, "home": home, "db": db}


def test_build_shows_roles_processes_problems_and_tokens(stand: dict) -> None:
    data = dispatcher.build([{"id": "p", "name": "Проект", "root": str(stand["root"])}],
                            now=NOW)
    assert data["ok"] is True
    roles = {row["role"] for row in data["profiles"]}
    assert {"driver", "prompter", "reviewer", "scout", "plan_reviewer", "plan_fixer"} <= roles
    driver = next(row for row in data["profiles"] if row["role"] == "driver")
    assert driver["profile"] == "demo"
    assert driver["cards"]["running"] == 1
    # Чужой каталог того же профиля не считается.
    assert driver["tokens"]["input"] == 1500
    assert driver["tokens"]["output"] == 300
    assert driver["tokens"]["cached"] == 7500
    assert driver["tokens"]["sessions"] == 2
    assert data["totals"]["input"] == 1500
    process = next(row for row in data["processes"] if row["id"] == "t_run")
    assert process["plan"] == "1" and process["step"] == "S1"
    assert process["actions"] == ["reclaim", "archive"]
    blocked = next(row for row in data["processes"] if row["id"] == "t_block")
    assert blocked["actions"] == ["unblock", "archive"]
    codes = {row["code"] for row in data["problems"]}
    assert "runs_red" in codes and "card_blocked" in codes
    assert data["problems"][0]["actions"]


def test_build_skips_done_cards_and_marks_missing_install(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "home"))
    root = tmp_path / "bare"
    root.mkdir()
    data = dispatcher.build([{"id": "bare", "name": "Пустой", "root": str(root)}], now=NOW)
    assert data["processes"] == []
    assert any(row["code"] == "not_installed" for row in data["problems"])


def test_act_dispatcher_runs_closed_operations(stand: dict, monkeypatch) -> None:
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))

        class Result:
            returncode = 0
            stdout = "ok"
            stderr = ""
        return Result()

    monkeypatch.setattr(ui_server.proj, "run", fake_run)
    state = ui_server.State(stand["root"], project_id="p", name="Проект")
    result = ui_server.act_dispatcher(state, {"op": "reclaim", "card": "t_run",
                                              "board": "dispboard"})
    assert result["ok"] is True
    assert calls and calls[0][-2:] == ["reclaim", "t_run"]
    calls.clear()
    result = ui_server.act_dispatcher(state, {"op": "unblock", "card": "t_block",
                                              "board": "dispboard"})
    assert result["ok"] is True
    assert "--reason" in calls[0]
    result = ui_server.act_dispatcher(state, {"op": "nope"})
    assert result["ok"] is False and "неизвестная операция" in result["error"]


def test_act_dispatcher_pause_and_resume_go_through_gate(stand: dict, monkeypatch) -> None:
    seen: list[tuple[str, ...]] = []

    def fake_engine(state, *args, **kwargs):
        seen.append(args)
        return {"ok": True, "stdout": "", "stderr": ""}

    monkeypatch.setattr(ui_server, "_run_engine", fake_engine)
    state = ui_server.State(stand["root"], project_id="p", name="Проект")
    ui_server.act_dispatcher(state, {"op": "pause", "plan": "1", "reason": "пауза"})
    ui_server.act_dispatcher(state, {"op": "resume", "plan": "1"})
    assert seen[0] == ("--plan", "1", "--stop", "пауза")
    assert seen[1] == ("--plan", "1", "--resume")


def test_dispatcher_endpoint_returns_all_projects(stand: dict) -> None:
    httpd = ui_server.make_server(stand["root"], port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/api/dispatcher"
    try:
        import urllib.request
        with urllib.request.urlopen(url, timeout=120) as response:
            data = json.loads(response.read().decode("utf-8"))
    finally:
        ui_server.close_server(httpd)
    assert data["ok"] is True
    assert data["profiles"] and data["profiles"][0]["role"]
    assert "totals" in data
