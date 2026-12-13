# -*- coding: utf-8 -*-
"""Живость смотрителя: отметка обхода и симптом `keeper_silent` (план 24, S4).

«Смотритель молчит» перестаёт быть догадкой: каждый скан — в том числе пустой и тот,
что зовёт часовой обход — пишет отметку в `.pipeline/state/keeper_last_scan.json`, а
тишина дольше `keeper.silence_minutes` сама приносит симптом с доказательством.

Стенд — как у соседей (`test_keeper_scan.py`, `test_blocked_reason.py`): фикстура
`project`, своя борда через `PIPELINE_KANBAN_DB`, фиксированный `NOW`, подмена внешних
команд и живости панели. Скан зовётся одним хелпером `scan_now` — других вызовов
`keeper_scan.scan` в файле нет.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine_kit import ENGINE, make_project  # noqa: F401 - фикстура `project` из conftest

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import health  # noqa: E402
import keeper_heal  # noqa: E402
import keeper_scan  # noqa: E402

#: Фиксированный момент замера: 20.11.2026, 12:00 MSK — как у соседних файлов.
NOW = 1795164000.0
MINUTE = 60.0
HOUR = 3600.0
STAMP = "%d.%m.%Y %H:%M:%S"


@pytest.fixture()
def isolated_board(tmp_path, monkeypatch):
    """Борда и состояние — только свои: настоящая база тестам не нужна."""
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(tmp_path / "no-board.db"))
    for name in ("PIPELINE_REPO", "PIPELINE_STATE_DIR", "PIPELINE_CONFIG", "PIPELINE_BOARD"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "no-board.db"


class FakeRun:
    """Подмена внешних команд: вывод задаётся, вызовы пишутся."""

    def __init__(self, rc: int = 0, create_out: str = "t_abc12345") -> None:
        self.rc = rc
        self.create_out = create_out
        self.calls: list[list[str]] = []

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        out = self.create_out if "create" in cmd else ""
        return SimpleNamespace(returncode=self.rc, stdout=out, stderr="")


class FakeProbe:
    """Подмена проверки живости панели: ответ задаётся тестом."""

    def __init__(self, alive: bool = False) -> None:
        self.alive = alive

    def __call__(self, host: str, port: int) -> bool:
        return self.alive


def scan_now(cfg: config_mod.Config, *, now: float = NOW, run=None,
             probe=None) -> dict:
    """Один скан настоящим движком: внешние команды и панель подменены."""
    return keeper_scan.scan(cfg, plugin_dir=None, now=now, run=run or FakeRun(),
                            probe=probe or FakeProbe(False), hermes="/fake/hermes")


def mark_path(cfg: config_mod.Config) -> Path:
    return keeper_scan.scan_mark_path(cfg)


def write_mark(cfg: config_mod.Config, moment: float, *, symptoms: int = 0,
               healed: int = 0, version: str = "", pid: int = 1) -> Path:
    """Отметка обхода по схеме C1: стенд пишет её сам, момент задаётся тестом."""
    path = mark_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({
        "ts": int(moment),
        "at": datetime.fromtimestamp(moment).strftime(STAMP),
        "symptoms": int(symptoms),
        "healed": int(healed),
        "version": version,
        "pid": int(pid),
    }, ensure_ascii=False), encoding="utf-8")
    return path


def read_mark(cfg: config_mod.Config) -> dict:
    return json.loads(mark_path(cfg).read_text(encoding="utf-8"))


def silence(result: dict) -> list[dict]:
    return [item for item in result["symptoms"] if item["kind"] == "keeper_silent"]


def make_symptom(cfg: config_mod.Config, kind: str, address: str, evidence: str) -> dict:
    """Симптом по схеме сканера — без импорта чужого файла тестов."""
    severity, healable = keeper_scan.KIND_RULES[kind]
    return {"project": str(cfg.project),
            "symptom_id": keeper_scan.symptom_id(str(cfg.project), kind, address),
            "kind": kind, "severity": severity, "address": address,
            "evidence": evidence, "healable": bool(healable)}


def off_marker(cfg: config_mod.Config) -> Path:
    path = Path(cfg.state_dir) / keeper_scan.OFF_MARKER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


def set_apply(project: Path) -> Path:
    """Подтверждение владельца: маркер `keeper.on` включает режим apply."""
    path = Path(project) / ".pipeline" / "state" / keeper_heal.ON_MARKER
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return path


# ─────────────────────────── T1: отметка обхода ───────────────────────────

def test_t1_empty_scan_writes_the_walk_mark(project: Path, isolated_board) -> None:
    """T1: пустой скан оставляет отметку из шести ключей в каталоге состояния."""
    cfg = config_mod.load(project)
    scan_now(cfg)

    path = mark_path(cfg)
    assert path == Path(cfg.state_dir) / health.KEEPER_SCAN_FILE
    assert path.is_file()
    mark = read_mark(cfg)
    assert set(mark) == {"ts", "at", "symptoms", "healed", "version", "pid"}
    assert mark["ts"] == int(NOW)
    assert mark["at"] == datetime.fromtimestamp(NOW).strftime(STAMP)
    assert mark["symptoms"] == 0
    assert mark["healed"] == 0
    # `.pipeline/VERSION` фикстура не создаёт — значит пустая строка (C1), а не выдумка.
    assert mark["version"] == ""
    assert mark["pid"] == os.getpid()


# ──────────────────────── T2–T3: условие симптома ────────────────────────

def test_t2_silence_over_threshold_reports_keeper_silent(project: Path,
                                                         isolated_board) -> None:
    """T2: отметка 130 минут назад — `keeper_silent` с доказательством и `high`."""
    cfg = config_mod.load(project)
    write_mark(cfg, NOW - 130 * MINUTE)

    result = scan_now(cfg)

    found = silence(result)
    assert len(found) == 1, [item["kind"] for item in result["symptoms"]]
    symptom = found[0]
    assert symptom["severity"] == "high"
    assert symptom["healable"] is False
    assert symptom["address"] == cfg.project
    assert "130" in symptom["evidence"] and "минут" in symptom["evidence"]
    # Отметка перезаписана моментом прогона, а не остаётся в прошлом.
    assert read_mark(cfg)["ts"] == int(NOW)


def test_t3_silence_under_threshold_is_quiet(project: Path, isolated_board) -> None:
    """T3: отметка 30 минут назад — симптома нет: порог 120 минут не превышен."""
    cfg = config_mod.load(project)
    write_mark(cfg, NOW - 30 * MINUTE)

    result = scan_now(cfg)

    assert silence(result) == []
    assert read_mark(cfg)["ts"] == int(NOW)


# ─────────────────── T4: выключенный сторож молчит, но жив ───────────────────

def test_t4_disabled_keeper_keeps_quiet_but_mark_is_written(project: Path,
                                                            isolated_board) -> None:
    """T4: `keeper.off` — симптома нет ни без отметки, ни со старой; отметка пишется."""
    cfg = config_mod.load(project)
    off_marker(cfg)

    first = scan_now(cfg)
    assert silence(first) == []
    assert mark_path(cfg).is_file()

    write_mark(cfg, NOW - 130 * MINUTE)
    second = scan_now(cfg)
    assert silence(second) == []
    assert read_mark(cfg)["ts"] == int(NOW)


# ──────────────────────── T5: повтор держит метка ────────────────────────

def test_t5_repeat_is_held_by_mark_not_by_freshness(project: Path,
                                                    isolated_board) -> None:
    """T5: первый и третий сканы дают симптом, второй — нет (метка 6 часов)."""
    cfg = config_mod.load(project)

    write_mark(cfg, NOW - 130 * MINUTE)
    assert len(silence(scan_now(cfg))) == 1

    # Отметка снова протухла, но с прошлого доклада прошёл час — метка держит.
    write_mark(cfg, NOW + HOUR - 130 * MINUTE)
    assert silence(scan_now(cfg, now=NOW + HOUR)) == []

    # Семь часов после доклада — пора повторить.
    write_mark(cfg, NOW + 7 * HOUR - 130 * MINUTE)
    assert len(silence(scan_now(cfg, now=NOW + 7 * HOUR))) == 1


# ─────────────── T6: обход дополняет счётчики, не подменяя `ts` ───────────────

def test_t6_hourly_fills_counters_without_touching_ts(project: Path,
                                                      isolated_board) -> None:
    """T6: `healed` из починок, `symptoms` из прогона, `ts` остаётся от скана."""
    cfg = config_mod.load(project)
    scan_now(cfg)                          # отметку создаёт скан, а не обход (C8)
    before = read_mark(cfg)
    set_apply(project)
    symptom = make_symptom(cfg, "panel_down", "ui", "панель не отвечает на порту 8770")

    result = keeper_heal.hourly(cfg, symptoms=[symptom], now=NOW + HOUR,
                                run=FakeRun(), probe=FakeProbe(True),
                                hermes="/fake/hermes")

    assert result["status"] == "carded"
    assert result["heal"]["counts"]["ok"] == 1, result["heal"]
    mark = read_mark(cfg)
    assert mark["symptoms"] == 1
    assert mark["healed"] == 1
    assert mark["ts"] == int(NOW)          # момент обхода в `ts` не попал
    assert mark["at"] == before["at"]
    assert mark["version"] == before["version"]
    assert mark["pid"] == before["pid"]

    # Второе плечо: скана в прогоне не было — обход отметку не создаёт.
    mark_path(cfg).unlink()
    again = keeper_heal.hourly(cfg, symptoms=[symptom], now=NOW + 2 * HOUR,
                               run=FakeRun(), probe=FakeProbe(True),
                               hermes="/fake/hermes")
    assert again["status"] == "carded"
    assert not mark_path(cfg).exists()


# ────────────────────────── T7: команда обхода ──────────────────────────

def test_t7_hint_carries_the_walk_command() -> None:
    """T7: строка подсказки вида называет команду обхода, а не «вне белого списка»."""
    hint = keeper_heal.KIND_HINTS["keeper_silent"]
    assert "hermes pipeline keeper --scan --now" in hint
    assert "keeper_silent" not in keeper_heal.ACTIONS


# ───────────────────────── T8: порог из конфига ─────────────────────────

def test_t8_threshold_comes_from_config(tmp_path: Path, isolated_board,
                                        capsys) -> None:
    """T8: умолчание, число, мусор и явный ноль — четыре плеча одного ключа."""
    def project_with(name: str, keeper=None) -> Path:
        root = make_project(tmp_path / name)
        path = root / "pipeline.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        if keeper is None:
            data.pop("keeper", None)
        else:
            data["keeper"] = keeper
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return root

    plain = config_mod.load(project_with("plain"))
    assert plain.keeper["silence_minutes"] == 120

    custom = config_mod.load(project_with("custom", {"silence_minutes": 45}))
    assert custom.keeper["silence_minutes"] == 45

    capsys.readouterr()
    broken = config_mod.load(project_with("broken", {"silence_minutes": "abc"}))
    assert broken.keeper["silence_minutes"] == 120
    assert capsys.readouterr().err.count("WARNING") == 1

    zero_root = project_with("zero", {"silence_minutes": 0})
    zero = config_mod.load(zero_root)
    assert zero.keeper["silence_minutes"] == 0
    assert "WARNING" not in capsys.readouterr().err
    write_mark(zero, NOW - 130 * MINUTE)
    assert silence(scan_now(zero)) == []
