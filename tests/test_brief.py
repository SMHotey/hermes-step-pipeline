# -*- coding: utf-8 -*-
"""Бриф проекта: десять вопросов, семь разделов, `docs/BRIEF.md` (план 21, шаг S1).

Проверяется то, что обещает постановка: умолчания дают все семь разделов и `Стек:
python-web`; пустое обязательное поле — отказ с названием поля; `--answers` работает без
терминала; существующий бриф без `--force` — отказ, с `--force` перезапись; `--dry-run`
ничего не пишет; готовый `--brief` без раздела — ошибка с названием раздела.

Интеграционный тест зовёт `python -m step_pipeline.cli start ...` подпроцессом с
`stdin=DEVNULL`: это и есть приёмка шага (F9 реестра — у модуля не было точки входа).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from step_pipeline import brief

REPO = Path(__file__).resolve().parent.parent
FIXTURE = REPO / "tests" / "fixtures" / "brief.json"


def _namespace(tmp_path: Path, **kwargs) -> Namespace:
    data = {
        "project": str(tmp_path),
        "answers": "",
        "brief": "",
        "yes": True,
        "dry_run": False,
        "force": False,
    }
    data.update(kwargs)
    return Namespace(**data)


def _run_cli(args: list[str]) -> subprocess.CompletedProcess:
    """Прогон настоящего модуля без терминала: вход — пустой поток."""
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "step_pipeline.cli", *args],
        cwd=str(REPO), capture_output=True, text=True, encoding="utf-8",
        errors="replace", stdin=subprocess.DEVNULL, env=env, timeout=120)


# --- вопросы и умолчания -------------------------------------------------------------

def test_ten_questions_cover_the_seven_sections():
    """Ровно десять вопросов, id уникальны, все разделы покрыты, стек по умолчанию."""
    ids = [question.id for question in brief.QUESTIONS]
    assert len(ids) == 10
    assert len(set(ids)) == 10
    assert {question.section for question in brief.QUESTIONS} == set(brief.SECTIONS)
    stack = next(question for question in brief.QUESTIONS if question.id == "stack")
    assert stack.default == "python-web"
    assert "python-web" in stack.choices


def test_defaults_render_seven_sections_and_stack_line():
    """Умолчания дают все семь разделов и строку `Стек: python-web` без единого ответа."""
    text = brief.render_brief({})
    assert text.startswith("# Бриф проекта")
    for name in brief.SECTIONS:
        assert f"## {name}" in text
    assert text.count("\n## ") == 7
    assert "Стек: python-web" in text
    assert text.count("\n- ") >= 3          # три сценария умолчания — пунктами


def test_defaults_pass_validation_and_validate_names_empty_field():
    """Умолчания годны, а пустой замысел — отказ, в котором есть раздел и id поля."""
    assert brief.validate_brief(brief.defaults()) == []
    answers = brief.defaults()
    answers["idea"] = "   "
    errors = brief.validate_brief(answers)
    assert len(errors) == 1
    assert "Замысел" in errors[0] and "idea" in errors[0]


def test_validate_rejects_unsupported_stack_by_field_name():
    answers = brief.defaults()
    answers["stack"] = "ruby-on-rails"
    errors = brief.validate_brief(answers)
    assert errors and "Стек" in errors[0] and "stack" in errors[0]


def test_fixture_answers_render_all_sections():
    """Фикстура закрывает все десять вопросов и даёт семираздельный бриф."""
    answers = brief.load_answers(FIXTURE)
    assert brief.validate_brief(answers) == []
    text = brief.render_brief(answers)
    assert "Стек: python-web" in text
    assert answers["idea"] in text
    assert answers["scenarios"][0] in text
    assert text.count("\n## ") == 7


# --- чтение ответов ------------------------------------------------------------------

def test_load_answers_reports_missing_and_broken_files(tmp_path):
    with pytest.raises(brief.BriefError) as missing:
        brief.load_answers(tmp_path / "нет.json")
    assert "не найден" in str(missing.value)

    broken = tmp_path / "broken.json"
    broken.write_text("{не json", encoding="utf-8")
    with pytest.raises(brief.BriefError) as exc:
        brief.load_answers(broken)
    assert "JSON" in str(exc.value)

    array = tmp_path / "array.json"
    array.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(brief.BriefError):
        brief.load_answers(array)


# --- запись брифа --------------------------------------------------------------------

def test_save_brief_refuses_existing_without_force(tmp_path):
    path = brief.save_brief(tmp_path, brief.load_answers(FIXTURE))
    before = path.read_text(encoding="utf-8")
    with pytest.raises(brief.BriefError) as exc:
        brief.save_brief(tmp_path, brief.load_answers(FIXTURE))
    assert "--force" in str(exc.value) and str(path) in str(exc.value)
    assert path.read_text(encoding="utf-8") == before


def test_save_brief_force_rewrites_only_brief(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    other = project / "notes.txt"
    other.write_text("чужой файл", encoding="utf-8")
    brief.save_brief(project, brief.load_answers(FIXTURE))
    answers = brief.load_answers(FIXTURE)
    answers["idea"] = "Другой замысел для проверки --force"
    path = brief.save_brief(project, answers, force=True)
    assert "Другой замысел для проверки --force" in path.read_text(encoding="utf-8")
    assert other.read_text(encoding="utf-8") == "чужой файл"
    assert sorted(p.name for p in project.iterdir()) == ["docs", "notes.txt"]


def test_dry_run_prints_path_and_writes_nothing(tmp_path, capsys):
    code = cli.cmd_start(_namespace(tmp_path, answers=str(FIXTURE), dry_run=True))
    captured = capsys.readouterr()
    assert code == 0
    assert "docs" in captured.out and "BRIEF.md" in captured.out
    assert not (tmp_path / "docs").exists()


def test_existing_brief_without_force_is_refused_by_cli(tmp_path, capsys):
    assert cli.cmd_start(_namespace(tmp_path, answers=str(FIXTURE))) == 0
    capsys.readouterr()
    assert cli.cmd_start(_namespace(tmp_path, answers=str(FIXTURE))) == 1
    captured = capsys.readouterr()
    assert "--force" in captured.err and "уже есть" in captured.err


def test_brief_file_with_missing_section_names_it(tmp_path, capsys):
    source = tmp_path / "готовый.md"
    body = "# Бриф проекта\n\n"
    for name in brief.SECTIONS:
        if name == "Стек":
            continue
        body += f"## {name}\n\nответ\n\n"
    source.write_text(body, encoding="utf-8")
    code = cli.cmd_start(_namespace(tmp_path, brief=str(source)))
    captured = capsys.readouterr()
    assert code == 1
    assert "Стек" in captured.err and "отсутствует" in captured.err
    assert not (tmp_path / "docs" / "BRIEF.md").exists()


def test_ready_brief_file_is_copied_verbatim(tmp_path):
    source = tmp_path / "готовый.md"
    body = "# Бриф проекта\n\n"
    for name in brief.SECTIONS:
        body += f"## {name}\n\nответ по разделу «{name}»\n\n"
    source.write_text(body, encoding="utf-8")
    assert cli.cmd_start(_namespace(tmp_path, brief=str(source))) == 0
    assert brief.brief_path(tmp_path).read_text(encoding="utf-8") == body


# --- интервью ------------------------------------------------------------------------

def test_interview_uses_defaults_on_empty_enter():
    """Пустой Enter на все вопросы — умолчания, бриф всё равно годен."""
    answers = brief.interview(prompt_fn=lambda _prompt: "", echo=lambda _line: None)
    assert answers == brief.defaults()
    assert brief.validate_brief(answers) == []
    assert "## Ограничения" in brief.render_brief(answers)


def test_interview_keeps_typed_answers_over_defaults():
    """Введённый ответ перекрывает умолчание, остальные десять остаются на месте."""
    calls: list[int] = []

    def answer(_prompt: str) -> str:
        calls.append(1)
        return "Доска задач для семьи" if len(calls) == 1 else ""

    answers = brief.interview(prompt_fn=answer, echo=lambda _line: None)
    assert answers["idea"] == "Доска задач для семьи"
    assert answers["stack"] == "python-web"
    assert len(answers) == 10
    assert "Доска задач для семьи" in brief.render_brief(answers)


def test_interview_without_terminal_explains_answers_flag():
    def eof(_prompt: str) -> str:
        raise EOFError

    with pytest.raises(brief.BriefError) as exc:
        brief.interview(prompt_fn=eof, echo=lambda _line: None)
    assert "--answers" in str(exc.value)


# --- приёмка шага: настоящий модуль, без терминала -----------------------------------

def test_module_entry_point_writes_brief_and_touches_nothing_else(tmp_path):
    """`python -m step_pipeline.cli start ...` пишет бриф, остальное не трогает."""
    project = tmp_path / "project"
    project.mkdir()
    keep = project / "keep.txt"
    keep.write_text("не трогать", encoding="utf-8")

    result = _run_cli(["start", "--project", str(project),
                       "--answers", str(FIXTURE), "--yes"])
    assert result.returncode == 0, result.stderr
    assert "Бриф записан" in result.stdout

    path = project / "docs" / "BRIEF.md"
    text = path.read_text(encoding="utf-8")
    assert "Стек: python-web" in text
    assert text.count("\n## ") == 7
    assert keep.read_text(encoding="utf-8") == "не трогать"
    assert sorted(p.name for p in project.iterdir()) == ["docs", "keep.txt"]
    assert sorted(p.name for p in (project / "docs").iterdir()) == ["BRIEF.md"]

    # повтор без --force: отказ, файл не изменился
    again = _run_cli(["start", "--project", str(project),
                      "--answers", str(FIXTURE), "--yes"])
    assert again.returncode == 1
    assert "--force" in again.stderr
    assert path.read_text(encoding="utf-8") == text

    # повтор с --force: перезаписан только бриф
    forced = _run_cli(["start", "--project", str(project),
                       "--answers", str(FIXTURE), "--yes", "--force"])
    assert forced.returncode == 0, forced.stderr
    assert keep.read_text(encoding="utf-8") == "не трогать"
    assert sorted(p.name for p in project.iterdir()) == ["docs", "keep.txt"]


def test_module_entry_point_runs_at_all_and_lists_start(tmp_path):
    """F9 реестра: у модуля есть точка входа — без неё был exit 0 и пустой вывод."""
    result = _run_cli([])
    assert result.returncode == 0
    assert "start" in result.stdout


def test_module_entry_point_requires_yes_without_terminal(tmp_path):
    result = _run_cli(["start", "--project", str(tmp_path),
                       "--answers", str(FIXTURE)])
    assert result.returncode == 1
    assert "отменено" in result.stdout
    assert not (tmp_path / "docs").exists()


def test_module_dry_run_writes_nothing(tmp_path):
    result = _run_cli(["start", "--project", str(tmp_path),
                       "--answers", str(FIXTURE), "--dry-run"])
    assert result.returncode == 0, result.stderr
    assert "BRIEF.md" in result.stdout
    assert not (tmp_path / "docs").exists()


def test_module_reports_broken_answers_file(tmp_path):
    broken = tmp_path / "answers.json"
    broken.write_text(json.dumps({"idea": "", "users": "кто-то", "success": "тесты"}),
                      encoding="utf-8")
    result = _run_cli(["start", "--project", str(tmp_path),
                       "--answers", str(broken), "--yes"])
    assert result.returncode == 1
    assert "Замысел" in result.stderr
    assert not (tmp_path / "docs").exists()
