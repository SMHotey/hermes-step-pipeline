# -*- coding: utf-8 -*-
"""Хвост объёма в строке журнала шага (план 22, шаг S3).

Строка журнала при закрытии несёт фактический объём: `объём: N файлов (вне постановки: k)`,
где `k` — файлы коммита строго вне пункта «Файл:» шага (белый список D7 не действует).
Случаи: только объявленные файлы, один посторонний, пять, семь (предел имён и остаток),
три подслучая «объём: неизвестен» с закрытием шага и строка карточки ревью.
"""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import config as config_mod
import gate
from engine_kit import make_project

DECLARED = ["app/models/invoice.py", "tests/test_invoice.py"]
REPORT_REL = "docs/reviews/1-S1.md"

STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": list(DECLARED), "gates": [], "dod": "d", "read": [], "notes": ""}


def git(root: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    """Проект-приёмник плюс настоящий git с начальным коммитом двух объявленных файлов."""
    root = make_project(tmp_path / "proj", git={"commit": True, "push": False})
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    for rel in DECLARED:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {rel}\n", encoding="utf-8")
    git(root, "add", "--", *DECLARED)
    git(root, "commit", "-m", "init")
    return root


def commit_paths(root: Path, paths: list[str]) -> str:
    """Коммит ровно перечисленных путей (не `git add -A`): файлов — сколько названо."""
    for rel in paths:
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"# {rel} 2\n", encoding="utf-8")
    git(root, "add", "--", *paths)
    git(root, "commit", "-m", "шаг S1")
    return git(root, "rev-parse", "HEAD")


def paths(root: Path) -> gate.Paths:
    return gate.resolve_paths(config_mod.load(root), "1")


def tail_of(root: Path, sha: str, step: dict | None = None) -> str:
    return gate.journal_scope_tail(paths(root), dict(step or STEP), sha)


def test_tail_only_declared(tmp_path: Path):
    """Коммит из объявленных файлов: объём есть, вне постановки — ноль."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, list(DECLARED))
    assert tail_of(root, sha) == "объём: 2 файлов (вне постановки: 0)"


def test_tail_one_foreign(tmp_path: Path):
    """Один посторонний файл назван по имени, счёт — по числу файлов коммита."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, DECLARED + ["app/extra.py"])
    assert tail_of(root, sha) == "объём: 3 файлов (вне постановки: 1: app/extra.py)"


def test_tail_five_foreign(tmp_path: Path):
    """Пять посторонних — все пять имён, слова «ещё» нет: остатка при пределе не бывает."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, DECLARED + [f"app/{chr(ord('a') + i)}.py" for i in range(5)])
    tail = tail_of(root, sha)
    assert tail == ("объём: 7 файлов (вне постановки: 5: app/a.py, app/b.py, "
                    "app/c.py, app/d.py, app/e.py)")
    assert "ещё" not in tail


def test_tail_seven_foreign(tmp_path: Path):
    """Семь посторонних — первые пять имён и остаток числом."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, DECLARED + [f"app/{chr(ord('a') + i)}.py" for i in range(7)])
    assert tail_of(root, sha) == ("объём: 9 файлов (вне постановки: 7: app/a.py, "
                                  "app/b.py, app/c.py, app/d.py, app/e.py, ещё 2)")


@pytest.mark.parametrize("sha, declared", [
    ("a" * 40, DECLARED),   # коммит нечитаем
    ("", DECLARED),         # sha нет
    ("HEAD", []),           # у шага нет объявленных файлов — сверять не с чем
], ids=["unreadable", "empty-sha", "no-declared"])
def test_tail_unknown_and_close_still_works(tmp_path: Path, sha: str, declared: list[str]):
    """Три случая «объём: неизвестен»: строка законная, шаг закрывается, падения нет."""
    root = make_repo(tmp_path)
    step = dict(STEP, files=list(declared))
    tail = tail_of(root, sha, step)
    assert tail == "объём: неизвестен"
    p = paths(root)
    evidence = f"ревью reviewer — APPROVE (docs/reviews/1-S1.md, коммит abc1234); {tail}"
    assert gate.append_journal_row(p, "S1", "Таблица счетов", "abc1234", evidence) is True
    assert gate.journal_closed(p, "S1") is True


def test_review_card_scope_line(project: Path):
    """Карточка ревью называет объём и F01 одной строкой: по объёму находку не заводят."""
    p = paths(project)
    body = gate.review_card_body(p, dict(STEP), 1, REPORT_REL, None)
    lines = [ln for ln in body.splitlines() if "вне постановки" in ln and "F01" in ln]
    assert len(lines) == 1, f"строк про объём и F01: {len(lines)}"
