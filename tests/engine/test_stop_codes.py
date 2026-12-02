# -*- coding: utf-8 -*-
"""Код остановки и сверка «раздел шагов ↔ журнал» (0.47.0).

Два класса простоев, которые раньше выглядели одинаково беспомощно:

1. Стоп-флаг без причины. Живой случай 02.12.2026: карточка шага встала в `blocked`
   с пустыми `error`/`result`, и владелец прочитал «в статусе blocked: » — пустоту.
   Теперь у каждой остановки есть машинный `code` и непустая причина.

2. Пропавший шаг. Заголовок `###S2.` (без пробела после решёток) не считается шагом,
   и план читался закрытым: тик писал ретроспективу при открытой строке журнала.
   Теперь это инцидент `plan_steps_mismatch` с адресом шага.

Стенд — `make_project` из `engine_kit`: копия движка, план и запись утверждения.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

from engine_kit import make_project, write_approval

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "step_pipeline" / "engine"))

import config as config_mod  # noqa: E402 - движок на sys.path
import gate  # noqa: E402 - движок на sys.path

CLOSED_S1 = ("| 01.12.2026 | S1 | abc1234 | прогоны зелёные | ЗАКРЫТ |",)


def plan_text(root: Path) -> Path:
    return root / "docs" / "plans" / "1-demo.md"


def approve(root: Path, plan: Path) -> None:
    """Утверждение после правки: иначе страж отвечает «план изменён», а не по делу."""
    write_approval(root, plan)


def run_status(root: Path) -> dict:
    import subprocess

    res = subprocess.run([sys.executable, str(root / ".pipeline" / "gate.py"),
                          "--status", "--plan", "1", "--json"],
                         cwd=str(root), capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=120)
    assert res.returncode == 0, res.stderr[-500:]
    return json.loads(res.stdout or "{}")


def close_s1(root: Path, text: str) -> str:
    return text.replace("| — | S1 | — | — | открыт |", CLOSED_S1[0])


def test_write_stop_keeps_reason_and_code(project: Path) -> None:
    """Пустая причина до файла не доходит, код сохраняется (T1)."""
    cfg = config_mod.load(project)
    paths = gate.resolve_paths(cfg, "1")
    gate.write_stop(paths, "   ", "gate")
    payload = json.loads(Path(paths.stop_file).read_text(encoding="utf-8"))
    assert payload["reason"] == "причина не названа"
    assert payload["code"] == "gate_stop"
    gate.write_stop(paths, "карточка упала", "gate", code="card_failed")
    payload = json.loads(Path(paths.stop_file).read_text(encoding="utf-8"))
    assert payload["code"] == "card_failed"
    assert payload["reason"] == "карточка упала"


def test_lost_heading_stops_instead_of_closing_plan(tmp_path: Path) -> None:
    """`###S2.` без пробела: стоп `plan_steps_mismatch`, а не «план закрыт» (T2)."""
    root = make_project(tmp_path / "lost", approved=False)
    plan = plan_text(root)
    text = close_s1(root, plan.read_text(encoding="utf-8")).replace("### S2.", "###S2.")
    plan.write_text(text, encoding="utf-8")
    approve(root, plan)
    data = run_status(root)
    decision = data.get("decision") or {}
    assert decision.get("action") == "stop"
    assert decision.get("code") == "plan_steps_mismatch"
    assert "S2" in str(decision.get("reason") or "")
    assert decision.get("action") != "write_retro"


def test_section_step_without_journal_row_does_not_stop(tmp_path: Path) -> None:
    """Шаг раздела без строки журнала — не потеря: шаг идёт, линтер называет расхождение.

    Стоп за обратное расхождение останавливал бы планы, которые так и живут (журнал
    заводится при закрытии шага): проверено живыми планами 9/17/19/20 и фикстурами.
    """
    root = make_project(tmp_path / "orphan", approved=False)
    plan = plan_text(root)
    text = close_s1(root, plan.read_text(encoding="utf-8")).replace(
        "| — | S2 | — | — | открыт |\n", "")
    plan.write_text(text, encoding="utf-8")
    approve(root, plan)
    data = run_status(root)
    decision = data.get("decision") or {}
    assert decision.get("action") != "stop"
    assert decision.get("step") == "S2"


def test_failed_card_without_text_has_reason(tmp_path: Path) -> None:
    """Пустые `error`/`result` карточки дают причину с её id, а не пустоту (T4)."""
    detail = gate.card_failure_detail({"id": "t_195a4925"})
    assert detail.startswith("борда причину не сообщила")
    assert "t_195a4925" in detail
    assert gate.card_failure_detail({"id": "t_x", "result": "тесты упали"}) == "тесты упали"
