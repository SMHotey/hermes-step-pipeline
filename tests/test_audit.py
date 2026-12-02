# -*- coding: utf-8 -*-
"""Внешний аудит: бриф и карточка (0.47.0).

Аудит не вызывает модель сам: cron заказывает карточку, канбан-диспетчер её берёт.
Тесты проверяют бриф (что аудитор видит) и заказ карточки (профиль, ключ, границы).
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
from step_pipeline import audit  # noqa: E402


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    root = install_project(tmp_path / "project", board="auditboard")
    cfg_path = root / "pipeline.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["profiles"]["auditor"] = "auditor-profile"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    stop = root / ".pipeline" / "state" / "plan_1_stop.json"
    stop.parent.mkdir(parents=True, exist_ok=True)
    stop.write_text(json.dumps({"reason": "тесты упали", "code": "runs_red",
                                "kind": "incident", "at": "02.12.2026 10:00:00"},
                               ensure_ascii=False), encoding="utf-8")
    return root


def test_auditor_profile_falls_back_to_reviewer() -> None:
    """Нет `profiles.auditor` — аудит идёт ревьюеру, а не падает (T1)."""
    assert audit.auditor_profile({"profiles": {"reviewer": "rev"}}) == "rev"
    assert audit.auditor_profile({"profiles": {"auditor": "aud"}}) == "aud"
    assert audit.auditor_profile({}) == "reviewer"


def test_brief_has_roles_problems_and_limits(project: Path) -> None:
    """Бриф называет роли, проблему с кодом и границы работы (T2)."""
    text = audit.compose_brief(project, now=1_800_000_000.0)
    assert "ТЫ АУДИТОР, А НЕ ИСПОЛНИТЕЛЬ" in text
    assert "driver" in text and "reviewer" in text
    assert "runs_red" in text
    assert "tests упали" not in text  # текст причины, а не выдумка
    assert "тесты упали" in text
    assert "docs/reports/audit-" in text


def test_ensure_card_orders_auditor_and_writes_brief(project: Path, monkeypatch) -> None:
    """Карточка: профиль аудитора, ключ на сутки, бриф лежит в state (T3)."""
    seen: list[list[str]] = []

    def fake_hermes(*args, **kwargs):
        seen.append(list(args))
        return SimpleNamespace(returncode=0, stdout='{"id": "t_abc123"}', stderr="")

    monkeypatch.setattr(audit.proj, "run_hermes", fake_hermes)
    result = audit.ensure_card(project, now=1_800_000_000.0)
    assert result["ok"] is True and result["card"] == "t_abc123"
    assert result["profile"] == "auditor-profile"
    brief = Path(result["brief"])
    assert brief.is_file() and "ВНЕШНИЙ РАЗБОР" in brief.read_text(encoding="utf-8")
    argv = seen[0]
    assert argv[:4] == ["kanban", "--board", "auditboard", "create"]
    assert "--assignee" in argv and argv[argv.index("--assignee") + 1] == "auditor-profile"
    assert "--idempotency-key" in argv
    key = argv[argv.index("--idempotency-key") + 1]
    assert key.startswith("audit:") and key.endswith(result["date"])
    assert "--skill" in argv and argv[argv.index("--skill") + 1] == "pipeline-auditor"
    assert "--body-file" in argv


def test_ensure_card_reports_board_failure(project: Path, monkeypatch) -> None:
    """Отказ борды — `ok: false` с текстом, а не исключение (T4)."""
    def fake_hermes(*args, **kwargs):
        return SimpleNamespace(returncode=2, stdout="", stderr="board locked")

    monkeypatch.setattr(audit.proj, "run_hermes", fake_hermes)
    result = audit.ensure_card(project, now=1_800_000_000.0)
    assert result["ok"] is False
    assert "board locked" in result["error"]
