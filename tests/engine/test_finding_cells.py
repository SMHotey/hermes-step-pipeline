# -*- coding: utf-8 -*-
"""Реестр находок: разделитель внутри обратных кавычек — текст ячейки (план 20, S4).

29.11.2026 план 34 встал инцидентом: строка 18 реестра постановки несла перечень полей
`logo|address|telephone` в одних обратных кавычках, разбор насчитал 7 ячеек вместо 5,
`gate.parse_findings` бросил `GateError`, страж поставил инцидентный стоп — и план стоял
восемь часов при уже выданном APPROVE и неначатом коде шага. Тот же класс дефекта один раз
уже останавливал шаг 9-S1 (19.11.2026, `\\|` внутри команды), тогда правили только
экранирование.

Правило: `|` вне пар обратных кавычек — разделитель ячеек, внутри пары — литерал ячейки;
`\\|` остаётся литералом в любом месте строки; непарная кавычка возвращает прежний разбор
(по каждому неэкранированному `|`); строка с лишней ячейкой по-прежнему ошибка — терпимость
к code span не разрешает лишних ячеек.
"""
from __future__ import annotations

import sys

from engine_kit import ENGINE

sys.path.insert(0, str(ENGINE))

import gate  # noqa: E402 - разбор реестра принадлежит движку

# Эталонные строки замера из постановки (§6.1). Порядок и ожидания — её же.
INCIDENT_ROW = "| F8 | стиль | C7: полей `logo|address|telephone` в списке нет | Заменить перечень | не блокирует |"
ESCAPED_ROW = "| F1 | стиль | `ls docs \\| grep 9-S1` → пусто | дописать | не блокирует |"
TWO_SPANS_ROW = "| F2 | стиль | `a|b` и `c|d` — два span | правка | не блокирует |"
UNPAIRED_ROW = "| F3 | стиль | тут `одна кавычка | и ещё | правка | не блокирует |"
EXTRA_CELL_ROW = "| F4 | стиль | текст | правка | лишняя | не блокирует |"

PROMPT_HEADER_LINE = "| " + " | ".join(gate.PROMPT_FINDINGS_HEADER) + " |"
PLAN_HEADER_LINE = "| " + " | ".join(gate.FINDINGS_HEADER) + " |"


def prompt_registry(*rows: str) -> str:
    """Текст реестра постановки: шапка, разделитель и строки как есть."""
    sep = "|" + "---|" * len(gate.PROMPT_FINDINGS_HEADER)
    return "\n".join([PROMPT_HEADER_LINE, sep, *rows]) + "\n"


def naive_cells(line: str) -> list[str]:
    """Прежний разбор: строка режется по каждому неэкранированному `|`, кавычки не в счёт."""
    body = str(line).strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.replace("\\|", "|").strip() for cell in _split_unescaped(body)]


def _split_unescaped(text: str) -> list[str]:
    cells: list[str] = []
    current: list[str] = []
    for index, char in enumerate(text):
        if char == "|" and (index == 0 or text[index - 1] != "\\"):
            cells.append("".join(current))
            current = []
            continue
        current.append(char)
    cells.append("".join(current))
    return cells


def count_naive(line: str) -> int:
    """Число ячеек по прежнему правилу — с ним сверяется терпимый разбор."""
    return len(naive_cells(line))


def test_incident_row_gives_five_cells_and_keeps_text() -> None:
    """Строка из инцидента 29.11.2026: 5 ячеек, третья несёт перечень целиком."""
    cells = gate._finding_cells(INCIDENT_ROW)

    assert len(cells) == 5
    assert "`logo|address|telephone`" in cells[2]
    assert count_naive(INCIDENT_ROW) == 7          # прежний разбор на этой строке — 7


def test_two_code_spans_in_one_cell() -> None:
    """Две пары кавычек в одной ячейке — по-прежнему одна ячейка."""
    cells = gate._finding_cells(TWO_SPANS_ROW)

    assert len(cells) == 5
    assert "`a|b`" in cells[2] and "`c|d`" in cells[2]


def test_escaped_pipe_stays_literal() -> None:
    """`\\|` — литерал, и в тексте ячейки он остаётся `|`, а не `\\|`."""
    cells = gate._finding_cells(ESCAPED_ROW)

    assert len(cells) == 5
    assert "|" in cells[2]
    assert "\\|" not in cells[2]


def test_unpaired_backtick_keeps_previous_split(capsys) -> None:
    """Непарная кавычка — прежний разбор, а лишняя ячейка склеивается (план 23, S1).

    Сверка числа ячеек с наивным разбором остаётся: непарная кавычка по-прежнему не
    защищает `|`. Ожидание отказа снято: с шага 23-S1 лишние ячейки склеиваются в «Что
    сделать», поэтому оба текста (`и ещё`, `правка`) остаются в разобранной строке.
    """
    cells = gate._finding_cells(UNPAIRED_ROW)

    assert len(cells) == 6
    assert len(cells) == count_naive(UNPAIRED_ROW)

    parsed = gate.parse_findings(prompt_registry(UNPAIRED_ROW), "prompt-20-S4-findings.md",
                                 gate.PROMPT_FINDINGS_HEADER, gate.PROMPT_FINDINGS_KEYS,
                                 id_re=gate.FINDING_ID_RE)
    assert parsed[0]["status"] == "не блокирует"
    assert "и ещё" in parsed[0]["action"] and "правка" in parsed[0]["action"]
    assert "ячеек 6, шапка 5 — лишние склеены" in capsys.readouterr().err


def test_extra_cell_is_glued_not_dropped(tmp_path, capsys) -> None:
    """Лишняя ячейка (вне кавычек) склеивается, а не отбрасывается (план 23, S1).

    До 23-S1 здесь ждали `GateError` «ячеек 6, нужно 5»: шаги 17-S8 и 17-S10 стояли на
    таких строках, хотя данные были целы. Проверка не ослаблена, а переадресована новому
    поведению: строка читается (разбором и через файл), статус берётся из ячейки-статуса,
    текст лишней ячейки остаётся в «Что сделать».
    """
    parsed = gate.parse_findings(prompt_registry(EXTRA_CELL_ROW), "prompt-20-S4-findings.md",
                                 gate.PROMPT_FINDINGS_HEADER, gate.PROMPT_FINDINGS_KEYS,
                                 id_re=gate.FINDING_ID_RE)
    assert parsed[0]["id"] == "F4"
    assert parsed[0]["status"] == "не блокирует"
    assert "правка" in parsed[0]["action"] and "лишняя" in parsed[0]["action"]

    path = tmp_path / "prompt-20-S4-findings.md"
    path.write_text(prompt_registry(EXTRA_CELL_ROW), encoding="utf-8")
    loaded = gate.load_findings(path, gate.PROMPT_FINDINGS_HEADER,
                                gate.PROMPT_FINDINGS_KEYS, id_re=gate.FINDING_ID_RE)
    assert loaded[0]["action"] == "правка — лишняя"
    assert "— лишние склеены" in capsys.readouterr().err


def test_headers_read_as_before(tmp_path) -> None:
    """Шапка таблицы разбирается в свой же кортеж, и `load_findings` её находит."""
    assert tuple(gate._finding_cells(PROMPT_HEADER_LINE)) == gate.PROMPT_FINDINGS_HEADER
    assert tuple(gate._finding_cells(PLAN_HEADER_LINE)) == gate.FINDINGS_HEADER

    prompt_path = tmp_path / "prompt-20-S4-findings.md"
    prompt_path.write_text(prompt_registry(INCIDENT_ROW), encoding="utf-8")
    parsed = gate.load_findings(prompt_path, gate.PROMPT_FINDINGS_HEADER,
                                gate.PROMPT_FINDINGS_KEYS, id_re=gate.FINDING_ID_RE)
    assert [item["id"] for item in parsed] == ["F8"]
    assert "logo|address|telephone" in parsed[0]["text"]

    plan_path = tmp_path / "plan-20-findings.md"
    plan_path.write_text("\n".join([PLAN_HEADER_LINE, "|---|---|---|---|---|---|",
                                    "| F1 | S4 | стиль | текст | правка | не блокирует |"]) + "\n",
                         encoding="utf-8")
    parsed_plan = gate.load_findings(plan_path)
    assert [item["id"] for item in parsed_plan] == ["F1"]


def test_twelve_finding_registry_reads(tmp_path) -> None:
    """Фикстура «Готово =»: 12 строк реестра постановки читаются без ошибки числа ячеек."""
    rows = []
    for number in range(1, 13):
        if number == 8:
            rows.append(INCIDENT_ROW.replace("F8", f"F{number}"))
            continue
        rows.append(f"| F{number} | стиль | находка {number} | правка {number} | не блокирует |")

    path = tmp_path / "prompt-34-S14-findings.md"
    path.write_text(prompt_registry(*rows), encoding="utf-8")

    parsed = gate.load_findings(path, gate.PROMPT_FINDINGS_HEADER,
                                gate.PROMPT_FINDINGS_KEYS, id_re=gate.FINDING_ID_RE)

    assert len(parsed) == 12
    assert [item["id"] for item in parsed] == [f"F{number}" for number in range(1, 13)]
    assert "logo|address|telephone" in parsed[7]["text"]


def test_writer_still_replaces_pipe() -> None:
    """Запись реестра не расширена: `|` в тексте по-прежнему пишется как `/`."""
    finding = {"id": "F1", "kind": "стиль",
               "text": "полей `logo|address|telephone` нет",
               "action": "заменить", "status": "не блокирует"}

    rows = gate.findings_table([finding], gate.PROMPT_FINDINGS_HEADER, gate.PROMPT_FINDINGS_KEYS)

    assert "logo/address/telephone" in rows[2]
    assert "logo|address" not in rows[2]
    # Записанная строка читается прежним числом ячеек — 5, без сюрпризов от кавычек.
    assert len(gate._finding_cells(rows[2])) == 5
