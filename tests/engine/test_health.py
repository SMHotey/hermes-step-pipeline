# -*- coding: utf-8 -*-
"""Витрина здоровья конвейера (`health.collect`): план 24, шаг S1.

Стенд — фикстуры `tests/engine/conftest.py`: `project` (копия движка, демо-план,
`pipeline.json`, запись утверждения) и `hermes_stub` (поддельный `hermes` в PATH и
`PIPELINE_KANBAN_DB` во временном каталоге).

Ключевые свойства, которые здесь держатся (план 24, S1):

- возраст стопа считается по полю `at` файла, а не по `mtime` (Допущение 2 плана):
  файл, записанный только что, но с `at` сорокаминутной давности, обязан дать 39–41 мин;
- cards — только карточки конвейера (`planloop:`), борда открыта на чтение;
- единственный писатель `.pipeline/state/health.json` — общий тик стража (`--run`);
- `--brief` — одна строка и код 0.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import pytest

from engine_kit import PLAN, make_project  # noqa: F401 - импорт ставит движок на sys.path

import config as config_mod  # noqa: E402
import health  # noqa: E402

#: Схема борды для стенда: колонки, которые читает витрина, плюс запас настоящей борды.
BOARD_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY, title TEXT, status TEXT DEFAULT 'ready', assignee TEXT,
    idempotency_key TEXT, completed_at INTEGER, result TEXT, last_failure_error TEXT,
    created_at INTEGER, started_at INTEGER, block_kind TEXT, max_runtime TEXT
);
"""

#: Обязательные ключи ответа `collect` (имена — часть контракта: их читает панель S5).
KEYS = ("project", "board", "collected_at", "collected_ts", "plans", "stops", "cards",
        "notify", "keeper", "tick", "due")

#: Демо-план с закрытым журналом: оба шага закрыты, следующий шаг — пустая строка.
CLOSED_PLAN = """# 1. Демо-план конвейера

Цель: проверить, что страж ведёт шаги.

## Шаги

### S1. Таблица счетов (1 дн)

- Файл: `app/models/invoice.py`

### S2. Эндпоинт списка (2 дн)

- Файл: `app/api/invoices.py`

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 01.01.2026 | S1 | aaa111 | 3 passed | ЗАКРЫТ |
| 02.01.2026 | S2 | bbb222 | 5 passed | ЗАКРЫТ |
"""


# ─────────────────────────────── стенд ───────────────────────────────


def write_stop(root: Path, plan: str = "1", *, code: str = "card_failed",
               kind: str = "incident", source: str = "gate",
               reason: str = "находка с кодом F08 не закрыта",
               age_minutes: float = 40.0, step: str | None = None) -> Path:
    """Записать стоп-флаг так, как это делает `gate.write_stop_at`: поле `at` строкой."""
    state = Path(root) / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%d.%m.%Y %H:%M:%S",
                          time.localtime(time.time() - age_minutes * 60))
    payload = {"reason": reason, "code": code, "source": source, "kind": kind, "at": stamp}
    if step is not None:
        payload["step"] = step
    path = state / f"plan_{plan}_stop.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def add_card(db: Path, card_id: str = "t_blocked", *, status: str = "blocked",
             key: str = "planloop:1:S1:step", age_minutes: float = 40.0,
             block_kind: str = "needs_input", title: str = "шаг S1") -> None:
    """Карточка конвейера в борде стенда; возраст — от `created_at`."""
    con = sqlite3.connect(db)
    try:
        con.executescript(BOARD_SCHEMA)
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee,"
                    " idempotency_key, created_at, block_kind)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (card_id, title, status, "pipeline", key,
                     int(time.time() - age_minutes * 60), block_kind))
        con.commit()
    finally:
        con.close()


def gate(root: Path, *args: str) -> subprocess.CompletedProcess:
    """Запустить движок проекта процессом (как cron и CLI плагина)."""
    return subprocess.run([sys.executable, str(Path(root) / ".pipeline" / "gate.py"), *args],
                          cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env={**os.environ})


@pytest.fixture()
def no_board(monkeypatch, tmp_path: Path) -> Path:
    """Борды нет вовсе: `kanban_db` указывает на несуществующий файл."""
    path = tmp_path / "no-board.db"
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(path))
    return path


# ─────────────────────────────── случаи ───────────────────────────────


def test_empty_project_gives_zeros_and_no_journal(project: Path, no_board: Path) -> None:
    """T1: пустой стенд — все ключи на месте, нули и честные «нет данных»."""
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    for key in KEYS:
        assert key in data, f"в ответе витрины нет ключа {key}"
    assert data["stops"] == []
    assert data["cards"]["total"] == 0
    assert data["notify"]["note"] == "доставка: нет журнала"
    assert data["notify"]["journal"] is False
    assert data["keeper"]["note"] == "нет отметки обхода"
    assert data["due"] == []
    assert [row["id"] for row in data["plans"]] == ["1"]


def test_stop_forty_minutes_old_has_age_and_proposal(project: Path, no_board: Path) -> None:
    """T2: возраст — по полю `at`, предложение — по коду находки из причины."""
    write_stop(project, "1", code="card_failed", age_minutes=40)
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert len(data["stops"]) == 1
    stop = data["stops"][0]
    assert stop["plan"] == "1"
    assert stop["step"] == "", "шага в файле нет — витрина его не выдумывает"
    assert stop["code"] == "card_failed"
    assert stop["owner"] is False
    assert 39 <= stop["age_minutes"] <= 41, stop["age_minutes"]
    assert "F08" in stop["proposal"]
    assert "--status принято" in stop["proposal"]


def test_owner_stop_visible_and_marked(project: Path, no_board: Path) -> None:
    """T3: стоп владельца виден, но в тексте помечен «решение владельца»."""
    write_stop(project, "1", code="owner", kind="owner", source="owner",
               reason="остановка владельца")
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert len(data["stops"]) == 1
    stop = data["stops"][0]
    assert stop["kind"] == "owner"
    assert stop["owner"] is True
    assert "решение владельца" in health.render_text(data)


def test_blocked_card_in_cards_with_age(project: Path, hermes_stub: Path) -> None:
    """T4: карточка `blocked` конвейера попадает в `cards.blocked` с возрастом."""
    add_card(hermes_stub, "t_blocked", age_minutes=40)
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert data["cards"]["by_status"]["blocked"] == 1
    assert data["cards"]["total"] == 1
    blocked = data["cards"]["blocked"]
    assert len(blocked) == 1
    assert blocked[0]["id"] == "t_blocked"
    assert 39 <= blocked[0]["age_minutes"] <= 41
    assert blocked[0]["stuck"] == "needs_input"


def test_tick_writes_health_json(project: Path, hermes_stub: Path) -> None:
    """T5: общий тик стража — единственный писатель `.pipeline/state/health.json`."""
    res = gate(project, "--run", "--json")
    assert res.returncode == 0, res.stderr
    path = project / ".pipeline" / "state" / "health.json"
    assert path.is_file(), "тик не записал витрину"
    data = json.loads(path.read_text(encoding="utf-8"))
    for key in ("plans", "stops", "cards", "notify", "keeper", "tick"):
        assert key in data, f"в health.json нет секции {key}"
    assert data["collected_ts"] > 0


def test_brief_prints_one_line(project: Path, no_board: Path) -> None:
    """T6: `--brief` — одна непустая строка и код 0."""
    res = gate(project, "--health", "--brief")
    assert res.returncode == 0, res.stderr
    lines = [line for line in (res.stdout or "").splitlines() if line.strip()]
    assert len(lines) == 1, lines
    assert "смотритель" in lines[0]
    assert "стопов" in lines[0]


def test_notify_limits_defaults_and_garbage(tmp_path: Path, capsys) -> None:
    """T7: пределы доставки — умолчания 30/60, мусор даёт умолчание и WARNING."""
    root = make_project(tmp_path / "proj")
    cfg = config_mod.load(root)
    assert cfg.notify["stop_age_minutes"] == 30
    assert cfg.notify["repeat_minutes"] == 60

    broken = make_project(tmp_path / "proj_broken",
                          notify={"stop_age_minutes": "abc", "repeat_minutes": 0})
    cfg = config_mod.load(broken)
    err = capsys.readouterr().err
    assert cfg.notify["stop_age_minutes"] == 30
    assert cfg.notify["repeat_minutes"] == 60
    assert "WARNING: notify.stop_age_minutes" in err
    assert "WARNING: notify.repeat_minutes" in err


def test_plan_row_is_cheap_not_a_decision(project: Path, no_board: Path) -> None:
    """T8: строка плана — факты, без вердикта стража; закрытый план — `next == ""`."""
    (project / "docs" / "plans" / "1-demo.md").write_text(CLOSED_PLAN, encoding="utf-8")
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    row = data["plans"][0]
    assert set(row) == {"id", "title", "file", "driven", "next", "closed", "steps_total",
                        "stop"}
    assert "1-" in row["file"]
    assert row["steps_total"] == 2
    assert row["closed"] == 2
    assert row["next"] == ""
    assert row["title"] and not row["title"].startswith("#")


def test_stop_request_is_not_a_stop(project: Path, no_board: Path) -> None:
    """T9: заявка `plan_1_stop_request.json` — жест, а не стоп."""
    write_stop(project, "1", code="gate_stop")
    (project / ".pipeline" / "state" / "plan_1_stop_request.json").write_text(
        json.dumps({"reason": "остановка владельца", "at": "01.01.2026 00:00:00"},
                   ensure_ascii=False), encoding="utf-8")
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert len(data["stops"]) == 1
    assert data["stops"][0]["file"].endswith("plan_1_stop.json")


def test_no_board_gives_empty_cards(project: Path, no_board: Path) -> None:
    """T10: нет базы борды — пустые счётчики, без исключения."""
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert data["cards"]["total"] == 0
    assert data["cards"]["blocked"] == []
    assert data["cards"]["by_status"] == {}


def test_unknown_code_says_human_needed(project: Path, no_board: Path) -> None:
    """T11: незнакомый код — честное «предложение не задано», а не выдумка."""
    write_stop(project, "1", code="что_то_новое", reason="непонятная причина")
    cfg = config_mod.load(project)
    data = health.collect(project, cfg)

    assert "предложение не задано" in data["stops"][0]["proposal"]
