# -*- coding: utf-8 -*-
"""Метрики автономии (план 9, шаг S6): шесть чисел из истории, доказательств, пакетов и git.

Число в утверждении — значение, которое тест сам насчитал в фикстуре: проверка
«ключ присутствует» предмет шага не закрывает. Ожидания взяты из §S6 постановки.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы модулей)
import project as proj
from step_pipeline import stats

CONFIG = {
    "project": "demo",
    "board": "demo",
    "paths": {"plans": "docs/plans", "reviews": "docs/reviews",
              "research": "docs/research", "state": ".pipeline/state"},
    "markers": {"journal": "журнал", "steps": "шаг"},
    "step_id_regex": r"(?P<id>[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?)",
}

PLAN = """# 1. План автономии

Конституция: docs/CONSTITUTION.md

## Шаги

### S1. Первый шаг (1 дн)

- Файл: `app/x.py`

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
"""


def make_project(root: Path, *, history: list[dict] | None = None,
                 plans: dict[str, str] | None = None) -> Path:
    """Проект-фикстура: `pipeline.json`, план с шагом S1, история тиков."""
    (root / "docs" / "plans").mkdir(parents=True)
    (root / "docs" / "reviews").mkdir(parents=True)
    (root / "pipeline.json").write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    for name, text in (plans or {"1-autonomy.md": PLAN}).items():
        (root / "docs" / "plans" / name).write_text(text, encoding="utf-8")
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True)
    if history is not None:
        lines = [json.dumps(item, ensure_ascii=False) for item in history]
        (state / "history.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


def closed_pair(plan: str, step: str, *, opened: float, closed: float,
                commit: str = "", fix: int = 0, prompt_fix: int = 0,
                stale: int = 0) -> list[dict]:
    """Записи истории одной пары: открытие, круги, закрытие (R13).

    `opened` — `ts` первой записи пары, `closed` — `ts` записи `close_step`;
    длительность пары считается между ними, круги ставятся посередине.
    """
    middle = (opened + closed) / 2
    records = [{"ts": opened, "action": "create_step", "plan": plan, "step": step}]
    for number in range(fix):
        records.append({"ts": middle, "action": "create_fix", "plan": plan,
                        "step": step, "cause": "блокирующая"})
    for number in range(prompt_fix):
        records.append({"ts": middle, "action": "create_prompt_fix", "plan": plan, "step": step})
    for number in range(stale):
        records.append({"ts": middle, "action": "create_prompt_fix", "plan": plan,
                        "step": step, "stale": True})
    records.append({"ts": closed, "action": "close_step", "plan": plan, "step": step,
                    "commit": commit})
    return records


def proof(root: Path, plan: str, step: str, sha: str, outcomes: list[str],
          *, mtime: int) -> Path:
    """Файл доказательства прогонов с заданным `mtime` (порядок файлов — по нему)."""
    runs_dir = root / ".pipeline" / "state" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"plan-{plan}-{step}-{sha}.json"
    rows = [{"command": f"cmd-{number}", "outcome": outcome, "code": 0}
            for number, outcome in enumerate(outcomes)]
    path.write_text(json.dumps({"plan": plan, "step": step, "sha": sha,
                                "total": len(rows),
                                "green": sum(1 for row in rows if row["outcome"] == "green"),
                                "runs": rows}, ensure_ascii=False), encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def package_file(root: Path, plan: str, step: str, mode: str) -> Path:
    """Файл пакета шага: шапка чисел с режимом `целиком` или `фрагменты`."""
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    path = state / f"package-plan-{plan}-{step}.md"
    path.write_text("ПАКЕТ ШАГА — демо\n\n"
                    f"Объём пакета: 1000 символов; режим: {mode}; "
                    "файлов целиком: 1, фрагментами: 0\n\nтело\n", encoding="utf-8")
    return path


def metrics(root: Path) -> dict:
    """Метрики проекта с его настоящим `pipeline.json`."""
    return stats.cycle_metrics(root, proj.read_config(root))


def git_init(root: Path) -> None:
    """Репозиторий в тестовой фикстуре (порядок — как в `test_plan_lint_gates.git_init`)."""
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def git_commit(root: Path, files: dict[str, str], message: str = "коммит") -> str:
    """Коммит с перечисленными файлами; возвращает полный sha."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "--", *files], cwd=str(root), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    subprocess.run(["git", "-c", "user.email=test@example.com", "-c", "user.name=Тест",
                    "commit", "-q", "-m", message], cwd=str(root), check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return subprocess.run(["git", "rev-parse", "HEAD"], cwd=str(root), check=True,
                          capture_output=True, text=True).stdout.strip()


def test_autonomy_counts_closed_steps_without_fix_cards(tmp_path: Path) -> None:
    """Пять закрытых пар, у двух есть карточка правки: без правок 3 из 5 (R13)."""
    history: list[dict] = []
    for number in range(1, 6):
        history += closed_pair("1", f"S{number}", opened=1000.0, closed=2000.0,
                               fix=1 if number <= 2 else 0)

    data = metrics(make_project(tmp_path / "project", history=history))

    assert data["closed_steps"] == 5
    assert data["closed_without_fix"] == 3


def test_autonomy_rounds_per_closed_step(tmp_path: Path) -> None:
    """Три правки, одно переписывание постановки, одна протухшая: 4 круга на 5 шагов = 0,8."""
    history: list[dict] = []
    for number in range(1, 6):
        history += closed_pair("1", f"S{number}", opened=1000.0, closed=2000.0,
                               fix=1 if number <= 3 else 0,
                               prompt_fix=1 if number == 4 else 0,
                               stale=1 if number == 5 else 0)

    data = metrics(make_project(tmp_path / "project", history=history))

    assert data["closed_steps"] == 5
    assert data["rounds_per_closed_step"] == 0.8

    # Граница: числитель — вся история, а не только закрытые пары (таблица §2). Правка
    # шага, который так и не закрылся, круг всё равно стоила: 5 кругов на 5 закрытых.
    open_round = {"ts": 2500.0, "action": "create_fix", "plan": "1", "step": "S9",
                  "cause": "блокирующая"}
    data = metrics(make_project(tmp_path / "open", history=history + [open_round]))
    assert data["closed_steps"] == 5
    assert data["rounds_per_closed_step"] == 1.0


def test_autonomy_first_run_red_share(tmp_path: Path) -> None:
    """Первый файл пары красный, поздний зелёный не спасает; `skipped` — не красный (R13)."""
    root = make_project(tmp_path / "project")
    proof(root, "1", "S1", "a" * 40, ["red"], mtime=2_000_000_000)
    proof(root, "1", "S1", "b" * 40, ["green"], mtime=2_000_000_100)
    proof(root, "1", "S2", "c" * 40, ["skipped"], mtime=2_000_000_200)

    data = metrics(root)

    assert data["first_run_steps"] == 2
    assert data["first_run_red_steps"] == 1


def test_autonomy_step_minutes_median(tmp_path: Path) -> None:
    """Три закрытые пары по 60, 120 и 600 секунд: медиана 2 минуты, замерено 3 (R14)."""
    history: list[dict] = []
    for number, seconds in enumerate((60.0, 120.0, 600.0), start=1):
        history += closed_pair("1", f"S{number}", opened=1000.0, closed=1000.0 + seconds)

    data = metrics(make_project(tmp_path / "project", history=history))

    assert data["step_minutes_measured"] == 3
    assert data["step_minutes_median"] == 2


def test_autonomy_edits_outside_declared_share(tmp_path: Path) -> None:
    """Правки `tests/` и `docs/` — белый список F01, нарушитель один из двух (R15, R17)."""
    root = make_project(tmp_path / "project")
    git_init(root)
    clean = git_commit(root, {"app/x.py": "x = 1\n",
                              "tests/test_x.py": "def test_x():\n    assert True\n",
                              "docs/notes.md": "# Заметки\n"}, "закрытие чистой пары")
    dirty = git_commit(root, {"app/y.py": "y = 2\n", "docs/notes.md": "# Заметки\n\nвторая\n"},
                       "закрытие грязной пары")
    # История тиков хранит сокращённый sha (`gate.remember_action`) — фикстура та же (R17).
    history = (closed_pair("1", "S1", opened=1000.0, closed=2000.0, commit=clean[:7])
               + closed_pair("1", "S2", opened=3000.0, closed=4000.0, commit=dirty[:7]))
    (root / ".pipeline" / "state" / "history.jsonl").write_text(
        "\n".join(json.dumps(item, ensure_ascii=False) for item in history) + "\n",
        encoding="utf-8")

    data = metrics(root)

    assert data["edits_measured"] == 2
    assert data["edits_outside_declared"] == 1


def test_autonomy_package_full_share(tmp_path: Path) -> None:
    """Три файла пакета, у одного «режим: целиком»; без пакетов — `None`, а не ноль (R16)."""
    root = make_project(tmp_path / "project")
    package_file(root, "1", "S1", "целиком")
    package_file(root, "1", "S2", "фрагменты")
    package_file(root, "1", "S3", "фрагменты")

    data = metrics(root)

    assert data["package_steps"] == 3
    assert data["package_full_steps"] == 1

    empty = metrics(make_project(tmp_path / "empty"))
    assert empty["package_steps"] is None
    assert empty["package_full_steps"] is None


def test_autonomy_tiles_and_status_line_on_empty_project(tmp_path: Path) -> None:
    """Пустой проект: шесть плиток с прочерками, строка статуса и база 7,7 % (D3, D4, D5)."""
    data = metrics(make_project(tmp_path / "project"))

    tiles = stats.autonomy_tiles(data)
    assert len(tiles) == 6
    assert [tile["value"] for tile in tiles] == ["—"] * 6
    assert "7,7" in tiles[5]["hint"]

    line = stats.render_autonomy(data)
    assert line.startswith("Автономия:")
    assert "7,7" in line

    # Строка автономии печатается второй строкой, когда её положил снимок (D5); голые
    # метрики без неё держат прежний однострочный формат (`tests/test_stats.py`).
    prepared = dict(data, autonomy_line=stats.render_autonomy(data))
    lines = stats.render_cycle(prepared).splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("Цикл:")
    assert lines[1].startswith("Автономия:")
    assert stats.render_cycle(data).startswith("Цикл:")
