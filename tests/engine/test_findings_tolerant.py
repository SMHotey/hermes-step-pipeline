# -*- coding: utf-8 -*-
"""Реестр находок с лишней ячейкой читается, код берётся и по ID строки (план 23, S1).

Живые случаи: 09.12.2026 шаг 17-S8 стоял на десяти строках с шестой ячейкой
`Закрыто: …факт…`, 10.12.2026 шаг 17-S10 — на четырёх; данные были целы, не читался только
формат. Правило шага: лишние ячейки склеиваются в «Что сделать» (решение Д2 постановки),
статус берётся из ячейки-статуса, отказ остаётся только при нехватке ячеек и при чужой
шапке. Второй источник кода находки — ID строки (`F3` → `F03`), и только для держания шага
(решение Д4); файл вопросов остаётся строгим (решение Д3).
"""
from __future__ import annotations

import sys

import pytest

from engine_kit import ENGINE

sys.path.insert(0, str(ENGINE))

import gate  # noqa: E402 - разбор реестра принадлежит движку
import keeper_heal  # noqa: E402 - соседний читатель реестра плана (смотритель)

STEP_HEADER_LINE = "| " + " | ".join(gate.STEP_FINDINGS_HEADER) + " |"
PLAN_HEADER_LINE = "| " + " | ".join(gate.FINDINGS_HEADER) + " |"
STEP_SEP = "|" + "---|" * len(gate.STEP_FINDINGS_HEADER)
PLAN_SEP = "|" + "---|" * len(gate.FINDINGS_HEADER)

# Живой вид строки 17-S10: лишняя ячейка «Закрыто: …факт…» стоит ПЕРЕД статусом.
SIX_CELLS_ROW = ("| F1 | значимая | F01 текст находки | правка | Закрыто: шаг 17-S10 | "
                 "закрыто |")
# Случай находки F-5 реестра плана: лишняя ячейка дописана ПОСЛЕ статуса.
EXTRA_AFTER_STATUS_ROW = ("| F1 | значимая | текст находки | правка | закрыто | "
                          "Закрыто: 17-S8 |")
FOUR_CELLS_ROW = "| F2 | стилистическая | текст находки | открыто |"
NO_CODE_ROW = "| F3 | стилистическая | текст без кода | правка | закрыто |"
NO_CODE_NOT_BLOCKING_ROW = "| F3 | стилистическая | текст без кода | правка | не блокирует |"
NO_ID_ROW = "|  | стилистическая | текст | правка | открыто |"
QUESTIONS_HEADER_LINE = "| " + " | ".join(gate.QUESTIONS_HEADER) + " |"
QUESTIONS_SEP = "|" + "---|" * len(gate.QUESTIONS_HEADER)
QUESTIONS_EXTRA_ROW = "| Q-1 | S1 | вопрос? | A | B | открыт | A | лишнее |"


def step_registry(*rows: str) -> str:
    """Текст реестра шага: шапка, разделитель и строки как есть."""
    return "\n".join([STEP_HEADER_LINE, STEP_SEP, *rows]) + "\n"


def questions_registry(*rows: str) -> str:
    """Текст файла вопросов: шапка, разделитель и строки как есть."""
    return "\n".join([QUESTIONS_HEADER_LINE, QUESTIONS_SEP, *rows]) + "\n"


def parse_step(text: str) -> list[dict]:
    """Разобрать реестр шага тем же вызовом, каким его читает движок."""
    return gate.parse_findings(text, "docs/reviews/step-23-S1-findings.md",
                               gate.STEP_FINDINGS_HEADER, gate.STEP_FINDINGS_KEYS,
                               kinds=gate.STEP_FINDING_KINDS)


def step(risk: str = "low") -> dict:
    """Шаг-исполнитель с нужным риском и объявленным прогоном."""
    return {"id": "S1", "epoch": "", "title": "Реестр находок", "days": 0.5, "owner": "",
            "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": "",
            "risk": risk,
            "runs": [{"command": "python -c pass", "expect": "exit", "value": "0",
                      "timeout": 60}]}


def proof() -> dict:
    """Доказательство зелёного прогона в том виде, в каком его пишет `run_step_runs`."""
    sha = "a" * 40
    return {"plan": "1", "step": "S1", "sha": sha, "total": 1, "green": 1, "seconds": 1.0,
            "budget": {},
            "runs": [{"command": "python -c pass", "outcome": "green", "code": 0,
                      "seconds": 1.0, "tail": ""}]}


def ctx(step_dict: dict, step_findings: list[dict] | None = None) -> dict:
    """Состояние «шаг done + ревью done» — точка, где решается закрытие."""
    return {"next": step_dict,
            "cards": [{"id": "t_step", "status": "done", "key": "planloop:1:S1:step",
                       "result": "", "error": ""},
                      {"id": "t_review1", "status": "done",
                       "key": "planloop:1:S1:review:1", "result": "", "error": ""}],
            "prev_cards": [], "closed": [], "prev_closed": None, "prev_verdict": None,
            "stop": None, "hold": [], "verdict": None, "journal_closed": False,
            "plan_id": "1", "step_runs": proof(), "fixes": [],
            "step_findings": step_findings or [],
            "max_fix_rounds": 2, "max_fix_rounds_high": 3, "prefetch": False,
            "require_prompt": True, "next_step": None, "next_prompt": None,
            "next_cards": []}


def test_six_cells_row_closes_step_and_keeps_every_cell(capsys) -> None:
    """С1 (живой вид 17-S10): строка с шестью ячейками читается и шаг закрывается.

    Все непустые тексты ячеек остаются в разобранной строке: «Что сделать» несёт и правку,
    и факт «Закрыто: …», который автор дописал лишней колонкой.
    """
    rows = parse_step(step_registry(SIX_CELLS_ROW))

    assert len(rows) == 1
    row = rows[0]
    assert row["id"] == "F1" and row["kind"] == "значимая"
    assert row["status"] == "закрыто"
    assert "правка" in row["action"]
    assert "Закрыто: шаг 17-S10" in row["action"]
    assert "F01 текст находки" in row["text"]

    err = capsys.readouterr().err
    assert "[registry] строка 3: ячеек 6, шапка 5 — лишние склеены" in err

    assert gate.open_step_findings({"step_findings": rows}) == []
    d = gate.decide(ctx(step("low"), step_findings=rows))
    assert d["action"] == "close_step", d


def test_four_cells_row_still_refused_with_line_sample() -> None:
    """С2: ячеек меньше шапки — прежний отказ, и в тексте есть номер строки и сама строка."""
    with pytest.raises(gate.GateError) as exc:
        parse_step(step_registry(FOUR_CELLS_ROW))

    message = str(exc.value)
    assert "строка 3" in message
    assert "ячеек 4" in message and "нужно 5" in message
    assert FOUR_CELLS_ROW in message, "образец строки обязан быть в тексте отказа"


def test_code_from_row_id_releases_step_only_when_closed() -> None:
    """С3 (Д4): код берётся по ID строки; `закрыто` снимает код, `не блокирует` держит."""
    closed = parse_step(step_registry(NO_CODE_ROW))
    assert closed[0]["text"] == "текст без кода"
    assert gate.closed_step_finding_codes({"step_findings": closed}) == {"F03"}

    held = parse_step(step_registry(NO_CODE_NOT_BLOCKING_ROW))
    assert gate.closed_step_finding_codes({"step_findings": held}) == set()


def test_row_without_id_and_code_keeps_previous_refusal() -> None:
    """С4: строка без ID и без кода — прежний отказ с подсказкой вида идентификатора."""
    with pytest.raises(gate.GateError) as exc:
        parse_step(step_registry(NO_ID_ROW))

    assert "идентификатор не вида" in str(exc.value)


def test_plan_header_in_step_registry_is_refusal_with_header_sample() -> None:
    """С5: шапка изменённого размера (шесть колонок) — отказ с образцом шапки реестра шага."""
    text = "\n".join([PLAN_HEADER_LINE, PLAN_SEP,
                      "| F1 | S1 | значимая | текст | правка | закрыто |"]) + "\n"

    with pytest.raises(gate.GateError) as exc:
        parse_step(text)

    message = str(exc.value)
    assert "нет шапки таблицы" in message
    assert STEP_HEADER_LINE in message
    assert "step-23-S1-findings.md" in message


def test_extra_cell_after_status_keeps_its_text(capsys) -> None:
    """С6 (случай F-5 плана): лишняя ячейка ПОСЛЕ статуса — статус из статуса, текст цел."""
    rows = parse_step(step_registry(EXTRA_AFTER_STATUS_ROW))

    assert rows[0]["status"] == "закрыто"
    assert "правка" in rows[0]["action"]
    assert "Закрыто: 17-S8" in rows[0]["action"]

    assert "ячеек 6, шапка 5 — лишние склеены" in capsys.readouterr().err
    d = gate.decide(ctx(step("low"), step_findings=rows))
    assert d["action"] == "close_step", d


def test_plan_registry_row_with_extra_cell_keeps_text(capsys) -> None:
    """С8 (F4 реестра шага): норма общая для трёх таблиц — склейка работает и на шапке плана.

    У реестра плана шесть объявленных колонок, лишняя седьмая не должна ни терять текст,
    ни уезжать в статус: статус берётся из ячейки-статуса, прочее склеивается в «Что сделать».
    """
    row = "| F1 | S1 | стиль | текст находки | правка | закрыто | Закрыто: факт |"
    text = "\n".join([PLAN_HEADER_LINE, PLAN_SEP, row]) + "\n"

    rows = gate.parse_findings(text, "docs/reviews/plan-23-findings.md",
                               gate.FINDINGS_HEADER, gate.FINDINGS_KEYS)

    assert len(rows) == 1
    assert rows[0]["id"] == "F1" and rows[0]["step"] == "S1"
    assert rows[0]["kind"] == "стиль"
    assert rows[0]["status"] == "закрыто"
    assert "правка" in rows[0]["action"]
    assert "Закрыто: факт" in rows[0]["action"]
    assert "текст находки" in rows[0]["text"]
    assert "[registry] строка 3: ячеек 7, шапка 6 — лишние склеены" in capsys.readouterr().err


def test_keeper_reads_plan_registry_row_with_extra_cell() -> None:
    """С9 (класс F1): соседний читатель — смотритель — видит лишнюю ячейку так же, как страж.

    Иначе реестр плана с дописанной колонкой `Закрыто: …` валил бы починку смотрителя,
    хотя страж такую строку уже читает.
    """
    row = "| F1 | S1 | значимая | текст находки | правка | закрыто | Закрыто: факт |"
    text = "\n".join([PLAN_HEADER_LINE, PLAN_SEP, row]) + "\n"

    rows = keeper_heal.parse_registry(text)

    assert [item["id"] for item in rows] == ["F1"]
    cells = rows[0]["cells"]
    assert len(cells) == len(keeper_heal.FINDING_HEADER)
    assert cells[0] == "F1" and cells[1] == "S1" and cells[2] == "значимая"
    assert cells[3] == "текст находки"
    assert "правка" in cells[4] and "Закрыто: факт" in cells[4]
    assert cells[5] == "закрыто"


def test_keeper_still_refuses_row_with_missing_cells() -> None:
    """С9, граница: нехватка ячеек у смотрителя остаётся отказом — там текст теряется."""
    row = "| F1 | S1 | значимая | текст | правка |"
    text = "\n".join([PLAN_HEADER_LINE, PLAN_SEP, row]) + "\n"

    with pytest.raises(keeper_heal.FindingsError) as exc:
        keeper_heal.parse_registry(text)

    assert "ячейками вместо" in str(exc.value)


def test_questions_file_stays_strict_on_extra_cell() -> None:
    """С7 (Д3): у файла вопросов последняя колонка — «Ответ», терпимость не включается."""
    path = "docs/reviews/plan-1-questions.md"
    rules = gate._question_rules()

    with pytest.raises(gate.GateError) as exc:
        gate.parse_findings(questions_registry(QUESTIONS_EXTRA_ROW), path,
                            gate.QUESTIONS_HEADER, gate.QUESTIONS_KEYS, **rules)

    message = str(exc.value)
    assert "строка 3" in message
    assert "ячеек 8" in message and "нужно 7" in message
