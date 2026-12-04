# -*- coding: utf-8 -*-
"""Простой попытки: окно лимита, стоп за границей, строка в stdout (план 20, S3).

Зачем файл: тик писал «конвейер ждёт» и на живую работу, и на попытку, которая не
сделала ни одного вызова модели за три часа. Ожидание «карточка в работе» получает
факты попытки (id карточки, номер, возраст, предел), флаг `stalled` в окне
«лимит роли < возраст <= предел», владельческий стоп `card_deadline` за границей и
строку простоя в stdout. Возраст считается от `task_runs.started_at` — той же строки,
что читает сканер (`keeper_scan._src_attempts`), поэтому паритет проверяется отдельным
тестом, а не на словах.

Стенд: проект с копией движка (`engine_kit.make_project`), поддельная борда в `tmp_path`
со схемой живой базы и фиксированные часы (`gate._now`). Окружение конвейера
(`PIPELINE_*`) стенд снимает целиком: живой `tick.lock` и чужой `pipeline.json` в тест
попадать не должны.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import config as config_mod
import gate
import keeper_scan
from engine_kit import make_project, write_approval

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK — тот же, что у стендов S1.
NOW = 1795164000.0
HOUR = 3600
MINUTE = 60

#: Лимиты умолчания (`config.DEFAULTS["runtimes"]`) и надбавка `watchdog`.
LIMIT_STEP = 3 * HOUR                  # шаг: 3 ч
GRACE_MINUTES = 15                     # `run_deadline_grace_minutes`
DEADLINE_STEP = LIMIT_STEP + GRACE_MINUTES * MINUTE      # 3 ч 15 мин

#: Окна контракта: 3 ч 10 мин — простой, 3 ч 20 мин — стоп, 1 ч — прежняя тишина.
AGE_STALL = LIMIT_STEP + 10 * MINUTE
AGE_STOP = LIMIT_STEP + 20 * MINUTE

#: Схема «живой» борды: у попытки свои `started_at`/`ended_at` (эталон — S1).
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT,
                    idempotency_key TEXT, completed_at INTEGER, result TEXT,
                    last_failure_error TEXT, created_at INTEGER, started_at INTEGER,
                    last_heartbeat_at INTEGER, max_runtime_seconds INTEGER);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE task_runs (id INTEGER PRIMARY KEY, task_id TEXT, status TEXT,
                        started_at INTEGER, ended_at INTEGER, last_heartbeat_at INTEGER);
CREATE TABLE comments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, body TEXT,
                       created_at INTEGER);
"""

#: Та же борда, но без таблицы попыток: источнику нечего читать — он молчит.
NO_RUNS_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT,
                    idempotency_key TEXT, completed_at INTEGER, result TEXT,
                    last_failure_error TEXT, created_at INTEGER, started_at INTEGER,
                    last_heartbeat_at INTEGER, max_runtime_seconds INTEGER);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE comments (id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT, body TEXT,
                       created_at INTEGER);
"""

PLAN = """# 1. Демо-план конвейера

Цель: проверить, что страж ведёт шаги.

## Шаги

### S1. Таблица счетов (1 дн)

- Файл: `app/models/invoice.py`, `tests/test_invoice.py`
- Тесты/гейты: `python -m pytest tests/test_invoice.py -q` → 3 passed
- Готово = таблица `invoice` создана, 3 теста зелёные

### S2. Эндпоинт списка (2 дн) `backend`

- Файл: `app/api/invoices.py`
- Тесты/гейты: `python -m pytest tests/test_api_invoice.py -q` → 5 passed
- Готово = `GET /invoices` отдаёт 200 и список

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
| — | S2 | — | — | открыт |
"""

#: Три шага: предзаказ постановки N+1 работает только там, где N+1 — не последний.
PLAN3 = PLAN.replace(
    """### S2. Эндпоинт списка (2 дн) `backend`""",
    """### S2. Эндпоинт списка (2 дн) `backend`
""").replace(
    """## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
| — | S2 | — | — | открыт |""",
    """### S3. Отчёт по счетам (1 дн)

- Файл: `app/reports/invoices.py`
- Тесты/гейты: `python -m pytest tests/test_invoice_report.py -q` → 2 passed
- Готово = отчёт собирается по счетам

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
| — | S2 | — | — | открыт |
| — | S3 | — | — | открыт |""")

STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": ""}


# ─────────────────────────────── стенд ───────────────────────────────

class FakeRun:
    """Подмена `run` сканера: внешних команд нет, любой вызов — пустой успех."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


def isolate_env(monkeypatch, board: Path | None = None) -> None:
    """Снять окружение конвейера целиком и оставить только борду стенда."""
    for name in sorted(os.environ):
        if name.startswith("PIPELINE_"):
            monkeypatch.delenv(name, raising=False)
    if board is not None:
        monkeypatch.setenv("PIPELINE_KANBAN_DB", str(board))


def make_board(db: Path, cards: list[dict], runs: list[dict] | None = None,
               schema: str = BOARD_SCHEMA) -> Path:
    """Записать поддельную борду: карточки и попытки."""
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    try:
        con.executescript(schema)
        for card in cards:
            created = int(card.get("created_at") or NOW - 60)
            row = {"id": card["id"], "title": card.get("title", "карточка"),
                   "status": card.get("status", "running"), "assignee": "demo",
                   "idempotency_key": card.get("key", ""), "completed_at": 0,
                   "result": "", "last_failure_error": "",
                   "created_at": created, "started_at": int(card.get("started_at") or 0),
                   "last_heartbeat_at": int(card.get("last_heartbeat_at") or 0),
                   "max_runtime_seconds": 0}
            con.execute("INSERT INTO tasks (" + ", ".join(row) + ") VALUES ("
                        + ", ".join("?" * len(row)) + ")", tuple(row.values()))
        for run in runs or []:
            con.execute("INSERT INTO task_runs (id, task_id, status, started_at,"
                        " ended_at, last_heartbeat_at) VALUES (?,?,?,?,?,?)",
                        (run.get("id"), run["task_id"], run.get("status", "running"),
                         run["started_at"], run.get("ended_at"),
                         run.get("last_heartbeat_at", 0)))
        con.commit()
    finally:
        con.close()
    return db


def setup_config(root: Path, *, require_prompt: bool = False) -> None:
    """Правка проекта: постановка шага не обязательна (иначе тик заказывает её первым)."""
    path = root / "pipeline.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["require_prompt"] = require_prompt
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")


def stand(tmp_path, monkeypatch, *, age_s: float, plan_text: str = PLAN,
          with_runs: bool = True, status: str = "running",
          card_id: str = "t_step", key: str = "planloop:1:S1:step",
          require_prompt: bool = False, insert_runs: bool = True,
          board_name: str = "kanban.db", root_name: str = "proj",
          now: float | None = None) -> SimpleNamespace:
    """Стенд «карточка шага в работе с одной попыткой возраста `age_s`».

    `now` — точка отсчёта возраста. В процессе её подменяет фикстура `clock`, а
    субпроцессные кейсы живут реальными часами: там `now` — `time.time()`, иначе борда
    окажется в прошлом на две недели и правило 12 ч перебьёт окно простоя.
    """
    root = make_project(tmp_path / root_name, approved=False)
    plan = root / "docs" / "plans" / "1-demo.md"
    plan.write_text(plan_text, encoding="utf-8")
    write_approval(root, plan, plan_id="1")
    setup_config(root, require_prompt=require_prompt)
    started = int((NOW if now is None else now) - age_s)
    db = make_board(
        tmp_path / board_name,
        [{"id": card_id, "status": status, "key": key, "started_at": started,
          "created_at": started - MINUTE}],
        runs=[{"id": 1, "task_id": card_id, "started_at": started, "ended_at": None}]
        if with_runs and insert_runs else None,
        schema=BOARD_SCHEMA if with_runs else NO_RUNS_SCHEMA)
    isolate_env(monkeypatch, db)
    # collector() запускает next_step.py, а тот берёт корень из PIPELINE_REPO.
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    return SimpleNamespace(root=root, db=db, cfg=config_mod.load(root))


def live_ctx(s: SimpleNamespace) -> dict:
    """`ctx` ровно как у тика: сбор фактов тот же, решение не применяется."""
    return gate.build_ctx(gate.resolve_paths(s.cfg, "1"))


def decision_of(s: SimpleNamespace) -> dict:
    return gate.decide(live_ctx(s))


def ctx(**kw) -> dict:
    """Синтетическое состояние решения — как у `test_card_deadline` и `test_runtime_loop_guard`."""
    base = {"next": dict(STEP), "cards": [], "prev_cards": [], "closed": [],
            "prev_closed": None, "prev_verdict": None, "stop": None, "hold": [],
            "verdict": None, "journal_closed": False, "plan_id": "1",
            "attempts": [], "runtime_guard": {}, "run_facts": {}, "board": "testboard",
            "step_questions": []}
    base.update(kw)
    return base


def facts(card_id: str = "t_retry", *, age_s: float = AGE_STALL,
          status: str = "running", attempt: int = 2) -> dict:
    """Факты попытки в форме `build_ctx`: одна карточка, роль `step`."""
    return {card_id: {"card": card_id, "status": status, "kind": "step", "role": "step",
                      "attempt": attempt, "started_at": int(NOW - age_s),
                      "age_s": int(age_s), "limit_s": LIMIT_STEP,
                      "deadline_s": DEADLINE_STEP, "grace_minutes": GRACE_MINUTES}}


def retry_card(status: str = "running", card_id: str = "t_retry") -> dict:
    return {"id": card_id, "status": status, "key": "planloop:1:S1:step:2",
            "result": "", "error": ""}


def retry_row(card_id: str = "t_retry") -> dict:
    """Строка метрики: попытка убита по лимиту, повтор заказан карточкой `t_retry`."""
    return {"plan": "1", "step": "S1", "card": card_id, "card_kind": "step",
            "run_id": "7", "model": "m-1", "limit_s": LIMIT_STEP, "killed_by": "runtime",
            "escalated": False, "body_sha": "a" * 64, "method": False,
            "wall_ms": 4_100_000, "attempt": 1, "stall": False, "stall_tool": "",
            "stall_s": 0}


@pytest.fixture()
def clock(monkeypatch) -> float:
    """Часы движка: `gate._now` отдаёт фиксированный момент (единственная точка подмены)."""
    monkeypatch.setattr(gate, "_now", lambda: NOW)
    return NOW


# ───────────────── окно простоя: шесть ветвей «карточка в работе» ─────────────────

def test_stalled_window_flag_and_line(tmp_path, monkeypatch, clock):
    """3 ч 10 мин при лимите 3 ч: `stalled`, id карточки и готовая команда снятия."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL)
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert decision["stalled"] is True
    assert decision["card"] == "t_step"
    assert decision["attempt"] == 1
    assert decision["age_s"] == int(AGE_STALL)
    assert decision["deadline_s"] == DEADLINE_STEP
    reason = decision["reason"]
    assert "3 ч 10 мин" in reason and "3 ч 15 мин" in reason
    assert "лимит роли 3 ч плюс 15 мин" in reason
    # Имя борды настоящее: заглушки в команде нет (Д8).
    assert "hermes kanban --board testboard reclaim t_step" in reason
    # Печать добавляет префикс; в решении причина — без него.
    line = gate.stall_wait_line(decision)
    assert line.startswith("⏳ простой: ")
    assert "\n" not in line and "--board testboard reclaim t_step" in line
    assert reason not in line or line.endswith(reason)


def test_stop_beyond_window_without_stall(tmp_path, monkeypatch, clock):
    """3 ч 20 мин: стоп `card_deadline` (19-S3), ни `stalled`, ни строки простоя."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STOP)
    decision = decision_of(s)
    assert decision["action"] == "stop"
    assert decision["kind"] == "owner"
    assert decision["code"] == "card_deadline"
    assert not decision.get("stalled")
    assert gate.stall_wait_line(decision) == ""
    # Причина без живого возраста: ветка стопа сравнивает предыдущую причину (Д8).
    assert "3 ч" not in decision["reason"]
    details = decision["details"]
    assert "--board testboard reclaim t_step" in details
    for part in ("3 ч 20 мин", "3 ч 15 мин", "t_step"):
        assert part in details
    # Поле `card_deadline` принадлежит правилу 12 ч и здесь не занимается (Д8).
    assert "card_deadline" not in decision


def test_deadline_boundary_is_stall_not_stop(tmp_path, monkeypatch, clock):
    """Ровно на пределе (`age == 3 ч 15 мин`) — ещё окно простоя, стоп начинается выше."""
    s = stand(tmp_path, monkeypatch, age_s=DEADLINE_STEP)
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert decision["stalled"] is True


def test_young_attempt_silent(tmp_path, monkeypatch, clock):
    """Попытка 1 ч: прежняя тишина — ни флага, ни строки, причина прежняя."""
    s = stand(tmp_path, monkeypatch, age_s=HOUR)
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert not decision.get("stalled")
    assert decision["reason"] == "шаг S1 в работе: карточка t_step (running)"
    assert gate.stall_wait_line(decision) == ""
    # Факты попытки решение несёт и вне окна — по ним ставится стоп за границей (T2).
    assert decision["card"] == "t_step" and decision["attempt"] == 1
    assert decision["age_s"] == int(HOUR)


def test_owner_stop_no_stall(tmp_path, monkeypatch, clock):
    """Стоп владельца отсекает всё: ожидание не украшается простым."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL)
    gate.write_stop(gate.resolve_paths(s.cfg, "1"), "решение владельца", "owner")
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert "стоп-флаг владельца" in decision["reason"]
    assert not decision.get("stalled")
    assert gate.stall_wait_line(decision) == ""


def test_legit_wait_no_stall(tmp_path, monkeypatch, clock):
    """Три законных повода разом — ручной допуск, стоп владельца, вопрос — простоя не дают."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL)
    paths = gate.resolve_paths(s.cfg, "1")

    held = live_ctx(s)
    held["hold"] = ["S1"]
    decision = gate.decide(held)
    assert "ручного допуска" in decision["reason"]
    assert not decision.get("stalled") and gate.stall_wait_line(decision) == ""

    stopped = live_ctx(s)
    stopped["stop"] = {"reason": "решение владельца", "kind": "owner"}
    decision = gate.decide(stopped)
    assert "стоп-флаг владельца" in decision["reason"]
    assert not decision.get("stalled") and gate.stall_wait_line(decision) == ""

    asked = live_ctx(s)
    asked["step_questions"] = [{"id": "Q1", "text": "какой путь?", "options": "A / B",
                               "recommend": "A"}]
    decision = gate.decide(asked)
    assert decision.get("question") == "Q1"
    assert not decision.get("stalled") and gate.stall_wait_line(decision) == ""
    # Файл стопа тестом не создавался: проверяем, что стенд чист.
    assert not Path(paths.stop_file).is_file()


def test_board_without_runs_silent(tmp_path, monkeypatch, clock):
    """Нет таблицы попыток (и строки у нерабочей карточки) — карточка без фактов, тишина."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL, with_runs=False)
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert not decision.get("stalled")
    assert decision["reason"] == "шаг S1 в работе: карточка t_step (running)"

    ready = stand(tmp_path, monkeypatch, age_s=AGE_STALL, status="ready",
                  card_id="t_ready", key="planloop:1:S1:step", insert_runs=False,
                  board_name="ready.db", root_name="proj-ready")
    decision = decision_of(ready)
    assert decision["action"] == "idle"
    assert not decision.get("stalled") and gate.stall_wait_line(decision) == ""


def test_stall_beats_prefetch(tmp_path, monkeypatch, clock):
    """Простой сильнее предзаказа постановки N+1: окно простоя не съедается заказом (Д4)."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL, plan_text=PLAN3,
              require_prompt=True)
    decision = decision_of(s)
    assert decision["action"] == "idle"
    assert decision["stalled"] is True
    # Контроль: та же борда со свежей попыткой предзаказ действительно заказывает.
    fresh = stand(tmp_path, monkeypatch, age_s=HOUR, plan_text=PLAN3,
                  require_prompt=True, board_name="fresh.db", root_name="proj-fresh")
    control = decision_of(fresh)
    assert control["action"] == "create_prompt"
    assert control["step"] == "S2"


# ──────────────── седьмое место: ожидание «повтор уже заказан» (17-S4) ────────────────

def test_retry_wait_stall():
    """Повтор убитой попытки ждёт в окне простоя: `stalled` и `clear_incident` сохранён."""
    decision = gate.decide(ctx(cards=[retry_card()], attempts=[retry_row()],
                               run_facts=facts()))
    assert decision["action"] == "idle"
    assert decision["stalled"] is True
    assert decision["card"] == "t_retry"
    assert decision["clear_incident"] is True
    assert "--board testboard reclaim t_retry" in decision["reason"]


def test_question_with_retry_card_no_stall():
    """Ожидание ответа на вопрос — законное: та же борда без `question` даёт `stalled`."""
    asked = gate.decide(ctx(cards=[retry_card()], attempts=[retry_row()],
                            run_facts=facts(), step_questions=[
                                {"id": "Q1", "text": "какой путь?", "options": "A / B",
                                 "recommend": "A"}]))
    # Ожидание выходит из `runtime_guard_decision` (правило 17-S4 стоит выше), но ограда
    # законного ожидания читается по `base`: вопроса нет — простоя нет.
    assert asked["action"] == "idle"
    assert "повтор уже заказан" in asked["reason"]
    assert not asked.get("stalled")
    assert gate.stall_wait_line(asked) == ""
    assert asked.get("clear_incident") is True

    plain = gate.decide(ctx(cards=[retry_card()], attempts=[retry_row()],
                            run_facts=facts()))
    assert plain["stalled"] is True
    # Ограда держится на `base`: с вопросом база — ожидание ответа, без него — карточки.
    asked_base = gate._decide_base(ctx(
        cards=[retry_card()], attempts=[retry_row()], run_facts=facts(),
        step_questions=[{"id": "Q1", "text": "какой путь?", "options": "A / B",
                         "recommend": "A"}]))
    assert asked_base.get("question") == "Q1"
    assert gate._legit_idle_wait(asked_base) is True


def test_prompt_retry_is_not_decorated():
    """Повтор вида `prompt` — другой шаг и другой шаг плана (Д5): украшения нет."""
    prompt_card = {"id": "t_prompt", "status": "running", "key": "planloop:1:S1:prompt",
                   "result": "", "error": ""}
    metric = dict(retry_row("t_prompt"), card_kind="prompt")
    decision = gate.decide(ctx(cards=[retry_card(), prompt_card], attempts=[metric],
                               run_facts=facts()))
    assert decision["action"] == "idle"
    assert not decision.get("stalled")


def test_review_wait_stall_uses_review_limit():
    """Ветка «ревью идёт» берёт лимит роли `review` (2 ч 30 мин) и свою карточку."""
    step_card = {"id": "t_step", "status": "done", "key": "planloop:1:S1:step",
                 "result": "", "error": ""}
    review_card = {"id": "t_review", "status": "running", "key": "planloop:1:S1:review:1",
                   "result": "", "error": ""}
    review_facts = {"t_review": {"card": "t_review", "status": "running", "kind": "review",
                                 "role": "review", "attempt": 1,
                                 "started_at": int(NOW - 2.7 * HOUR),
                                 "age_s": int(2.7 * HOUR), "limit_s": 150 * MINUTE,
                                 "deadline_s": 165 * MINUTE, "grace_minutes": GRACE_MINUTES}}
    decision = gate.decide(ctx(cards=[step_card, review_card],
                              run_facts=review_facts))
    assert decision["action"] == "idle"
    assert decision["card"] == "t_review"
    assert decision["stalled"] is True
    assert "лимит роли 2 ч 30 мин плюс 15 мин" in decision["reason"]
    assert "--board testboard reclaim t_review" in decision["reason"]


def test_retry_card_beyond_deadline_stops():
    """Повтор за пределом окна: стоп `card_deadline` без `stalled` и без отмены стопа."""
    decision = gate.decide(ctx(cards=[retry_card()], attempts=[retry_row()],
                               run_facts=facts(age_s=AGE_STOP)))
    assert decision["action"] == "stop"
    assert decision["kind"] == "owner"
    assert decision["code"] == "card_deadline"
    assert not decision.get("stalled")
    assert not decision.get("clear_incident")
    assert gate.stall_wait_line(decision) == ""


# ─────────────────── паритет со сканером и дедупликация уведомления ───────────────────

def test_parity_with_scanner(tmp_path, monkeypatch, clock):
    """Одна строка `task_runs` на обе стороны: 3 ч 20 мин — стоп и симптом, 3 ч 10 мин — тишина."""
    over = stand(tmp_path / "over", monkeypatch, age_s=AGE_STOP)
    scanned = keeper_scan.scan(over.cfg, now=NOW, run=FakeRun(),
                               probe=lambda host, port: False, hermes="hermes")
    symptoms = [item for item in scanned["symptoms"] if item["kind"] == "run_no_heartbeat"]
    assert [item["address"] for item in symptoms] == ["t_step"]
    assert decision_of(over)["code"] == "card_deadline"

    under = stand(tmp_path / "under", monkeypatch, age_s=AGE_STALL)
    scanned = keeper_scan.scan(under.cfg, now=NOW, run=FakeRun(),
                               probe=lambda host, port: False, hermes="hermes")
    assert [item for item in scanned["symptoms"] if item["kind"] == "run_no_heartbeat"] == []
    decision = decision_of(under)
    assert decision["action"] == "idle" and decision["stalled"] is True


def test_notice_deduped_per_card(tmp_path, monkeypatch, clock):
    """Два тика через 10 минут с растущим возрастом — одно уведомление, а не два."""
    # Возраст стартует у нижней границы окна: через 10 минут попытка ещё в окне
    # (3 ч 15 мин — предел включительно), иначе второй тик дал бы стоп, а не простой.
    s = stand(tmp_path, monkeypatch, age_s=LIMIT_STEP + 5 * MINUTE)
    paths = gate.resolve_paths(s.cfg, "1")
    said: list[str] = []
    gate.run_gate(paths, execute=True, notify_fn=said.append)
    first = [text for text in said if "простой" in text]
    assert len(first) == 1                     # окно простоя уже больше watchdog_hours
    assert "t_step" in first[0]

    monkeypatch.setattr(gate, "_now", lambda: NOW + 10 * MINUTE)
    said.clear()
    gate.run_gate(paths, execute=True, notify_fn=said.append)
    assert [text for text in said if "простой" in text] == []
    state = json.loads(Path(paths.state_file).read_text(encoding="utf-8"))
    assert str(state.get("waiting_reason") or "").startswith("шаг S1")
    assert state.get("stall_notice_key") or state.get("waiting_key")


# ─────────────────────── печать строки простоя: CLI (slow) ───────────────────────

def gate_run(s: SimpleNamespace, *args: str) -> subprocess.CompletedProcess:
    """Прогон `gate.py` проекта-стенда: своё окружение, движок из фикстуры."""
    env = {name: value for name, value in os.environ.items()
           if not name.startswith("PIPELINE_")}
    env["PIPELINE_KANBAN_DB"] = str(s.db)
    env["PIPELINE_REPO"] = str(s.root)
    return subprocess.run([sys.executable, str(s.root / ".pipeline" / "gate.py"), *args],
                          cwd=str(s.root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def test_preview_prints_stall_line(tmp_path, monkeypatch, clock):
    """Предпросмотр `--plan 1`: строка простоя с id и командой вместо общей фразы (T5)."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL, now=time.time())
    res = gate_run(s, "--plan", "1")
    assert res.returncode == 0, res.stderr
    out = res.stdout.strip()
    assert out.startswith("⏳ простой: "), out
    assert "t_step" in out and "reclaim t_step" in out
    assert "конвейер ждёт" not in out


def test_fresh_preview_prints_nothing(tmp_path, monkeypatch, clock):
    """Свежая попытка: вывод прежний — ни строки, ни фразы-заглушки."""
    s = stand(tmp_path, monkeypatch, age_s=HOUR, now=time.time())
    res = gate_run(s, "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert res.stdout.strip() == ""
    assert res.stderr.strip() == ""


def test_tick_run_prints_stall_line(tmp_path, monkeypatch, clock):
    """Общий тик (`--run` без плана) печатает строки всех простаивающих планов."""
    s = stand(tmp_path, monkeypatch, age_s=AGE_STALL, now=time.time())
    res = gate_run(s, "--run")
    assert res.returncode == 0, res.stderr
    assert "⏳ простой: " in res.stdout
    assert "reclaim t_step" in res.stdout
    # Второй тик повторяет строку в лог (это лог, его читают глазами) — уведомление молчит.
    again = gate_run(s, "--run")
    assert again.returncode == 0, again.stderr
    assert "⏳ простой: " in again.stdout
    assert "простой" not in again.stderr


pytestmark_slow = pytest.mark.slow
test_preview_prints_stall_line = pytest.mark.slow(test_preview_prints_stall_line)
test_fresh_preview_prints_nothing = pytest.mark.slow(test_fresh_preview_prints_nothing)
test_tick_run_prints_stall_line = pytest.mark.slow(test_tick_run_prints_stall_line)
