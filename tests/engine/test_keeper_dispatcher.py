# -*- coding: utf-8 -*-
"""Источник `dispatcher` сканера: «очередь непустая, воркеров ноль» (план 20, S5).

Молчание диспетчера шлюза становится находкой: журнал шлюза уже пишет
`kanban dispatcher stuck: ready queue non-empty … but 0 workers spawned`, а сканер
его не читал. Здесь — контракт источника: вид `dispatch_stuck` (`high`,
`healable: False`), адрес `gateway.log`, окно 30 минут, чтение хвоста журнала и
строка смотрителя с командой рестарта.

Стенд — как у соседей (`test_keeper_zombie.py`, `test_keeper_scan.py`): проект из
`engine_kit.make_project`, свой `FakeRun`, а дом Hermes уже подменён автофикстурой
`tests/conftest.py::isolated_hermes_home` — журнал кладётся в `logs/gateway.log`
внутри `HERMES_HOME`, живой журнал машины тест не читает. Время — фиксированный
`NOW`, кроме приёмки через CLI: живой `main` берёт текущие часы.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from engine_kit import ENGINE, make_project  # noqa: F401 - `make_project` через себя

sys.path.insert(0, str(ENGINE))

import config as config_mod  # noqa: E402 - движок на sys.path
import keeper_heal  # noqa: E402 - строка смотрителя и отказ белого списка
import keeper_scan  # noqa: E402
from step_pipeline.project import install_home as project_install_home  # noqa: E402

#: Фиксированный момент скана: 20.11.2026, 12:00 MSK.
NOW = 1795164000.0

MINUTE = 60

#: Точная фраза строки диспетчера (Д4) — находкой считается только она.
STUCK = ("kanban dispatcher stuck: ready queue non-empty for 6 consecutive ticks"
         " but 0 workers spawned. Check profile health (venv, PATH, credentials) and"
         " `hermes kanban list --status ready`.")

#: Вторая живая форма (с «Last tick held back») из снимка Ф3 постановки.
STUCK_HELD = ("kanban dispatcher stuck: ready queue non-empty for 17 consecutive ticks"
              " but 0 workers spawned. Last tick held back: blocker_auth=***"
              " Check profile health (venv, PATH, credentials) and"
              " `hermes kanban list --status ready`.")


# ───────────────────────────── стенд ─────────────────────────────

class FakeRun:
    """Подмена `run`: внешних команд нет, любой вызов — пустой успех."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, cmd: list[str], timeout: float):
        self.calls.append(list(cmd))
        return SimpleNamespace(returncode=0, stdout="", stderr="")


#: Префикс переменных, которыми страж задаёт окружение прогона шага: прогон идёт
#: ВНУТРИ процесса стража и наследует их, поэтому стенд снимает их все.
ENV_PREFIX = "PIPELINE_"


def isolate_env(monkeypatch) -> None:
    """Снять окружение конвейера целиком и оставить борду, которой нет."""
    for name in sorted(os.environ):
        if name.startswith(ENV_PREFIX):
            monkeypatch.delenv(name, raising=False)


def stand(tmp_path: Path, monkeypatch) -> Path:
    """Проект стенда: своя борда (пустая), свой `pipeline.json`."""
    isolate_env(monkeypatch)
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(tmp_path / "no-board.db"))
    return make_project(tmp_path / "proj")


def hermes_home() -> Path:
    """Дом Hermes из окружения: его ставит автофикстура `isolated_hermes_home`."""
    return Path(os.environ["HERMES_HOME"])


def log_line(minutes_ago: float, text: str = STUCK, *, now: float = NOW) -> str:
    """Строка журнала шлюза в формате `%Y-%m-%d %H:%M:%S,%f` от `now`."""
    moment = dt.datetime.fromtimestamp(now - minutes_ago * MINUTE)
    return (f"{moment:%Y-%m-%d %H:%M:%S},{moment.microsecond // 1000:03d}"
            f" WARNING gateway.run: {text}")


def write_log(lines: list[str], *, home: Path | None = None) -> Path:
    """Журнал шлюза: `logs/gateway.log` в доме Hermes (по умолчанию — из фикстуры)."""
    root = home if home is not None else hermes_home()
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "gateway.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def scan_project(project: Path, *, now: float = NOW) -> dict:
    """Один проход сканера по проекту стенда с фиксированным временем."""
    cfg = config_mod.load(project)
    return keeper_scan.scan(cfg, now=now, run=FakeRun(),
                            probe=lambda host, port: True, hermes="hermes")


def of_kind(result: dict, kind: str = "dispatch_stuck") -> list[dict]:
    return [item for item in result["symptoms"] if item["kind"] == kind]


def source_line(result: dict, name: str) -> dict:
    return next(item for item in result["sources"] if item["name"] == name)


def stuck_line_evidence(minutes_ago: float = 12) -> str:
    """Время последней строки в том виде, в каком его печатает источник."""
    moment = dt.datetime.fromtimestamp(NOW - minutes_ago * MINUTE)
    return f"последняя {moment:%d.%m.%Y %H:%M}"


# ─────────────────────── вид и источник на своих местах ───────────────────────

def test_dispatch_stuck_is_high_and_not_healable() -> None:
    """Вид объявлен: `high`, починки плагином нет — рестарт решает владелец."""
    assert keeper_scan.KIND_RULES["dispatch_stuck"] == ("high", False)


def test_dispatcher_source_goes_right_after_attempts() -> None:
    """Порядок источников — часть контракта вывода (п. 6.1 постановки)."""
    names = list(keeper_scan.SOURCE_NAMES)
    assert "dispatcher" in names
    assert names[names.index("attempts") + 1] == "dispatcher"


# ───────────────────────── T1–T4: окно и счёт строк ─────────────────────────

def test_stuck_line_inside_window_gives_one_symptom(tmp_path, monkeypatch) -> None:
    """T1: строка 12 минут назад → ровно один `dispatch_stuck` с временем строки."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(12)])
    result = scan_project(project)
    found = of_kind(result)
    assert len(found) == 1
    item = found[0]
    assert item["severity"] == "high"
    assert item["healable"] is False
    assert item["address"] == "gateway.log"
    assert stuck_line_evidence(12) in item["evidence"]
    assert "hermes gateway restart" in item["evidence"]
    line = source_line(result, "dispatcher")
    assert line["status"] == "ok"
    assert line["detail"] == "строк stuck в окне: 1"


def test_second_live_form_of_the_line_is_recognized(tmp_path, monkeypatch) -> None:
    """T1б: форма с «Last tick held back» — та же находка, а не пропуск."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(12, STUCK_HELD)])
    found = of_kind(scan_project(project))
    assert len(found) == 1
    assert "в окне 1" in found[0]["evidence"]


def test_stuck_line_older_than_window_is_not_a_finding(tmp_path, monkeypatch) -> None:
    """T2: та же строка 45 минут назад → находки нет, источник `ok`."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(45)])
    result = scan_project(project)
    assert of_kind(result) == []
    line = source_line(result, "dispatcher")
    assert line["status"] == "ok"
    assert line["detail"] == "строк stuck в окне нет"


def test_two_lines_count_only_the_one_inside_window(tmp_path, monkeypatch) -> None:
    """T3: строки 45 и 12 минут назад → один симптом, в счёте только окно."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(45), log_line(12)])
    found = of_kind(scan_project(project))
    assert len(found) == 1
    assert "в окне 1" in found[0]["evidence"]
    assert stuck_line_evidence(12) in found[0]["evidence"]


def test_five_old_lines_give_no_finding(tmp_path, monkeypatch) -> None:
    """T4: пять строк возрастом 2–6 часов → находок нет (окно 30 минут)."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(minutes) for minutes in (120, 180, 240, 300, 360)])
    result = scan_project(project)
    assert of_kind(result) == []
    assert source_line(result, "dispatcher")["status"] == "ok"


# ───────────────────────── T5–T7: нет файла и чужие строки ─────────────────────────

def test_missing_log_is_skipped_and_pass_survives(tmp_path, monkeypatch) -> None:
    """T5: журнала нет → `skipped` с путём, скан не падает, все источники отчитались."""
    project = stand(tmp_path, monkeypatch)
    result = scan_project(project)
    line = source_line(result, "dispatcher")
    assert line["status"] == "skipped"
    assert "logs/gateway.log" in line["detail"]
    assert [item["name"] for item in result["sources"]] == list(keeper_scan.SOURCE_NAMES)


def test_log_without_stuck_lines_is_ok(tmp_path, monkeypatch) -> None:
    """T6: журнал без `stuck` — только служебные строки диспетчера, находок нет."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(5, "kanban dispatcher [step-pipeline]: spawned=1 reclaimed=0"
                           " crashed=0 in 0.3s"),
               log_line(6, "dispatcher: reaped 1 zombie worker(s)"),
               log_line(7, "dispatcher: max_in_progress=6"),
               log_line(8, "gateway started")])
    result = scan_project(project)
    assert of_kind(result) == []
    assert source_line(result, "dispatcher")["status"] == "ok"


def test_foreign_formats_do_not_give_a_false_finding(tmp_path, monkeypatch) -> None:
    """T7: чужая борда, чужой отправитель и служебная строка — не находки (Д4)."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(3, "kanban dispatcher [otherboard]: spawned=1 reclaimed=0"),
               log_line(4, "telegram dispatcher stuck: ready queue non-empty"),
               log_line(5, "kanban dispatcher: reaped 1 zombie worker(s)")])
    result = scan_project(project)
    assert of_kind(result) == []
    assert source_line(result, "dispatcher")["status"] == "ok"


# ───────────────────────── T8–T9: хвост и кодировка ─────────────────────────

def test_stuck_line_beyond_tail_is_not_reading_whole_file(tmp_path, monkeypatch) -> None:
    """T8а: 5000 строк, `stuck` в первой сотне — читается хвост, находки нет."""
    project = stand(tmp_path, monkeypatch)
    lines = [log_line(11, STUCK)] + [log_line(1, "gateway alive") for _ in range(4999)]
    write_log(lines)
    result = scan_project(project)
    assert of_kind(result) == []
    assert source_line(result, "dispatcher")["detail"] == "строк stuck в окне нет"


def test_stuck_line_inside_tail_is_found(tmp_path, monkeypatch) -> None:
    """T8б: 5000 строк, `stuck` в последних 400 → находка есть."""
    project = stand(tmp_path, monkeypatch)
    lines = [log_line(1, "gateway alive") for _ in range(4999)] + [log_line(12, STUCK)]
    write_log(lines)
    assert len(of_kind(scan_project(project))) == 1


def test_broken_bytes_do_not_break_the_pass(tmp_path, monkeypatch) -> None:
    """T9: невалидные байты в середине и `stuck` в конце → скан не падает."""
    project = stand(tmp_path, monkeypatch)
    path = hermes_home() / "logs" / "gateway.log"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = (log_line(20).encode("utf-8") + b"\n"
               + b"\xff\xfe broken bytes \xc3\x28\n"
               + log_line(12).encode("utf-8") + b"\n")
    path.write_bytes(payload)
    result = scan_project(project)
    line = source_line(result, "dispatcher")
    assert line["status"] == "ok"
    found = of_kind(result)
    assert len(found) == 1
    assert stuck_line_evidence(12) in found[0]["evidence"]


# ───────────────────────── T10: вывод и источники ─────────────────────────

def test_all_sources_report_and_output_carries_dispatcher(tmp_path, monkeypatch) -> None:
    """T10: источники идут в порядке `SOURCE_NAMES`, `format_human` и JSON их видят."""
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(12)])
    result = scan_project(project)
    assert [item["name"] for item in result["sources"]] == list(keeper_scan.SOURCE_NAMES)
    human = keeper_scan.format_human(result)
    assert "dispatcher=ok" in human
    row = next(line for line in human.splitlines() if "dispatch_stuck" in line)
    assert row.split()[:2] == ["high", "dispatch_stuck"]
    assert json.dumps(result, ensure_ascii=False)


# ───────────────────────── T11: приёмка через CLI ─────────────────────────

def test_cli_scan_prints_high_dispatch_stuck(tmp_path, monkeypatch, capsys) -> None:
    """T11: живой `main --scan` печатает `high dispatch_stuck` с временем строки."""
    project = stand(tmp_path, monkeypatch)
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    moment = dt.datetime.fromtimestamp(time.time() - 12 * MINUTE)
    write_log([f"{moment:%Y-%m-%d %H:%M:%S},{moment.microsecond // 1000:03d}"
               f" WARNING gateway.run: {STUCK}"])
    assert keeper_scan.main(["--scan", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    row = next(line for line in out.splitlines() if "dispatch_stuck" in line)
    assert row.split()[:2] == ["high", "dispatch_stuck"]
    assert f"последняя {moment:%d.%m.%Y %H:%M}" in row
    assert "симптомов 1" in out

    write_log([log_line(1, "gateway alive", now=time.time())])
    assert keeper_scan.main(["--scan", "--project", str(project)]) == 0
    out = capsys.readouterr().out
    assert "симптомов 0" in out
    assert "dispatcher=ok" in out


# ───────────────────────── T12: строка смотрителя ─────────────────────────

def test_keeper_refuses_dispatch_stuck_and_names_restart(tmp_path, monkeypatch) -> None:
    """T12: вид вне белого списка, но строка несёт `hermes gateway restart`."""
    project = stand(tmp_path, monkeypatch)
    cfg = config_mod.load(project)
    symptom = keeper_scan.make_symptom(cfg, "dispatch_stuck", "gateway.log",
                                       "строк stuck в окне 1")
    result = keeper_heal.heal(cfg, [symptom], now=NOW, run=FakeRun(),
                              probe=lambda host, port: True, hermes="hermes")
    assert len(result["results"]) == 1
    entry = result["results"][0]
    assert entry["status"] == "refused"
    assert entry["reason"] == "not_in_whitelist"
    assert "hermes gateway restart" in entry["detail"]
    assert "dispatch_stuck" not in keeper_heal.ACTIONS


# ───────────────────────── T13–T15: дом установки ─────────────────────────

def test_profile_home_collapses_to_install_root(tmp_path, monkeypatch) -> None:
    """T13: журнал лежит в корне установки, выше каталога профиля."""
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "profiles" / "demo"))
    project = stand(tmp_path, monkeypatch)
    (tmp_path / "profiles" / "demo" / "logs").mkdir(parents=True, exist_ok=True)
    write_log([log_line(12)], home=tmp_path)
    result = scan_project(project)
    assert len(of_kind(result)) == 1
    assert not (tmp_path / "profiles" / "demo" / "logs" / "gateway.log").exists()


def test_localappdata_used_without_hermes_home(tmp_path, monkeypatch) -> None:
    """T14: `HERMES_HOME` снят, задан `LOCALAPPDATA` → журнал из `LOCALAPPDATA/hermes`."""
    monkeypatch.delenv("HERMES_HOME", raising=False)
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localappdata"))
    project = stand(tmp_path, monkeypatch)
    write_log([log_line(12)], home=tmp_path / "localappdata" / "hermes")
    assert len(of_kind(scan_project(project))) == 1


def test_install_home_matches_project_module(tmp_path, monkeypatch) -> None:
    """T15: зеркало `keeper_scan.install_home` не разъезжается с мастером установки."""
    monkeypatch.delenv("HERMES_PROFILE", raising=False)
    forms = [
        {"HERMES_HOME": str(tmp_path / "home")},
        {"HERMES_HOME": str(tmp_path / "profiles" / "demo")},
        {"LOCALAPPDATA": str(tmp_path / "localappdata")},
    ]
    for form in forms:
        monkeypatch.delenv("HERMES_HOME", raising=False)
        monkeypatch.delenv("LOCALAPPDATA", raising=False)
        for name, value in form.items():
            monkeypatch.setenv(name, value)
        assert keeper_scan.install_home() == project_install_home(), form
