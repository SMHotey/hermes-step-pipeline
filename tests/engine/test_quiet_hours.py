# -*- coding: utf-8 -*-
"""Пауза по расписанию: окна системного времени, в которые тик не работает (0.28.2).

Проверяется то, от чего зависит вся настройка: разбор `quiet_hours` (мусор — ошибка
конфигурации, а не молчаливое умолчание), попадание минуты в окно (включая окно через
полночь и невключаемый конец), ответ `--pause` для панели и главное — тик в окне не
трогает ни доску, ни состояние плана и выходит с кодом 0.
"""
from __future__ import annotations

import json
import sqlite3
import time
from datetime import datetime
from pathlib import Path

import pytest

import config as config_mod
import gate
import health
from engine_kit import cards, make_project


def created_cards(db: Path) -> list[dict]:
    """Карточки поддельной борды; пустая база — карточек не заказывали вовсе."""
    if not db.exists():
        return []
    try:
        return cards(db)
    except sqlite3.OperationalError:      # таблицы ещё нет: ни одной карточки не создавали
        return []


def moment(hour: int, minute: int) -> float:
    """Epoch локального момента: 15.11.2026, ЧЧ:ММ — та же дата, что у остальных тестов."""
    return time.mktime(datetime(2026, 11, 15, hour, minute).timetuple())


def write_hours(root: Path, value) -> Path:
    """Положить `quiet_hours` в pipeline.json проекта (остальное не трогая)."""
    path = root / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["quiet_hours"] = value
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


@pytest.fixture()
def night_project(tmp_path: Path, hermes_stub: Path, monkeypatch):
    """Проект с ночным окном 23:00–07:00 и обеденным 13:00–14:00; карточки — по требованию."""
    root = make_project(tmp_path / "quiet", require_prompt=False)
    write_hours(root, {"enabled": True,
                       "windows": [{"from": "23:00", "to": "07:00"},
                                   {"from": "13:00", "to": "14:00"}]})
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    return root


# ───────────────────────────── разбор конфигурации ─────────────────────────────

def test_defaults_have_pause_off(project: Path):
    """Умолчание — выключено: поведение проектов, не знающих о ключе, не меняется."""
    cfg = config_mod.load(project)
    assert cfg.quiet_hours == {"enabled": False, "windows": [], "scope": "pause"}
    assert config_mod.pause_state(cfg, moment(23, 30))["paused"] is False


def test_windows_are_parsed_in_order(project: Path):
    write_hours(project, {"enabled": True,
                          "windows": [{"from": "23:00", "to": "07:00"},
                                      {"from": "13:00", "to": "14:00"}]})
    cfg = config_mod.load(project)
    assert cfg.quiet_hours["enabled"] is True
    assert cfg.quiet_hours["windows"] == [{"from": "23:00", "to": "07:00"},
                                          {"from": "13:00", "to": "14:00"}]


@pytest.mark.parametrize("value, expected", [
    ("полдень", "quiet_hours"),
    ({"enabled": "да", "windows": []}, "enabled"),
    ({"enabled": True, "windows": {"from": "23:00", "to": "07:00"}}, "windows"),
    ({"enabled": True, "windows": [{"from": "7:00", "to": "07:30"}]}, "windows[1].from"),
    ({"enabled": True, "windows": [{"from": "25:00", "to": "07:00"}]}, "windows[1].from"),
    ({"enabled": True, "windows": [{"from": "23:60", "to": "07:00"}]}, "windows[1].from"),
    ({"enabled": True, "windows": [{"from": "23:00"}]}, "windows[1].to"),
    ({"enabled": True, "windows": [{"from": "23:00", "to": "23:00"}]}, "совпадают"),
    ({"enabled": True, "windows": [{"from": "23:00", "to": "07:00"},
                                   {"from": "23:00", "to": "07:00"}]}, "уже задан"),
    ({"enabled": True, "windows": [{"from": "23:00", "to": "07:00"},
                                   {"from": "12:00", "to": "13:00"},
                                   {"from": "15:00", "to": "16:00"}]}, "не больше 2"),
    ({"enabled": True, "windows": ["23:00-07:00"]}, "windows[1]"),
])
def test_bad_value_is_config_error(project: Path, value, expected: str):
    """Мусор в паузе — ошибка с именем поля: молча тикать «не тогда» нельзя."""
    write_hours(project, value)
    with pytest.raises(config_mod.ConfigError) as exc:
        config_mod.load(project)
    assert expected in str(exc.value), str(exc.value)


def test_enabled_without_windows_is_allowed(project: Path):
    """Включённая пауза без окон законна: конвейер идёт круглосуточно, и это видно словами."""
    write_hours(project, {"enabled": True, "windows": []})
    cfg = config_mod.load(project)
    state = config_mod.pause_state(cfg, moment(23, 30))
    assert state["paused"] is False
    assert "интервалы не заданы" in state["reason"]


# ───────────────────────────── попадание в окно ─────────────────────────────

@pytest.mark.parametrize("hour, minute, paused", [
    (23, 0, True),        # начало окна включается
    (23, 30, True),
    (0, 0, True),         # окно через полночь
    (6, 59, True),
    (7, 0, False),        # конец окна не включается: в 07:00 тик уже работает
    (12, 59, False),
    (13, 0, True),        # второе окно
    (13, 59, True),
    (14, 0, False),
    (22, 59, False),
])
def test_window_boundaries(project: Path, hour: int, minute: int, paused: bool):
    write_hours(project, {"enabled": True,
                          "windows": [{"from": "23:00", "to": "07:00"},
                                      {"from": "13:00", "to": "14:00"}]})
    cfg = config_mod.load(project)
    state = config_mod.pause_state(cfg, moment(hour, minute))
    assert state["paused"] is paused, (hour, minute, state["reason"])


def test_paused_state_names_window_and_end(project: Path):
    write_hours(project, {"enabled": True,
                          "windows": [{"from": "23:00", "to": "07:00"}]})
    cfg = config_mod.load(project)
    state = config_mod.pause_state(cfg, moment(2, 5))
    assert state["paused"] is True
    assert state["window"] == {"from": "23:00", "to": "07:00"}
    assert state["until"] == "07:00"
    assert state["at"] == "02:05"
    assert "23:00–07:00" in state["reason"] and "до 07:00" in state["reason"]


def test_disabled_pause_never_pauses(project: Path):
    """Окна заданы, но пауза выключена: тики идут в любое время."""
    write_hours(project, {"enabled": False,
                          "windows": [{"from": "00:00", "to": "23:59"}]})
    cfg = config_mod.load(project)
    assert config_mod.pause_state(cfg, moment(3, 0))["paused"] is False


# ───────────────────────────── тик и --pause ─────────────────────────────

def test_pause_flag_answers_json(night_project: Path, capsys, monkeypatch):
    """`--pause --json` — та же форма, что читает панель: без плана и без блокировки."""
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--pause", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["paused"] is True and data["until"] == "07:00"
    assert data["windows"][0] == {"from": "23:00", "to": "07:00"}


def test_tick_inside_window_does_nothing(night_project: Path, hermes_stub: Path,
                                         capsys, monkeypatch):
    """Тик в окне: код 0, карточек нет, состояние плана не создано, в выводе — окно."""
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--plan", "1", "--run"]) == 0
    out = capsys.readouterr().out
    assert "пауза по расписанию" in out, out
    assert created_cards(hermes_stub) == [], "в окне паузы карточки не заказываются"
    state_dir = night_project / ".pipeline" / "state"
    assert not (state_dir / "plan_1_state.json").exists(), "состояние плана не тронуто"


def test_single_plan_branch_is_paused_too(night_project: Path, hermes_stub: Path,
                                          monkeypatch):
    """Ветка `--plan N --run` (её зовут панель и бот) паузу слушает так же, как `--run`."""
    monkeypatch.setattr(gate, "_now", lambda: moment(13, 30))
    assert gate.main(["--run"]) == 0
    assert created_cards(hermes_stub) == []


def test_tick_outside_window_works(night_project: Path, hermes_stub: Path,
                                   capsys, monkeypatch):
    """Вне окна тик работает как обычно: разница с паузой — не «тик вообще не ходит»."""
    monkeypatch.setattr(gate, "_now", lambda: moment(10, 0))
    assert gate.main(["--plan", "1", "--run"]) == 0
    assert [card["key"] for card in created_cards(hermes_stub)] == ["planloop:1:S1:step"]


def test_owner_stop_ignores_pause(night_project: Path, monkeypatch):
    """Стоп и допуск — команды владельца: в окне паузы они работают (иначе не снять стоп ночью)."""
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--plan", "1", "--stop", "остановка владельца"]) == 0
    stop = json.loads((night_project / ".pipeline" / "state" / "plan_1_stop.json")
                      .read_text(encoding="utf-8"))
    assert stop["reason"] == "остановка владельца"


# ───────────────────────────── режим тихих часов (29-S5) ─────────────────────────────

@pytest.mark.parametrize("value", ["тишина", 1, True, None])
def test_bad_scope_is_config_error(project: Path, value):
    """Мусор в `quiet_hours.scope` — ошибка с именем поля, а не молчаливое умолчание."""
    write_hours(project, {"enabled": True, "windows": [], "scope": value})
    with pytest.raises(config_mod.ConfigError) as exc:
        config_mod.load(project)
    assert "quiet_hours.scope" in str(exc.value), str(exc.value)


def test_scope_notify_state_fields(night_project: Path):
    """`scope: notify` в окне — окно действует, но тик идёт; без ключа — прежняя пауза."""
    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "23:00", "to": "07:00"},
                                            {"from": "13:00", "to": "14:00"}]})
    cfg = config_mod.load(night_project)
    state = config_mod.pause_state(cfg, moment(23, 30))
    assert state["scope"] == "notify"
    assert state["scope_line"] == "окна: только уведомления"
    assert state["in_window"] is True
    assert state["paused"] is False
    assert state["window"] == {"from": "23:00", "to": "07:00"}
    assert state["until"] == "07:00"
    assert "тики идут" in state["reason"] and "не отправляются" in state["reason"]
    day = config_mod.pause_state(cfg, moment(10, 0))
    assert day["in_window"] is False and day["paused"] is False
    assert "сейчас не окно" in day["reason"]

    write_hours(night_project, {"enabled": True,
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    cfg = config_mod.load(night_project)
    old = config_mod.pause_state(cfg, moment(23, 30))
    assert old["scope"] == "pause" and old["scope_line"] == "окна: пауза"
    assert old["in_window"] is True and old["paused"] is True


def test_scope_notify_lets_tick_run_in_window(night_project: Path, hermes_stub: Path,
                                              tmp_path: Path, capsys, monkeypatch):
    """В notify-окне тик идёт и заказывает карточку; без ключа — прежняя пауза тика."""
    control = make_project(tmp_path / "quiet-control", require_prompt=False)
    write_hours(control, {"enabled": True,
                          "windows": [{"from": "23:00", "to": "07:00"}]})
    monkeypatch.setenv("PIPELINE_REPO", str(control))
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--run"]) == 0
    assert created_cards(hermes_stub) == []
    capsys.readouterr()          # вывод паузы контроля не мешает JSON ниже

    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    monkeypatch.setenv("PIPELINE_REPO", str(night_project))
    assert gate.main(["--plan", "1", "--run", "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["decision"]["action"] != "paused"
    assert [card["key"] for card in created_cards(hermes_stub)] == ["planloop:1:S1:step"]


def test_scope_notify_silences_notify_in_window(night_project: Path, monkeypatch):
    """В notify-окне уведомление не уходит и не пишется в журнал; вне окна — уходит."""
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    path = night_project / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("notify", {})["enabled"] = True
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    cfg = config_mod.load(night_project)
    monkeypatch.setenv(str(cfg.notify["token_env"]), "123:ABC")
    monkeypatch.setenv(str(cfg.notify["chat_env"]), "42")
    calls: list[object] = []

    class FakeResponse:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self) -> bytes:
            return b'{"ok":true}'

    def opener(request, timeout=None, context=None):
        calls.append(request)
        return FakeResponse()

    monkeypatch.setattr(gate.urllib.request, "urlopen", opener)
    monkeypatch.setattr(gate.time, "sleep", lambda seconds: None)
    journal = Path(cfg.state_dir) / health.NOTIFY_FILE

    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.notify(cfg, "текст") is False
    assert calls == []
    assert not journal.exists() or journal.read_text(encoding="utf-8").strip() == ""

    monkeypatch.setattr(gate, "_now", lambda: moment(10, 0))
    assert gate.notify(cfg, "текст") is True
    assert len(calls) == 1
    rows = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines() if line]
    assert len(rows) == 1 and rows[0]["ok"] is True


def test_scope_notify_digest_deferred_out_of_window(night_project: Path, monkeypatch):
    """Сводка в notify-окне не отправляется и не сгорает на отметке дня."""
    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "09:00", "to": "13:00"}]})
    cfg = config_mod.load(night_project)
    marker = Path(cfg.state_dir) / gate.DIGEST_FILE
    monkeypatch.setattr(gate, "_now", lambda: moment(10, 30))
    assert gate.send_digest(cfg) is False
    assert not marker.exists()
    monkeypatch.setattr(gate, "_now", lambda: moment(14, 0))
    assert gate.send_digest(cfg) is True
    assert marker.exists()
    assert gate.send_digest(cfg) is False


def test_scope_notify_health_brief_prints_mode(night_project: Path, capsys, monkeypatch):
    """Витрина печатает режим окон: «окна: только уведомления» и «окна: пауза» без ключа."""
    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--health", "--brief"]) == 0
    out = capsys.readouterr().out
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) == 1 and "окна: только уведомления" in lines[0], out
    cfg = config_mod.load(night_project)
    data = health.collect(night_project, cfg, now=moment(23, 30))
    assert data["quiet_hours"]["scope"] == "notify"
    assert "окна: только уведомления" in health.render_text(data)

    write_hours(night_project, {"enabled": True,
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    assert gate.main(["--health", "--brief"]) == 0
    assert "окна: пауза" in capsys.readouterr().out


def test_scope_notify_snapshot_carries_scope(night_project: Path, hermes_stub: Path,
                                             capsys, monkeypatch):
    """Снимок панели несёт режим окон: scope, scope_line, in_window и paused."""
    write_hours(night_project, {"enabled": True, "scope": "notify",
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    monkeypatch.setattr(gate, "_now", lambda: moment(23, 30))
    assert gate.main(["--snapshot", "--json"]) == 0
    pause = json.loads(capsys.readouterr().out)["pause"]
    assert pause["scope"] == "notify"
    assert pause["scope_line"] == "окна: только уведомления"
    assert pause["paused"] is False and pause["in_window"] is True

    write_hours(night_project, {"enabled": True,
                                "windows": [{"from": "23:00", "to": "07:00"}]})
    assert gate.main(["--snapshot", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["pause"]["scope"] == "pause"
