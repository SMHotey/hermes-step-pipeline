# -*- coding: utf-8 -*-
"""Ожидание слота видно, а симптомы смотрителя не стоят в общей очереди (план 23, S4).

Основание: 10.12 карточка постановки 22-S4 стояла в `ready` 44 минуты, и в выводе стража
этого не было; три карточки-симптома смотрителя висели за тем же единственным слотом доски,
что и работа. 14.12 на борде `gapaudit` так накопилось 95 карточек-симптомов (CONTEXT §8).

Пять случаев плана:

1. `ready`-карточка конвейера возрастом 40 минут даёт строку «Ожидание слота: карточка ИД
   ждёт слота N мин» в выводе `--status`;
2. та же карточка — одно и то же число минут в причине решения `waiting` и в строке
   «Ожидание постановки» шага S3 (Д5: сверяются эти две величины, хотя новая строка
   называет самую старую голодающую карточку — соседнюю);
3. `ready`-карточка возрастом 5 минут строки не даёт; порог `0` выключает вид целиком;
4. карточка-симптом смотрителя создаётся с `--priority` выше шагового нуля и не выше
   владельческой единицы;
5. канал карточки недоступен — уходит вызов `notify`, а обход несёт запись `card_notify`.

Стенд — как у соседей `test_waiting_decision.py`, `test_queue_per_repo.py` (проект с
движком, поддельная борда `hermes_stub`, часы — подменой `gate._now`) и
`test_keeper_cron_incident.py` (`keeper_heal.hourly` с `FakeRun`, запоминающим argv).
"""
from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE  # noqa: F401 - движок на sys.path ставит engine_kit

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import gate  # noqa: E402
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402

import pytest  # noqa: E402

#: Момент «сейчас» для стража: один на файл, иначе «40 минут» значили бы разное.
NOW = 1_900_000_000.0

#: Момент обхода смотрителя — полдень, как у соседа: окно паузы по расписанию не в игре.
KEEPER_NOW = datetime(2026, 12, 9, 12, 0).timestamp()

#: Схема поддельной борды: колонки заглушки `hermes` (`stub_hermes.SCHEMA`) плюс те, что
#: читает `gate.read_cards` для возраста карточки, — `started_at`, `last_heartbeat_at`,
#: `max_runtime_seconds`.
TASKS = ("CREATE TABLE IF NOT EXISTS tasks ("
         " id TEXT PRIMARY KEY, title TEXT, status TEXT DEFAULT 'ready', assignee TEXT,"
         " idempotency_key TEXT, completed_at INTEGER, result TEXT, last_failure_error TEXT,"
         " created_at INTEGER, tenant TEXT, workspace TEXT, max_runtime TEXT,"
         " started_at INTEGER, last_heartbeat_at INTEGER, max_runtime_seconds INTEGER)")


# ───────────────────────────────── стенд ─────────────────────────────────

@pytest.fixture()
def stand(project: Path, hermes_stub: Path, monkeypatch, tmp_path: Path) -> Path:
    """Стенд тика: проект с движком, поддельная борда, подменённые часы."""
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


def seed_card(db: Path, card_id: str, key: str, *, status: str = "ready",
              age_minutes: int = 40, assignee: str = "pipeline") -> None:
    """Карточка конвейера в поддельной борде: ключ `planloop:<план>:…`, возраст — `created_at`."""
    con = sqlite3.connect(db)
    try:
        con.executescript(TASKS)
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee,"
                    " idempotency_key, created_at, started_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (card_id, f"карточка {card_id}", status, assignee,
                     f"planloop:{key}", int(NOW) - age_minutes * 60, None))
        con.commit()
    finally:
        con.close()


def status_of(root: Path) -> dict:
    """Вывод `--status` без записи на диск: словарь `run_gate(execute=False)`."""
    cfg = config_mod.load(root)
    return gate.run_gate(gate.resolve_paths(cfg, "1"), execute=False)


class FakeRun:
    """Подмена `state.run`: argv записывается, ответ на создание карточки задаётся тестом."""

    def __init__(self, create_out: str = "t_abc12345", create_rc: int = 0) -> None:
        self.create_out = create_out
        self.create_rc = create_rc
        self.calls: list[list[str]] = []

    def __call__(self, cmd, timeout=None):
        cmd = list(cmd)
        self.calls.append(cmd)
        if "create" in cmd:
            return SimpleNamespace(returncode=self.create_rc,
                                   stdout=self.create_out if not self.create_rc else "",
                                   stderr="" if not self.create_rc else "борда недоступна")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def created(self) -> list[list[str]]:
        """Только вызовы создания карточки."""
        return [call for call in self.calls if "create" in call]


class FakeProbe:
    """Подмена проверки живости панели: панель не поднята."""

    def __call__(self, host: str, port: int) -> bool:
        return False


class FakeNotify:
    """Подмена отправки владельцу: собирает тексты, отвечает по сценарию."""

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.texts: list[str] = []

    def __call__(self, cfg, text) -> bool:
        self.texts.append(text)
        return self.ok


def symptom(kind: str = "git_dirty", address: str = "repo") -> dict:
    """Симптом по схеме сканера: severity и healable — из `keeper_scan.KIND_RULES`."""
    severity, healable = keeper_scan.KIND_RULES[kind]
    return {"project": "demo",
            "symptom_id": keeper_scan.symptom_id("demo", kind, address),
            "kind": kind, "severity": severity, "address": address,
            "evidence": f"замер {address}", "healable": bool(healable)}


def set_apply(project: Path) -> None:
    """Подтверждение владельца `keeper.on`: без него обход идёт в dry-run."""
    path = project / ".pipeline" / "state" / keeper_heal.ON_MARKER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")


def run_hourly(project: Path, symptoms: list[dict], run: FakeRun) -> dict:
    """Один часовой обход с готовыми симптомами: скан и сеть не нужны."""
    cfg = config_mod.load(project)
    return keeper_heal.hourly(cfg, symptoms=symptoms, now=KEEPER_NOW, run=run,
                              probe=FakeProbe(), hermes="/fake/hermes")


# ───────────── случай 1: `ready` 40 минут — строка ожидания слота ─────────────

def test_ready_card_waits_for_slot_in_status(stand: Path, hermes_stub: Path):
    """Случай 1. Сорок минут в `ready` — в `--status` есть строка «ждёт слота» с минутами."""
    seed_card(hermes_stub, "t_starve", "1:S1:step", age_minutes=40)

    result = status_of(stand)

    assert "Ожидание слота: карточка t_starve ждёт слота 40 мин" in result["status"]


# ──── случай 2: одно число минут в причине решения и в строках S3, хвост «ещё 1» ────

def test_slot_line_and_waiting_reason_share_minutes(stand: Path, hermes_stub: Path):
    """Случай 2. Минуты карточки постановки в причине решения и в строке S3 — одно число.

    Новая строка называет самую старую голодающую карточку, а это соседняя (90 минут),
    поэтому её минуты с причиной решения не сверяются — сверяются строки шага S3 (Д5).
    """
    seed_card(hermes_stub, "t_prompt", "1:S1:prompt", age_minutes=40, assignee="prompter")
    seed_card(hermes_stub, "t_old", "1:S2:step", age_minutes=90)
    cfg = config_mod.load(stand)

    ctx = gate.build_ctx(gate.resolve_paths(cfg, "1"))
    decision = gate.decide(ctx)
    text = gate.status_text(ctx, decision)

    assert decision["action"] == "waiting"
    assert decision["minutes"] == 40
    assert "ждёт 40 мин" in decision["reason"]
    assert "Ожидание постановки: карточка t_prompt, ждёт 40 мин" in text
    assert ("Ожидание слота: карточка t_old ждёт слота 90 мин"
            "; ещё 1 карточка в ready") in text


# ───────────────── случай 3: `ready` 5 минут — строки нет ─────────────────

def test_recent_ready_card_gives_no_line(stand: Path, hermes_stub: Path):
    """Случай 3. Пять минут в `ready` — строки ожидания слота нет (порог 30 минут)."""
    seed_card(hermes_stub, "t_fresh", "1:S1:step", age_minutes=5)

    result = status_of(stand)

    assert "ждёт слота" not in result["status"]


def test_zero_threshold_switches_view_off(stand: Path, hermes_stub: Path):
    """Случай 3 (граница). Порог `0` выключает вид целиком: строки нет и у старой карточки."""
    seed_card(hermes_stub, "t_starve", "1:S1:step", age_minutes=40)
    load_cfg(stand, watchdog={"ready_stranded_minutes": 0})

    result = status_of(stand)

    assert "ждёт слота" not in result["status"]


# ── случай 4: приоритет карточки-симптома — выше шагового, не выше владельческого ──

def test_symptom_card_gets_priority_above_step(stand: Path):
    """Случай 4. В argv создания есть `--priority 1`; обе границы закрыты константой."""
    run = FakeRun()

    result = run_hourly(stand, [symptom()], run)

    created = run.created()
    assert len(created) == 1
    argv = created[0]
    assert "--priority" in argv
    assert argv[argv.index("--priority") + 1] == "1"
    # Заголовок остаётся первым словом после `create`: флаг приоритета его не съедает.
    assert argv[argv.index("create") + 1].startswith("[смотритель]")
    assert keeper_heal.KEEPER_CARD_PRIORITY == 1
    # Выше шагового `0` и не выше владельческого `1` — обе границы правила.
    assert 0 < keeper_heal.KEEPER_CARD_PRIORITY <= 1
    # Канал карточки в порядке: сообщения нет, ключ есть и он список.
    assert result["card"] == "t_abc12345"
    assert result["card_notify"] == []


# ──────── случай 5: канал карточки недоступен — владельцу уходит `notify` ────────

def test_unavailable_card_channel_calls_notify(stand: Path, monkeypatch):
    """Случай 5. CLI отказал: одна запись `card_notify` и один вызов канала владельцу."""
    set_apply(stand)                              # без `keeper.on` обход идёт в dry-run
    sent = FakeNotify()
    monkeypatch.setattr(keeper_heal, "notify_owner", sent)
    run = FakeRun(create_rc=1)

    result = run_hourly(stand, [symptom()], run)

    assert result["card"] == ""
    records = result["card_notify"]
    assert isinstance(records, list) and len(records) == 1
    record = records[0]
    assert record["причина"] == "sent"
    assert record["отправлено"] is True
    assert "карточка не создана" in record["текст"]
    assert "симптомов 1" in record["текст"]
    assert len(sent.texts) == 1
    assert sent.texts[0] == record["текст"]


def test_blocked_kind_does_not_double_owner_message(stand: Path, monkeypatch):
    """Случай 5 (граница). Свой канал S6 уже сказал — общего сообщения нет: одно за прогон."""
    set_apply(stand)
    sent = FakeNotify()
    monkeypatch.setattr(keeper_heal, "notify_owner", sent)
    run = FakeRun(create_rc=1)

    result = run_hourly(stand, [symptom("card_blocked_owner", "t_blk30")], run)

    assert result["card"] == ""
    assert result["blocked_notify"][0]["причина"] == "sent"
    assert result["card_notify"] == []
    assert len(sent.texts) == 1
    assert "unblock" in sent.texts[0]
