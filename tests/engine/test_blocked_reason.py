# -*- coding: utf-8 -*-
"""Блокировка без причины и висящая блокировка видны владельцу (план 20, S6).

Живой замер 01.12.2026: карточка `t_929ab424` висела в `blocked` 205 ч, `t_c40ce1d6` —
95 ч. Стоп-флаг писал «карточка шага t_929ab424 в статусе blocked: » без текста, сканер
видел такие карточки общим видом `card_stuck` (без починки и без адресата), а владелец не
узнавал о блокировке сутками.

Три части продукта и три группы тестов:

1. `gate.card_failure_detail` называет причину по порядку `block_kind` → `last_failure_error`
   → `error` → `result`, а при пустоте честно говорит «причина блокировки не записана» и
   даёт команду разбора `kanban show` (Т1–Т6).
2. `keeper_scan` отдаёт вид `card_blocked_owner` для карточки в `blocked` старше порога
   `notify.blocked_age_minutes` (60 мин с шага 24-S5; было сутками константой) (B1–B3).
3. `keeper_heal.notify_blocked` уведомляет владельца не чаще раза в календарные сутки, в
   dry-run — строкой без отправки, а отказ канала пишется исходом `failed` (Т10–Т12).

Стенд — как у соседей: фикстура `project` из `conftest`, своя борда через
`PIPELINE_KANBAN_DB`, фиксированный `NOW`, подмена `keeper_heal.notify_owner`.
"""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine_kit import ENGINE, make_project  # noqa: F401 - фикстура `project` из conftest

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import gate  # noqa: E402
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

HOUR = 3600

#: Схема «живой» борды: колонка `block_kind` есть не во всех версиях ядра, поэтому
#: чтение обязано быть терпимым к схеме, а тесты проверяют оба случая.
BOARD_SCHEMA = """
CREATE TABLE tasks (id TEXT PRIMARY KEY, title TEXT, status TEXT, assignee TEXT,
                    created_at INTEGER, started_at INTEGER, completed_at INTEGER,
                    last_heartbeat_at INTEGER, idempotency_key TEXT, tenant TEXT,
                    block_kind TEXT, last_failure_error TEXT, result TEXT);
CREATE TABLE task_events (task_id TEXT, run_id TEXT, kind TEXT, payload TEXT,
                          created_at INTEGER);
CREATE TABLE task_runs (task_id TEXT, status TEXT, last_heartbeat_at INTEGER,
                        started_at INTEGER, ended_at INTEGER, error TEXT);
"""


@pytest.fixture(autouse=True)
def isolated_board(tmp_path, monkeypatch):
    """Борда и состояние — только свои: настоящая база тестам не нужна."""
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(tmp_path / "board.db"))
    for name in ("PIPELINE_REPO", "PIPELINE_STATE_DIR", "PIPELINE_CONFIG", "PIPELINE_BOARD"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "board.db"


def make_board(path: Path, cards: list[dict]) -> Path:
    """Борда с колонкой `block_kind` и карточками из списка."""
    con = sqlite3.connect(path)
    try:
        con.executescript(BOARD_SCHEMA)
        for card in cards:
            con.execute(
                """INSERT INTO tasks (id, title, status, assignee, created_at, started_at,
                                      completed_at, last_heartbeat_at, idempotency_key,
                                      tenant, block_kind, last_failure_error, result)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (card.get("id"), card.get("title", ""), card.get("status", "blocked"),
                 card.get("assignee", "pipeline"), int(card.get("created_at", NOW)),
                 int(card.get("started_at", 0)), 0, int(card.get("last_heartbeat_at", 0)),
                 card.get("idempotency_key", "planloop:1:S1:step"), "plan",
                 card.get("block_kind"), card.get("last_failure_error", ""),
                 card.get("result", "")),
            )
        con.commit()
    finally:
        con.close()
    return path


# ─────────────────── причина стопа: gate.card_failure_detail ───────────────────

def test_reason_from_block_kind():
    """Т1: код блокировки читается человеком; неизвестный код печатается как есть."""
    text = gate.card_failure_detail(
        {"id": "t_bk", "status": "blocked", "block_kind": "needs_input"})
    assert "needs_input" in text
    assert "нужен ответ человека" in text

    dep = gate.card_failure_detail(
        {"id": "t_bk2", "status": "blocked", "block_kind": "dependency"})
    assert "dependency" in dep
    assert "ждёт родительскую карточку" in dep
    assert dep != text

    unknown = gate.card_failure_detail(
        {"id": "t_bk3", "status": "blocked", "block_kind": "странный-код"})
    assert "странный-код" in unknown


def test_reason_from_last_failure_error():
    """Т2: `last_failure_error` — второй источник причины."""
    text = gate.card_failure_detail(
        {"id": "t_lfe", "status": "blocked",
         "last_failure_error": "pid 42 exited with code 1 [managed worker lost]"})
    assert text == "pid 42 exited with code 1 [managed worker lost]"


def test_reason_from_error():
    """Т3: ключ `error` (в него `read_cards` кладёт `last_failure_error`) — третий."""
    assert gate.card_failure_detail(
        {"id": "t_err", "status": "blocked", "error": "сбой шлюза"}) == "сбой шлюза"


def test_reason_priority_block_kind_first():
    """Т4: порядок источников — `block_kind` раньше `last_failure_error`/`error`/`result`."""
    all_four = gate.card_failure_detail(
        {"id": "t_all", "status": "blocked", "block_kind": "capability",
         "last_failure_error": "lfe", "error": "err", "result": "res"})
    assert "capability" in all_four
    assert "lfe" not in all_four and "err" not in all_four and "res" not in all_four

    # `error` раньше `result` — контракт существующего поведения.
    assert gate.card_failure_detail(
        {"id": "t_er", "error": "e", "result": "r"}) == "e"


def test_reason_empty_is_honest_and_has_show():
    """Т5: пусто во всех источниках — честная фраза и команда разбора с id."""
    text = gate.card_failure_detail({"id": "t_195a4925", "status": "blocked"})
    assert text.startswith("борда причину не сообщила")
    assert "причина блокировки не записана" in text
    assert "show" in text
    assert "hermes kanban --board" in text
    assert "show t_195a4925" in text
    assert "t_195a4925" in text


def test_reason_long_text_truncated():
    """Т6: длинный текст обрезается до 300 символов, а не возвращается целиком."""
    text = gate.card_failure_detail(
        {"id": "t_long", "status": "blocked", "error": "я" * 500})
    assert len(text) == 300


# ─────────────────────── стенд: сканер и смотритель ───────────────────────

class FakeRun:
    """Подмена внешних команд сканера и смотрителя: вывод задаётся, вызовы пишутся."""

    def __init__(self, cron_text: str = "", git_out: str = "",
                 create_out: str = "t_abc12345", rc: int = 0) -> None:
        self.cron_text = cron_text
        self.git_out = git_out
        self.create_out = create_out
        self.rc = rc
        self.calls: list[list[str]] = []

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        out = ""
        if "cron" in cmd:
            return SimpleNamespace(returncode=0, stdout=self.cron_text, stderr="")
        if "git" in cmd:
            return SimpleNamespace(returncode=0, stdout=self.git_out, stderr="")
        if "create" in cmd:
            out = self.create_out
        return SimpleNamespace(returncode=self.rc, stdout=out, stderr="")


class FakeProbe:
    """Подмена проверки живости панели: ответ задаётся тестом."""

    def __init__(self, alive: bool = False) -> None:
        self.alive = alive

    def __call__(self, host: str, port: int) -> bool:
        return self.alive


def scan_project(project: Path, *, now: float = NOW) -> dict:
    """Просканировать проект настоящим `Config`, подменив внешние зависимости."""
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, plugin_dir=None, now=now, run=FakeRun(),
                            probe=FakeProbe(False), hermes="hermes")


def kinds(result: dict) -> list[str]:
    return [item["kind"] for item in result["symptoms"]]


def make_symptom(project: str, kind: str, address: str, evidence: str) -> dict:
    """Симптом по схеме сканера: severity и healable берутся из `KIND_RULES`."""
    severity, healable = keeper_scan.KIND_RULES[kind]
    return {"project": str(project),
            "symptom_id": keeper_scan.symptom_id(str(project), kind, address),
            "kind": kind, "severity": severity, "address": address,
            "evidence": evidence, "healable": bool(healable)}


def run_hourly(project: Path, symptoms: list[dict], moment: float = NOW) -> dict:
    """Один обход смотрителя с подменёнными внешними зависимостями и своим `now`."""
    cfg = config_mod.load(project)
    return keeper_heal.hourly(cfg, symptoms=symptoms, now=moment, run=FakeRun(),
                              probe=FakeProbe(True), hermes="/fake/hermes")


def set_apply(project: Path) -> Path:
    """Подтверждение владельца: маркер `keeper.on` включает режим apply."""
    path = project / ".pipeline" / "state" / keeper_heal.ON_MARKER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


# ─────────────────────── сканер: вид card_blocked_owner ───────────────────────

def test_scan_blocked_owner_after_day(project: Path, isolated_board: Path) -> None:
    """B1: карточка `blocked` 30 ч — вид с минутами и порогом из конфига (60 мин)."""
    make_board(isolated_board, [{"id": "t_blk30", "title": "ждёт ответа владельца",
                                 "status": "blocked", "created_at": int(NOW - 30 * HOUR)}])
    result = scan_project(project)

    found = [item for item in result["symptoms"] if item["kind"] == "card_blocked_owner"]
    assert len(found) == 1, kinds(result)
    symptom = found[0]
    assert symptom["severity"] == "normal"
    assert symptom["healable"] is False
    assert symptom["address"] == "t_blk30"
    assert "в blocked" in symptom["evidence"]
    assert "1800 мин" in symptom["evidence"]
    assert "порог 60 мин" in symptom["evidence"]

    line = keeper_scan.format_human(result)
    assert "card_blocked_owner" in line
    assert "t_blk30" in line


def test_scan_blocked_owner_before_and_after_threshold(project: Path, isolated_board: Path,
                                                       monkeypatch) -> None:
    """B2: 10 мин — вида нет; 13 ч — и блокировка (порог 60 мин), и `card_stuck`."""
    fresh = make_board(isolated_board.parent / "fresh.db",
                       [{"id": "t_fresh", "status": "blocked",
                         "created_at": int(NOW - 10 * 60)}])
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(fresh))
    result = scan_project(project)
    assert result["symptoms"] == [], kinds(result)

    stale = make_board(isolated_board.parent / "stale.db",
                       [{"id": "t_13h", "status": "blocked",
                         "created_at": int(NOW - 13 * HOUR)}])
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(stale))
    later = scan_project(project)
    # Предел ожидания (`watchdog.card_deadline_hours` = 12 ч) шаг не менял: 13 ч дают оба вида.
    assert "card_stuck" in kinds(later)
    found = [item for item in later["symptoms"] if item["kind"] == "card_blocked_owner"]
    assert len(found) == 1, kinds(later)
    assert "780 мин" in found[0]["evidence"]
    assert "порог 60 мин" in found[0]["evidence"]


def test_scan_blocked_owner_threshold_comes_from_config(tmp_path: Path, isolated_board: Path,
                                                        monkeypatch) -> None:
    """B3: `notify.blocked_age_minutes: 90` — 70 мин молчит, 100 мин даёт вид."""
    project90 = make_project(tmp_path / "proj90", notify={"blocked_age_minutes": 90})
    below = make_board(tmp_path / "b70.db",
                       [{"id": "t_70", "status": "blocked",
                         "created_at": int(NOW - 70 * 60)}])
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(below))
    assert "card_blocked_owner" not in kinds(scan_project(project90))

    above = make_board(tmp_path / "b100.db",
                       [{"id": "t_100", "status": "blocked",
                         "created_at": int(NOW - 100 * 60)}])
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(above))
    result = scan_project(project90)
    found = [item for item in result["symptoms"] if item["kind"] == "card_blocked_owner"]
    assert len(found) == 1, kinds(result)
    assert "порог 90 мин" in found[0]["evidence"]


# ─────────────── страж: стоп по заблокированной карточке (e2e) ───────────────

def put_stub_card(db: Path, card_id: str, key: str, status: str) -> None:
    """Карточка в борду-заглушку: схема без `block_kind` — проверка терпимости (Д3)."""
    import time as time_mod

    import stub_hermes

    con = sqlite3.connect(db, timeout=15)
    try:
        con.executescript(stub_hermes.SCHEMA)
        con.execute(
            "INSERT INTO tasks (id, title, status, assignee, idempotency_key, completed_at,"
            " result, last_failure_error, created_at, tenant, workspace, max_runtime)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (card_id, "[план 1 S1] Демо-шаг", status, "demo", key, None, "", "",
             int(time_mod.time()), "plan", "dir:x", "30m"))
        con.commit()
    finally:
        con.close()


def test_status_prints_reason_with_show(project: Path, hermes_stub: Path) -> None:
    """Т9: `--status` на `blocked` без причины печатает причину и команду `show`."""
    import subprocess

    put_stub_card(hermes_stub, "t_noreason", "planloop:1:S1:step", "blocked")
    res = subprocess.run([sys.executable, str(project / ".pipeline" / "gate.py"),
                          "--status", "--plan", "1"],
                         cwd=str(project), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=180)

    assert res.returncode == 0, res.stderr
    assert "причина блокировки не записана" in res.stdout, res.stdout
    # Команда целиком, а не слово «show»: без `hermes kanban --board` разбор не выполнить.
    assert "hermes kanban --board" in res.stdout, res.stdout
    assert "show t_noreason" in res.stdout, res.stdout


# ──────────────── смотритель: уведомление о блокировке (сутки) ────────────────

def test_hourly_notifies_blocked_once_a_day(project: Path, isolated_board: Path,
                                            monkeypatch) -> None:
    """Т10: два прохода в те же сутки — одно уведомление; после смены суток — второе."""
    set_apply(project)
    make_board(isolated_board, [{"id": "t_blk30", "status": "blocked",
                                 "created_at": int(NOW - 30 * HOUR)}])
    sent: list[str] = []
    monkeypatch.setattr(keeper_heal, "notify_owner",
                        lambda cfg, text: sent.append(text) or True)
    symptom = make_symptom("demo", "card_blocked_owner", "t_blk30",
                           "карточка в статусе blocked висит 30.0 ч (порог 24 ч): ждёт ответа")

    first = run_hourly(project, [dict(symptom)])
    second = run_hourly(project, [dict(symptom)])

    assert len(sent) == 1, sent
    assert "t_blk30" in sent[0] and "unblock" in sent[0]
    assert first["blocked_notify"][0]["причина"] == "sent"
    assert second["blocked_notify"][0]["причина"] == "already_today"

    third = run_hourly(project, [dict(symptom)], moment=NOW + 86400)
    assert len(sent) == 2, sent
    assert third["blocked_notify"][0]["причина"] == "sent"


def test_hourly_dry_run_line_without_notify(project: Path, isolated_board: Path,
                                            monkeypatch, capsys) -> None:
    """Т11: без `keeper.on` отправки нет, но строка построена и напечатана."""
    make_board(isolated_board, [{"id": "t_blk30", "status": "blocked",
                                 "created_at": int(NOW - 30 * HOUR)}])
    sent: list[str] = []
    monkeypatch.setattr(keeper_heal, "notify_owner",
                        lambda cfg, text: sent.append(text) or True)
    symptom = make_symptom("demo", "card_blocked_owner", "t_blk30",
                           "карточка в статусе blocked висит 30.0 ч (порог 24 ч)")

    result = run_hourly(project, [dict(symptom)])

    assert sent == []
    records = result["blocked_notify"]
    assert len(records) == 1
    assert records[0]["текст"] and "t_blk30" in records[0]["текст"]
    assert records[0]["причина"] == "dry_run"
    assert records[0]["отправлено"] is False
    assert records[0]["карточка"] == "t_blk30"
    assert "[notify]" in capsys.readouterr().err


def test_hourly_channel_refusal_records_failed(project: Path, isolated_board: Path,
                                               monkeypatch: pytest.MonkeyPatch) -> None:
    """Т12: канал отказал — исход `failed` в ключе «причина», лишнего `reason` нет.

    Пятый исход §6.3.4 постановки пишется словарным ключом, как остальные четыре:
    иначе запись несёт пустую «причину» и английский ключ, а отказ канала неотличим
    от «ещё не отправлено». Отметки в журнале нет — следующий проход пробует снова.
    """
    set_apply(project)
    make_board(isolated_board, [{"id": "t_blk30", "status": "blocked",
                                 "created_at": int(NOW - 30 * HOUR)}])
    attempts: list[str] = []

    def refuse(cfg, text):
        attempts.append(text)
        return False

    monkeypatch.setattr(keeper_heal, "notify_owner", refuse)
    symptom = make_symptom("demo", "card_blocked_owner", "t_blk30",
                           "карточка в статусе blocked висит 30.0 ч (порог 24 ч)")

    first = run_hourly(project, [dict(symptom)])

    record = first["blocked_notify"][0]
    assert len(attempts) == 1, attempts
    assert record["причина"] == "failed", record
    assert record["отправлено"] is False, record
    assert "reason" not in record, record
    assert not keeper_heal.notified_path(project / ".pipeline" / "state").is_file()

    second = run_hourly(project, [dict(symptom)])

    assert len(attempts) == 2, attempts
    assert second["blocked_notify"][0]["причина"] == "failed"

