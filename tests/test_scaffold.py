# -*- coding: utf-8 -*-
"""Каркас `python-web`: 14 файлов шаблона и маркер, подстановка имени, отказы и ветка CLI (план 21, S2; план 30, S2).

Проверяется то, что обещает постановка: набор путей равен 14 файлам шаблона и маркеру и ни одного
неподставленного `{{`; шаблонный `app/main.py` компилируется до подстановки; каждый
созданный `.py` компилируется, а `__pycache__` не остаётся; непустой каталог, файл на
месте каталога и неизвестный стек — `ScaffoldError`; `--dry-run` не пишет; ветка
`start --scaffold` работает без `pipeline.json` и не смотрит на `--project`; три
несовместимых ключа и пустое имя — код 1.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from step_pipeline import brief, scaffold, update

EXPECTED = {
    ".gitignore",
    ".github/workflows/ci.yml",
    ".pipeline-scaffold.json",
    "README.md",
    "app/__init__.py",
    "app/main.py",
    "app/static/app.js",
    "app/templates/index.html",
    "docs/BRIEF.md",
    "pyproject.toml",
    "requirements.txt",
    "run.py",
    "scripts/check.py",
    "tests/__init__.py",
    "tests/test_app.py",
}


def _parse(argv: list[str]) -> argparse.Namespace:
    """Разбор строки тем же парсером, каким её видит `python -m step_pipeline.cli`."""
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _disable_project(monkeypatch) -> None:
    """Проект не находится никаким путём: env снят, поиск вверх падает, если его позовут."""
    monkeypatch.setattr(cli.proj, "configured_project_root", lambda: None)

    def boom():
        raise AssertionError("ветка каркаса не должна искать проект")

    monkeypatch.setattr(cli.proj, "find_project", boom)
    for key in ("PIPELINE_PROJECT_ROOT", "PIPELINE_REPO"):
        monkeypatch.delenv(key, raising=False)


# --- генератор: набор файлов и подстановка ------------------------------------------

def test_scaffold_writes_exactly_the_fifteen_paths(tmp_path: Path) -> None:
    paths = scaffold.scaffold(tmp_path / "demo", "demo")
    assert set(paths) == EXPECTED
    assert len(paths) == 15


def test_no_unfilled_placeholder_and_name_lands_in_four_files(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    for path in project.rglob("*"):
        if path.is_file():
            assert "{{" not in path.read_text(encoding="utf-8"), path
    for relative in ("README.md", "app/main.py", "app/templates/index.html", "docs/BRIEF.md"):
        assert "demo" in (project / relative).read_text(encoding="utf-8"), relative


def test_template_main_compiles_before_substitution() -> None:
    text = (scaffold.TEMPLATES_DIR / "python-web" / "app" / "main.py").read_text(encoding="utf-8")
    compile(text, "app/main.py", "exec")


def test_created_python_files_compile_and_no_pycache_left(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    paths = scaffold.scaffold(project, "demo")
    python_files = [relative for relative in paths if relative.endswith(".py")]
    assert len(python_files) == 6
    for relative in python_files:
        source = (project / relative).read_text(encoding="utf-8")
        compile(source, relative, "exec")
    assert not list(project.rglob("__pycache__"))


# --- отказы --------------------------------------------------------------------------

def test_nonempty_directory_is_refused_with_path_and_count(tmp_path: Path) -> None:
    target = tmp_path / "taken"
    target.mkdir()
    (target / "a.txt").write_text("a", encoding="utf-8")
    (target / "b.txt").write_text("b", encoding="utf-8")
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(target, "demo")
    assert str(target) in str(exc.value)
    assert "2" in str(exc.value)
    assert sorted(item.name for item in target.iterdir()) == ["a.txt", "b.txt"]


def test_destination_file_is_refused_and_untouched(tmp_path: Path) -> None:
    target = tmp_path / "file.txt"
    target.write_text("не трогать", encoding="utf-8")
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(target, "demo")
    assert str(target) in str(exc.value)
    assert target.read_text(encoding="utf-8") == "не трогать"


def test_second_run_is_refused(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(project, "demo")
    assert str(project) in str(exc.value)


def test_unknown_stack_names_available_stack(tmp_path: Path) -> None:
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(tmp_path / "demo", "demo", stack="rust-cli")
    assert "python-web" in str(exc.value)


def test_dry_run_returns_paths_and_writes_nothing(tmp_path: Path) -> None:
    target = tmp_path / "demo"
    paths = scaffold.scaffold(target, "demo", dry_run=True)
    assert set(paths) == EXPECTED
    assert len(paths) == 15
    assert ".pipeline-scaffold.json" in paths
    assert not target.exists()


# --- ветка CLI -----------------------------------------------------------------------

def test_parser_registers_scaffold_keys() -> None:
    parsed = _parse(["start", "--scaffold", "demo", "--name", "demo"])
    assert parsed.handler is cli.cmd_start
    assert parsed.scaffold == "demo"
    assert parsed.name == "demo"
    assert _parse(["start", "--scaffold", "demo"]).name is None


def test_scaffold_works_without_project(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    code = cli.run(_parse(["start", "--scaffold", "demo", "--name", "demo"]))
    assert code == 0
    assert len(list((tmp_path / "demo").rglob("*"))) > 0
    assert sum(1 for item in (tmp_path / "demo").rglob("*") if item.is_file()) == 15
    capsys.readouterr()

    other = tmp_path / "other"
    other.mkdir()
    code = cli.run(_parse(["start", "--scaffold", "demo2", "--name", "demo",
                           "--project", str(other)]))
    assert code == 0
    assert sum(1 for item in (tmp_path / "demo2").rglob("*") if item.is_file()) == 15
    assert list(other.iterdir()) == []


def test_name_defaults_to_directory_name(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    assert cli.run(_parse(["start", "--scaffold", "my-app"])) == 0
    readme = (tmp_path / "my-app" / "README.md").read_text(encoding="utf-8")
    assert "my-app" in readme
    capsys.readouterr()


@pytest.mark.parametrize("extra", [["--answers", "answers.json"],
                                   ["--brief", "brief.md"],
                                   ["--force"]])
def test_scaffold_conflicts_with_brief_keys(tmp_path: Path, monkeypatch, capsys,
                                            extra: list[str]) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    code = cli.run(_parse(["start", "--scaffold", "demo", *extra]))
    captured = capsys.readouterr()
    assert code == 1
    assert "ошибка" in captured.err
    assert not (tmp_path / "demo").exists()


def test_empty_name_is_refused(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    code = cli.run(_parse(["start", "--scaffold", "demo", "--name", ""]))
    captured = capsys.readouterr()
    assert code == 1
    assert "пустое имя" in captured.err
    assert not (tmp_path / "demo").exists()


def test_success_prints_count_and_paths(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    assert cli.run(_parse(["start", "--scaffold", "demo", "--name", "demo"])) == 0
    out = capsys.readouterr().out
    assert "Каркас python-web: 15 файлов" in out
    assert "app/main.py" in out


def test_crlf_template_is_normalized_to_lf(tmp_path: Path, monkeypatch) -> None:
    source = scaffold.TEMPLATES_DIR / "python-web"
    mirror = tmp_path / "templates" / "python-web"
    shutil.copytree(source, mirror)
    for path in mirror.rglob("*"):
        if path.is_file():
            crlf = path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            path.write_bytes(crlf)
    monkeypatch.setattr(scaffold, "TEMPLATES_DIR", tmp_path / "templates")
    project = tmp_path / "demo"
    paths = scaffold.scaffold(project, "demo")
    assert len(paths) == 15
    for relative in paths:
        assert b"\r\n" not in (project / relative).read_bytes(), relative


# --- контракт каркаса: заготовка брифа, маркер, scripts/check.py (план 30, S2) --------

def test_template_files_include_brief_and_check_script() -> None:
    files = [item.as_posix() for item in scaffold.template_files("python-web")]
    assert len(files) == 14
    assert "docs/BRIEF.md" in files
    assert "scripts/check.py" in files


def test_brief_stub_has_seven_sections_and_hints(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    text = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    parsed = brief.parse_brief(text)
    assert list(parsed) == list(brief.SECTIONS)
    errors = brief.validate_text(text)
    assert errors
    joined = "\n".join(errors)
    for name in ("Замысел", "Пользователи", "Критерии успеха"):
        assert name in joined
    assert "заполни: hermes pipeline start" in text
    assert "Стек: python-web" in text
    assert "{{" not in text


def test_marker_lists_name_stack_and_plugin_version(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    payload = json.loads((project / ".pipeline-scaffold.json").read_text(encoding="utf-8"))
    assert list(payload) == ["name", "stack", "version"]
    assert payload == {"name": "demo", "stack": "python-web",
                       "version": update.local_version()}


def _run_check(project: Path, *flags: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *flags, "scripts/check.py"], cwd=str(project),
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=180)


def test_check_script_is_green_on_generated_project(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    result = _run_check(project)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip().splitlines()[-1] == "check: ok"
    if importlib.util.find_spec("fastapi") is None:
        assert "шаг pytest: пропущен" in result.stdout
    if importlib.util.find_spec("ruff") is not None:
        assert "шаг ruff: ok" in result.stdout


def test_check_script_skips_missing_tools_under_dash_s(tmp_path: Path) -> None:
    project = tmp_path / "demo"
    scaffold.scaffold(project, "demo")
    result = _run_check(project, "-S")
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip().splitlines()[-1] == "check: ok"
    assert "шаг pytest: пропущен" in result.stdout
    assert "ruff: нет" in result.stdout
