# -*- coding: utf-8 -*-
"""Авто-приём плана одной кнопкой: дверь, журнал решений и отмена (план 21, S4).

Стенд — установленный проект с движком (`helpers.install_project`), поддельная борда
(`hermes_stub`) и черновик 21 в `docs/plans/drafts`. Дверь в тестах открыта ключом
`novice.auto_accept`, ведение — списком `driven_plans: ["1"]`: при `*` запись номера в
список не видна (R9).
"""
from __future__ import annotations

import argparse
import json
import time

import pytest

import helpers
import cli
from step_pipeline import novice, plan_accept
from step_pipeline.engine import config as config_mod
from step_pipeline.engine import registry

CONSTITUTION = "Конституция: docs/CONSTITUTION.md"

#: Линтер-чистый черновик (R10): helpers.PLAN плюс шапка, раздел «Разведка» и шаг S2.
RESEARCH = """## Разведка

Артефакт: `docs/research/21-prior-art.md`. Лицензии: MIT. Кандидаты: demo/spec-kit.
Решение: go — берём практики demo/spec-kit.

Правки по разведке: 0
"""


def draft_text(*, research: str = RESEARCH, risk_high: bool = False) -> str:
    """Текст черновика 21: заголовок номера, строка конституции, разведка, шаги, журнал."""
    text = helpers.PLAN.replace("# 1. Демо-план конвейера", "# 21. Демо-план конвейера", 1)
    text = text.replace("# 21. Демо-план конвейера\n",
                        f"# 21. Демо-план конвейера\n\n{CONSTITUTION}\n", 1)
    if research:
        text = text.replace("## Шаги", f"{research}\n## Шаги", 1)
    if risk_high:
        text = text.replace(
            "- Готово = `GET /invoices` отдаёт 200 и список",
            "- Готово = `GET /invoices` отдаёт 200 и список\n- Риск: high", 1)
    return text


def _configure(project, *, auto_accept: bool, driven: list[str] | None = None,
               undo_hours: int | None = None) -> None:
    """Ключи `novice` и ведение в `pipeline.json` стенда."""
    path = project / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    novice_cfg = {"auto_accept": auto_accept}
    if undo_hours is not None:
        novice_cfg["undo_hours"] = undo_hours
    data["novice"] = novice_cfg
    if driven is not None:
        data["driven_plans"] = driven
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_draft(project, text: str) -> "object":
    """Черновик `docs/plans/drafts/21-demo.md` текстом шага."""
    folder = plan_accept.drafts_dir(project)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "21-demo.md"
    path.write_text(text, encoding="utf-8")
    return path


def _journal_rows(project) -> list[list[str]]:
    """Строки журнала решений без шапки и разделителя."""
    path = novice.decisions_path(project)
    lines = path.read_text(encoding="utf-8").splitlines()
    rows = []
    for line in lines[2:]:
        cells = [cell.strip() for cell in line.strip().strip("|").split("|")]
        if cells:
            rows.append(cells)
    return rows


def _namespace(project, **overrides) -> argparse.Namespace:
    """Аргументы `hermes pipeline start ...` как их собрал бы argparse."""
    values = {"project": str(project), "answers": "", "brief": "", "scaffold": "",
              "name": None, "yes": True, "dry_run": False, "force": False,
              "plan": False, "auto_accept": "", "undo": ""}
    values.update(overrides)
    return argparse.Namespace(**values)


@pytest.fixture()
def stand(project, hermes_stub):
    """Проект с движком, открытой дверью авто-приёма и черновиком 21."""
    _configure(project, auto_accept=True, driven=["1"], undo_hours=24)
    _write_draft(project, draft_text())
    return project


# ───────────────────────────── решение двери (T1–T5) ─────────────────────────────

def test_should_auto_accept_refuses_when_flag_off(stand):
    """T1: ключ выключен — отказ с подсказкой про полный жест `plan --accept`."""
    project = stand
    _configure(project, auto_accept=False, driven=["1"])
    cfg = config_mod.load(project)
    ok, reason = novice.should_auto_accept(plan_accept.drafts_dir(project) / "21-demo.md", cfg)
    assert ok is False
    assert "auto_accept выключен" in reason
    assert "plan --accept" in reason


def test_should_auto_accept_refuses_not_lint_clean(stand):
    """T2: черновик без раздела «Разведка» линтер не проходит — отказ с находкой."""
    project = stand
    draft = _write_draft(project, draft_text(research=""))
    cfg = config_mod.load(project)
    ok, reason = novice.should_auto_accept(draft, cfg)
    assert ok is False
    assert "план не линтер-чист" in reason
    assert "Разведка" in reason


def test_should_auto_accept_refuses_risk_word(stand):
    """T3: риск-слово в тексте — отказ с названным стемом, даже если линтер чист."""
    project = stand
    research = RESEARCH.replace("Решение: go", "Решение: go, деплой позже")
    draft = _write_draft(project, draft_text(research=research))
    cfg = config_mod.load(project)
    assert plan_accept.check_draft(project, draft) == []
    ok, reason = novice.should_auto_accept(draft, cfg)
    assert ok is False
    assert "риск-слова" in reason
    assert "деплой" in reason


def test_should_auto_accept_refuses_high_risk_step(stand):
    """T4: шаг класса `high` — отказ с идентификатором шага из разбора движка."""
    project = stand
    draft = _write_draft(project, draft_text(risk_high=True))
    cfg = config_mod.load(project)
    assert plan_accept.check_draft(project, draft) == []
    ok, reason = novice.should_auto_accept(draft, cfg)
    assert ok is False
    assert "шаги с риском high" in reason
    assert "S2" in reason


def test_should_auto_accept_accepts_clean_draft(stand):
    """T5: линтер-чистый план без риск-слов и шагов high — решение «принимать»."""
    project = stand
    draft = plan_accept.drafts_dir(project) / "21-demo.md"
    ok, reason = novice.should_auto_accept(draft, config_mod.load(project))
    assert (ok, reason) == (True, "")


# ───────────────────────────── жест приёма (T6–T9) ─────────────────────────────

def test_accept_moves_plan_and_drives_it(stand):
    """T6: план перенесён, утверждён, ведётся; черновика нет, отчета ревью нет."""
    project = stand
    result = novice.accept(project, "21")
    assert result["ok"] is True, result
    assert result["code"] == 0
    assert result["file"] == "docs/plans/21-demo.md"
    assert (project / "docs" / "plans" / "21-demo.md").is_file()
    assert not (plan_accept.drafts_dir(project) / "21-demo.md").exists()
    approval = project / ".pipeline" / "state" / "plan_21_approval.json"
    assert approval.is_file()
    data = json.loads((project / "pipeline.json").read_text(encoding="utf-8"))
    assert data["driven_plans"] == ["1", "21"]
    cfg = config_mod.load(project)
    assert "21" in registry.driven_ids(cfg)
    assert "21" in config_mod.load(project).driven
    from step_pipeline import snapshot as snapshot_mod
    assert "21" in snapshot_mod.snapshot(project)["driven"]


def test_accept_writes_decision_line(stand):
    """T7: журнал решений — шапка из шести колонок и одна строка приёма с причиной."""
    project = stand
    novice.accept(project, "21")
    path = novice.decisions_path(project)
    assert path.is_file()
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == ("| Дата | План | Решение | Причина | Что проверено | Как отменить |")
    rows = _journal_rows(project)
    assert len(rows) == 1
    assert rows[0][1] == "21"
    assert rows[0][2] == "приём"
    assert rows[0][3] == novice.ACCEPT_REASON
    assert "линтер" in rows[0][4]
    assert rows[0][5] == "hermes pipeline start --undo 21"


def test_accept_writes_no_review_report(stand):
    """T8: приём отчётов ревью не пишет — их заказывает страж, а не новый жест."""
    project = stand
    novice.accept(project, "21")
    assert not (project / "docs" / "reviews" / "plan-21.md").exists()
    reviews = list((project / "docs" / "reviews").glob("*"))
    assert reviews == []


def test_accept_is_idempotent(stand):
    """T9: повторный приём не пишет вторую строку журнала и говорит idempotent."""
    project = stand
    first = novice.accept(project, "21")
    second = novice.accept(project, "21")
    assert second["ok"] is True
    assert second["idempotent"] is True
    assert second["code"] == 0
    assert second["file"] == first["file"]
    assert len(_journal_rows(project)) == 1


# ───────────────────────────── отмена (T10–T12) ─────────────────────────────

def test_undo_returns_plan_to_drafts_and_undrives(stand):
    """T10: отмена возвращает файл в черновики, снимает запись и ведение — все три следа."""
    project = stand
    novice.accept(project, "21")
    result = novice.undo(project, "21")
    assert result["ok"] is True, result
    assert result["status"] == "undone"
    assert result["driven"] == "removed"
    draft = plan_accept.drafts_dir(project) / "21-demo.md"
    assert draft.is_file()
    assert draft.read_text(encoding="utf-8") == draft_text()
    assert not (project / "docs" / "plans" / "21-demo.md").exists()
    assert not (project / ".pipeline" / "state" / "plan_21_approval.json").exists()
    data = json.loads((project / "pipeline.json").read_text(encoding="utf-8"))
    assert data["driven_plans"] == ["1"]
    rows = _journal_rows(project)
    assert [row[2] for row in rows] == ["приём", "отмена"]
    assert rows[-1][3] == "владелец отменил приём"
    assert rows[-1][5] == "hermes pipeline start --auto-accept 21"


def test_undo_refuses_after_window(stand):
    """T11: окно `undo_hours` истекло — отказ `expired`, файл и запись не двигаются."""
    project = stand
    _configure(project, auto_accept=True, driven=["1"], undo_hours=1)
    novice.accept(project, "21")
    approval = project / ".pipeline" / "state" / "plan_21_approval.json"
    record = json.loads(approval.read_text(encoding="utf-8"))
    record["review_reset_at"] = int(time.time()) - 2 * 3600
    approval.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    result = novice.undo(project, "21")
    assert result["ok"] is False
    assert result["status"] == "expired"
    assert "окно отмены" in result["reason"]
    assert (project / "docs" / "plans" / "21-demo.md").is_file()
    assert approval.is_file()
    data = json.loads((project / "pipeline.json").read_text(encoding="utf-8"))
    assert "21" in data["driven_plans"]


def test_undo_refuses_started_plan(stand):
    """T12: план уже начат (файл состояния шага есть) — отказ `started`, файл на месте."""
    project = stand
    novice.accept(project, "21")
    state = project / ".pipeline" / "state" / "plan_21_state.json"
    state.write_text(json.dumps({"plan": "21"}), encoding="utf-8")
    result = novice.undo(project, "21")
    assert result["ok"] is False
    assert result["status"] == "started"
    assert (project / "docs" / "plans" / "21-demo.md").is_file()
    assert not (plan_accept.drafts_dir(project) / "21-demo.md").exists()


# ───────────────────────────── CLI, страж и конфиг (T13–T15) ─────────────────────────────

def test_cli_start_auto_accept_and_undo(stand, capsys):
    """T13: обе ветки CLI работают, несовместимые флаги дают код 2 и текст без стека."""
    project = stand
    code = cli.cmd_start(_namespace(project, auto_accept="21"))
    out = capsys.readouterr()
    assert code == 0
    assert "21-demo.md" in out.out
    assert "Журнал решений: docs/reports/novice-decisions.md" in out.out
    assert (project / "docs" / "plans" / "21-demo.md").is_file()

    code = cli.cmd_start(_namespace(project, undo="21"))
    out = capsys.readouterr()
    assert code == 0
    assert "отменён" in out.out
    assert (plan_accept.drafts_dir(project) / "21-demo.md").is_file()

    code = cli.cmd_start(_namespace(project, undo="21", auto_accept="21"))
    err = capsys.readouterr()
    assert code == 2
    assert "не сочетается" in err.err

    code = cli.cmd_start(_namespace(project, auto_accept="21", scaffold=str(project / "x")))
    err = capsys.readouterr()
    assert code == 2
    assert "--scaffold" in err.err


def test_gate_orders_plan_review_after_accept(stand):
    """T14: после приёма страж сам заказывает ревью плана — приём его не имитирует."""
    project = stand
    assert novice.accept(project, "21")["ok"] is True
    research = project / "docs" / "research" / "21-prior-art.md"
    research.parent.mkdir(parents=True, exist_ok=True)
    research.write_text("Кандидаты: demo/spec-kit. Лицензии: MIT.\n", encoding="utf-8")
    run = helpers.run_gate(project, "--plan", "21", "--status", "--json")
    assert run.returncode == 0, run.stderr
    payload = json.loads(run.stdout)
    assert payload["decision"]["action"] == "create_plan_review", payload["decision"]
    assert not (project / "docs" / "reviews" / "plan-21.md").exists()


def test_config_novice_defaults_and_strict_values(project):
    """T15: умолчания `novice`, строгий разбор полей и ошибка на неизвестном ключе."""
    cfg = config_mod.load(project)
    assert cfg.novice == {"auto_accept": False, "undo_hours": 24}
    assert config_mod.DEFAULTS["novice"] == {"auto_accept": False, "undo_hours": 24}

    _configure(project, auto_accept=True, driven=["1"], undo_hours=2)
    assert config_mod.load(project).novice == {"auto_accept": True, "undo_hours": 2}

    def load_with(value) -> None:
        path = project / "pipeline.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["novice"] = value
        path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        config_mod.load(project)

    with pytest.raises(config_mod.ConfigError):
        load_with({"auto_accept": True, "unknown": 1})
    with pytest.raises(config_mod.ConfigError):
        load_with({"auto_accept": "yes"})
    with pytest.raises(config_mod.ConfigError):
        load_with({"undo_hours": 0})
    with pytest.raises(config_mod.ConfigError):
        load_with({"undo_hours": "24"})


# ───────────────────────────── симметрия ведения ─────────────────────────────

def test_undrive_plan_outcomes(project):
    """`undrive_plan` симметрична `drive_plan`: канонический номер, `*` не переписывается."""
    assert plan_accept.undrive_plan(project, "21") == "all"      # стенд: driven_plans ["*"]
    _configure(project, auto_accept=True, driven=["1", "21"])
    assert plan_accept.undrive_plan(project, "021") == "removed"
    data = json.loads((project / "pipeline.json").read_text(encoding="utf-8"))
    assert data["driven_plans"] == ["1"]
    assert plan_accept.undrive_plan(project, "21") == "absent"
    path = project / "pipeline.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw.pop("driven_plans", None)
    path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
    assert plan_accept.undrive_plan(project, "21") == "all"
