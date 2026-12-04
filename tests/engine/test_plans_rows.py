# -*- coding: utf-8 -*-
"""Обзор планов в панели: статус, причина и «что сделать» (план 5, шаг S2A).

Проверяется то, что читает панель: `gate.plans_rows` — состояние строки считается
решением стража (`build_ctx` + `decide`), а остаточный стоп-файл статус не подменяет.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import config as config_mod
import gate
from engine_kit import PLAN, cards, complete, make_project, write_approval

LONG_REASON = ("остановка владельцем: ждём решения по разведке готовых решений, потому "
               "что план опирается на найденный код, а без ответа владельца дальше идти "
               "нельзя — причина длиннее ста двадцати символов, чтобы проверить перенос")


@pytest.fixture()
def stand(project: Path, hermes_stub: Path, monkeypatch):
    """Пути плана 1 на временном проекте (шаблон — tests/engine/test_risk.py)."""
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    return project, config_mod.load(project)


def rows(root: Path) -> list[dict]:
    return gate.plans_rows(config_mod.load(root))


def plan_row(root: Path, plan_id: str = "1") -> dict:
    return next(row for row in rows(root) if str(row["id"]) == plan_id)


def write_stop(root: Path, plan_id: str = "1", **payload) -> Path:
    path = Path(root) / ".pipeline" / "state" / f"plan_{plan_id}_stop.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def mark_cron(root: Path) -> Path:
    """Метка заведённой cron-джобы: её пишет мастер установки (`setup_flow`)."""
    path = Path(root) / ".pipeline" / "cron.json"
    path.write_text(json.dumps({"driver": "demo", "name": gate.CRON_JOB_NAME,
                                "workdir": str(root)}, ensure_ascii=False), encoding="utf-8")
    return path


def test_running_plan_with_cron_marker_has_no_action(stand):
    root, _cfg = stand
    mark_cron(root)
    row = plan_row(root)
    assert row["state"] == "running"
    assert row["state_label"] == "идёт"
    assert row["note"] == ""
    assert row["action"] == {"kind": "none", "text": "", "command": ""}


def test_missing_cron_marker_gives_cron_action(stand):
    root, _cfg = stand
    row = plan_row(root)
    assert row["state"] == "running"
    assert row["action"]["kind"] == "cron"
    assert "cron create" in row["action"]["command"]
    assert f'--name "{gate.CRON_JOB_NAME}"' in row["action"]["command"]
    assert f'--workdir "{root}"' in row["action"]["command"]


def test_owner_stop_is_stopped_and_keeps_reason_whole(stand):
    root, _cfg = stand
    write_stop(root, kind="owner", source="owner", reason=LONG_REASON,
               at="06.11.2026 22:00:00")
    row = plan_row(root)
    assert row["state"] == "stopped"
    assert row["state_label"] == "остановлен"
    assert row["reason"] == LONG_REASON              # посимвольно, без обрезки
    assert row["action"]["kind"] == "resume"
    assert row["action"]["command"].endswith("--plan 1 --resume")


def test_blocked_step_card_gives_unblock_with_command(tmp_path: Path, hermes_stub: Path,
                                                     monkeypatch):
    # require_prompt=False — карточка шага создаётся сразу, без заказа постановки.
    root = make_project(tmp_path / "blocked", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    assert gate.main(["--plan", "1", "--run"]) == 0
    created = cards(hermes_stub)
    assert [card["key"] for card in created] == ["planloop:1:S1:step"]
    card_id = created[0]["id"]
    complete(hermes_stub, "S1:step", status="blocked")
    row = plan_row(root)
    assert row["state"] == "stopped"
    assert row["action"]["kind"] == "unblock"
    assert card_id in row["action"]["text"]
    assert row["action"]["command"] == f"hermes kanban --board testboard unblock {card_id}"


def test_incident_without_blocked_card_gives_tick(tmp_path: Path, hermes_stub: Path,
                                                  monkeypatch):
    root = make_project(tmp_path / "incident", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    assert gate.main(["--plan", "1", "--run"]) == 0
    card_id = cards(hermes_stub)[0]["id"]
    complete(hermes_stub, "S1:step", status="crashed")
    # Инцидентный стоп-флаг ставит сам страж; причина та же, что в решении.
    write_stop(root, kind="incident", source="gate",
               reason=f"карточка шага {card_id} в статусе crashed: прогон упал")
    row = plan_row(root)
    assert row["state"] == "stopped"
    assert row["action"]["kind"] == "tick"
    assert row["action"]["command"].endswith("--plan 1 --run")


def test_cleared_incident_stop_is_running_with_note(stand):
    root, _cfg = stand
    write_stop(root, kind="incident", source="gate",
               reason="нет постановки шага S1: заказана роли prompter")
    row = plan_row(root)
    assert row["state"] == "running"
    assert row["note"] == ("стоп снят (было: нет постановки шага S1: "
                           "заказана роли prompter)")
    assert row["stop"] is not None                   # файл-то есть
    assert row["action"]["kind"] == "none"


def test_hold_gives_unhold_action(stand):
    root, _cfg = stand
    assert gate.main(["--plan", "1", "--hold", "S1"]) == 0
    row = plan_row(root)
    assert row["state"] == "running"
    assert row["action"]["kind"] == "unhold"
    assert "S1" in row["action"]["text"]
    assert "--unhold S1" in row["action"]["command"]


def test_plan_outside_driven_list_is_not_driven(tmp_path: Path, hermes_stub: Path,
                                                monkeypatch):
    root = make_project(tmp_path / "not-driven", driven_plans=["2"])
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    row = plan_row(root)
    assert row["state"] == "not-driven"
    assert row["state_label"] == "не ведётся"
    assert row["reason"] == gate.NOT_DRIVEN_REASON
    assert row["action"]["kind"] == "drive"
    # Подсказка строки — та же команда включения, которой отказывает адресный тик:
    # живой `driven_plans` плюс номер в конце (S2 плана 14).
    command = row["action"]["command"]
    assert command.startswith("hermes pipeline config --set driven_plans '")
    assert json.loads(command.split("'")[1]) == ["2", "1"]
    assert command == gate.driven_command(config_mod.load(root), "1")
    assert gate.not_driven_refusal(config_mod.load(root), "1").endswith(
        "включить: " + command)


def test_closed_plan_ignores_stop_file(stand):
    root, _cfg = stand
    path = root / "docs" / "plans" / "1-demo.md"
    path.write_text(PLAN.replace("| открыт |", "| закрыт |"), encoding="utf-8")
    write_approval(root, path)
    # Стоп-файл поставлен заранее: закрытый план обязан остаться закрытым.
    write_stop(root, kind="owner", source="owner", reason="остановка владельцем")
    row = plan_row(root)
    assert row["state"] == "closed"
    assert row["state_label"] == "закрыт"
    assert row["action"] == {"kind": "none", "text": "закрыт, действий не требуется",
                             "command": ""}


def test_plan_row_carries_approval_label(stand):
    """Утверждение видно отдельным бейджем: состояния конвейера про него не говорят (0.22.0)."""
    root, _cfg = stand
    mark_cron(root)
    row = plan_row(root)
    assert row["approval"]["state"] == "approved", row["approval"]
    assert row["approval"]["label"] == "утверждён"
    assert row["approval"]["approved_at"]
    assert row["state_label"] in ("идёт", "остановлен", "закрыт", "не ведётся")


def test_plan_row_marks_changed_plan(stand):
    """План правился после утверждения: бейдж «изменён после утверждения», а не «утверждён»."""
    root, _cfg = stand
    mark_cron(root)
    plan = Path(root) / "docs" / "plans" / "1-demo.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\n- правка после утверждения\n",
                    encoding="utf-8")
    row = plan_row(root)
    assert row["approval"]["state"] == "changed", row["approval"]
    assert row["approval"]["label"] == "изменён после утверждения"


# ─────────────── план 19, S1: закрытая строка без полной сборки решения ───────────────

#: Журнал целиком закрыт: план закрыт дешёвым разбором (`plan_steps` + `closed_steps`).
CLOSED_PLAN = PLAN.replace("| открыт |", "| закрыт |")
#: План без раздела «Шаги»: закрытость им не считается (Д6), причина — «раздел шагов
#: не распознан», то есть план идёт полным путём.
NO_STEPS_PLAN = (PLAN.split("## Шаги")[0] + "## Журнал выполнения"
                 + PLAN.split("## Журнал выполнения")[1]).replace("| открыт |", "| закрыт |")


def add_plan(root: Path, number: int, text: str = PLAN) -> Path:
    """Второй (третий) план стенда: копия шаблона с другим номером и записью утверждения."""
    path = Path(root) / "docs" / "plans" / f"{number}-demo.md"
    path.write_text(text.replace("# 1.", f"# {number}."), encoding="utf-8")
    write_approval(root, path)
    return path


def close_plan(root: Path, number: int = 1) -> Path:
    """Закрыть план стенда в журнале (все строки «закрыт») и переутвердить версию."""
    path = Path(root) / "docs" / "plans" / f"{number}-demo.md"
    path.write_text(CLOSED_PLAN.replace("# 1.", f"# {number}."), encoding="utf-8")
    write_approval(root, path)
    return path


def test_closed_plan_skips_collector_open_plan_calls_it_once(tmp_path: Path,
                                                             hermes_stub: Path, monkeypatch):
    """Закрытый план строку не собирает: сборщик зовётся только для открытого (19-S1)."""
    root = make_project(tmp_path / "counted", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    add_plan(root, 1)                                   # план 1 — закрыт в журнале
    close_plan(root, 1)
    add_plan(root, 2)                                   # план 2 — открыт
    calls: list[str] = []
    real = gate.collector

    def counted(p):
        calls.append(p.plan_id)
        return real(p)

    monkeypatch.setattr(gate, "collector", counted)
    rows = gate.plans_rows(config_mod.load(root))
    assert calls == ["2"], calls                          # закрытый план сборщик не звал
    by_id = {str(row["id"]): row for row in rows}
    assert by_id["1"]["state"] == "closed"
    assert by_id["2"]["state"] != "closed"


def test_closed_plan_row_equals_full_view_except_reason(tmp_path: Path, hermes_stub: Path,
                                                        monkeypatch):
    """Дешёвая строка закрытого плана равна полной: расходится только причина (Д3)."""
    root = make_project(tmp_path / "parity", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    close_plan(root, 1)
    cfg = config_mod.load(root)
    row = next(item for item in gate.plans_rows(cfg) if str(item["id"]) == "1")
    view = gate.plan_view(cfg, gate.resolve_paths(cfg, "1"),
                          set(gate.registry.driven_ids(cfg)), True)
    common = set(view) - {"reason"}
    assert common <= set(row), sorted(set(view) - set(row))
    for key in sorted(common):
        assert row[key] == view[key], key
    assert row["reason"] == gate.CLOSED_REASON
    assert row["reason"] != view["reason"]               # прежний текст причины — другой


def test_plan_without_steps_section_takes_full_path(tmp_path: Path, hermes_stub: Path,
                                                    monkeypatch):
    """Журнал закрыт, а раздел шагов не распознан: это не закрытость (Д6)."""
    root = make_project(tmp_path / "no-steps", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    plan = Path(root) / "docs" / "plans" / "1-demo.md"
    plan.write_text(NO_STEPS_PLAN, encoding="utf-8")
    write_approval(root, plan)
    calls: list[str] = []
    real = gate.collector
    monkeypatch.setattr(gate, "collector", lambda p: (calls.append(p.plan_id), real(p))[1])
    row = plan_row(root)
    assert calls == ["1"]                                # дешёвая ветка не сработала
    assert row["state"] == "closed"
    assert "не распознан раздел шагов" in row["reason"]


def test_broken_plan_state_does_not_break_table(tmp_path: Path, hermes_stub: Path,
                                                monkeypatch):
    """Сбой одного плана не роняет таблицу: строка `stopped` с причиной (живой `KeyError`)."""
    root = make_project(tmp_path / "broken", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    add_plan(root, 2)
    add_plan(root, 3)
    clean = {str(row["id"]): row for row in gate.plans_rows(config_mod.load(root))}
    Path(root, ".pipeline", "state", "plan_3_state.json").write_text("{ битый json",
                                                                     encoding="utf-8")
    rows = gate.plans_rows(config_mod.load(root))
    assert [str(row["id"]) for row in rows] == ["1", "2", "3"]
    by_id = {str(row["id"]): row for row in rows}
    assert by_id["1"] == clean["1"] and by_id["2"] == clean["2"]
    assert by_id["3"]["state"] == "stopped"
    assert by_id["3"]["reason"]
    assert by_id["3"]["approval"]["state"]                # набор ключей полный (было KeyError)


def test_closed_plan_with_broken_state_row_is_stopped(tmp_path: Path, hermes_stub: Path,
                                                      monkeypatch):
    """Сбой чтения состояния закрытого плана — не закрытость, а строка сбоя (§4.1 п.4)."""
    root = make_project(tmp_path / "broken-closed", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    close_plan(root, 1)
    add_plan(root, 2)
    clean = {str(row["id"]): row for row in gate.plans_rows(config_mod.load(root))}
    Path(root, ".pipeline", "state", "plan_1_state.json").write_text("не json", encoding="utf-8")
    rows = gate.plans_rows(config_mod.load(root))
    by_id = {str(row["id"]): row for row in rows}
    assert by_id["1"]["state"] == "stopped"
    assert "файл состояния не читается" in by_id["1"]["reason"]
    assert clean["1"]["state"] == "closed"                # до сбоя план был закрыт
    assert by_id["2"] == clean["2"]                       # второй план не задет (F5)


def test_closed_plan_with_leftover_stop_keeps_stop_field(tmp_path: Path, hermes_stub: Path,
                                                         monkeypatch):
    """Закрытый план остаётся закрытым и с остаточным стопом; поле `stop` при этом не пустое."""
    root = make_project(tmp_path / "closed-stop", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    close_plan(root, 1)
    write_stop(root, kind="owner", source="owner", reason="остановка владельцем")
    row = plan_row(root)
    assert row["state"] == "closed"
    assert row["action"] == {"kind": "none", "text": "закрыт, действий не требуется",
                             "command": ""}
    assert row["stop"] and row["stop"]["kind"] == "owner"


def test_wrong_type_state_field_does_not_break_table(tmp_path: Path, hermes_stub: Path,
                                                     monkeypatch):
    """Кривой тип поля состояния не роняет таблицу: `hold_steps: 5` читается пустым (F4).

    Живой дефект круга 1: валидный json с числом вместо списка давал `TypeError: 'int'
    object is not iterable` — и на дешёвой ветке закрытого плана, и на полной сборке
    открытого. §4.3 постановки обещает «любой сбой на пути строки не выносит таблицу».
    """
    root = make_project(tmp_path / "wrong-type", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    close_plan(root, 1)                                   # закрытый план — дешёвая ветка
    add_plan(root, 2)                                     # открытый — полная сборка
    clean = {str(row["id"]): row for row in gate.plans_rows(config_mod.load(root))}
    for plan_id in ("1", "2"):
        Path(root, ".pipeline", "state", f"plan_{plan_id}_state.json").write_text(
            json.dumps({"hold_steps": 5}), encoding="utf-8")
    rows = gate.plans_rows(config_mod.load(root))
    assert [str(row["id"]) for row in rows] == ["1", "2"]
    by_id = {str(row["id"]): row for row in rows}
    assert by_id["1"]["state"] == "closed" and by_id["1"]["hold"] == []
    assert by_id["2"]["state"] == "running" and by_id["2"]["hold"] == []
    assert by_id == clean                                 # остальные поля те же


def test_row_failure_of_any_type_keeps_table(tmp_path: Path, hermes_stub: Path, monkeypatch):
    """Сбой строки вне прежнего списка исключений тоже не уносит таблицу (F4, §4.3)."""
    root = make_project(tmp_path / "any-fail", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    add_plan(root, 2)
    real = gate.plan_view

    def broken(cfg, p, driven, cron_ok):
        if str(p.plan_id) == "2":
            raise TypeError("'int' object is not iterable")
        return real(cfg, p, driven, cron_ok)

    monkeypatch.setattr(gate, "plan_view", broken)
    rows = gate.plans_rows(config_mod.load(root))
    assert [str(row["id"]) for row in rows] == ["1", "2"]
    by_id = {str(row["id"]): row for row in rows}
    assert by_id["1"]["state"] != "stopped"               # соседняя строка цела
    assert by_id["2"]["state"] == "stopped"
    assert "int" in by_id["2"]["reason"]
    assert by_id["2"]["approval"]["state"]                # набор ключей строки полный


@pytest.mark.parametrize("exc,expected", [(ValueError(""), "ValueError"),
                                          (gate.GateError(""), "GateError")])
def test_failed_row_reason_names_exception_type(tmp_path: Path, hermes_stub: Path,
                                                monkeypatch, exc: Exception, expected: str):
    """Пустое сообщение исключения не оставляет строку без причины: имя класса (F15).

    `str(exc)` у `raise ValueError("")` пуст, и строка остановленного плана приходила без
    причины. Обе ветки сбоя (`plan_view` ловит `GateError`, `plans_rows` — остальное)
    отдают имя класса, а не пустую строку.
    """
    root = make_project(tmp_path / f"empty-{expected}", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    add_plan(root, 2)
    real = gate.plan_view

    def broken(cfg, p, driven, cron_ok):
        if str(p.plan_id) == "2":
            raise exc
        return real(cfg, p, driven, cron_ok)

    monkeypatch.setattr(gate, "plan_view", broken)
    row = next(item for item in rows(root) if str(item["id"]) == "2")
    assert row["state"] == "stopped"
    assert row["reason"] == expected
