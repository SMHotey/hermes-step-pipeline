# -*- coding: utf-8 -*-
"""Экран «Шаг» и `git show` в отдельном модуле `step_view.py` (план 27 S4).

Четыре случая договора шага:
T1 — `step_detail` из `step_view` отдаёт прежний контракт полей и равен `snapshot.step_detail`;
T2 — `_git_show` кэшируется по `(root, sha, limit)`, наружу — `deepcopy`, невалидный sha и
ошибка git не кэшируются;
T3 — поверхность `snapshot` не сузилась: перенесённые имена — те же объекты `step_view`;
T4 — `snapshot.clear_cache()` сбрасывает кэш `git show` (повторные вызовы git).

Стенд — `install_project` из `tests/helpers.py`; кэш `git show` — на кэше процесса, поэтому
каждый тест начинается и заканчивается `snapshot.clear_cache()`.
"""
from __future__ import annotations

import subprocess

import pytest

import helpers
import project
import snapshot
from step_pipeline import step_view

EXPECTED_KEYS = {
    "ok", "plan", "step", "title", "contract", "prompt", "review", "runs", "commit", "cards",
    "progress", "plan_review", "plan_findings", "times", "stages", "roles", "step_roles",
    "hold", "limit",
}

MOVED_FUNCS = (
    "_ro", "cards", "journal_tail", "_ts", "_card_times", "_fmt_ts", "_prompt_file", "_relative",
    "_headings", "_section_end", "_duration", "_fmt_ms", "_metric_int", "_metrics_by_card",
    "_metrics_summary", "_metrics_text", "_plan_state", "_plan_stop", "_plan_file_of",
    "_lines_word", "_clip", "_clip_chars", "comments", "comments_total", "_closed_steps",
    "_progress_settings", "_bullets", "_contract", "_finding_class", "_findings_section",
    "_finding_item", "_review", "_plan_findings", "_git_show", "_stage_title", "_stage_of",
    "_role_of", "_card_start", "_current_run", "_step_times", "_stages", "_role_rows",
    "_step_roles", "_plan_roles", "_card_runs", "_attempts", "step_detail", "_step_runs",
)
MOVED_CONSTS = (
    "CARD_COLUMNS", "METRICS_FILE", "_HEADING_RE", "_DEFAULT_STEP_ID", "STEP_LINES",
    "CARD_TEXT_LIMIT", "FINDING_TEXT_LIMIT", "_VERDICT_RE", "_COMMIT_RE", "_SHA_RE",
    "_BULLET_RE", "_LABEL_RE", "_TICK_RE", "_FINDING_NUMBER_RE", "_FINDING_ROLE_RE",
    "_FINDING_BOLD_RE", "_FINDING_CLASS_RE", "_NO_FINDINGS_RE", "_STEP_FINDINGS_TITLE",
    "_CLOSED_FINDINGS_RE", "HEARTBEAT_STALE", "ROLE_LABELS", "ROLE_ORDER", "STAGE_TITLES",
    "STAGE_TITLES_NUMBERED", "RUN_LABELS", "RUN_BAD", "_GIT_SHOW_CACHE",
    "GIT_SHOW_CACHE_LIMIT",
)


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэш `git show` — состояние процесса: между тестами его обнуляем."""
    snapshot.clear_cache()
    yield
    snapshot.clear_cache()


def test_step_detail_same_contract_fields(tmp_path):
    """T1: `step_view.step_detail` и `snapshot.step_detail` равны, ключи — прежние 19."""
    root = helpers.install_project(tmp_path / "step-view-project")
    from_view = step_view.step_detail(root, "1", "S1")
    from_snapshot = snapshot.step_detail(root, "1", "S1")
    assert from_view == from_snapshot
    assert set(from_view) == EXPECTED_KEYS
    assert {"found", "title", "files", "gates", "what", "done"} <= set(from_view["contract"])


def test_git_show_cached_by_sha(tmp_path, monkeypatch):
    """T2: кэш по `(root, sha, limit)`, `deepcopy` наружу, невалидный sha и ошибка git не кэшируются."""
    root = helpers.install_project(tmp_path / "step-view-project")
    runs: list = []

    def fake_run(cmd, *args, **kwargs):
        runs.append(list(cmd))
        out = "--stat fake" if "--stat" in cmd else "+diff"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(project, "run", fake_run)
    first = step_view._git_show(root, "abc1234", 20)
    assert first["available"] is True
    assert len(runs) == 2
    second = step_view._git_show(root, "abc1234", 20)
    assert second == first
    assert second["diff"] is not first["diff"]
    assert len(runs) == 2
    step_view._git_show(root, "abc1234", 21)
    assert len(runs) == 4
    snapshot.clear_cache()
    step_view._git_show(root, "abc1234", 20)
    assert len(runs) == 6
    bad = step_view._git_show(root, "не-sha", 20)
    assert bad["available"] is False
    assert len(runs) == 6

    def failing_run(cmd, *args, **kwargs):
        runs.append(list(cmd))
        return subprocess.CompletedProcess(cmd, 1, "", "fatal: bad object")

    monkeypatch.setattr(project, "run", failing_run)
    err1 = step_view._git_show(root, "def5678", 20)
    assert err1["available"] is False
    assert err1["error"]
    assert len(runs) == 8
    err2 = step_view._git_show(root, "def5678", 20)
    assert err2 == err1
    assert len(runs) == 10


def test_snapshot_surface_not_narrowed():
    """T3: все перенесённые имена остаются доступны как `snapshot.имя` — те же объекты."""
    assert snapshot.step_detail is step_view.step_detail
    assert snapshot._git_show is step_view._git_show
    for name in MOVED_FUNCS + MOVED_CONSTS:
        assert hasattr(snapshot, name), name
        assert getattr(snapshot, name) is getattr(step_view, name), name


def test_clear_cache_resets_git_show_cache(tmp_path, monkeypatch):
    """T4: `snapshot.clear_cache()` сбрасывает кэш `git show` — следующий вызов снова зовёт git."""
    root = helpers.install_project(tmp_path / "step-view-project")
    runs: list = []

    def fake_run(cmd, *args, **kwargs):
        runs.append(list(cmd))
        out = "--stat fake" if "--stat" in cmd else "+diff"
        return subprocess.CompletedProcess(cmd, 0, out, "")

    monkeypatch.setattr(project, "run", fake_run)
    step_view._git_show(root, "abc1234", 20)
    assert len(runs) == 2
    assert step_view._GIT_SHOW_CACHE
    snapshot.clear_cache()
    assert not step_view._GIT_SHOW_CACHE
    step_view._git_show(root, "abc1234", 20)
    assert len(runs) == 4
