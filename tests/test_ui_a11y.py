# -*- coding: utf-8 -*-
"""Доступность и состояние связи панели (план 26 S2).

Пять случаев контракта шага: бейдж потока и возраст снимка в шапке, live-регионы
тоста и строки статуса, скелетоны с `aria-busy`, ошибки полей с `aria-describedby`
и `aria-invalid`, ключ `last_build_at` в снимке и блок «Задания» с хвостом лога.
Проверки статические по тексту страницы, кроме снимка в T5: JS-движка в проекте нет.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
PAGE = PLUGIN / "step_pipeline" / "ui" / "index.html"

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402,F401  (поднимает алиасы плагина)
import snapshot  # noqa: E402

PLAN_TEXT = """# 7. Настоящий план проекта

## Шаги

### S1. Первый шаг (1 дн)

- Файл: `app/a.py`
- Тесты/гейты: `pytest tests/test_a.py -q` → 2 passed
- Готово = файл `app/a.py` есть

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 01.11.2026 | S1 (Первый шаг) | abc1234 | ревью APPROVE | ЗАКРЫТ |
"""


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def block(text: str, start: str, end: str = "\n}\n") -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


def tag(html: str, attr: str) -> str:
    """Открывающий тег, в котором встречается атрибут (до первого `>` после него)."""
    at = html.index(attr)
    begin = html.rfind("<", 0, at)
    return html[begin:html.index(">", at) + 1]


def test_connection_badge_and_fresh_age():
    """T1: бейдж состояния потока и возраст снимка в шапке, возраст тикает."""
    html = page()
    assert 'id="conn"' in html
    assert 'id="fresh"' in html
    for label in ("онлайн", "переподключение", "нет связи"):
        assert label in html, label
    for needle in ("onopen", "onerror", "last_build_at", "обновлено", "сек назад"):
        assert needle in html, needle
    conn = tag(html, 'id="conn"')
    assert "role=" in conn and "aria-live=" in conn
    times = block(html, "function tickTimes(")
    assert "tickFresh(" in times


def test_live_regions_for_toast_and_status():
    """T2: live-регионы тоста и строки статуса, тост 8 с и кнопка закрытия."""
    html = page()
    assert 'role="status"' in html
    assert 'aria-live="polite"' in html
    assert 'role="alert"' in html
    toast_tag = tag(html, 'id="toast"')
    assert "aria-live=" in toast_tag
    assert 'role="status"' in toast_tag
    toast_body = block(html, "function toast(")
    assert "8000" in toast_body
    assert "toast-close" in toast_body or "toast-text" in toast_body
    assert 'setAttribute("role"' in toast_body
    status_body = block(html, "function planStatus(")
    assert 'setAttribute("role"' in status_body
    assert 'setAttribute("aria-live"' in status_body
    status_tag = tag(html, 'id="plans-status"')
    assert 'role="status"' in status_tag
    assert 'aria-live="polite"' in status_tag
    assert 'class="clip"' in status_tag


def test_skeletons_and_aria_busy():
    """T3: скелетоны и aria-busy на трёх контейнерах, снимается первым рендером."""
    html = page()
    for anchor in ('id="overview"', 'id="plans-rows"', 'id="events-rows"'):
        assert 'aria-busy="true"' in tag(html, anchor), anchor
    assert "skeleton" in html
    assert "function markLoaded(" in html
    assert 'setAttribute("aria-busy", "false")' in html
    assert 'markLoaded("overview")' in block(html, "function render(data)")
    assert 'markLoaded("plans-rows")' in block(html, "function renderPlansTab(")
    assert 'markLoaded("events-rows")' in block(html, "function drawEvents(")


def test_field_errors_have_aria_attributes():
    """T4: ошибки полей у поля (err-поле, aria-describedby, aria-invalid) и вызовы."""
    html = page()
    for name in ("board", "step", "pause_from_1", "answer_timeout", "path_plans",
                 "setup-token", "tg-chat"):
        assert f'aria-describedby="err-{name}"' in html, name
    assert 'id="err-' in html
    assert 'role="alert"' in html
    assert html.count('id="err-') > 20
    assert 'setAttribute("aria-invalid"' in html
    assert 'removeAttribute("aria-invalid"' in html
    for fn in ("fieldForError(", "showFieldErrors(", "clearFieldErrors("):
        assert f"function {fn}" in html, fn
    check = block(html, '$("config-check").onclick', '$("save-config").onclick')
    save = block(html, '$("save-config").onclick', '$("config-revert").onclick')
    revert = block(html, '$("config-revert").onclick', '$("save-tg").onclick')
    setup = block(html, "async function runSetupStep(", "// D7")
    save_tg = block(html, '$("save-tg").onclick', '$("test-tg").onclick')
    test_tg = block(html, '$("test-tg").onclick', '$("notify-master")')
    for name, body in (("config-check", check), ("save-config", save),
                       ("config-revert", revert), ("runSetupStep", setup),
                       ("save-tg", save_tg), ("test-tg", test_tg)):
        assert "showFieldErrors(" in body, name
    config_error = block(html, "function configError(")
    assert "config-error" in config_error
    # F1 ревью: поле ошибки ищется в своей области, а не глобальным $(name):
    # name="board" совпадает с id="board" бейджа борды в шапке.
    show = block(html, "function showFieldErrors(")
    assert "$(name)" not in show
    assert "fieldNode(name, scope)" in show
    scopes_at = html.index("const FIELD_ERROR_SCOPES =")
    scopes = html[scopes_at:html.index("};", scopes_at)]
    for root in ('config: "form-config"', 'setup: "tab-setup"', 'tg: "settings"'):
        assert root in scopes, root
    node = block(html, "function fieldNode(")
    assert "root.querySelector('[name=\"' + name + '\"]')" in node
    header_board = tag(html, 'id="board"')
    assert "aria-invalid" not in header_board
    assert "aria-describedby" not in header_board
    start = html.index('id="form-config"')
    form = html[start:html.index("</form>", start)]
    assert '<input type="text" name="board" aria-describedby="err-board">' in form


def test_snapshot_last_build_at_and_jobs_block(tmp_path: Path):
    """T5: снимок отдаёт last_build_at, страница рисует блок «Задания» с логом."""
    plans = tmp_path / "docs" / "plans"
    plans.mkdir(parents=True)
    (plans / "7-real.md").write_text(PLAN_TEXT, encoding="utf-8")
    snapshot.clear_cache()
    data = snapshot.snapshot(tmp_path, preview=True, max_age=0)
    assert "last_build_at" in data
    assert isinstance(data["last_build_at"], int)
    assert abs(time.time() - data["last_build_at"]) <= 120
    html = page()
    assert "data.jobs" in html
    assert "function renderJobs(" in html
    assert "progress" in html
    assert ".slice(-20)" in html
    assert "job-log" in html
    assert "renderJobs(data)" in block(html, "function render(data)")
