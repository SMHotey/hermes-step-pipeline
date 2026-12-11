# -*- coding: utf-8 -*-
"""Прогон шага находит инструменты проекта (план 17, S10).

Первый токен пункта «Прогон» без разделителя пути ищется сначала в `.venv` проекта
(`Scripts` на Windows, `bin` на POSIX), затем в `PATH`. Не найдено нигде — красный
прогон с именем инструмента и `code: null`, а не `FileNotFoundError`. Ключ
`step_runs.path: off` возвращает прежнее поведение: только `PATH`.

Тесты T1–T9 постановки `docs/prompts/2026-12-10_17-S10_prompt.md` §4.1 плюс T10 —
круг правок по ревью (находки F1–F3 круга 1: цепочка `a && b`, отдельная строка сбоя,
полный `ruff check .`; F9 круга 2: обёртка первой команды печатает без перевода строки,
иначе проверка разделителя тавтологична). Стенд — фикстуры `project`/`hermes_stub` и
`gate.Paths`, как в `test_runs_exec.py::stand`.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

import config as config_mod
import gate
import next_step
from engine_kit import write_approval

#: Значение «ключа нет» для `_load_step_runs`: `None` — законное значение `path`.
_ABSENT = object()


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """Конфиг стенда — из проекта, а не из чужих `PIPELINE_*` в сессии."""
    for name in ("PIPELINE_CONFIG", "PIPELINE_PLANS", "PIPELINE_STATE_DIR",
                 "PIPELINE_BOARD", "PIPELINE_REPO"):
        monkeypatch.delenv(name, raising=False)
    yield
    os.environ.pop("PIPELINE_REPO", None)


def git(root: Path, *args: str) -> str:
    """git в стенде: коммит обязателен — доказательство именуется по HEAD."""
    res = subprocess.run(["git", *args], cwd=str(root), capture_output=True,
                         text=True, encoding="utf-8")
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def plan_text(runs: list[str]) -> str:
    """План 1 из одного шага: шапка, раздел шагов и журнал — иначе шага движок не видит."""
    lines = ["# 1. Демо-план конвейера", "",
             "Цель: прогон шага находит инструменты проекта.", "",
             "## Шаги", "", "### S1. Шаг с прогонами (1 дн)", "",
             "- Файл: `app/step.py`",
             "- Тесты/гейты: `python -m pytest tests/test_step.py -q` → 1 passed",
             *runs,
             "- Готово = прогоны зелёные", "",
             "## Журнал выполнения", "",
             "| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |",
             "|---|---|---|---|---|",
             "| — | S1 | — | — | открыт |", ""]
    return "\n".join(lines) + "\n"


def stand(root: Path, runs: list[str], *,
          step_runs: object = _ABSENT) -> gate.Paths:
    """План с пунктами «Прогон», утверждение, постановка, git-коммит и `Paths` стенда."""
    plan = root / "docs" / "plans" / "1-demo.md"
    plan.write_text(plan_text(runs), encoding="utf-8")
    write_approval(root, plan)
    prompt = root / "docs" / "prompts" / "2026-12-10_1-S1_prompt.md"
    prompt.parent.mkdir(parents=True, exist_ok=True)
    prompt.write_text("# Постановка S1\n", encoding="utf-8")
    if step_runs is not _ABSENT:
        cfg_path = root / "pipeline.json"
        raw = json.loads(cfg_path.read_text(encoding="utf-8"))
        raw["step_runs"] = step_runs
        cfg_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2),
                            encoding="utf-8")
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "stand@example.com")
    git(root, "config", "user.name", "Stand")
    git(root, "add", "-A")
    git(root, "commit", "-m", "начало стенда")
    os.environ["PIPELINE_REPO"] = str(root)
    return gate.resolve_paths(config_mod.load(root), "1")


def venv_dir(root: Path) -> Path:
    """Каталог venv проекта: `Scripts` на Windows, `bin` на POSIX (Д1)."""
    return root / ".venv" / ("Scripts" if os.name == "nt" else "bin")


def ruff_config_text() -> str:
    """`ruff.toml` стенда T9: тот же узкий набор правил, что у репозитория (F1).

    Копия движка в `.pipeline/` линтеру проекта не подотчётна: без `exclude` прогон
    `ruff check .` краснел бы на чужих файлах (`Found 192 errors`) и доказывал бы не
    резолв инструмента, а чужую базу. Проверка `argv[0]` при этом не ослабляется.
    """
    return ("# Стенд T9: копия движка в `.pipeline` — не предмет линта проекта.\n"
            'target-version = "py311"\n'
            'exclude = [".pipeline", ".venv"]\n\n'
            "[lint]\n"
            'select = ["E4", "E7", "E9", "F"]\n')


def make_tool(folder: Path, name: str, text: str, *, newline: bool = True) -> Path:
    """Запускаемая обёртка инструмента по образцу `conftest.py::hermes_stub`.

    `newline=False` — печать без перевода строки (`<nul set /p` в cmd, `printf` в sh):
    только на таком выводе видно, поставил ли движок разделитель перед текстом сбоя.
    Обёртка с `echo` сама заканчивает строку, и проверка разделителя становится
    тавтологией (находка F9).
    """
    folder.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        path = folder / f"{name}.cmd"
        body = f"@echo {text}" if newline else f"@echo off\r\n<nul set /p ={text}"
        path.write_text(f"{body}\r\n@exit /b 0\r\n", encoding="utf-8")
    else:
        path = folder / name
        line = f"echo {text}" if newline else f"printf %s {text}"
        path.write_text(f"#!/bin/sh\n{line}\nexit 0\n", encoding="utf-8")
        path.chmod(0o755)
    return path


def restrict_path(monkeypatch: pytest.MonkeyPatch, *extra: Path) -> None:
    """`PATH` без инструментов машины: каталог git (нужен движку) плюс каталоги стенда."""
    git_bin = shutil.which("git")
    assert git_bin, "git обязателен движку: без него не пишется доказательство"
    dirs = [Path(git_bin).parent, *extra]
    monkeypatch.setenv("PATH", os.pathsep.join(str(item) for item in dirs))


def next_step_dict(root: Path) -> dict:
    """Шаг ровно в том виде, в каком его отдаёт сборщик стражу (`--json`)."""
    return next_step.build_package(config_mod.load(root), "1")["next"]


def run_row(root: Path, p: gate.Paths) -> dict:
    """Единственная строка доказательства прогона шага."""
    proof = gate.run_step_runs(p, next_step_dict(root))
    assert proof is not None and proof["runs"], "доказательство пустое"
    return proof["runs"][0]


def load_step_runs(root: Path, value: object) -> dict:
    """`step_runs` из `pipeline.json` стенда: `_ABSENT` — ключа нет."""
    path = root / "pipeline.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    if value is _ABSENT:
        raw.pop("step_runs", None)
    else:
        raw["step_runs"] = value
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    return config_mod.load(root).step_runs


# ─────────────────────────── T1–T3: venv, PATH, красный ───────────────────────────


def test_t1_tool_from_venv_is_found_and_runs(project: Path,
                                             monkeypatch: pytest.MonkeyPatch):
    """T1: инструмент лежит только в `.venv` — находится и исполняется зелёным."""
    make_tool(venv_dir(project), "tool_s10", "venv_tool_s10")
    p = stand(project, ["- Прогон: `tool_s10` → exit 0"])
    restrict_path(monkeypatch)

    argv = gate.runs_argv(p, "tool_s10")

    assert Path(argv[0]).resolve().parent == venv_dir(project).resolve()
    assert Path(argv[0]).is_file()
    row = run_row(project, p)
    assert (row["outcome"], row["code"]) == ("green", 0)
    assert "venv_tool_s10" in row["tail"]
    assert Path(argv[0]).name.lower().startswith("tool_s10")


def test_t2_venv_beats_path(project: Path, monkeypatch: pytest.MonkeyPatch):
    """T2: то же имя есть в `PATH` — исполняется venv-овский инструмент, не `PATH`-ный."""
    make_tool(venv_dir(project), "tool_s10_both", "from_venv")
    path_dir = project.parent / "path_bin"
    make_tool(path_dir, "tool_s10_both", "from_path")
    p = stand(project, ["- Прогон: `tool_s10_both` → exit 0"])
    restrict_path(monkeypatch, path_dir)

    argv = gate.runs_argv(p, "tool_s10_both")
    row = run_row(project, p)

    assert Path(argv[0]).resolve().parent == venv_dir(project).resolve()
    assert (row["outcome"], row["code"]) == ("green", 0)
    assert "from_venv" in row["tail"] and "from_path" not in row["tail"]


def test_t3_missing_tool_is_red_with_name(project: Path,
                                          monkeypatch: pytest.MonkeyPatch):
    """T3: нет ни в venv, ни в `PATH` — `red`, `code: null`, имя инструмента без трассировки."""
    p = stand(project, ["- Прогон: `tool_s10_absent` → exit 0"])
    restrict_path(monkeypatch)

    row = run_row(project, p)

    assert (row["outcome"], row["code"]) == ("red", None)
    tail = row["tail"]
    assert "tool_s10_absent" in tail
    assert "не найден ни в venv проекта, ни в PATH" in tail
    assert "FileNotFoundError" not in tail
    assert row["reason"] == "прогон не запустился"


# ─────────────────────────── T4–T6: интерпретатор, off, разделитель ───────────────────────────


def test_t4_python_token_is_engine_python(project: Path,
                                          monkeypatch: pytest.MonkeyPatch):
    """T4: `python` по-прежнему подменяется интерпретатором движка, а не venv-инструментом."""
    make_tool(venv_dir(project), "python", "venv_python_decoy")
    p = stand(project, ['- Прогон: `python -c "print(42)"` → exit 0'])
    restrict_path(monkeypatch)

    argv = gate.runs_argv(p, 'python -c "print(42)"')
    row = run_row(project, p)

    assert argv[0] == gate._python(p)
    assert Path(argv[0]).is_file()
    assert "python_decoy" not in Path(argv[0]).name
    assert (row["outcome"], row["code"]) == ("green", 0)
    assert "42" in row["tail"]


def test_t5_path_off_keeps_previous_behaviour(project: Path,
                                              monkeypatch: pytest.MonkeyPatch):
    """T5: `step_runs.path: off` — venv не спрашивается, токен дословен, текст прежний."""
    make_tool(venv_dir(project), "tool_s10_off", "venv_tool_off")
    p = stand(project, ["- Прогон: `tool_s10_off` → exit 0"],
              step_runs={"path": "off"})
    restrict_path(monkeypatch)

    argv = gate.runs_argv(p, "tool_s10_off")
    row = run_row(project, p)

    assert argv[0] == "tool_s10_off"
    assert (row["outcome"], row["code"]) == ("red", None)
    assert "не найден ни в venv проекта" not in row["tail"]


def test_t6_token_with_separator_stays_verbatim(project: Path):
    """T6: токен с разделителем пути в venv не ищется и уходит как есть (Д5)."""
    make_tool(venv_dir(project), "tool_s10", "venv_tool_s10")
    p = stand(project, ["- Прогон: `./tool_s10` → exit 0"])

    assert gate.runs_argv(p, "./tool_s10") == ["./tool_s10"]
    assert gate.runs_argv(p, "sub/tool_s10 --flag") == ["sub/tool_s10", "--flag"]


# ─────────────────────────── T7–T9: PATH, конфиг, настоящий ruff ───────────────────────────


def test_t7_tool_outside_venv_found_in_path(project: Path,
                                            monkeypatch: pytest.MonkeyPatch):
    """T7: инструмента в venv нет — `PATH` находит его, как раньше (аналог `npm`)."""
    path_dir = project.parent / "path_bin"
    make_tool(path_dir, "tool_s10_path", "path_tool_s10")
    p = stand(project, ["- Прогон: `tool_s10_path` → exit 0"])
    restrict_path(monkeypatch, path_dir)

    argv = gate.runs_argv(p, "tool_s10_path")
    row = run_row(project, p)

    assert Path(argv[0]).resolve().parent == path_dir.resolve()
    assert (row["outcome"], row["code"]) == ("green", 0)
    assert "path_tool_s10" in row["tail"]


def test_t8_step_runs_path_parsing(project: Path):
    """T8: разбор `step_runs.path` — нормализация, `null`/нет ключа, мусор — ошибка (Д3)."""
    assert load_step_runs(project, {"path": "OFF"})["path"] == "off"
    assert load_step_runs(project, {"path": "  venv "})["path"] == "venv"
    assert load_step_runs(project, {"path": None})["path"] == "venv"
    assert load_step_runs(project, _ABSENT)["path"] == "venv"
    for bad in ("PATH", 1, True):
        with pytest.raises(config_mod.ConfigError, match=r"step_runs\.path"):
            load_step_runs(project, {"path": bad})


def test_t9_real_ruff_with_clean_path(project: Path, monkeypatch: pytest.MonkeyPatch):
    """T9: настоящий ruff при вычищенном `PATH` — зелёный прогон «All checks passed» (Д7).

    Прогон ровно `ruff check .`, как требует «Готово =» плана: стенд несёт копию движка
    в `.pipeline/`, и без конфига линтер находил бы в ней чужие ошибки (`Found 192
    errors`), а не резолв. Поэтому в стенд пишется `ruff.toml` с тем же узким набором
    правил, что у репозитория, и с `exclude` для `.pipeline`/`.venv` (F1): проверка
    `argv[0]` не ослаблена — инструмент обязан прийти из `.venv` проекта.
    """
    repo = Path(__file__).resolve().parents[2]
    source = repo / ".venv" / ("Scripts" if os.name == "nt" else "bin") / \
        ("ruff.exe" if os.name == "nt" else "ruff")
    if not source.is_file():
        found = shutil.which("ruff")
        source = Path(found) if found else None  # type: ignore[assignment]
    if source is None or not Path(source).is_file():
        pytest.skip("ruff нет ни в .venv репозитория, ни в PATH — T9 нечем доказать")
    target_dir = venv_dir(project)
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / ("ruff.exe" if os.name == "nt" else "ruff")
    shutil.copy2(source, target)
    target.chmod(0o755)
    (project / "ruff.toml").write_text(ruff_config_text(), encoding="utf-8")
    (project / "app").mkdir(exist_ok=True)
    (project / "app" / "step.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    p = stand(project, ["- Прогон: `ruff check .` → exit 0"])
    restrict_path(monkeypatch)

    argv = gate.runs_argv(p, "ruff check .")
    row = run_row(project, p)

    assert Path(argv[0]).resolve().parent == target_dir.resolve()
    assert (row["outcome"], row["code"]) == ("green", 0)
    assert "All checks passed" in row["tail"]


# ─────────────────────────── T10: цепочка `a && b` ───────────────────────────


def test_t10_chain_second_tool_missing_is_red(project: Path,
                                              monkeypatch: pytest.MonkeyPatch):
    """T10 (F2, F9): `a && b`, вторая команда не найдена — красный с её именем, первая отработала.

    Ветвь «инструмент не найден» стоит внутри цикла по сегментам, и покрытие одной
    командой её не держало: склейка `argv` и признака ломается именно на цепочке.
    Проверяется факт выполнения первой команды (её отметка в хвосте), имя второго
    инструмента, `code: null` и то, что текст сбоя начат отдельной строкой (F3).

    Обёртка первой команды печатает БЕЗ перевода строки (`newline=False`): её собственный
    `echo` заканчивал строку, и assert на разделитель проходил бы даже без ведущего `\\n`
    в движке — тавтология (находка F9). Побайтовое равенство префикса делает проверку
    несущей: без `\\n` в `gate.py::run_step_runs` префикс был бы `first_ok_s10`.
    """
    make_tool(venv_dir(project), "tool_s10_ok", "first_ok_s10", newline=False)
    p = stand(project, ["- Прогон: `tool_s10_ok && tool_s10_gone` → exit 0"])
    restrict_path(monkeypatch)

    row = run_row(project, p)

    assert (row["outcome"], row["code"]) == ("red", None)
    tail = row["tail"]
    assert "first_ok_s10" in tail, "первая команда цепочки не исполнилась"
    assert "не найден ни в venv проекта, ни в PATH" in tail
    assert "FileNotFoundError" not in tail
    assert row["reason"] == "прогон не запустился"
    marker = tail.index("инструмент tool_s10_gone")
    assert tail[:marker] == "first_ok_s10\n", \
        "текст сбоя склеен с выводом первой команды"
