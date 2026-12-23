# -*- coding: utf-8 -*-
"""Бюджет размера файлов и функций (план 27 S3): сторож держит потолки монолитов.

Пять случаев T1–T5 без сети, движка и внешних зависимостей (только stdlib):
T1 — текущие файлы и функции в бюджете;
T2 — превышение строки файла в минимальном примере ловится;
T3 — превышение длины функции ловится;
T4 — бюджет не выше фактического размера (поднять потолок нельзя, понизить можно);
T5 — в `docs/ARCHITECTURE.md` есть раздел «Переходы состояния» с таблицей артефактов.

Длина функции — `end_lineno - lineno + 1` по `ast.walk` (`FunctionDef`/`AsyncFunctionDef`,
включая вложенные и методы классов); число строк файла — `len(text.splitlines())`.
"""
from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
ARCHITECTURE = REPO / "docs" / "ARCHITECTURE.md"

# Потолки файлов — замер на начало шага (факт, без запаса).
FILE_BUDGETS = {
    "step_pipeline/engine/gate.py": 11919,
    "step_pipeline/ui_server.py": 5228,
    "step_pipeline/snapshot.py": 2868,
    "step_pipeline/engine/keeper_heal.py": 2104,
}

# Личные потолки пяти функций — факт на начало шага; у остальных предел общий.
FUNCTION_BUDGETS = {
    "step_pipeline/engine/gate.py::run_gate": 407,
    "step_pipeline/engine/gate.py::build_ctx": 382,
    "step_pipeline/engine/gate.py::main": 392,
    "step_pipeline/engine/gate.py::_decide_base": 358,
    "step_pipeline/ui_server.py::_validate_patch": 632,
}

FUNCTION_MAX_LINES = 450

ARTIFACTS = (
    "pipeline.json",
    "_state.json",
    "_stop.json",
    "queue.json",
    "tick.lock",
    "runs/",
    "metrics.jsonl",
    "notify.jsonl",
    "health.json",
    "docs/reviews",
    "kanban.db",
    "projects.json",
    "snapshot",
)


def count_lines(text: str) -> int:
    """Число строк файла: элементы `splitlines()`."""
    return len(text.splitlines())


def function_lengths(text: str) -> list[tuple[str, int]]:
    """Пары «имя функции → длина» по `ast.walk`, включая вложенные и методы."""
    tree = ast.parse(text)
    result: list[tuple[str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            length = (node.end_lineno or node.lineno) - node.lineno + 1
            result.append((node.name, length))
    return result


def max_function_length(text: str, name: str) -> int | None:
    """Наибольшая длина среди определений функции с данным именем (None — не найдена)."""
    lengths = [length for func_name, length in function_lengths(text) if func_name == name]
    return max(lengths) if lengths else None


def budget_violations(
    path: str,
    text: str,
    file_budgets: dict[str, int] | None = None,
    function_budgets: dict[str, int] | None = None,
    function_max_lines: int = FUNCTION_MAX_LINES,
) -> list[str]:
    """Нарушения бюджета для файла: имя объекта и два числа (факт и потолок)."""
    file_limits = FILE_BUDGETS if file_budgets is None else file_budgets
    func_limits = FUNCTION_BUDGETS if function_budgets is None else function_budgets
    violations: list[str] = []
    lines = count_lines(text)
    file_limit = file_limits.get(path)
    if file_limit is not None and lines > file_limit:
        violations.append(f"файл {path}: {lines} строк > бюджет {file_limit}")
    for name, length in function_lengths(text):
        key = f"{path}::{name}"
        limit = func_limits.get(key, function_max_lines)
        if length > limit:
            violations.append(f"функция {key}: {length} строк > потолок {limit}")
    return violations


def architecture_transitions_section(text: str) -> str:
    """Текст подраздела со словами «Переходы состояния» до следующего заголовка."""
    lines = text.splitlines()
    start = None
    for index, line in enumerate(lines):
        if line.startswith("#") and "Переходы состояния" in line:
            start = index
            break
    assert start is not None, "в docs/ARCHITECTURE.md нет заголовка «Переходы состояния»"
    level = len(lines[start]) - len(lines[start].lstrip("#"))
    end = len(lines)
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if line.startswith("#"):
            current = len(line) - len(line.lstrip("#"))
            if current <= level:
                end = index
                break
    return "\n".join(lines[start:end])


def table_rows(section: str) -> list[list[str]]:
    """Строки markdown-таблицы раздела без разделителя; первая строка — шапка."""
    rows: list[list[str]] = []
    for line in section.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if all(cell and set(cell) <= set("-: ") for cell in cells):
            continue
        rows.append(cells)
    return rows


def test_current_files_and_functions_within_budget():
    """T1: текущие четыре файла и все их функции не выше своих бюджетов."""
    violations: list[str] = []
    for path in FILE_BUDGETS:
        text = (REPO / path).read_text(encoding="utf-8")
        lines = count_lines(text)
        assert lines <= FILE_BUDGETS[path], f"файл {path}: {lines} строк > бюджет {FILE_BUDGETS[path]}"
        for name, length in function_lengths(text):
            key = f"{path}::{name}"
            limit = FUNCTION_BUDGETS.get(key, FUNCTION_MAX_LINES)
            assert length <= limit, f"функция {key}: {length} строк > потолок {limit}"
        violations.extend(budget_violations(path, text))
    assert violations == [], "\n".join(violations)


def test_file_line_overflow_is_caught_on_minimal_example(tmp_path):
    """T2: временный файл длиннее своего бюджета даёт нарушение с именем и двумя числами."""
    sample = tmp_path / "sample.py"
    sample.write_text("a = 1\nb = 2\nc = 3\nd = 4\ne = 5\n", encoding="utf-8")
    path = str(sample)
    violations = budget_violations(path, sample.read_text(encoding="utf-8"), file_budgets={path: 3})
    assert len(violations) == 1, violations
    message = violations[0]
    assert path in message
    assert "5" in message and "3" in message


def test_function_length_overflow_is_caught(tmp_path):
    """T3: функция длиннее личного потолка или общего предела ловится с именем и числами."""
    sample = tmp_path / "sample_func.py"
    body = ["def long_one():"]
    body += ["    x = 1"] * 6
    body.append("    return x")
    sample.write_text("\n".join(body) + "\n", encoding="utf-8")
    text = sample.read_text(encoding="utf-8")
    path = str(sample)
    assert count_lines(text) == 8 and max_function_length(text, "long_one") == 8

    personal = budget_violations(
        path, text, file_budgets={path: 20}, function_budgets={f"{path}::long_one": 5}
    )
    assert len(personal) == 1, personal
    assert "long_one" in personal[0]
    assert "8" in personal[0] and "5" in personal[0]

    general = budget_violations(
        path, text, file_budgets={path: 20}, function_budgets={}, function_max_lines=4
    )
    assert len(general) == 1, general
    assert "long_one" in general[0]
    assert "8" in general[0] and "4" in general[0]


def test_budget_never_above_actual_size():
    """T4: бюджет не выше факта — потолок с запасом запрещён, понижать можно."""
    texts = {path: (REPO / path).read_text(encoding="utf-8") for path in FILE_BUDGETS}
    for path, budget in FILE_BUDGETS.items():
        actual = count_lines(texts[path])
        assert budget <= actual, f"бюджет файла {path} ({budget}) выше факта ({actual})"
    for key, budget in FUNCTION_BUDGETS.items():
        path, name = key.split("::", 1)
        actual = max_function_length(texts[path], name)
        assert actual is not None, f"функция {key} не найдена в {path}"
        assert budget <= actual, f"потолок функции {key} ({budget}) выше факта ({actual})"


def test_architecture_transitions_table():
    """T5: в docs/ARCHITECTURE.md есть раздел «Переходы состояния» с таблицей из ≥ 10 строк."""
    section = architecture_transitions_section(ARCHITECTURE.read_text(encoding="utf-8"))
    rows = table_rows(section)
    assert rows, "в разделе «Переходы состояния» нет таблицы"
    header = rows[0]
    for column in ("Артефакт", "Кто пишет", "Кто читает", "Формат", "Инвариант"):
        assert any(column in cell for cell in header), f"нет колонки «{column}» в шапке: {header}"
    assert len(header) >= 5, header
    data_rows = rows[1:]
    assert len(data_rows) >= 10, f"строк данных таблицы переходов: {len(data_rows)} < 10"
    for artifact in ARTIFACTS:
        assert artifact in section, f"в разделе переходов нет артефакта «{artifact}»"
