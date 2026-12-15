# -*- coding: utf-8 -*-
"""`cli.render_status`: слова про git различают «вне репозитория» и «репозиторий без коммитов».

У репозитория без первого коммита `git rev-parse --abbrev-ref HEAD` печатает «HEAD»,
а `git log -1` ничего не даёт — раньше строка врала «не репозиторий», хотя репозиторий
есть и страж вправе делать в нём первые коммиты шагов. Каталог вне git даёт «?».
"""
from __future__ import annotations

from step_pipeline import cli


def _data(git: dict) -> dict:
    return {"project": "demo", "board": "demo", "git": git, "plans": []}


def test_unborn_repo_says_no_commits():
    out = cli.render_status(_data({"branch": "HEAD", "head": "?", "dirty_count": 0}))
    assert "Git: репозиторий без коммитов (HEAD пуст)" in out
    assert "не репозиторий" not in out


def test_outside_git_says_not_a_repo():
    out = cli.render_status(_data({"branch": "?", "head": "?", "dirty_count": 0}))
    assert "Git: не репозиторий (коммиты страж не делает)" in out


def test_repo_with_commits_unchanged():
    out = cli.render_status(_data({"branch": "master", "head": "abc1234 msg",
                                   "dirty_count": 2}))
    assert "Git: master @ abc1234 msg | грязно файлов: 2" in out
