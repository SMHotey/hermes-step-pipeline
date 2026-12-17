# -*- coding: utf-8 -*-
"""`gate.py --snapshot --json`: один запуск движка на снимок (план 27, шаг S2).

Проверяется контракт режима: шесть ключей верхнего уровня, совпадение с прежними
вызовами (`--plans`, `--status`, `next_step.py`, `--pause`), выбор плана, одна сборка
контекста на батч, пустой проект, ошибка несуществующего `--plan`, человеческий
текст без `--json` и чтение `plan_mode.json` движком.
"""
from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path

import pytest

import gate
import next_step
from engine_kit import PLAN, make_project, write_approval


def moment() -> float:
    """Замороженный момент: часы `gate._now` не должны влиять на сравнение."""
    return time.mktime(datetime(2026, 12, 15, 12, 0).timetuple())


@pytest.fixture()
def stand(tmp_path: Path, hermes_stub: Path, monkeypatch):
    """Стенд с одним открытым планом; `PIPELINE_REPO` и часы зафиксированы."""
    root = make_project(tmp_path / "snap", require_prompt=False)
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    monkeypatch.setattr(gate, "_now", moment)
    return root


def run_json(capsys, argv: list[str]) -> tuple[int, object]:
    """Вызвать `gate.main` и разобрать stdout как JSON."""
    code = gate.main(argv)
    out = capsys.readouterr().out
    return code, json.loads(out)


def next_json(capsys, argv: list[str]) -> object:
    code = next_step.main(argv)
    assert code == 0
    return json.loads(capsys.readouterr().out)


def count_build_ctx(monkeypatch) -> dict:
    """Обёртка-счётчик над `gate.build_ctx`: сколько раз собирался контекст."""
    calls = {"n": 0}
    real = gate.build_ctx

    def counting(p):
        calls["n"] += 1
        return real(p)

    monkeypatch.setattr(gate, "build_ctx", counting)
    return calls


def test_t1_snapshot_matches_old_calls(stand: Path, capsys, monkeypatch):
    """T1: `--snapshot --json` даёт те же данные, что прежние вызовы, и одну сборку ctx."""
    calls = count_build_ctx(monkeypatch)

    code = gate.main(["--snapshot", "--json"])
    snap = json.loads(capsys.readouterr().out)
    assert code == 0
    assert calls["n"] == 1
    assert set(snap) == {"ok", "plans", "status", "next", "pause", "plan_mode"}
    assert snap["ok"] is True

    code, plans = run_json(capsys, ["--plans", "--json"])
    assert code == 0
    assert snap["plans"] == plans

    code, cli_status = run_json(capsys, ["--status", "--plan", "1", "--json"])
    assert code == 0
    assert "pending_commit" not in snap["status"]
    cli_status.pop("pending_commit")
    snap["status"]["metrics"].pop("generated_at")
    cli_status["metrics"].pop("generated_at")
    assert snap["status"] == cli_status

    nxt = next_json(capsys, ["--plan", "1", "--json"])
    nxt.pop("date")
    snap["next"].pop("date")
    assert snap["next"] == nxt

    code, pause = run_json(capsys, ["--pause", "--json"])
    assert code == 0
    assert snap["pause"] == pause

    assert snap["plan_mode"] == {"plan_mode": True, "changed_at": ""}

    mode_path = stand / ".pipeline" / "state" / "plan_mode.json"
    mode_path.write_text(json.dumps({"plan_mode": False, "changed_at": "2026-12-15T10:00:00"}),
                         encoding="utf-8")
    code, snap = run_json(capsys, ["--snapshot", "--json"])
    assert code == 0
    assert snap["plan_mode"] == {"plan_mode": False, "changed_at": "2026-12-15T10:00:00"}


def test_t2_snapshot_plan_and_default_choice(tmp_path: Path, hermes_stub: Path,
                                            monkeypatch, capsys):
    """T2: `--snapshot --plan N` и выбор плана без `--plan` по правилу панели."""
    root = make_project(tmp_path / "two", require_prompt=False)
    plans_dir = root / "docs" / "plans"
    (plans_dir / "2-demo.md").write_text(PLAN, encoding="utf-8")
    write_approval(root, plans_dir / "2-demo.md")
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    monkeypatch.setattr(gate, "_now", moment)

    calls = count_build_ctx(monkeypatch)
    code = gate.main(["--snapshot", "--plan", "2", "--json"])
    snap = json.loads(capsys.readouterr().out)
    assert code == 0
    assert calls["n"] == 2
    assert snap["status"]["plan_id"] == "2"
    assert snap["next"]["plan_id"] == "2"
    assert {str(row["id"]) for row in snap["plans"]} == {"1", "2"}
    assert "План 2" in snap["status"]["status"]

    code, cli_status = run_json(capsys, ["--status", "--plan", "2", "--json"])
    assert code == 0
    cli_status.pop("pending_commit")
    snap["status"]["metrics"].pop("generated_at")
    cli_status["metrics"].pop("generated_at")
    assert snap["status"] == cli_status

    # План 1 закрыт, план 2 открыт: без --plan выбирается план 2, а не наименьший номер.
    closed = PLAN.replace("| открыт |", "| ЗАКРЫТ |")
    (plans_dir / "1-demo.md").write_text(closed, encoding="utf-8")
    write_approval(root, plans_dir / "1-demo.md")
    calls["n"] = 0

    code = gate.main(["--snapshot", "--json"])
    snap = json.loads(capsys.readouterr().out)
    assert code == 0
    assert calls["n"] == 1
    assert snap["status"]["plan_id"] == "2"

    code, cli_status = run_json(capsys, ["--status", "--plan", "2", "--json"])
    assert code == 0
    cli_status.pop("pending_commit")
    snap["status"]["metrics"].pop("generated_at")
    cli_status["metrics"].pop("generated_at")
    assert snap["status"] == cli_status
    assert snap["status"] != json.loads(
        json.dumps(run_json(capsys, ["--status", "--plan", "1", "--json"])[1]))


def test_t3_empty_project(tmp_path: Path, hermes_stub: Path, monkeypatch, capsys):
    """T3: пустой проект — код 0 и null вместо статуса; `--plan 1` — код 2 и stderr."""
    root = make_project(tmp_path / "empty", require_prompt=False)
    for path in (root / "docs" / "plans").glob("*.md"):
        path.unlink()
    monkeypatch.setenv("PIPELINE_REPO", str(root))
    monkeypatch.setattr(gate, "_now", moment)

    state_dir = root / ".pipeline" / "state"
    before = sorted(p.name for p in state_dir.glob("*")) if state_dir.exists() else []

    code = gate.main(["--snapshot", "--json"])
    captured = capsys.readouterr()
    assert code == 0
    snap = json.loads(captured.out)
    assert set(snap) == {"ok", "plans", "status", "next", "pause", "plan_mode"}
    assert snap["plans"] == []
    assert snap["status"] is None
    assert snap["next"] is None
    assert "reason" in snap["pause"]
    assert snap["plan_mode"]["plan_mode"] is True

    code = gate.main(["--snapshot", "--plan", "1", "--json"])
    captured = capsys.readouterr()
    assert code == 2
    assert captured.err.strip()
    assert captured.out.strip() == ""

    assert not (state_dir / "tick.lock").exists()
    after = sorted(p.name for p in state_dir.glob("*")) if state_dir.exists() else []
    assert after == before


def test_t4_without_json_prints_text(stand: Path, capsys):
    """T4: без `--json` печатается человеческий текст: план, шаг и причина паузы."""
    code = gate.main(["--pause", "--json"])
    pause = json.loads(capsys.readouterr().out)
    assert code == 0

    code = gate.main(["--snapshot"])
    out = capsys.readouterr().out
    assert code == 0
    with pytest.raises(json.JSONDecodeError):
        json.loads(out)
    assert "1" in out
    assert "S1" in out
    assert pause["reason"] in out
