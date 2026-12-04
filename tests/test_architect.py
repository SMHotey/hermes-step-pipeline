# -*- coding: utf-8 -*-
"""Режим «бриф → план»: карточка автору плана и её вход (план 21, шаг S3).

Проверяется обещание шага: по команде `hermes pipeline start --plan` на борде
появляется карточка со скиллом `pipeline-plan-authoring` и профилем `profiles.driver`,
в теле — бриф, нормативный формат, конституция и запрет трогать конфиг; повторный
заказ в тот же день возвращает тот же id, а фикстурный черновик проходит `plan --check`
без правок человека.

Настоящая борда не участвует: `architect.proj.run_hermes` подменяется функцией,
которая пишет argv в список и читает `--body-file` в память — тесты обязаны быть
герметичными.
"""
from __future__ import annotations

import shutil
import sys
import time
from argparse import Namespace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from helpers import install_project
from step_pipeline import architect

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "architect-draft.md"
BRIEF_TEXT = "# Бриф проекта\n\n## Стек\n\npython-web\n\n## Идея\n\nучёт заявок\n"
NOW = 1796370000.0


class Board:
    """Подмена `proj.run_hermes`: собирает argv, читает тело и отвечает id карточки."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []
        self.bodies: list[str] = []

    def __call__(self, *args: str, timeout: int = 180) -> SimpleNamespace:
        argv = list(args)
        self.calls.append(argv)
        body = ""
        if "--body-file" in argv:
            path = Path(argv[argv.index("--body-file") + 1])
            body = path.read_text(encoding="utf-8")
            self.bodies.append(body)
        return SimpleNamespace(returncode=0, stdout='{"id": "t_abc12345"}', stderr="")

    def create_calls(self) -> int:
        return sum(1 for argv in self.calls if "create" in argv)


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = install_project(tmp_path / "project", board="planboard")
    (root / "docs" / "BRIEF.md").write_text(BRIEF_TEXT, encoding="utf-8")
    return root


@pytest.fixture()
def board(monkeypatch) -> Board:
    stub = Board()
    monkeypatch.setattr(architect.proj, "run_hermes", stub)
    return stub


def _value(argv: list[str], flag: str) -> str:
    return argv[argv.index(flag) + 1] if flag in argv else ""


def _start(project: Path, **kwargs) -> Namespace:
    data = {"project": str(project), "answers": "", "brief": "", "yes": True,
            "dry_run": False, "force": False, "plan": True, "scaffold": ""}
    data.update(kwargs)
    return Namespace(**data)


# --- тело карточки -------------------------------------------------------------------

def test_body_names_brief_format_constitution_and_drafts(project: Path):
    """T1: тело называет бриф, формат, конституцию, каталог черновиков и проверку."""
    body = architect.compose_body(project, BRIEF_TEXT)
    for anchor in ("docs/BRIEF.md", "docs/PLAN-FORMAT.md", "docs/CONSTITUTION.md",
                   "docs/plans/drafts/", "plan --check"):
        assert anchor in body, f"в теле карточки нет {anchor!r}"
    assert "python-web" in body, "текст брифа не попал в тело"
    assert "pipeline-plan-authoring" in body, "тело не адресует роль по имени скилла"


def test_body_forbids_code_and_omits_driven_plans(project: Path):
    """T2: запрет писать код есть, имени ключа ведомых планов в теле нет (R1)."""
    body = architect.compose_body(project, BRIEF_TEXT, cfg={"paths": {"plans": "docs/plans"}})
    assert "код не писать" in body
    assert "driven_plans" not in body, "тело карточки не должно содержать имени ключа"
    assert "решение владельца" in body


def test_baseline_text_lands_in_body(project: Path):
    """T6: baseline — отдельный раздел, без него раздела нет (задел §S5)."""
    with_base = architect.compose_body(project, BRIEF_TEXT, baseline="kivy: 0.2")
    assert "## Baseline (adopt)" in with_base
    assert "kivy: 0.2" in with_base
    plain = architect.compose_body(project, BRIEF_TEXT)
    assert "Baseline (adopt)" not in plain


# --- заказ карточки ------------------------------------------------------------------

def test_order_uses_driver_profile_role_skill_and_key(project: Path, board: Board):
    """T3: argv несёт профиль водителя, скилл роли, ключ, workspace, tenant и лимит."""
    root = project.resolve()
    result = architect.order(project, now=NOW)
    assert result["ok"] is True
    assert result["card"] == "t_abc12345"
    argv = board.calls[0]
    assert "create" in argv
    assert _value(argv, "--assignee") == "demo"
    assert _value(argv, "--skill") == "pipeline-plan-authoring"
    key = _value(argv, "--idempotency-key")
    date = time.strftime("%Y-%m-%d", time.localtime(NOW))
    assert key == f"architect:{root.name}:{date}"
    assert _value(argv, "--workspace") == f"dir:{root}"
    assert _value(argv, "--tenant") == "plan"
    assert _value(argv, "--max-runtime") == "3h"
    assert "--board" in argv and _value(argv, "--board") == "planboard"
    assert board.create_calls() == 1
    state = project / ".pipeline" / "state"
    assert list(state.glob("architect-body-*.md")) == [], \
        "временный файл тела должен удаляться"


def test_repeat_order_same_day_keeps_key_and_id(project: Path, board: Board):
    """T4: два заказа с одним `now` дают один ключ и один id, борда не участвует."""
    first = architect.order(project, now=NOW)
    second = architect.order(project, now=NOW)
    assert first["key"] == second["key"] == architect.card_key(project, now=NOW)
    assert first["card"] == second["card"] == "t_abc12345"
    assert board.create_calls() == 2
    assert len({_value(argv, "--idempotency-key") for argv in board.calls}) == 1


def test_order_without_brief_returns_error_without_board_call(project: Path, board: Board):
    """T5: нет брифа — ok False, ошибка называет путь и команду, борда не тронута."""
    (project / "docs" / "BRIEF.md").unlink()
    result = architect.order(project, now=NOW)
    assert result["ok"] is False
    assert "docs" in result["brief"] and "BRIEF.md" in result["brief"]
    assert "hermes pipeline start" in result["error"]
    assert board.calls == []


# --- фикстурный черновик --------------------------------------------------------------

def test_fixture_draft_passes_plan_check(project: Path, capsys):
    """T7: черновик действующего формата проходит `plan --check` без правок человека."""
    drafts = project / "docs" / "plans" / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    target = drafts / "21-architect-draft.md"
    shutil.copyfile(FIXTURE, target)

    code = cli.cmd_plan(Namespace(list=False, check=str(target), accept="",
                                  project=str(project)))
    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    assert "ИТОГ: ошибок нет" in captured.out
    assert "✗" not in captured.out


def test_fixture_draft_has_step_contract():
    """T8: у каждого шага фикстуры есть файл, гейты, прогон, готово, риск, стоп."""
    text = FIXTURE.read_text(encoding="utf-8")
    assert "## Допущения" in text
    steps = [part for part in text.split("### S")[1:]]
    assert len(steps) == 2, "в фикстуре ожидались два шага"
    for step in steps:
        for anchor in ("Файл:", "Тесты/гейты:", "Прогон:", "→", "exit 0",
                       "Готово =", "Риск: normal", "Стоп, если"):
            assert anchor in step, f"у шага нет {anchor!r}"


# --- команда start --plan -------------------------------------------------------------

def test_start_plan_flag_orders_card(project: Path, board: Board, capsys):
    """T9: `start --plan` печатает id, код 0 и не перезаписывает бриф."""
    before = (project / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    code = cli.cmd_start(_start(project))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Карточка плана: t_abc12345" in captured.out
    assert "Ключ: architect:" in captured.out
    assert (project / "docs" / "BRIEF.md").read_text(encoding="utf-8") == before
    assert board.create_calls() == 1


def test_start_plan_without_brief_returns_1(project: Path, board: Board, capsys):
    """T10: без брифа код 1 и подсказка `hermes pipeline start`."""
    (project / "docs" / "BRIEF.md").unlink()
    code = cli.cmd_start(_start(project))
    captured = capsys.readouterr()
    assert code == 1
    assert "hermes pipeline start" in captured.err
    assert board.calls == []


def test_start_plan_dry_run_orders_nothing(project: Path, board: Board, capsys):
    """T11: `--dry-run` печатает путь, ключ и профиль, карточку не заказывает."""
    code = cli.cmd_start(_start(project, dry_run=True))
    captured = capsys.readouterr()
    assert code == 0
    assert "docs" in captured.out and "BRIEF.md" in captured.out
    assert "architect:" in captured.out and "demo" in captured.out
    assert board.calls == []


def test_start_plan_rejects_answers(project: Path, board: Board, capsys):
    """R5: `--answers` вместе с `--plan` — ошибка использования, код 2."""
    code = cli.cmd_start(_start(project, answers='{"stack": "python-web"}'))
    captured = capsys.readouterr()
    assert code == 2
    assert "--answers" in captured.err
    assert board.calls == []
