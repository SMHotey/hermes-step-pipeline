# -*- coding: utf-8 -*-
"""Частичный рендер секций панели (план 26 S1): сторож держит контракт кадра.

Кадр SSE не перезаписывает секцию, чей HTML не изменился, несколько кадров схлопываются
в один `requestAnimationFrame`, скрытая вкладка копит данные и рисует один раз при
возврате, при записи сохраняются фокус, выделение, скролл и открытые `<details>`, а клики
в перерисовываемых списках идут через делегирование по `data-action`. Проверки статические
по тексту страницы: JS-движка в проекте нет и не появляется.
"""
from __future__ import annotations

from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
PAGE = PLUGIN / "step_pipeline" / "ui" / "index.html"

SECTIONS = (
    "plans", "steps", "flow-summary", "flow", "cards", "journal", "ov-bars",
    "roles-rows", "cy-grid", "au-grid", "load-grid", "health-grid", "rollout-rows",
    "events-rows", "step-cards", "step-questions",
)


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def block(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


def test_section_hash_skips_unchanged_section():
    """T1: хэш секции сравнен до записи innerHTML, шестнадцать секций идут через paintSection."""
    html = page()
    for needle in ("function sectionHash(", "function paintSection(", "const sectionHashes"):
        assert needle in html, needle
    paint = block(html, "function paintSection(", "function saveSectionState(")
    assert "sectionHash(" in paint
    assert paint.index("sectionHashes[id]") < paint.index("innerHTML =")
    for name in ("render(", "renderOverview(", "renderRoles(", "renderCycle(",
                 "renderAutonomy(", "renderLoad(", "renderHealth(", "renderRollout(",
                 "drawEvents(", "renderStepQuestions("):
        body = block(html, f"function {name}", "\n}\n")
        assert ".innerHTML =" not in body, name
    step = block(html, "function renderStep(", "\n}\n")
    assert '$("step-cards").innerHTML' not in step
    for section in SECTIONS:
        assert f'paintSection("{section}"' in html, section


def test_render_frame_coalesced_by_request_animation_frame():
    """T2: кадр пишется одним rAF-колбэком, оба входа кадра идут через scheduleRender."""
    html = page()
    sched = block(html, "function scheduleRender(", "function flushPendingRender(")
    assert "requestAnimationFrame(" in sched
    assert "frameQueued" in sched
    assert "if (document.hidden || frameQueued) return;" in sched
    start = block(html, "function startEvents(", "// ── правка конфигурации")
    assert "scheduleRender(data)" in start
    assert "render(data)" not in start
    refr = block(html, "async function refresh(", "// ── уведомления")
    assert "scheduleRender(data)" in refr
    assert "render(data)" not in refr


def test_hidden_tab_defers_render_until_visible():
    """T3: скрытая вкладка не рендерит, при возврате рисует отложенный кадр до startEvents."""
    html = page()
    sched = block(html, "function scheduleRender(", "function flushPendingRender(")
    assert "document.hidden" in sched
    flush = block(html, "function flushPendingRender(", "const ACTION_HANDLERS")
    assert "pendingData" in flush
    assert "render(" in flush
    vis = block(html, 'addEventListener("visibilitychange"', "</script>")
    assert "flushPendingRender()" in vis
    assert "document.hidden" in vis
    assert vis.index("flushPendingRender()") < vis.index("startEvents()")


def test_open_details_focus_and_scroll_restored_on_write():
    """T4: перед записью состояние секции сохраняется, после записи — восстанавливается.

    Держит и согласие форматов: ключ открытого `<details>` и скролла строится одним
    помощником `stateKey` (`"#id"` / `[data-key="…"]`), поиск при восстановлении идёт
    тем же помощником `nodeByStateKey`, а значения атрибутов в селекторе фокуса экранируются.
    """
    html = page()
    paint = block(html, "function paintSection(", "function saveSectionState(")
    assert paint.index("saveSectionState(") < paint.index("innerHTML =")
    assert paint.index("innerHTML =") < paint.index("restoreSectionState(")
    save = block(html, "function saveSectionState(", "function restoreSectionState(")
    for needle in ("document.activeElement", "details", "dataset.key", "scrollTop",
                   "window.scrollX", "stateKey("):
        assert needle in save, needle
    save_fn = block(html, "function saveSectionState(", "// Ключ узла для сохранения состояния")
    details_part = save_fn[save_fn.index('querySelectorAll("details")'):]
    assert "stateKey(el)" in details_part
    assert "dataset.key" not in details_part
    assert "el.id" not in details_part
    scroll_part = save_fn[:save_fn.index('querySelectorAll("details")')]
    assert "stateKey(el)" in scroll_part
    key_helper = block(html, "function stateKey(", "function nodeByStateKey(")
    assert '"#" + el.id' in key_helper
    assert '`[data-key="${key}"]`' in key_helper
    find_helper = block(html, "function nodeByStateKey(", "function restoreSectionState(")
    assert "stateKey(el) === key" in find_helper
    restore = block(html, "function restoreSectionState(", "function cssAttrValue(")
    for needle in ("focus(", "scrollTop", "open = true", "nodeByStateKey(root, key)"):
        assert needle in restore, needle
    assert "key.match(" not in restore
    assert 'querySelector(`[data-key="' not in restore
    focus = block(html, "function cssAttrValue(", "let pendingData = null;")
    assert '.replace(/"' in focus
    assert "cssAttrValue(value)" in focus
    step = block(html, "function renderStep(", "\n}\n")
    assert 'data-key="comments-' in step
    assert 'data-key="attempts-' in step


def test_events_rows_use_data_action_not_onclick():
    """T5: лента, планы, роли, шаг и проекты делегируют по data-action, перевешиваний нет."""
    html = page()
    draw = block(html, "function drawEvents(", "function renderEvents(")
    for needle in ('data-action="event-open"', 'data-action="event-goto"',
                   'data-action="event-file"'):
        assert needle in draw, needle
    assert "onclick" not in draw
    assert "function bindActionDelegation(" in html
    assert 'closest("[data-action]")' in html
    assert "ACTION_HANDLERS" in html
    assert "bindActionDelegation();" in html
    assert "function bindApprove" not in html
    render = block(html, "function render(data)", "\n}\n")
    assert "row.onclick" not in render
    assert "bindApprove(" not in render
    roles = block(html, "function renderRoles(", "function copyTrustCommand(")
    assert 'data-action="copy-trust"' in roles
    assert 'onclick="copyTrustCommand' not in roles
    step = block(html, "function renderStep(", "\n}\n")
    assert "link.onclick" not in step
    projects = block(html, "function renderProjects(", "function filterPlansTab(")
    assert "tr.onclick" not in projects
    assert "button.onclick" not in projects
    closed = block(html, "function renderClosedPlans(", "function withProject(")
    assert "bindPlanActionsFor(" not in closed
