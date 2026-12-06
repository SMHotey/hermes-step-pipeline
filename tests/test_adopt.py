# -*- coding: utf-8 -*-
"""Шаг 21-S5: `adopt` — baseline чужого репозитория и карточка автору плана.

Проверяется обещание шага: на python- и node-фикстурах распознаётся стек и
собираются команды из манифестов (не из README), безопасные пробы идут с
таймаутом и без кэшей в чужом дереве, отчёт держит ровно шесть разделов,
карточка автору плана содержит baseline, а повторный запуск в те же сутки
перезаписывает отчёт и не плодит карточку.

Настоящая борда не участвует: `architect.proj.run_hermes` подменяется двойником
с дедупликацией по `--idempotency-key` (правило T4 постановки). Внешние команды
подменяются на `adopt.proj.run` (правило T3), `run_command` остаётся живым кодом.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from helpers import stub_cards
from step_pipeline import adopt, architect

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "repos"
PYTHON_MIN = FIXTURES / "python-min"
NODE_MIN = FIXTURES / "node-min"
NOW = 1796490000.0


# --------------------------------------------------------------------------
# Двойники
# --------------------------------------------------------------------------

class Board:
    """Подмена `architect.proj.run_hermes` с идемпотентностью настоящей борды.

    Первый заказ с новым `--idempotency-key` заводит запись и отдаёт id; второй
    заказ с занятым ключом возвращает ТОТ ЖЕ id и второй записи не заводит.
    """

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.bodies: list[str] = []
        self.cards: dict[str, str] = {}
        self._next = 0

    def __call__(self, *args: str, timeout: int = 180) -> SimpleNamespace:
        argv = list(args)
        self.calls.append(argv)
        if "--body-file" in argv:
            path = Path(argv[argv.index("--body-file") + 1])
            self.bodies.append(path.read_text(encoding="utf-8"))
        key = argv[argv.index("--idempotency-key") + 1] if "--idempotency-key" in argv else ""
        if key and key in self.cards:
            card = self.cards[key]
        else:
            self._next += 1
            card = f"t_stub{self._next:04d}"
            if key:
                self.cards[key] = card
        return SimpleNamespace(returncode=0, stdout=json.dumps({"id": card}), stderr="")

    def create_calls(self) -> int:
        return sum(1 for argv in self.calls if "create" in argv)


class FakeRun:
    """Подмена `adopt.proj.run`: журнал вызовов, ответ по argv, исключения по условию."""

    def __init__(self, answer=None, raises=None) -> None:
        self.calls: list[dict] = []
        self.answer = answer or (lambda argv: ("", 0))
        self.raises = raises

    def __call__(self, cmd, *, cwd=None, timeout=180, env=None, text=True):
        argv = list(cmd)
        self.calls.append({"argv": argv, "cwd": cwd, "timeout": timeout, "env": env})
        if self.raises is not None:
            exc = self.raises(argv)
            if exc is not None:
                raise exc
        stdout, code = self.answer(argv)
        return SimpleNamespace(returncode=code, stdout=stdout, stderr="")


def _answers(argv: list[str]) -> tuple[str, int]:
    """Ответ двойника: git «не репозиторий», тест собирает один тест, python жив."""
    if argv and argv[0] == "git":
        return "", 1
    if "--collect-only" in argv:
        return "tests/test_sample.py::test_sum\n\n1 test collected in 0.01s\n", 0
    return "Python 3.11.15\n", 0


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _copy(tmp_path: Path, name: str) -> Path:
    """Копия фикстуры в `tmp_path` (правило T1): дерево фикстур только читается."""
    dest = tmp_path / name
    shutil.copytree(PYTHON_MIN if name == "python-min" else NODE_MIN, dest,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    return dest


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace")


def _commit_all(root: Path) -> None:
    """`git init` и один коммит (правило T5)."""
    assert _git(root, "init").returncode == 0
    assert _git(root, "add", "-A").returncode == 0
    done = _git(root, "-c", "user.name=Тест", "-c", "user.email=test@example.com",
                "commit", "-m", "init")
    assert done.returncode == 0, done.stderr


def _status(root: Path) -> list[str]:
    out = _git(root, "status", "--porcelain", "-uall").stdout
    return [line for line in out.splitlines() if line.strip()]


def _section(text: str, title: str) -> list[str]:
    """Строки раздела второго уровня до следующего заголовка."""
    rows: list[str] = []
    inside = False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == f"## {title}"
            continue
        if inside:
            rows.append(line)
    return [row for row in rows if row.strip()]


@pytest.fixture()
def board(monkeypatch) -> Board:
    stub = Board()
    monkeypatch.setattr(architect.proj, "run_hermes", stub)
    return stub


@pytest.fixture()
def fake_run(monkeypatch) -> FakeRun:
    stub = FakeRun(answer=_answers)
    monkeypatch.setattr(adopt.proj, "run", stub)
    return stub


# --------------------------------------------------------------------------
# 4.1 Распознавание стека и 4.2 команды из манифестов
# --------------------------------------------------------------------------

def test_python_fixture_detects_stack_and_commands() -> None:
    stack = adopt.detect_stack(PYTHON_MIN)
    assert stack == {"name": "python", "manifest": "pyproject.toml", "ok": True}
    commands = adopt.collect_commands(PYTHON_MIN, stack)
    by_kind = {command["kind"]: command for command in commands}
    assert set(by_kind) == {"test", "run", "install"}
    assert by_kind["test"]["argv"] == ["python", "-m", "pytest"]
    assert by_kind["test"]["source"] == "pyproject.toml: [tool.pytest.ini_options]"
    assert by_kind["run"]["argv"] == ["python", "-m", "app"]
    assert by_kind["run"]["source"] == "app/__main__.py"
    assert by_kind["install"]["argv"] == ["python", "-m", "pip", "install", "-e", "."]
    assert by_kind["install"]["source"] == "pyproject.toml"
    assert all(command["safe"] is False for command in commands)


def test_node_fixture_detects_stack_and_commands() -> None:
    stack = adopt.detect_stack(NODE_MIN)
    assert stack == {"name": "node", "manifest": "package.json", "ok": True}
    commands = adopt.collect_commands(NODE_MIN, stack)
    by_kind = {command["kind"]: command for command in commands}
    assert by_kind["test"]["argv"] == ["npm", "test"]
    assert by_kind["test"]["source"] == "package.json: scripts.test"
    assert by_kind["run"]["argv"] == ["npm", "start"]
    assert by_kind["run"]["source"] == "package.json: scripts.start"
    assert by_kind["lint"]["argv"] == ["npm", "run", "lint"]
    assert by_kind["lint"]["source"] == "package.json: scripts.lint"
    assert by_kind["install"]["argv"] == ["npm", "install"]
    assert by_kind["install"]["source"] == "package.json"
    assert all(command["safe"] is False for command in commands)


def test_no_manifest_reports_unrecognized_stack(tmp_path: Path, board: Board) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    result = adopt.adopt(plain)
    assert result["ok"] is True
    assert result["stack"] == ""
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "стек не распознан" in text
    assert result["sections"] == 6
    assert board.create_calls() == 1


def test_readme_commands_are_not_used(tmp_path: Path) -> None:
    copy = _copy(tmp_path, "python-min")
    before = adopt.collect_commands(copy)
    (copy / "README.md").write_text(
        "# README\n\n```\npytest -q\npython run.py\nruff check .\n```\n", encoding="utf-8")
    assert adopt.collect_commands(copy) == before


def test_test_probe_is_built_from_test_argv() -> None:
    commands = adopt.collect_commands(PYTHON_MIN)
    test_command = next(command for command in commands if command["kind"] == "test")
    probes = adopt.probe_commands(PYTHON_MIN)
    probe = next(item for item in probes if item["kind"] == "test")
    assert probe["argv"] == test_command["argv"] + [
        "--collect-only", "-q", "-p", "no:cacheprovider"]
    assert probe["safe"] is True
    assert all("--collect-only" not in command["argv"] for command in commands)


def test_version_probes_have_no_manifest_source() -> None:
    python_probes = [item for item in adopt.probe_commands(PYTHON_MIN) if item["kind"] == "version"]
    node_probes = [item for item in adopt.probe_commands(NODE_MIN) if item["kind"] == "version"]
    assert {probe["source"] for probe in python_probes} == {"интерпретатор"}
    assert {probe["source"] for probe in node_probes} <= {"PATH", "package.json"}


# --------------------------------------------------------------------------
# 4.3 Безопасный прогон и таймаут
# --------------------------------------------------------------------------

def test_hanging_command_cut_by_timeout(tmp_path: Path, board: Board, monkeypatch) -> None:
    copy = _copy(tmp_path, "python-min")

    def hang(argv: list[str]):
        return None if argv and argv[0] == "git" else subprocess.TimeoutExpired(argv, 1)

    monkeypatch.setattr(adopt.proj, "run", FakeRun(answer=_answers, raises=hang))
    code = cli.run(_parse(["adopt", "--project", str(copy)]))
    assert code == 0
    text = (copy / adopt.BASELINE_REL).read_text(encoding="utf-8")
    assert "по таймауту" in text


def test_probe_uses_project_interpreter(tmp_path: Path, board: Board, fake_run: FakeRun) -> None:
    copy = _copy(tmp_path, "python-min")
    adopt.adopt(copy)
    collect_calls = [call for call in fake_run.calls if "--collect-only" in call["argv"]]
    assert collect_calls
    assert collect_calls[0]["argv"][0] == adopt.proj.python_exe(copy)


def test_probe_env_disables_bytecode(tmp_path: Path, board: Board, fake_run: FakeRun,
                                     monkeypatch) -> None:
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    copy = _copy(tmp_path, "python-min")
    adopt.adopt(copy)
    assert fake_run.calls
    assert all(call["env"]["PYTHONDONTWRITEBYTECODE"] == "1" for call in fake_run.calls)
    assert "PYTHONDONTWRITEBYTECODE" not in os.environ


def test_safe_command_output_lands_in_report(tmp_path: Path, board: Board, fake_run: FakeRun) -> None:
    copy = _copy(tmp_path, "python-min")
    result = adopt.adopt(copy)
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "Python 3.11.15" in "\n".join(_section(text, "Команды"))


def test_tool_missing_is_not_failure(tmp_path: Path, board: Board, monkeypatch) -> None:
    copy = _copy(tmp_path, "python-min")

    def missing(argv: list[str]):
        return None if argv and argv[0] == "git" else FileNotFoundError(argv[0])

    monkeypatch.setattr(adopt.proj, "run", FakeRun(answer=_answers, raises=missing))
    result = adopt.adopt(copy)
    assert result["ok"] is True
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "не проверено" in text


def test_install_not_called_without_flag(tmp_path: Path, board: Board, fake_run: FakeRun) -> None:
    copy = _copy(tmp_path, "python-min")
    result = adopt.adopt(copy)
    assert not [call for call in fake_run.calls if "pip" in call["argv"] or "npm" in call["argv"]]
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "не выполнялись (нужен --allow-install)" in text


def test_install_called_with_flag(tmp_path: Path, board: Board, fake_run: FakeRun) -> None:
    copy = _copy(tmp_path, "python-min")
    adopt.adopt(copy, allow_install=True)
    installs = [call for call in fake_run.calls if "pip" in call["argv"]]
    assert len(installs) == 1
    assert installs[0]["argv"][1:] == ["-m", "pip", "install", "-e", "."]


# --------------------------------------------------------------------------
# 4.4 Отчёт ровно из шести разделов
# --------------------------------------------------------------------------

def test_report_has_exactly_six_sections(tmp_path: Path, board: Board, fake_run: FakeRun) -> None:
    copy = _copy(tmp_path, "python-min")
    result = adopt.adopt(copy)
    text = Path(result["report"]).read_text(encoding="utf-8")
    headers = [line for line in text.splitlines() if line.startswith("## ")]
    assert headers == ["## Стек", "## Команды", "## Git", "## Тесты", "## Риски", "## Пробелы"]
    assert result["sections"] == 6


def test_gaps_listed_for_plain_repo(tmp_path: Path, board: Board) -> None:
    plain = tmp_path / "plain"
    plain.mkdir()
    result = adopt.adopt(plain)
    expected = ("нет CI", "линтер не настроен", "нет тестов", "нет README", "нет `.gitignore`")
    text = Path(result["report"]).read_text(encoding="utf-8")
    gaps = "\n".join(_section(text, "Пробелы"))
    for phrase in expected:
        assert phrase in result["gaps"]
        assert phrase in gaps


def test_git_section_has_branch_and_commit(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    _commit_all(copy)
    sha = _git(copy, "rev-parse", "HEAD").stdout.strip()
    result = adopt.adopt(copy)
    text = Path(result["report"]).read_text(encoding="utf-8")
    git_rows = "\n".join(_section(text, "Git"))
    assert "- ветка: " in git_rows
    assert "последний коммит:" in git_rows
    assert sha[:12] in git_rows


def test_non_git_repo_is_named(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    result = adopt.adopt(copy)
    assert result["ok"] is True
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert "не git-репозиторий" in "\n".join(_section(text, "Git"))


# --------------------------------------------------------------------------
# 4.5 Карточка автору плана с baseline
# --------------------------------------------------------------------------

def test_card_body_contains_baseline(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    result = adopt.adopt(copy)
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert board.create_calls() == 1
    assert text.strip() in board.bodies[0]


def test_empty_brief_counts_as_absent(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    (copy / "docs").mkdir()
    (copy / "docs" / "BRIEF.md").write_text("   \n\n", encoding="utf-8")
    result = adopt.adopt(copy)
    text = Path(result["report"]).read_text(encoding="utf-8")
    assert result["ok"] is True
    assert board.create_calls() == 1
    assert text.strip() in board.bodies[0]
    assert "## Бриф" in board.bodies[0]


def test_board_double_deduplicates_by_key(tmp_path: Path) -> None:
    board = Board()
    body = tmp_path / "body.md"
    body.write_text("тело", encoding="utf-8")

    def order(key: str) -> str:
        return json.loads(board("kanban", "create", "title", "--body-file", str(body),
                                "--idempotency-key", key).stdout)["id"]

    first = order("architect:python-min:2026-12-06")
    second = order("architect:python-min:2026-12-06")
    other = order("architect:python-min:2026-12-07")
    assert first == second
    assert other != first
    assert len(board.cards) == 2


def test_second_run_overwrites_report_and_reuses_card_key(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    first = adopt.adopt(copy, now=NOW)
    expected_key = architect.card_key(copy, now=NOW)
    assert first["key"] == expected_key
    report = Path(first["report"])
    report.write_text(report.read_text(encoding="utf-8") + "\nМАРКЕР-ДО-ВТОРОГО-ЗАПУСКА\n",
                      encoding="utf-8")
    second = adopt.adopt(copy, now=NOW)
    assert second["key"] == expected_key
    assert second["card"] == first["card"]
    assert len(board.cards) == 1
    assert "МАРКЕР-ДО-ВТОРОГО-ЗАПУСКА" not in report.read_text(encoding="utf-8")


def test_adopt_leaves_repo_clean(tmp_path: Path, board: Board) -> None:
    copy = _copy(tmp_path, "python-min")
    _commit_all(copy)
    result = adopt.adopt(copy)
    assert result["ok"] is True
    assert _status(copy) == ["?? docs/reports/baseline.md"]


# --------------------------------------------------------------------------
# 4.6 CLI `hermes pipeline adopt`
# --------------------------------------------------------------------------

def test_parser_registers_adopt_keys() -> None:
    args = _parse(["adopt", "--project", "x", "--allow-install", "--timeout", "5", "--json"])
    assert args.project == "x"
    assert args.allow_install is True
    assert args.timeout == 5.0
    assert args.json is True
    assert args.handler is cli.cmd_adopt


def test_cli_adopt_python_fixture_code_0(tmp_path: Path, hermes_stub: Path) -> None:
    copy = _copy(tmp_path, "python-min")
    code = cli.run(_parse(["adopt", "--project", str(copy)]))
    assert code == 0
    assert (copy / adopt.BASELINE_REL).is_file()
    cards = stub_cards(hermes_stub)
    assert len(cards) == 1
    assert cards[0]["key"].startswith("architect:python-min:")


def test_cli_adopt_refuses_missing_or_file_path(tmp_path: Path, capsys) -> None:
    missing = tmp_path / "nope"
    assert cli.run(_parse(["adopt", "--project", str(missing)])) == 2
    assert "каталог не найден" in capsys.readouterr().err
    file_path = tmp_path / "file.txt"
    file_path.write_text("x", encoding="utf-8")
    assert cli.run(_parse(["adopt", "--project", str(file_path)])) == 2


def test_cli_adopt_json_shape(tmp_path: Path, hermes_stub: Path, capsys) -> None:
    copy = _copy(tmp_path, "python-min")
    code = cli.run(_parse(["adopt", "--project", str(copy), "--json"]))
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert set(payload) >= {"ok", "report", "stack", "sections", "gaps", "tests",
                            "card", "key", "error"}
    assert payload["ok"] is True
    assert payload["stack"] == "python"
    assert payload["sections"] == 6
    assert payload["tests"]["files"] == 1


def test_cli_adopt_without_project_outside_pipeline_code_2(tmp_path: Path, monkeypatch,
                                                          capsys) -> None:
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    monkeypatch.chdir(tmp_path)
    code = cli.run(_parse(["adopt"]))
    assert code == 2
    assert "передай --project" in capsys.readouterr().err


# --------------------------------------------------------------------------
# 4.7 Фикстуры-репозитории, невидимые для сбора тестов плагина
# --------------------------------------------------------------------------

def _pytest_collect(cwd: Path, target: str = "") -> subprocess.CompletedProcess:
    argv = [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider"]
    if target:
        argv.append(target)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    return subprocess.run(argv, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def test_fixtures_invisible_to_plugin_collection(tmp_path: Path, board: Board) -> None:
    repo = Path(__file__).resolve().parents[1]
    outer = _pytest_collect(repo, "tests/fixtures/repos")
    assert "python-min" not in outer.stdout
    assert "::" not in outer.stdout

    copy = _copy(tmp_path, "python-min")
    inner = _pytest_collect(copy)
    assert "tests/test_sample.py::test_sum" in inner.stdout

    result = adopt.adopt(copy)
    assert result["tests"] == {"files": 1, "cases": 1}


# --------------------------------------------------------------------------
# 4.8 Приёмка «Готово =» одной командой
# --------------------------------------------------------------------------

def test_gotovo_cli_on_python_fixture(tmp_path: Path, hermes_stub: Path) -> None:
    copy = _copy(tmp_path, "python-min")
    _commit_all(copy)
    code = cli.run(_parse(["adopt", "--project", str(copy)]))
    assert code == 0
    text = (copy / adopt.BASELINE_REL).read_text(encoding="utf-8")
    assert "pytest" in text
    assert "python -m app" in text
    assert _section(text, "Пробелы")
    cards = stub_cards(hermes_stub)
    assert len(cards) == 1
    assert cards[0]["key"] == architect.card_key(copy)
    assert _status(copy) == ["?? docs/reports/baseline.md"]
