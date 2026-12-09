# -*- coding: utf-8 -*-
"""Очередь одного дерева: пока идёт шаг одного плана, шаг другого ждёт.

Правило: базовое решение `create_step` подменяется на `queue_wait`, если в борде
есть живая карточка шага другого плана (статус вне `gate.TERMINAL`, включая
`ready`). Ожидание пишется строкой в `.pipeline/state/queue.json`, снимается само
на тике, где чужой шаг закрылся; дольше `queue_wait_limit` — стоп владельцу.
Ключ `one_step_per_repo: false` выключает правило целиком.

Девять случаев Б7 (Т1–Т9) плюс случаи круга правок 1: чужой повтор `:step:<N>`,
эскалация своей убитой попытки при занятом дереве, снятие инцидентного стопа и
`null` в строгих ключах. Стенд — как у соседей:
две плановые дорожки файлами планов (`make_project` + `write_approval`), поддельная
борда `hermes_stub`, часы — подменой `gate._now`, как в `test_artifact_first.py`.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

import config as config_mod
import gate
import step_metrics
from engine_kit import PLAN, cards, write_approval

#: Момент «сейчас»: один на файл — иначе «13 часов ожидания» в двух тестах означали бы разное.
NOW = 1_900_000_000.0
#: Предел ожидания из умолчаний: 12 часов.
LIMIT = 12 * 3600

#: Схема поддельной борды: колонки заглушки `hermes` (`stub_hermes.SCHEMA`) плюс
#: `started_at` и `max_runtime_seconds` — их читает `gate.read_cards`, и по возрасту
#: карточки правило называет, сколько чужой шаг в работе.
TASKS = ("CREATE TABLE IF NOT EXISTS tasks ("
         " id TEXT PRIMARY KEY, title TEXT, status TEXT DEFAULT 'ready', assignee TEXT,"
         " idempotency_key TEXT, completed_at INTEGER, result TEXT, last_failure_error TEXT,"
         " created_at INTEGER, tenant TEXT, workspace TEXT, max_runtime TEXT,"
         " started_at INTEGER, max_runtime_seconds INTEGER)")


# ───────────────────────────────── стенд ─────────────────────────────────

@pytest.fixture()
def stand(project: Path, hermes_stub: Path, monkeypatch, tmp_path: Path) -> Path:
    """Стенд тика: проект с движком, поддельная борда, подменённые часы.

    `HERMES_HOME`/`LOCALAPPDATA` подменяются, иначе страж читал бы логи настоящего
    хоста (бюджет попытки), и числа теста зависели бы от машины.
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
    raw["require_prompt"] = False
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


def two_plans(stand: Path, **overrides) -> config_mod.Config:
    """Две плановые дорожки в одной борде: план 2 дописывается файлом и утверждается."""
    plans = stand / "docs" / "plans"
    (plans / "2-demo.md").write_text(PLAN, encoding="utf-8")
    write_approval(stand, plans / "2-demo.md")
    return load_cfg(stand, driven_plans=["1", "2"], max_actions=1, **overrides)


def seed_step(db: Path, card_id: str = "t_foreign", *, plan: str = "2", step: str = "S1",
              status: str = "running", started_ago: int = 3600,
              attempt: int | None = None) -> None:
    """Карточка шага чужого плана: её и видит правило держателем дерева.

    `attempt` — номер эскалированной попытки (17-S4): её ключ `planloop:<план>:<шаг>:step:<N>`
    — такая же карточка шага, и дерево она держит наравне с первой.
    """
    key = f"planloop:{plan}:{step}:step" + (f":{attempt}" if attempt else "")
    con = sqlite3.connect(db)
    try:
        con.executescript(TASKS)
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee,"
                    " idempotency_key, created_at, started_at, max_runtime_seconds)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (card_id, f"шаг {step}", status, "demo", key,
                     int(NOW) - LIMIT, int(NOW) - started_ago, 3600))
        con.commit()
    finally:
        con.close()


def seed_killed(stand: Path, db: Path, card_id: str = "t_own", *,
                plan: str = "1", step: str = "S1") -> None:
    """Убитая по лимиту карточка шага своего плана: вход правила эскалации (17-S4)."""
    con = sqlite3.connect(db)
    try:
        con.executescript(TASKS)
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee,"
                    " idempotency_key, created_at, started_at, max_runtime_seconds)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (card_id, f"шаг {step}", "timed_out", "demo",
                     f"planloop:{plan}:{step}:step", int(NOW) - LIMIT,
                     int(NOW) - 3600, 10800))
        con.commit()
    finally:
        con.close()


def seed_attempt(stand: Path, card_id: str = "t_own", *, plan: str = "1",
                 step: str = "S1") -> None:
    """Строка метрики убитой попытки — то, что записал бы тик убийства (17-S4)."""
    cfg = config_mod.load(stand)
    path = step_metrics.metrics_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = {"plan": plan, "step": step, "card": card_id, "card_kind": "step",
            "run_id": "1", "killed_by": "runtime", "limit_s": 10800,
            "model": "m-1", "body_sha": "a" * 64, "method": False,
            "wall_ms": 10_802_000, "attempt": 1, "stall": False, "stall_tool": "",
            "stall_s": 0, "ts": int(NOW) - 200}
    path.write_text(json.dumps(line, ensure_ascii=False) + "\n", encoding="utf-8")


def write_stop_file(root: Path, *, kind: str = "incident",
                    reason: str = "инцидент: чужой прогон не закрылся") -> Path:
    """Стоп-флаг плана 1: инцидентный стоп снимает сам страж, владельческий — нет."""
    path = stop_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"reason": reason, "code": "gate_stop", "source": "gate",
                                "kind": kind, "at": "01.01.2026 00:00:00"},
                               ensure_ascii=False), encoding="utf-8")
    return path


def set_status(db: Path, card_id: str, status: str) -> None:
    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE tasks SET status = ?, completed_at = ? WHERE id = ?",
                    (status, int(NOW) if status == "done" else None, card_id))
        con.commit()
    finally:
        con.close()


def queue_file(root: Path) -> Path:
    return Path(root) / ".pipeline" / "state" / "queue.json"


def read_queue(root: Path) -> dict:
    path = queue_file(root)
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def write_queue(root: Path, data: dict) -> None:
    path = queue_file(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def stop_file(root: Path, plan_id: str = "1") -> Path:
    return Path(root) / ".pipeline" / "state" / f"plan_{plan_id}_stop.json"


def keys(db: Path, plan: str = "1") -> list[str]:
    return [str(c["key"]) for c in cards(db) if str(c["key"]).startswith(f"planloop:{plan}:")]


# ─────────────────────────── Т1–Т2: ожидание и снятие ───────────────────────────

def test_foreign_step_running_waits(stand: Path, hermes_stub: Path):
    """Т1. Чужой шаг в работе: решение `queue_wait`, ни карточки, ни постановки."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")

    result = gate.tick(cfg)

    assert result["decision"]["action"] == "queue_wait"
    assert keys(hermes_stub) == []
    entry = read_queue(stand)["1"]
    assert entry["step"] == "S1"
    assert entry["waits_for"] == "2-S1"
    assert entry["holder_plan"] == "2"
    assert entry["holder_card"] == "t_foreign"
    assert isinstance(entry["since"], int)
    assert not stop_file(stand).is_file()


def test_queue_releases_after_foreign_done(stand: Path, hermes_stub: Path):
    """Т2. Чужой шаг закрылся: на следующем тике карточка шага заказана, строка снята."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")
    gate.tick(cfg)
    assert "1" in read_queue(stand)          # ожидание записано до закрытия чужого шага

    set_status(hermes_stub, "t_foreign", "done")
    gate.tick(cfg)

    assert "planloop:1:S1:step" in keys(hermes_stub, "1")
    assert "1" not in read_queue(stand)
    # Опустевший файл очереди удаляется, а не остаётся пустым объектом (Д5, F4 круга 1).
    assert not queue_file(stand).is_file()


# ────────────────────────────── Т3: предел ожидания ──────────────────────────────

def test_wait_over_limit_stops_owner(stand: Path, hermes_stub: Path):
    """Т3. Ожидание сверх `queue_wait_limit`: стоп владельцу `queue_stuck`, карточки нет."""
    cfg = two_plans(stand, queue_wait_limit="12h")
    seed_step(hermes_stub, status="running")
    write_queue(stand, {"1": {"step": "S1", "waits_for": "2-S1", "holder_plan": "2",
                              "holder_card": "t_foreign", "since": int(NOW) - 13 * 3600}})

    gate.tick(cfg)

    stop = json.loads(stop_file(stand).read_text(encoding="utf-8"))
    assert stop["kind"] == "owner"
    assert stop["code"] == "queue_stuck"
    assert "очередь не движется" in stop["reason"]
    assert "2-S1" in stop["reason"]
    assert "13" in stop["reason"]
    assert keys(hermes_stub, "1") == []


def test_zero_limit_never_stops(stand: Path, hermes_stub: Path):
    """Т3 (продолжение): `0h` — предела нет, ожидание не превращается в стоп."""
    cfg = two_plans(stand, queue_wait_limit="0h")
    seed_step(hermes_stub, status="running")
    write_queue(stand, {"1": {"step": "S1", "waits_for": "2-S1", "holder_plan": "2",
                              "holder_card": "t_foreign", "since": int(NOW) - 40 * 3600}})

    gate.tick(cfg)

    assert not stop_file(stand).is_file()
    assert read_queue(stand)["1"]["since"] == int(NOW) - 40 * 3600


# ─────────────────────── Т4–Т6: `ready` держит, простой и ключ ───────────────────────

def test_ready_foreign_card_holds_tree(stand: Path, hermes_stub: Path):
    """Т4. Карточка в `ready` (воркер не взял) держит дерево наравне с `running`."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="ready")

    gate.tick(cfg)

    assert keys(hermes_stub, "1") == []
    assert read_queue(stand)["1"]["waits_for"] == "2-S1"


def test_wait_is_not_a_stall(stand: Path, hermes_stub: Path):
    """Т5. Три тика ожидания: нет стопа, `since` не сдвинулся, причина тика про ожидание."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")

    gate.tick(cfg)
    since = read_queue(stand)["1"]["since"]
    gate.tick(cfg)
    third = gate.tick(cfg)

    assert not stop_file(stand).is_file()
    assert read_queue(stand)["1"]["since"] == since
    assert "ждёт закрытия" in third["reason"]
    assert "2-S1" in third["reason"]


def test_rule_can_be_switched_off(stand: Path, hermes_stub: Path):
    """Т6. `one_step_per_repo: false` — правила нет: карточка заказана, файла нет."""
    cfg = two_plans(stand, one_step_per_repo=False)
    seed_step(hermes_stub, status="running")

    gate.tick(cfg)

    assert "planloop:1:S1:step" in keys(hermes_stub, "1")
    assert not queue_file(stand).is_file()


# ──────────────────────────── Т7: ключи конфигурации ────────────────────────────

def test_config_keys_are_strict(stand: Path):
    """Т7. Длительность разбирается в секунды, мусор — `ConfigError` с именем ключа."""
    assert load_cfg(stand).one_step_per_repo is True
    assert load_cfg(stand, queue_wait_limit="12h").queue_wait_limit == LIMIT
    assert load_cfg(stand, queue_wait_limit="720m").queue_wait_limit == LIMIT
    assert load_cfg(stand, queue_wait_limit="0h").queue_wait_limit == 0
    assert load_cfg(stand, one_step_per_repo=False).one_step_per_repo is False

    with pytest.raises(config_mod.ConfigError) as exc:
        load_cfg(stand, queue_wait_limit="12")
    assert "queue_wait_limit" in str(exc.value)

    with pytest.raises(config_mod.ConfigError) as exc:
        load_cfg(stand, one_step_per_repo="false")
    assert "one_step_per_repo" in str(exc.value)

    # Явный `null` — ошибка, а не умолчание: PLAN-FORMAT §7 обещает `ConfigError`,
    # а умолчание приходит из `DEFAULTS`, не из ветки `None` (F3 круга 1).
    with pytest.raises(config_mod.ConfigError) as exc:
        load_cfg(stand, one_step_per_repo=None, queue_wait_limit="12h")
    assert "one_step_per_repo" in str(exc.value)

    with pytest.raises(config_mod.ConfigError) as exc:
        load_cfg(stand, one_step_per_repo=True, queue_wait_limit=None)
    assert "queue_wait_limit" in str(exc.value)


# ──────────────────────── Т8–Т9: статус и молчание правила ────────────────────────

def test_status_shows_queue_and_writes_nothing(stand: Path, hermes_stub: Path):
    """Т8. `--status`: решение `queue_wait`, строка «Очередь дерева», на диск — ничего."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")

    result = gate.run_gate(gate.resolve_paths(cfg, "1"), execute=False)

    assert result["decision"]["action"] == "queue_wait"
    assert "Очередь дерева" in result["status"]
    assert "2-S1" in result["status"]
    assert not queue_file(stand).is_file()


STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": ""}


def ctx(**kw) -> dict:
    """Синтетическое состояние тика — как в `test_gate_decide.py`, без файлов и борды."""
    base = {"next": dict(STEP), "cards": [], "prev_cards": [], "closed": [],
            "prev_closed": None, "prev_verdict": None, "stop": None, "hold": [],
            "verdict": None, "journal_closed": False, "plan_id": "1"}
    base.update(kw)
    return base


def test_rule_silent_without_repo_cards():
    """Т9. Нет `repo_cards` в `ctx` (синтетика, golden) — правило молчит, решение прежнее.

    Та же синтетика с чужим живым шагом в `repo_cards` даёт ожидание: правило читает
    только `ctx`, файлов и борды не касается.
    """
    assert gate.decide(ctx())["action"] == "create_step"

    foreign = {"id": "t_x", "status": "running", "key": "planloop:2:S1:step",
               "created_at": 1, "started_at": 1}
    decision = gate.decide(ctx(repo_cards=[foreign], one_step_per_repo=True,
                               queue_wait_limit=0, queue={}, now=int(NOW)))
    assert decision["action"] == "queue_wait"
    assert decision["waits_for"] == "2-S1"


# ─────────── круг 1: держатель-повтор, эскалация и снятие стопа ───────────

def test_foreign_escalated_step_holds_tree(stand: Path, hermes_stub: Path):
    """F1. Чужой повтор `planloop:2:S1:step:2` — та же карточка шага: дерево занято."""
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running", attempt=2)

    gate.tick(cfg)

    assert keys(hermes_stub, "1") == []
    assert read_queue(stand)["1"]["waits_for"] == "2-S1"

    # На чистом решении тот же ключ тоже держит дерево: вид карточки — `card_of`.
    foreign = {"id": "t_x", "status": "running", "key": "planloop:2:S1:step:2",
               "created_at": 1, "started_at": 1}
    decision = gate.decide(ctx(repo_cards=[foreign], one_step_per_repo=True,
                               queue_wait_limit=0, queue={}, now=int(NOW)))
    assert decision["action"] == "queue_wait"


def test_escalation_waits_when_tree_busy(stand: Path, hermes_stub: Path):
    """F1. Эскалация убитой попытки при живом чужом шаге — ожидание, карточки нет.

    Карточку шага заказывает не только `create_step`: повтор убитой по лимиту попытки
    (`escalate_attempt`) делает то же самое и обязан уважать правило очереди.
    """
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")
    seed_killed(stand, hermes_stub)
    seed_attempt(stand)
    # Вход правила: база не `create_step`, а эскалация убитой попытки — иначе тест
    # проверял бы обычную ветку очереди, а не её применение на пути `escalate_attempt`.
    assert gate.decide(gate.build_ctx(gate.resolve_paths(cfg, "1")))["action"] \
        == "escalate_attempt"

    result = gate.tick(cfg)

    assert result["decision"]["action"] == "queue_wait"
    assert "planloop:1:S1:step:2" not in keys(hermes_stub, "1")
    assert read_queue(stand)["1"]["waits_for"] == "2-S1"


def test_incident_clear_wait_is_not_a_stall(stand: Path, hermes_stub: Path):
    """F2. Снятие инцидентного стопа при живом чужом шаге — ожидание, а не зависание.

    `queue_wait` из пересчёта после `clear_incident` не должно доходить до ветви
    «действие не применилось» и до счётчика `action_streak`: причина тика — ожидание.
    """
    cfg = two_plans(stand)
    seed_step(hermes_stub, status="running")
    write_stop_file(stand)
    # Вход ветви: `decide` даёт `create_step` со снятием инцидента; после `clear_stop`
    # пересчёт в `run_gate` даёт `queue_wait` — ровно тот путь, который чинится.
    pending = gate.decide(gate.build_ctx(gate.resolve_paths(cfg, "1")))
    assert pending["action"] == "create_step" and pending.get("clear_incident") is True

    result = gate.tick(cfg)

    assert result["decision"]["action"] == "queue_wait"
    assert "ждёт закрытия" in result["reason"]
    assert keys(hermes_stub, "1") == []
    assert not stop_file(stand).is_file()
    state_path = Path(stand) / ".pipeline" / "state" / "plan_1_state.json"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    assert "action_streak" not in state


def test_load_queue_rejects_non_object(stand: Path):
    """F5. JSON не-объект в `queue.json` — `GateError` с путём, а не «очередь пуста»."""
    cfg = two_plans(stand)
    p = gate.resolve_paths(cfg, "1")
    path = queue_file(stand)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("[1, 2]", encoding="utf-8")

    with pytest.raises(gate.GateError) as exc:
        gate.load_queue(p)
    assert "queue.json" in str(exc.value)
