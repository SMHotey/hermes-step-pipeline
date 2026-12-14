# -*- coding: utf-8 -*-
"""Живая карточка постановки — ожидание, а не повтор `create_step` (план 23, шаг S3).

Правило: пока карточка постановки шага жива (статус вне `gate.TERMINAL`, включая
`ready`), решение плана — `waiting` с причиной «постановка в очереди: карточка ИД,
ждёт N мин». Ожидание действием не считается: ни карточки, ни инцидентного стопа
`prompt_missing`, ни счётчика `action_streak`, ни строки «create_step не сдвинуло».
`create_step` остаётся для случая «карточки нет либо она закрытая».

Шесть случаев постановки (T1–T6); стенд — как у соседа `test_queue_per_repo.py`:
проект с движком (`make_project`), поддельная борда `hermes_stub` со своей схемой
`TASKS`, часы — подменой `gate._now`.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import config as config_mod
import gate

#: Момент «сейчас»: один на файл — иначе «61 минута» в двух тестах означала бы разное.
NOW = 1_900_000_000.0

#: Схема поддельной борды: колонки заглушки `hermes` (`stub_hermes.SCHEMA`) плюс те,
#: что читает `gate.read_cards` для возраста карточки, — `started_at`,
#: `last_heartbeat_at`, `max_runtime_seconds`.
TASKS = ("CREATE TABLE IF NOT EXISTS tasks ("
         " id TEXT PRIMARY KEY, title TEXT, status TEXT DEFAULT 'ready', assignee TEXT,"
         " idempotency_key TEXT, completed_at INTEGER, result TEXT, last_failure_error TEXT,"
         " created_at INTEGER, tenant TEXT, workspace TEXT, max_runtime TEXT,"
         " started_at INTEGER, last_heartbeat_at INTEGER, max_runtime_seconds INTEGER)")


# ───────────────────────────────── стенд ─────────────────────────────────

@pytest.fixture()
def stand(project: Path, hermes_stub: Path, monkeypatch, tmp_path: Path) -> Path:
    """Стенд тика: проект с движком, поддельная борда, подменённые часы.

    `require_prompt: true` — умолчание движка и вход случая T6: без строгого режима
    ни заказа карточки постановки, ни стопа `prompt_missing` не будет.
    """
    for name in ("PIPELINE_CONFIG", "PIPELINE_PLANS", "PIPELINE_STATE_DIR", "PIPELINE_BOARD"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes-home"))
    (tmp_path / "hermes-home").mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    (tmp_path / "local").mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(gate, "_now", lambda: NOW)
    raw = json.loads((project / "pipeline.json").read_text(encoding="utf-8"))
    raw["require_prompt"] = True
    raw["notify"] = {"enabled": False}
    (project / "pipeline.json").write_text(json.dumps(raw, ensure_ascii=False),
                                           encoding="utf-8")
    return project


def load_cfg(root: Path, **overrides) -> config_mod.Config:
    """Конфиг временного проекта с правками `pipeline.json`."""
    raw = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    raw.update(overrides)
    (root / "pipeline.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    return config_mod.load(root)


def seed_prompt_card(db: Path, card_id: str = "t_wait", *, status: str = "ready",
                     age_minutes: int = 61, plan: str = "1",
                     step: str = "S1") -> None:
    """Карточка постановки шага: ключ `planloop:<план>:<шаг>:prompt`, возраст — `created_at`."""
    con = sqlite3.connect(db)
    try:
        con.executescript(TASKS)
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee,"
                    " idempotency_key, created_at, started_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (card_id, f"постановка {step}", status, "prompter",
                     f"planloop:{plan}:{step}:prompt", int(NOW) - age_minutes * 60, None))
        con.commit()
    finally:
        con.close()


def state_path(root: Path, plan: str = "1") -> Path:
    return Path(root) / ".pipeline" / "state" / f"plan_{plan}_state.json"


def read_state(root: Path) -> dict:
    path = state_path(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write_state(root: Path, data: dict) -> None:
    path = state_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def stop_file(root: Path, plan: str = "1") -> Path:
    return Path(root) / ".pipeline" / "state" / f"plan_{plan}_stop.json"


def prompt_cards(db: Path) -> list[str]:
    con = sqlite3.connect(db)
    try:
        con.executescript(TASKS)
        rows = con.execute("SELECT id FROM tasks WHERE idempotency_key LIKE"
                           " 'planloop:1:S1:prompt%'").fetchall()
    finally:
        con.close()
    return [str(r[0]) for r in rows]


# ─────────────── T1: восемь тиков по живой `ready`-карточке ───────────────

def test_eight_ticks_on_live_card_are_waiting(stand: Path, hermes_stub: Path):
    """T1. Живая карточка постановки: восемь тиков — восемь ожиданий, следов повтора нет."""
    cfg = load_cfg(stand)
    seed_prompt_card(hermes_stub)

    results = [gate.tick(cfg) for _ in range(8)]

    for number, result in enumerate(results, 1):
        assert result["decision"]["action"] == "waiting", f"тик {number}"
        assert result["applied"] is False, f"тик {number}"
        assert result["decision"]["step"] == "S1"
    state = read_state(stand)
    # Ожидание — не действие: счётчика повторов нет, сторож простоя не запущен.
    assert "action_streak" not in state
    for key in ("waiting_since", "waiting_reason", "waiting_key"):
        assert key not in state
    # Поле ожидания — ровно два ключа (Д5): шаг и карточка, без `since` и порога.
    assert state.get("prompt_wait") == {"step": "S1", "card": "t_wait"}
    assert set(state["prompt_wait"]) == {"step", "card"}
    # Ни стопа, ни строк ожидания в журнале действий.
    assert not stop_file(stand).is_file()
    assert [a for a in (state.get("last_actions") or []) if a.get("action") == "waiting"] == []
    # Повторного заказа не было: карточка постановки в борде одна.
    assert prompt_cards(hermes_stub) == ["t_wait"]


# ──────────────────── T2: упавшая карточка — прежний заказ ────────────────────

def test_crashed_prompt_card_keeps_create_step(stand: Path, hermes_stub: Path):
    """T2. Карточка `crashed` — не живая: решение прежнее, `create_step`."""
    cfg = load_cfg(stand)
    seed_prompt_card(hermes_stub, status="crashed", age_minutes=5)

    decision = gate.decide(gate.build_ctx(gate.resolve_paths(cfg, "1")))

    assert decision["action"] == "create_step"
    assert decision.get("card") is None


# ──────────────── T3: файл постановки появился — заказ шага ────────────────

def test_prompt_file_appeared_orders_step_and_clears_wait(stand: Path, hermes_stub: Path):
    """T3. Постановка на месте — карточка шага, а засеянное поле ожидания снято действием."""
    cfg = load_cfg(stand, prompt_review="never")
    seed_prompt_card(hermes_stub)
    prompts = stand / "docs" / "prompts"
    prompts.mkdir(parents=True, exist_ok=True)
    (prompts / "2026-12-12_1-S1_prompt.md").write_text("# постановка шага S1\n",
                                                        encoding="utf-8")
    write_state(stand, {"prompt_wait": {"step": "S1", "card": "t_wait"}})

    result = gate.tick(cfg)

    assert result["decision"]["action"] == "create_step"
    assert result["decision"].get("card") is None
    assert result["applied"] is True
    # Первое применённое действие снимает ожидание: ключа в состоянии нет.
    assert "prompt_wait" not in read_state(stand)


# ─────────────── T4: 61 минута при пороге `ready_stranded_minutes` 30 ───────────────

def test_stranded_mark_uses_keeper_counter_and_threshold(stand: Path, hermes_stub: Path):
    """T4. Возраст от `last_event`, порог из `watchdog`; порог 0 — пометки нет."""
    cfg = load_cfg(stand)
    seed_prompt_card(hermes_stub)

    decision = gate.decide(gate.build_ctx(gate.resolve_paths(cfg, "1")))

    assert decision["action"] == "waiting"
    assert decision["minutes"] == 61
    assert decision["stranded"] is True
    assert "61" in decision["reason"]
    assert "ready_stranded" in decision["reason"]
    assert "порог 30 мин" in decision["reason"]

    # Вид выключен порогом `0`: ожидание есть, пометки простоя нет.
    cfg0 = load_cfg(stand, watchdog={"ready_stranded_minutes": 0})
    decision0 = gate.decide(gate.build_ctx(gate.resolve_paths(cfg0, "1")))

    assert decision0["action"] == "waiting"
    assert decision0["minutes"] == 61
    assert decision0["stranded"] is False
    assert "простой" not in decision0["reason"]


# ─────────────── T5: `--status` называет то же ожидание тем же числом ───────────────

def test_status_line_names_same_minutes(stand: Path, hermes_stub: Path):
    """T5. Строка статуса берёт карточку и минуты из решения, а не пересчитывает их."""
    cfg = load_cfg(stand)
    seed_prompt_card(hermes_stub)

    ctx = gate.build_ctx(gate.resolve_paths(cfg, "1"))
    decision = gate.decide(ctx)
    text = gate.status_text(ctx, decision)

    assert "ждёт 61 мин" in decision["reason"]
    assert "Ожидание постановки: карточка t_wait, ждёт 61 мин" in text


# ───────────── T6: карточки нет — прежнее поведение вместе с переходом ─────────────

def test_no_card_orders_prompt_then_waits(stand: Path, hermes_stub: Path):
    """T6. Первый тик заказывает постановку и пишет стоп, второй — снимает и ждёт, третий — ждёт."""
    cfg = load_cfg(stand)

    first = gate.tick(cfg)

    assert first["decision"]["action"] == "create_step"
    order = json.loads(stop_file(stand).read_text(encoding="utf-8"))
    assert order["code"] == "prompt_missing"
    assert order["kind"] == "incident"
    assert "нет постановки шага S1" in order["reason"]
    created = prompt_cards(hermes_stub)
    assert len(created) == 1

    second = gate.tick(cfg)

    assert not stop_file(stand).is_file()
    assert second["incident_cleared"] is True
    assert second["decision"]["action"] == "waiting"
    assert second["decision"]["card"] == created[0]
    # Текст снятия стопа остаётся в `cleared`, а не в причине решения.
    assert "стоп-причина снята" not in second["decision"]["reason"]
    assert "постановка в очереди: карточка" in second["decision"]["reason"]
    assert "ждёт" in second["decision"]["reason"]
    assert read_state(stand).get("prompt_wait") == {"step": "S1", "card": created[0]}

    third = gate.tick(cfg)

    assert third["decision"]["action"] == "waiting"
    assert "постановка в очереди: карточка" in third["decision"]["reason"]
    assert not stop_file(stand).is_file()
    # Повторного заказа нет: карточка постановки по-прежнему одна.
    assert prompt_cards(hermes_stub) == created
