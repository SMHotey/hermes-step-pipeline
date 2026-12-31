# -*- coding: utf-8 -*-
"""Бриф под стек `seo-affiliate` и предзаполненный `docs/BRIEF.md` (план 28, шаг S6).

Проверяется обязательное из постановки: сгенерированный проект несёт готовый бриф на
семь разделов (`Стек: seo-affiliate` и `Партнёрская программа: <id> — <name>`),
`validate_text` его принимает; смысл разделов собран из партнёров, а не из умолчаний;
`start --project` на существующем брифе без `--force` отказывает, не спрашивая вопросов;
help называет оба стека и `--partner`; образец `templates/BRIEF.md` упоминает
`seo-affiliate`; `--dry-run` печатает `docs/BRIEF.md` и каталог не создаёт.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from argparse import Namespace
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from step_pipeline import brief

REPO = Path(__file__).resolve().parent.parent
TEMPLATE_BRIEF = REPO / "step_pipeline" / "templates" / "BRIEF.md"

BASE = ["--stack", "seo-affiliate", "--partner", "ozon",
        "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид"]


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _disable_project(monkeypatch) -> None:
    monkeypatch.setattr(cli.proj, "configured_project_root", lambda: None)

    def boom():
        raise AssertionError("ветка каркаса не должна искать проект")

    monkeypatch.setattr(cli.proj, "find_project", boom)
    for key in ("PIPELINE_PROJECT_ROOT", "PIPELINE_REPO"):
        monkeypatch.delenv(key, raising=False)


def _run_cli(tmp_path: Path, monkeypatch, capsys, extra: list[str],
             name: str = "gid") -> tuple[int, str, str]:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    code = cli.run(_parse(["start", "--scaffold", str(tmp_path / name), *extra]))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _generate(tmp_path: Path, monkeypatch, capsys, extra: list[str] | None = None,
              name: str = "gid") -> Path:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys,
                              list(BASE if extra is None else extra), name)
    assert code == 0, (out, err)
    return tmp_path / name


def _sub(args: list[str]) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONPATH"] = str(REPO) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.run(
        [sys.executable, "-m", "step_pipeline.cli", *args], cwd=str(REPO),
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        stdin=subprocess.DEVNULL, env=env, timeout=120)


# --- «Готово =»: сгенерированный бриф ------------------------------------------------

def test_generated_brief_exists_and_is_valid(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    path = project / "docs" / "BRIEF.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert brief.validate_text(text) == []
    assert "Стек: seo-affiliate" in text
    assert "Партнёрская программа: ozon — Ozon" in text
    assert len(brief.parse_brief(text)) == 7
    assert "{{" not in text


def test_generated_brief_sections_carry_project_meaning(tmp_path: Path, monkeypatch,
                                                        capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    text = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    sections = brief.parse_brief(text)
    assert "SEO-сайт о" in sections["Замысел"]
    assert "маркетплейс" in sections["Замысел"] and "Ozon" in sections["Замысел"]
    assert "люди, которые ищут информацию" in sections["Пользователи"]
    assert "сравнивают программы" in sections["Пользователи"]
    assert "без нишевых статей до подтверждения условий партнёрок" in sections["Границы"]
    assert "без обещаний дохода" in sections["Границы"]
    assert "сборка sitegen, пять гейтов и unittest зелёные" in sections["Критерии успеха"]
    assert "активная ссылка — только после кабинета и реквизитов маркировки" \
        in sections["Критерии успеха"]
    assert "не выдумывать условия партнёрки" in sections["Ограничения"]
    assert "рекламные материалы маркировать" in sections["Ограничения"]
    assert "персональные данные — по 152-ФЗ" in sections["Ограничения"]
    assert "Без платежей и сбора личных данных" not in text
    scenario_lines = [line for line in sections["Сценарии"].splitlines()
                      if line.startswith("- ")]
    assert len(scenario_lines) == 3
    assert text.count("Стек: ") == 1
    assert text.count("\n## ") == 7


def test_two_partners_brief_is_valid_and_names_first_partner(tmp_path: Path, monkeypatch,
                                                              capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon,aviasales",
        "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид"],
        name="two")
    text = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    assert brief.validate_text(text) == []
    assert "Партнёрская программа: ozon — Ozon" in text
    assert "Aviasales" in brief.parse_brief(text)["Замысел"]


# --- отказ при существующем брифе ----------------------------------------------------

def test_start_refuses_existing_brief_in_subprocess(tmp_path: Path, monkeypatch,
                                                    capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    path = project / "docs" / "BRIEF.md"
    before = path.read_text(encoding="utf-8")
    result = _sub(["start", "--project", str(project)])
    assert result.returncode == 1
    assert "уже есть" in result.stderr and "--force" in result.stderr
    assert path.read_text(encoding="utf-8") == before


def test_start_refuses_existing_brief_before_interview(tmp_path: Path, monkeypatch,
                                                       capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    args = Namespace(project=str(project), answers="", brief="", yes=True,
                     dry_run=False, force=False)
    code = cli.cmd_start(args)
    captured = capsys.readouterr()
    assert code == 1
    assert "уже есть" in captured.err and "--force" in captured.err
    assert "Бриф проекта:" not in captured.out


# --- help и образец ------------------------------------------------------------------

def test_start_help_names_both_stacks_and_partner() -> None:
    result = _sub(["start", "--help"])
    assert result.returncode == 0
    assert "seo-affiliate" in result.stdout
    assert "--stack" in result.stdout
    assert "--partner" in result.stdout


def test_templates_brief_mentions_seo_affiliate() -> None:
    text = TEMPLATE_BRIEF.read_text(encoding="utf-8")
    assert "seo-affiliate" in text
    assert "Партнёрская программа" in text
    assert text.count("\n## ") == 7


# --- dry-run и структура -------------------------------------------------------------

def test_dry_run_lists_brief_and_creates_nothing(tmp_path: Path, monkeypatch,
                                                 capsys) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, BASE + ["--dry-run"],
                              name="dry")
    assert code == 0, err
    assert "docs/BRIEF.md" in out
    assert not (tmp_path / "dry").exists()


def test_generated_brief_sections_follow_order_and_required_nonempty(
        tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    text = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    sections = brief.parse_brief(text)
    assert list(sections) == list(brief.SECTIONS)
    for name in ("Замысел", "Пользователи", "Критерии успеха"):
        assert sections[name].strip(), name


def test_generated_brief_roundtrips_through_validate_brief(tmp_path: Path, monkeypatch,
                                                           capsys) -> None:
    """Ответы генератора проходят и `validate_brief` — поле partner заполнено первым id."""
    project = _generate(tmp_path, monkeypatch, capsys, BASE, name="roundtrip")
    text = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    assert brief.validate_brief(brief.defaults()) == []
    assert "Стек: seo-affiliate" in text
    assert brief.validate_text(text) == []
