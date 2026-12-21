# -*- coding: utf-8 -*-
"""Адаптивная вёрстка и клавиатура панели (план 26 S3): сторож держит контракт узкого экрана.

Пять статических случаев T1–T5 по тексту `step_pipeline/ui/index.html`: брейкпоинты
1200/900/600, скролл и сворачивание `.tabs`, таблицы-карточки с `data-label`,
touch-target ≥ 44 px и `prefers-reduced-motion`, вкладки с ролями и focus-trap в `<dialog>`.
JS-движка, браузера и сети тест не запускает.
"""
from __future__ import annotations

from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
PAGE = PLUGIN / "step_pipeline" / "ui" / "index.html"


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def block(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


def media(text: str, query: str) -> str:
    """Тело медиа-блока от открывающей до парной закрывающей скобки."""
    begin = text.index(query)
    open_at = text.index("{", begin)
    depth = 0
    for pos in range(open_at, len(text)):
        if text[pos] == "{":
            depth += 1
        elif text[pos] == "}":
            depth -= 1
            if depth == 0:
                return text[open_at:pos + 1]
    raise AssertionError(f"незакрытый блок: {query}")


def test_breakpoints_600_900_1200_present():
    """T1: брейкпоинты 1200/900/600 на месте, 980 заменён, 600 стоит выше 380."""
    html = page()
    for query in ("@media (max-width: 1200px)", "@media (max-width: 900px)",
                  "@media (max-width: 600px)", "@media (max-width: 380px)"):
        assert query in html, query
    assert "@media (max-width: 980px)" not in html
    wide = media(html, "@media (max-width: 1200px)")
    assert "repeat(3" in wide
    mid = media(html, "@media (max-width: 900px)")
    assert ".ov-grid" in mid
    assert "repeat(2" in mid or "1fr 1fr" in mid
    assert ".cols" in mid and "grid-template-columns: 1fr" in mid
    narrow = media(html, "@media (max-width: 600px)")
    assert "grid-template-columns: 1fr" in narrow
    assert html.index("@media (max-width: 600px)") < html.index("@media (max-width: 380px)")


def test_tabs_scroll_and_collapse():
    """T2: .tabs скроллится и сворачивается кнопкой «Разделы» вне role=tablist."""
    html = page()
    for needle in ('id="tabs-nav"', 'id="tabs-toggle"', 'aria-controls="tabs-nav"',
                   'aria-expanded="true"', "Разделы"):
        assert needle in html, needle
    nav = block(html, "<nav", "</nav>")
    assert 'role="tablist"' in nav
    assert 'id="tabs-nav"' in nav
    assert "tabs-toggle" not in nav
    narrow = media(html, "@media (max-width: 600px)")
    assert ".tabs" in narrow
    assert "overflow-x: auto" in narrow
    assert "flex-wrap: nowrap" in narrow
    assert ".tabs.collapsed" in narrow
    assert "display: none" in narrow
    assert "#tabs-toggle" in narrow
    assert "display: inline-block" in narrow
    toggle = block(html, "function toggleTabs(", "\n}\n")
    assert "collapsed" in toggle
    assert "aria-expanded" in toggle
    show = block(html, "function showTab(", "\n}\n")
    assert "tabs-toggle" in show
    assert "scrollIntoView(" in show or "scrollLeft" in show


def test_tables_become_cards_with_data_label():
    """T3: labelTables ставит data-label из шапки, карточки работают на ширине до 600 px."""
    html = page()
    label = block(html, "function labelTables(", "\n}\n")
    assert 'setAttribute("data-label"' in label or "dataset.label" in label
    assert "thead" in label
    assert "tbody" in label
    # Корень-`tbody`/`tr`/сама `table`: подпись доходит до своей таблицы (F1).
    assert 'closest("table")' in label
    assert 'tagName === "TABLE"' in label
    for name in ("paintSection", "renderProjects", "renderRunning", "renderDispatcher",
                 "renderNovice", "renderNotify", "renderTimes", "loadStep"):
        body = block(html, f"function {name}(", "\n}\n")
        assert "labelTables(" in body, name
    render_times = block(html, "function renderTimes(", "\n}\n")
    for table_id in ("step-stages", "step-roles", "plan-roles"):
        assert f'labelTables($("{table_id}"))' in render_times, table_id
    narrow = media(html, "@media (max-width: 600px)")
    assert "thead" in narrow
    assert "display: none" in narrow
    assert "tr" in narrow
    assert "display: block" in narrow
    assert "::before" in narrow
    assert "attr(data-label)" in narrow
    assert "td:first-child" in narrow


def test_touch_targets_and_reduced_motion():
    """T4: touch-target 44 px в блоке 600, reduced-motion снимает анимацию и плавный скролл."""
    html = page()
    narrow = media(html, "@media (max-width: 600px)")
    assert "min-height: 44px" in narrow
    for needle in ("button", "select", "input"):
        assert needle in narrow, needle
    assert "@media (prefers-reduced-motion: reduce)" in html
    motion = media(html, "@media (prefers-reduced-motion: reduce)")
    assert "transition: none" in motion
    assert "animation: none" in motion
    assert "scroll-behavior: auto" in motion
    assert ":focus-visible" in html


def test_header_wraps_and_grid_children_shrink():
    """T6 (0.68.1): шапка переносится на любой ширине, grid-дети сжимаются (D1/D2)."""
    html = page()
    header = block(html, "  header {", "}")
    assert "flex-wrap: wrap" in header
    assert "min-width: 0" in block(html, "  header > * {", "}")
    tabs = block(html, "  .tabs {", "}")
    assert "flex-wrap: wrap" in tabs
    mid = media(html, "@media (max-width: 900px)")
    assert ".cols > *" in mid
    assert "min-width: 0" in mid
    assert "overflow-x: auto" in mid


def test_tabs_keyboard_and_dialog_focus_trap():
    """T5: вкладки с ролями и стрелками, диалог держит фокус и возвращает его открывателю."""
    html = page()
    for needle in ('role="tablist"', 'role="tab"', "aria-selected", 'aria-controls="tab-'):
        assert needle in html, needle
    assert 'tabindex="0"' in html
    assert 'tabindex="-1"' in html
    show = block(html, "function showTab(", "\n}\n")
    assert 'setAttribute("tabindex"' in show
    assert "ArrowRight" in html
    assert "ArrowLeft" in html
    assert "function tabsKeydown(" in html
    trap = block(html, "function trapFocus(", "\n}\n")
    assert "dialog[open]" in trap
    assert "Tab" in trap
    assert "focus(" in trap
    dialog = block(html, "function showDialog(", "\n}\n")
    assert "showModal(" in dialog
    assert "_opener" in dialog
    assert html.count(".showModal()") == 1
    assert "function restoreDialogFocus(" in html or 'addEventListener("close"' in html
    assert "focus(" in html
    for dialog_id in ('id="settings"', 'id="hotkeys-help"', 'id="question-dialog"',
                      'id="observer-dialog"'):
        assert dialog_id in html, dialog_id
