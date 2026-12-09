# -*- coding: utf-8 -*-
"""Инцидент cron доносит до владельца команду снятия (план 20, S7).

Живой замер: в профиле `doorsystem` джоба `b5199fdb001d` (`pipeline_watchdog.py`)
падала с первого запуска (`failure_streak` 234), а сигнал смотрителя уходил карточкой
`t_483b86bb`, которая сама упала дважды и легла в `blocked` 50 ч. Два разрыва, которые
закрывает шаг: симптом `cron_incident` нёс имя джобы без id и без команды (владельцу
нечего копировать), а адресного уведомления по этому виду не было вовсе — только общая
эскалация `high` без суточного дедупа.

Что доказывает файл:
* Т1 — симптом несёт `hermes --profile demo cron rm b5199fdb001d` и укладывается
  в 199 символов; длинная ошибка команду не вытесняет (Д6);
* Т2 — имя джобы не нашлось: команда деградирует до `cron list`, источник `cron` — `ok`;
* Т3 — уведомление владельцу уходит один раз в календарные сутки на `symptom_id`;
* Т4 — в dry-run оно не отправляется, но строка построена и напечатана;
* Т5 — отказ канала пишется исходом `failed`, отметки в журнале нет.

Окружение подменено: `run`/`probe` — стенд (`FakeRun`/`FakeProbe`), борда —
`PIPELINE_KANBAN_DB` во временном файле, профиль — `keeper_scan.install_home()`
(в тестах это `HERMES_HOME` из `tests/conftest.py`), отправка — подменой
`keeper_heal.notify_owner`. Живой `hermes`, сеть и настоящий профиль не нужны.
"""
from __future__ import annotations

import json
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE  # noqa: F401 - фикстура `project` приходит из conftest

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402

NOW = datetime(2026, 12, 9, 12, 0).timestamp()
HOUR = 3600.0
DAY = 86400.0

DEAD_ID = "b5199fdb001d"
DEAD_NAME = "Конвейеры: контроль каждые 45 минут (3 проекта)"
DEAD_SCRIPT = "pipeline_watchdog.py"
INCIDENT = "b5199fdb_4ebfbb55477b"
PROFILE = "demo"


# ─────────────────────────────── стенд ───────────────────────────────

class FakeRun:
    """Подмена внешних команд: вывод cron задаётся тестом, вызовы записываются."""

    def __init__(self, cron_text: str = "", create_out: str = "t_abc12345") -> None:
        self.cron_text = cron_text
        self.create_out = create_out
        self.calls: list[list[str]] = []

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        out = self.create_out if "create" in cmd else ""
        if "cron" in cmd:
            return SimpleNamespace(returncode=0, stdout=self.cron_text, stderr="")
        return SimpleNamespace(returncode=0, stdout=out, stderr="")


class FakeProbe:
    """Подмена проверки живости панели."""

    def __call__(self, host: str, port: int) -> bool:
        return False


class FakeNotify:
    """Подмена отправки владельцу: собирает тексты и отвечает по сценарию."""

    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.texts: list[str] = []

    def __call__(self, cfg, text) -> bool:
        self.texts.append(text)
        return self.ok

    @property
    def cron(self) -> list[str]:
        """Только адресные уведомления об инциденте: эскалация `high` — другой канал."""
        return [text for text in self.texts if f"вид {keeper_heal.CRON_KIND}" in text]


def jobs_path(profile: str = PROFILE) -> Path:
    """`cron/jobs.json` профиля глазами движка (`install_home`), а не литералом."""
    return keeper_scan.install_home() / "profiles" / profile / "cron" / "jobs.json"


def write_jobs(jobs: list[dict], profile: str = PROFILE) -> Path:
    path = jobs_path(profile)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"jobs": jobs, "updated_at": "2026-12-09T00:00:00"},
                               ensure_ascii=False), encoding="utf-8")
    return path


def dead_job() -> dict:
    """Копия замера: id, имя, скрипт и поля джобы из профиля `doorsystem`."""
    return {"id": DEAD_ID, "name": DEAD_NAME, "script": DEAD_SCRIPT, "enabled": True,
            "workdir": "C:\\Users\\malik\\PycharmProjects\\doorsystem",
            "schedule": {"expr": "*/45 * * * *"}, "failure_streak": 234}


def write_marker(project: Path, driver: str = PROFILE) -> None:
    (project / ".pipeline" / "cron.json").write_text(
        json.dumps({"driver": driver, "name": "План: страж шага (конвейер)"}),
        encoding="utf-8")


def cron_output(*, job: str = DEAD_NAME, error: str = "agent exited 1",
                hours_ago: float = 2.0, state: str = "detected") -> str:
    """Вывод `hermes cron incidents list` в форме ядра."""
    seen = datetime.fromtimestamp(NOW - hours_ago * HOUR).isoformat()
    return ("Cron failure incidents:\n\n"
            f"  {INCIDENT}  {state}\n"
            f"    Job: {job}\n"
            "    Type: agent\n"
            f"    First seen: {seen}\n"
            f"    Last seen: {seen}\n"
            f"    Error: {error}\n\n"
            "  1 incident(s)  |  ack one with: hermes cron incidents ack <id>\n")


def scan_project(project: Path, cron_text: str, *, now: float = NOW) -> dict:
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, plugin_dir=None, now=now, run=FakeRun(cron_text),
                            probe=FakeProbe(), hermes="/fake/hermes")


def set_apply(project: Path) -> Path:
    """Подтверждение владельца: маркер `keeper.on` включает режим apply."""
    path = project / ".pipeline" / "state" / keeper_heal.ON_MARKER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def cron_symptom(evidence: str) -> dict:
    """Симптом `cron_incident` по схеме сканера, с готовым `evidence`."""
    severity, healable = keeper_scan.KIND_RULES["cron_incident"]
    return {"project": "demo",
            "symptom_id": keeper_scan.symptom_id("demo", "cron_incident", INCIDENT),
            "kind": "cron_incident", "severity": severity, "address": INCIDENT,
            "evidence": evidence, "healable": bool(healable)}


def run_hourly(project: Path, symptoms: list[dict], moment: float = NOW) -> dict:
    cfg = config_mod.load(project)
    return keeper_heal.hourly(cfg, symptoms=symptoms, now=moment, run=FakeRun(),
                              probe=FakeProbe(), hermes="/fake/hermes")


# ─────────────────────── Т1–Т2: команда в симптоме ───────────────────────

def test_incident_evidence_carries_removal_command(project: Path) -> None:
    """Т1: симптом несёт id джобы и команду снятия, укладываясь в 199 символов."""
    write_marker(project)
    write_jobs([dead_job()])

    result = scan_project(project, cron_output())

    assert [item["kind"] for item in result["symptoms"]] == ["cron_incident"]
    symptom = result["symptoms"][0]
    assert symptom["address"] == INCIDENT
    assert symptom["severity"] == "high"
    assert symptom["healable"] is False
    assert f"hermes --profile {PROFILE} cron rm {DEAD_ID}" in symptom["evidence"]
    assert len(symptom["evidence"]) <= 199


def test_long_error_does_not_cut_removal_command(project: Path) -> None:
    """Т1 (вторая половина): ошибка на 300 символов не вытесняет команду (Д6)."""
    write_marker(project)
    write_jobs([dead_job()])

    result = scan_project(project, cron_output(error="я" * 300))

    evidence = result["symptoms"][0]["evidence"]
    assert f"hermes --profile {PROFILE} cron rm {DEAD_ID}" in evidence
    assert len(evidence) <= 199
    assert "…" in evidence


def test_unknown_job_name_falls_back_to_list(project: Path) -> None:
    """Т2: имени джобы нет в `jobs.json` — команда `cron list`, источник cron — ok."""
    write_marker(project)

    result = scan_project(project, cron_output(job="Джоба, которой нет"))

    assert [item["kind"] for item in result["symptoms"]] == ["cron_incident"]
    evidence = result["symptoms"][0]["evidence"]
    assert f"hermes --profile {PROFILE} cron list" in evidence
    assert "cron rm" not in evidence
    statuses = {item["name"]: item["status"] for item in result["sources"]}
    assert statuses["cron"] == "ok"


# ─────────────────── Т3–Т5: суточное уведомление владельцу ───────────────────

def test_cron_incident_notified_once_per_day(project: Path, monkeypatch) -> None:
    """Т3: одно уведомление в календарные сутки на `symptom_id`, через сутки — снова."""
    set_apply(project)
    notify = FakeNotify()
    monkeypatch.setattr(keeper_heal, "notify_owner", notify)
    symptom = cron_symptom(f"инцидент cron {INCIDENT} джобы {DEAD_NAME}; снять:"
                           f" hermes --profile {PROFILE} cron rm {DEAD_ID}")

    first = run_hourly(project, [dict(symptom)])

    assert len(notify.cron) == 1
    assert "demo" in notify.cron[0] and "cron rm" in notify.cron[0]
    record = first["cron_notify"][0]
    assert record["причина"] == "sent"
    assert record["отправлено"] is True
    assert record["адрес"] == INCIDENT
    assert "cron rm" in record["текст"]

    second = run_hourly(project, [dict(symptom)])
    assert len(notify.cron) == 1
    assert second["cron_notify"][0]["причина"] == "already_today"

    third = run_hourly(project, [dict(symptom)], moment=NOW + DAY)
    assert len(notify.cron) == 2
    assert third["cron_notify"][0]["причина"] == "sent"


def test_cron_incident_dry_run_prints_without_sending(project: Path, monkeypatch,
                                                      capsys) -> None:
    """Т4: без `keeper.on` отправки нет, но строка построена и напечатана."""
    notify = FakeNotify()
    monkeypatch.setattr(keeper_heal, "notify_owner", notify)
    symptom = cron_symptom(f"снять: hermes --profile {PROFILE} cron rm {DEAD_ID}")

    result = run_hourly(project, [dict(symptom)])

    assert notify.cron == []
    record = result["cron_notify"][0]
    assert record["причина"] == "dry_run"
    assert record["отправлено"] is False
    assert "cron rm" in record["текст"]
    assert "[notify]" in capsys.readouterr().err


def test_cron_incident_channel_refusal_records_failed(project: Path, monkeypatch) -> None:
    """Т5: канал отказал — исход `failed`, журнал не создан, следующий обход пробует снова."""
    set_apply(project)
    notify = FakeNotify(ok=False)
    monkeypatch.setattr(keeper_heal, "notify_owner", notify)
    symptom = cron_symptom(f"снять: hermes --profile {PROFILE} cron rm {DEAD_ID}")

    result = run_hourly(project, [dict(symptom)])

    assert len(notify.cron) == 1
    assert result["cron_notify"][0]["причина"] == "failed"
    assert not keeper_heal.notified_path(config_mod.load(project).state_dir).exists()

    notify.ok = True
    again = run_hourly(project, [dict(symptom)])
    assert again["cron_notify"][0]["причина"] == "sent"
