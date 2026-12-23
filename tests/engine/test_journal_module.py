# -*- coding: utf-8 -*-
"""Журнал плана и git-хелперы шага в отдельном модуле `engine/journal.py` (план 27 S4).

Четыре случая договора шага:
T1 — `journal` импортируется без `gate` (самостоятельный модуль движка);
T2 — `append_journal_row` пишет ту же строку журнала, что и прежняя `gate`;
T3 — повторное закрытие шага — no-op, файл плана побайтно не изменился;
T4 — имена `gate.*` — те же объекты, что `journal.*` (реэкспорт не сузил поверхность).
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

import config as config_mod
import gate
import journal
from engine_kit import ENGINE, make_project

DECLARED = ["app/models/invoice.py", "tests/test_invoice.py"]
STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": list(DECLARED), "gates": [], "dod": "d", "read": [], "notes": ""}

MOVED_NAMES = (
    "_journal_rows", "journal_closed", "journal_closed_with_remarks", "append_journal_row",
    "_git_ignored", "commit_and_push", "head_commit", "commit_files", "_declared_covers",
    "journal_scope_tail", "REMARKS_EVIDENCE", "JOURNAL_SCOPE_NAMES",
)


def git(root: Path, *args: str) -> str:
    res = subprocess.run(["git", *args], cwd=str(root), capture_output=True, text=True,
                         encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def make_repo(tmp_path: Path) -> Path:
    """Проект-приёмник плюс настоящий git с начальным коммитом объявленных файлов."""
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


def test_journal_imports_without_gate(tmp_path: Path):
    """T1: подпроцесс импортирует `journal` без загрузки `gate`."""
    script = (
        "import sys\n"
        f"sys.path.insert(0, {str(ENGINE)!r})\n"
        "import journal\n"
        "assert 'journal' in sys.modules\n"
        "print('gate' if 'gate' in sys.modules else 'clean')\n"
        "sys.exit(1 if 'gate' in sys.modules else 0)\n"
    )
    res = subprocess.run([sys.executable, "-c", script], cwd=str(tmp_path),
                         capture_output=True, text=True, encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stdout + res.stderr
    assert res.stdout.strip() == "clean"


def test_append_journal_row_same_line(tmp_path: Path):
    """T2: хвост объёма и строка журнала пишутся прежним форматом."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, list(DECLARED))
    p = paths(root)
    tail = journal.journal_scope_tail(p, dict(STEP), sha)
    assert tail.startswith("объём:")
    evidence = f"ревью APPROVE; {tail}"
    assert journal.append_journal_row(p, "S1", STEP["title"], sha[:7], evidence) is True
    plan_text = Path(p.plan_file).read_text(encoding="utf-8")
    row = next(line for line in plan_text.splitlines() if "| S1 (Таблица счетов) |" in line)
    cells = [c.strip() for c in row.strip().strip("|").split("|")]
    assert re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", cells[0]), cells
    assert cells[1] == "S1 (Таблица счетов)"
    assert cells[2] == sha[:7]
    assert "объём:" in cells[3]
    assert cells[4].startswith("ЗАКРЫТ")


def test_second_close_is_noop(tmp_path: Path):
    """T3: повторное закрытие шага возвращает False и файл плана не меняется."""
    root = make_repo(tmp_path)
    sha = commit_paths(root, list(DECLARED))
    p = paths(root)
    assert journal.append_journal_row(p, "S1", STEP["title"], sha[:7], "ревью APPROVE") is True
    before = Path(p.plan_file).read_bytes()
    assert journal.append_journal_row(p, "S1", STEP["title"], sha[:7], "ревью APPROVE") is False
    assert Path(p.plan_file).read_bytes() == before


def test_gate_names_are_journal_objects(tmp_path: Path):
    """T4: перенесённые имена `gate.*` — те же объекты, что в `journal`, журнал видит закрытие."""
    for name in MOVED_NAMES:
        assert hasattr(gate, name), name
        assert getattr(gate, name) is getattr(journal, name), name
    root = make_repo(tmp_path)
    sha = commit_paths(root, list(DECLARED))
    p = paths(root)
    assert journal.journal_closed(p, "S1") is False
    assert journal.append_journal_row(p, "S1", STEP["title"], sha[:7], "ревью APPROVE") is True
    assert journal.journal_closed(p, "S1") is True
    assert gate.journal_closed(p, "S1") is True
