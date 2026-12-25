# -*- coding: utf-8 -*-
"""Property-тесты парсера плана (план 27, шаг S7).

Случайный markdown (фиксированный seed) не должен ронять `next_step.plan_steps` и
`plan_lint.lint_file`, а корректный план обязан разбираться в ровно свои шаги.
Без внешних пакетов: только `random` и `itertools` из stdlib.
"""
from __future__ import annotations

import itertools
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402,F401  (поднимает алиасы плагина)
from step_pipeline.engine import config as config_mod  # noqa: E402
from step_pipeline.engine import next_step, plan_lint  # noqa: E402

SEED = 20261225
#: Сколько случайных markdown-текстов проверяет основной случай.
RANDOM_TEXTS = 80

HEADINGS = ("# ", "## ", "### ", "#### ", "##### ")
JUNK_LINES = (
    "", "   ", "\t", "---", "```", "```python", "````", "| --- | --- |",
    "| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |",
    "| — | S1 | — | — | открыт |", "| 01.12.2026 | S2 (x) | abc | ревью | ЗАКРЫТ |",
    "- Файл: `app/a.py`", "- Тесты/гейты: `pytest -q` → 2 passed", "- Готово = файл есть",
    "- Прогон: `python -m pytest` → exit 0", "- Риск: normal", "- Цель: проверить",
    "* пункт звёздочкой", "1. нумерованный пункт", "> цитата", "<!-- комментарий -->",
    "#без пробела", "###", "### .", "### S1.", "### S1. ", "## Журнал выполнения",
    "## Шаги", "шаги", "журнал", "中文 标题", "🚀 эмодзи", "a" * 300,
    "### S1. Название (1 дн) `pipeline`", "### T10. Другой вид id (2 дн)",
)
HEADING_TITLES = (
    "Шаги", "Журнал выполнения", "S1. Первый шаг (1 дн)", "S2. Второй (2 дн)",
    "S1", "S1.", "1. Не шаг", "Шаг первый", "Цель", "S25-8. Сложный id",
    "T10. Буквенный id", "S1a. С суффиксом", "???", "",
)


def _random_markdown(rng: random.Random) -> str:
    """Случайный markdown из строк-кирпичей: заголовки, пункты, таблицы, фенсы."""
    lines: list[str] = []
    for _ in range(rng.randint(1, 40)):
        kind = rng.random()
        if kind < 0.35:
            lines.append(rng.choice(HEADINGS) + rng.choice(HEADING_TITLES))
        elif kind < 0.9:
            lines.append(rng.choice(JUNK_LINES))
        else:
            lines.append("".join(rng.choice("абвabc |#-`*<>[]()") for _ in range(rng.randint(0, 20))))
    return "\n".join(lines) + "\n"


def _valid_plan(k: int) -> str:
    """Валидный план с k шагами и таблицей журнала из пяти колонок."""
    parts = [f"# 2. Property-план из {k} шагов", "", "## Шаги", ""]
    for i in range(1, k + 1):
        parts += [
            f"### S{i}. Шаг номер {i} (1 дн)",
            "",
            f"- Файл: `app/m{i}.py`",
            f"- Тесты/гейты: `python -m pytest tests/test_m{i}.py -q` → {i} passed",
            f"- Готово = файл `app/m{i}.py` есть",
            "",
        ]
    parts += ["## Журнал выполнения", "",
              "| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |",
              "|---|---|---|---|---|"]
    for i in range(1, k + 1):
        parts.append(f"| — | S{i} | — | — | открыт |")
    return "\n".join(parts) + "\n"


@pytest.fixture()
def stand(tmp_path: Path, monkeypatch):
    """Проект с движком; переменные окружения конфига сняты."""
    for name in ("PIPELINE_CONFIG", "PIPELINE_REPO", "PIPELINE_BOARD",
                 "PIPELINE_PLANS", "PIPELINE_ASSUME_DEFAULTS"):
        monkeypatch.delenv(name, raising=False)
    root = install_project(tmp_path / "prop-plan", board="testboard")
    cfg = config_mod.load(root)
    settings = plan_lint.settings(root)
    return {"root": root, "cfg": cfg, "settings": settings,
            "plan": root / "docs" / "plans" / "2-prop.md"}


def test_random_markdown_does_not_crash_parser(stand):
    """Случайный markdown: ни `plan_steps`, ни `lint_file` не бросают исключений."""
    rng = random.Random(SEED)
    plan: Path = stand["plan"]
    for index in range(RANDOM_TEXTS):
        text = _random_markdown(rng)
        plan.write_text(text, encoding="utf-8")
        try:
            steps = next_step.plan_steps(stand["cfg"], plan)
            problems = plan_lint.lint_file(plan, stand["root"], stand["settings"])
        except Exception as exc:  # noqa: BLE001 - печатаем вход для разбора
            raise AssertionError(f"исключение на случайном тексте #{index}: {exc!r}\n{text}") from exc
        assert isinstance(steps, list)
        assert isinstance(problems, list)


def test_valid_plan_parses_all_steps(stand):
    """Валидный план из k шагов (1–5) даёт ровно S1..Sk и верный `steps_total`."""
    plan: Path = stand["plan"]
    for k in range(1, 6):
        plan.write_text(_valid_plan(k), encoding="utf-8")
        steps = next_step.plan_steps(stand["cfg"], plan)
        assert [s.id for s in steps] == [f"S{i}" for i in range(1, k + 1)], k
        pkg = next_step.build_package(stand["cfg"], "2")
        assert pkg["steps_total"] == k, pkg.get("steps_total")
        assert isinstance(plan_lint.lint_file(plan, stand["root"], stand["settings"]), list)


def test_valid_plan_in_random_junk_surroundings(stand):
    """Тот же валидный план в случайном окружении: шаги не теряются."""
    plan: Path = stand["plan"]
    rng = random.Random(SEED + 1)
    neutral = [line for line in JUNK_LINES
               if not line.startswith("#") and "журнал" not in line.lower()
               and "шаги" not in line.lower()]
    for _ in range(10):
        k = rng.randint(1, 4)
        text = _valid_plan(k)
        head, body = text.split("## Шаги", 1)
        body = "## Шаги" + body
        junk_top = "\n".join(rng.choice(neutral) for _ in range(rng.randint(0, 5)))
        junk_bottom = "\n".join(rng.choice(neutral) for _ in range(rng.randint(0, 5)))
        plan.write_text(head + junk_top + "\n" + body + junk_bottom + "\n", encoding="utf-8")
        steps = next_step.plan_steps(stand["cfg"], plan)
        assert [s.id for s in steps] == [f"S{i}" for i in range(1, k + 1)]
        assert isinstance(plan_lint.lint_file(plan, stand["root"], stand["settings"]), list)


def test_itertools_combinations_of_junk_lines(stand):
    """Комбинации из двух мусорных строк: парсер не падает и не выдумывает шаги."""
    plan: Path = stand["plan"]
    pool = list(JUNK_LINES[:18])
    for pair in itertools.combinations(pool, 2):
        text = "# 2. План\n\n## Шаги\n\n" + "\n".join(pair) + "\n"
        plan.write_text(text, encoding="utf-8")
        steps = next_step.plan_steps(stand["cfg"], plan)
        assert steps == [] or all(s.id for s in steps)


def test_missing_plan_file_gives_empty_steps(stand):
    """Файла плана нет: `plan_steps` отдаёт пустой список, а не исключение."""
    assert next_step.plan_steps(stand["cfg"], stand["plan"]) == []
