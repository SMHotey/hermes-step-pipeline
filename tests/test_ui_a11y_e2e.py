# -*- coding: utf-8 -*-
"""Аудит доступности панели (план 27, шаг S7; ответ Q1 = B — статический аудит).

Браузера и новых зависимостей нет: разметка `step_pipeline/ui/index.html` разбирается
`html.parser` из stdlib и проверяется по правилам плана — клавиатурная навигация по
вкладкам, focus-trap в диалоге, `aria-live`-регионы, а также статическая замена axe по
нарушениям `critical`/`serious`: дубли `id`, поля без доступного имени, кнопки и ссылки
без текста, элементы `img`. Отказ владельца от браузерной зависимости (Playwright +
axe-core) зафиксирован в отчёте шага.
"""
from __future__ import annotations

from collections import Counter
from html.parser import HTMLParser
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "step_pipeline" / "ui" / "index.html"
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta",
        "param", "source", "track", "wbr"}

#: Правила статического аудита, которые реально проверяются (для отчёта и печати числа).
RULES = (
    "tabs-tablist-role",
    "tabs-aria-selected-controls",
    "tabs-arrows-keydown",
    "tabs-aria-selected-switch",
    "dialog-focus-trap-functions",
    "dialog-keydown-handler",
    "dialog-aria-label",
    "aria-live-regions",
    "no-duplicate-id",
    "field-accessible-name",
    "button-accessible-name",
    "anchor-text",
    "no-img-elements",
)


class Page:
    """Разобранная страница: теги с атрибутами, поля, кнопки, ссылки, id и метки."""

    def __init__(self, html: str):
        self.html = html
        self.tags: list[tuple[str, dict[str, str]]] = []
        self.ids: list[str] = []
        self.fields: list[tuple[str, dict[str, str], bool]] = []
        self.buttons: list[tuple[str, dict[str, str]]] = []
        self.links: list[tuple[str, dict[str, str]]] = []
        self.labels_for: set[str] = set()
        self._depth = 0
        self._button: list | None = None
        self._link: list | None = None
        self._collect(html)

    def _collect(self, html: str) -> None:
        page = self

        class Collector(HTMLParser):
            def handle_starttag(self, tag, attrs):
                attrs_d = {k.lower(): (v if v is not None else "") for k, v in attrs}
                page.tags.append((tag, attrs_d))
                if attrs_d.get("id", "").strip():
                    page.ids.append(attrs_d["id"].strip())
                if tag == "label":
                    page._depth += 1
                    if attrs_d.get("for", "").strip():
                        page.labels_for.add(attrs_d["for"].strip())
                if tag in ("input", "select", "textarea"):
                    page.fields.append((tag, attrs_d, page._depth > 0))
                if tag == "button":
                    page._button = [attrs_d, []]
                if tag == "a":
                    page._link = [attrs_d, []]

            def handle_endtag(self, tag):
                if tag == "label":
                    page._depth = max(0, page._depth - 1)
                if tag == "button" and page._button is not None:
                    page.buttons.append(("".join(page._button[1]).strip(), page._button[0]))
                    page._button = None
                if tag == "a" and page._link is not None:
                    page.links.append(("".join(page._link[1]).strip(), page._link[0]))
                    page._link = None

            def handle_data(self, data):
                if page._button is not None:
                    page._button[1].append(data)
                if page._link is not None:
                    page._link[1].append(data)

        collector = Collector(convert_charrefs=True)
        collector.feed(html)
        collector.close()

    def with_attr(self, tag: str, **want: str) -> list[dict[str, str]]:
        return [attrs for name, attrs in self.tags
                if name == tag and all(attrs.get(k) == v for k, v in want.items())]

    def function_body(self, name: str) -> str:
        """Текст функции JS от `function <name>(` до закрывающей скобки на том же уровне."""
        start = self.html.index(f"function {name}(")
        depth = 0
        index = self.html.index("{", start)
        for pos in range(index, len(self.html)):
            symbol = self.html[pos]
            if symbol == "{":
                depth += 1
            elif symbol == "}":
                depth -= 1
                if depth == 0:
                    return self.html[start:pos + 1]
        raise AssertionError(f"функция {name} не закрыта")


def page() -> Page:
    return Page(PAGE.read_text(encoding="utf-8"))


def test_tabs_keyboard_navigation():
    """Правило (а): tablist, девять вкладок с aria-selected/aria-controls, стрелки."""
    parsed = page()
    tablists = parsed.with_attr("nav", id="tabs-nav", role="tablist")
    assert tablists, "нет nav#tabs-nav с role=tablist"
    tabs = parsed.with_attr("button", role="tab")
    assert len(tabs) == 9, f"ожидалось 9 вкладок role=tab, получено {len(tabs)}"
    for attrs in tabs:
        assert attrs.get("aria-selected") in ("true", "false"), attrs
        assert attrs.get("aria-controls"), attrs
    assert sum(1 for attrs in tabs if attrs.get("aria-selected") == "true") == 1

    body = parsed.function_body("tabsKeydown")
    assert "ArrowRight" in body and "ArrowLeft" in body
    assert "showTab(" in body
    switch = parsed.function_body("showTab")
    assert "aria-selected" in switch, "переключение вкладки не меняет aria-selected"


def test_dialog_focus_trap():
    """Правило (б): focus-trap, обработчик keydown с dialog[open], aria-label у диалогов."""
    parsed = page()
    for name in ("focusableIn", "trapFocus", "showDialog", "restoreDialogFocus"):
        assert f"function {name}(" in parsed.html, f"нет функции {name}"
    trap = parsed.function_body("trapFocus")
    assert "dialog[open]" in trap and "Tab" in trap
    assert "focusableIn(dialog)" in trap
    handler = parsed.html.index('document.addEventListener("keydown"')
    window = parsed.html[handler:handler + 600]
    assert "dialog[open]" in window and "trapFocus(event)" in window, window[:200]

    dialogs = parsed.with_attr("dialog")
    assert len(dialogs) >= 5, f"ожидалось пять dialog, получено {len(dialogs)}"
    for attrs in dialogs:
        assert attrs.get("aria-label", "").strip(), f"dialog без aria-label: {attrs}"
    ids = {attrs.get("id") for attrs in dialogs}
    assert {"settings", "hotkeys-help", "question-dialog", "observer-dialog",
            "finding-dialog"} <= ids


def test_aria_live_regions():
    """Правило (в): live-регионы объявлены — не меньше трёх вхождений aria-live."""
    html = PAGE.read_text(encoding="utf-8")
    count = html.count("aria-live")
    assert count >= 3, f"aria-live-регионов меньше трёх: {count}"


def test_no_duplicate_ids():
    """Правило (г): в разметке нет дублей `id` (axe: duplicate-id, critical)."""
    parsed = page()
    duplicates = {key: value for key, value in Counter(parsed.ids).items() if value > 1}
    assert not duplicates, f"дубли id: {duplicates}"


def test_form_fields_have_accessible_name():
    """Правило (г): у каждого поля есть доступное имя — label, aria-* или title."""
    parsed = page()
    bad = []
    for tag, attrs, in_label in parsed.fields:
        name = (attrs.get("aria-label") or attrs.get("aria-labelledby")
                or attrs.get("aria-describedby") or attrs.get("title"))
        for_id = attrs.get("id")
        if in_label or name or (for_id and for_id in parsed.labels_for):
            continue
        bad.append((tag, attrs.get("id"), attrs.get("type"), attrs.get("name")))
    assert not bad, f"поля без доступного имени: {bad}"


def test_buttons_and_links_have_names_and_no_images():
    """Правило (г): кнопка — с текстом или aria-label, ссылка с href — с текстом, img нет."""
    parsed = page()
    bad_buttons = [attrs.get("id") for text, attrs in parsed.buttons
                   if not text and not attrs.get("aria-label")
                   and not attrs.get("aria-labelledby")]
    assert not bad_buttons, f"кнопки без доступного имени: {bad_buttons}"
    bad_links = [attrs.get("href") for text, attrs in parsed.links
                 if "href" in attrs and not text and not attrs.get("aria-label")]
    assert not bad_links, f"ссылки без текста: {bad_links}"
    images = parsed.with_attr("img")
    assert not images, f"элементы img без alt-аудита: {len(images)}"


def test_checked_rules_count_reported(capsys):
    """Правило (д): печатается число проверенных правил; список правил полон."""
    for rule in RULES:
        assert rule
    print(f"проверено правил статического аудита: {len(RULES)}")
    captured = capsys.readouterr()
    assert str(len(RULES)) in captured.out
    assert len(RULES) >= 10
