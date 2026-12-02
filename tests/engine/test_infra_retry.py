# -*- coding: utf-8 -*-
"""Инфраструктурный сбой карточки — один молчаливый повтор (план 19, S4).

Шлюз перезапускается и борда теряет воркера: карточка падает с `Kanban owner refused`,
`managed worker lost`, `Gateway starting` или `owner silent …`. Раньше это выглядело как
провал работы — инцидентный стоп плана, круг правок и бюджет шага. Теперь первая такая
карточка возвращается в очередь (`hermes kanban unblock`) молча, со счётчиком в
состоянии плана; второй сбой по той же карточке стопит план, потому что лежит уже
платформа, а не моргнул шлюз. Содержательный провал («тесты упали») идёт прежним путём.
"""
from __future__ import annotations

import json
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import gate
import stub_hermes

KIT = Path(__file__).resolve().parents[2]

INFRA_ERROR = ("pid 42 exited with code 1 [managed worker lost: managed_worker_failed] "
               "Worker's last output: 'Kanban owner refused: Kanban execution unknown; "
               "retained by owner'")
CONTENT_ERROR = "прогон красный: 3 failed, 5 passed — тесты не зелёные"

STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": ""}


def ctx(**kw) -> dict:
    base = {"next": dict(STEP), "cards": [], "prev_cards": [], "closed": [],
            "prev_closed": None, "prev_verdict": None, "stop": None, "hold": [],
            "verdict": None, "journal_closed": False, "plan_id": "1",
            "infra_retries": {}}
    base.update(kw)
    return base


def card(kind: str, status: str, error: str = "", n: str = "") -> dict:
    key = f"planloop:1:S1:{kind}" + (f":{n}" if n else "")
    return {"id": f"t_{kind}", "status": status, "key": key, "result": "", "error": error}


def run_gate(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(root / ".pipeline" / "gate.py"), *args],
                          cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=180)


def put_card(db: Path, card_id: str, key: str, status: str, error: str) -> None:
    """Положить карточку прямо в базу-заглушку: так борда отдаёт упавший прогон."""
    con = sqlite3.connect(db, timeout=15)
    try:
        con.executescript(stub_hermes.SCHEMA)
        con.execute(
            "INSERT INTO tasks (id, title, status, assignee, idempotency_key, completed_at,"
            " result, last_failure_error, created_at, tenant, workspace, max_runtime)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (card_id, "[план 1 S1] Таблица счетов", status, "demo", key, None, "",
             error, int(time.time()), "plan", "dir:x", "30m"))
        con.commit()
    finally:
        con.close()


def status_of(db: Path, card_id: str) -> str:
    con = sqlite3.connect(db, timeout=15)
    try:
        row = con.execute("SELECT status FROM tasks WHERE id = ?", (card_id,)).fetchone()
    finally:
        con.close()
    return str(row[0]) if row else ""


def plan_state(root: Path) -> dict:
    path = root / ".pipeline" / "state" / "plan_1_state.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def test_infra_texts_are_classified() -> None:
    for text in ("Kanban owner refused: Kanban execution unknown",
                 "pid 1 exited with code 1 [managed worker lost: managed_worker_failed]",
                 "Kanban owner silent for 181s: Gateway starting",
                 "Kanban owner silent for 248s: Gateway connection failed"):
        assert gate.infra_failure(text), text
    for text in (CONTENT_ERROR, "", "нет ответа от сборщика шагов"):
        assert not gate.infra_failure(text), text


def test_infra_crash_retries_step_card() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", INFRA_ERROR)]))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "step"
    assert decision["card"] == "t_step"
    assert decision["step"] == "S1"


def test_content_crash_stops_as_before() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", CONTENT_ERROR)]))
    assert decision["action"] == "stop", decision
    assert "в статусе blocked" in decision["reason"]


def test_infra_crash_of_unrevivable_status_stops() -> None:
    """`unblock` берёт только `blocked`/`scheduled`: упавшую иначе карточку страж не трогает."""
    decision = gate.decide(ctx(cards=[card("step", "crashed", INFRA_ERROR)]))
    assert decision["action"] == "stop", decision


def test_second_infra_crash_stops() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", INFRA_ERROR)],
                               infra_retries={"step:t_step": 1}))
    assert decision["action"] == "stop", decision


def test_infra_crash_retries_review_card() -> None:
    cards = [card("step", "done"), card("review", "blocked", INFRA_ERROR, n="1")]
    decision = gate.decide(ctx(cards=cards))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "review"
    assert decision["card"] == "t_review"


def test_infra_crash_retries_plan_review_card() -> None:
    review_card = {"id": "t_planreview", "status": "blocked", "key": "planloop:1:planreview:4",
                   "result": "", "error": INFRA_ERROR}
    decision = gate.decide(ctx(plan_review_format=True, plan_review_ok=True,
                               plan_review_cards=[review_card], cards=[]))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "planreview"
    assert decision.get("plan_review") is True


def test_tick_returns_infra_card_to_queue(project: Path, hermes_stub: Path) -> None:
    put_card(hermes_stub, "t_infra1", "planloop:1:S1:step", "blocked", INFRA_ERROR)
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert status_of(hermes_stub, "t_infra1") == "ready", res.stderr
    assert plan_state(project)["infra_retries"]["step:t_infra1"] == 1
    assert not (project / ".pipeline" / "state" / "plan_1_stop.json").exists()
    assert "возвращена в очередь" in res.stderr


def test_tick_stops_on_second_infra_failure(project: Path, hermes_stub: Path) -> None:
    put_card(hermes_stub, "t_infra2", "planloop:1:S1:step", "blocked", INFRA_ERROR)
    state_file = project / ".pipeline" / "state" / "plan_1_state.json"
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"infra_retries": {"step:t_infra2": 1}},
                                     ensure_ascii=False), encoding="utf-8")
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert status_of(hermes_stub, "t_infra2") == "blocked"
    stop = json.loads((project / ".pipeline" / "state" / "plan_1_stop.json")
                      .read_text(encoding="utf-8"))
    assert stop["kind"] == "incident"
    assert "в статусе blocked" in stop["reason"]
