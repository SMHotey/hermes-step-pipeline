# -*- coding: utf-8 -*-
"""Минимальный рендер markdown на stdlib: h2–h4 с `id`, абзацы, списки, ссылки,
картинки, `**жирный**` и инлайн-`код`. HTML в тексте экранируется, строка `# ` (h1)
заголовком не становится — h1 даёт шаблон страницы.
"""
from __future__ import annotations

import html
import re

_CODE_RE = re.compile(r"`([^`]+)`")
_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)\s]+)\)")
_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_OL_RE = re.compile(r"^\d+\.\s+")


def slugify(text: str) -> str:
    """Слаг заголовка: нижний регистр, не-буквы/цифры → `-`, кириллица сохраняется."""
    lowered = text.strip().lower()
    slug = "".join(ch if ch.isalnum() else "-" for ch in lowered)
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug.strip("-")


def _inline_segment(text: str) -> str:
    """Инлайн-разметка одного отрезка без кода: экранирование, картинки, ссылки, жирный."""
    escaped = html.escape(text, quote=True)
    escaped = _IMAGE_RE.sub(
        lambda m: f'<img src="{m.group(2)}" alt="{m.group(1)}">', escaped)
    escaped = _LINK_RE.sub(
        lambda m: f'<a href="{m.group(2)}">{m.group(1)}</a>', escaped)
    escaped = _BOLD_RE.sub(lambda m: f"<strong>{m.group(1)}</strong>", escaped)
    return escaped


def render_inline(text: str) -> str:
    """Инлайн-разметка абзаца или пункта списка: `код`, `**жирный**`, ссылки, картинки."""
    parts: list[str] = []
    position = 0
    for match in _CODE_RE.finditer(text):
        parts.append(_inline_segment(text[position:match.start()]))
        parts.append(f"<code>{html.escape(match.group(1), quote=False)}</code>")
        position = match.end()
    parts.append(_inline_segment(text[position:]))
    return "".join(parts)


def render_markdown(text: str) -> str:
    """Отрендерить markdown-текст в HTML-фрагмент (без обёртки страницы)."""
    source = text.replace("\r\n", "\n").replace("\r", "\n")
    blocks: list[str] = []
    paragraph: list[str] = []
    list_kind = ""
    list_items: list[str] = []

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append("<p>" + render_inline(" ".join(paragraph)) + "</p>")
            paragraph.clear()

    def flush_list() -> None:
        nonlocal list_kind
        if list_kind and list_items:
            items = "".join(f"<li>{render_inline(item)}</li>" for item in list_items)
            blocks.append(f"<{list_kind}>{items}</{list_kind}>")
        list_items.clear()
        list_kind = ""

    for line in source.split("\n"):
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            flush_list()
            continue
        heading: tuple[int, str] | None = None
        for level in (4, 3, 2):
            prefix = "#" * level + " "
            if stripped.startswith(prefix):
                heading = (level, stripped[len(prefix):].strip())
                break
        if heading is not None:
            flush_paragraph()
            flush_list()
            level, title = heading
            blocks.append(
                f'<h{level} id="{slugify(title)}">{render_inline(title)}</h{level}>')
            continue
        if stripped.startswith("- "):
            flush_paragraph()
            if list_kind != "ul":
                flush_list()
                list_kind = "ul"
            list_items.append(stripped[2:].strip())
            continue
        ordered = _OL_RE.match(stripped)
        if ordered:
            flush_paragraph()
            if list_kind != "ol":
                flush_list()
                list_kind = "ol"
            list_items.append(stripped[ordered.end():].strip())
            continue
        flush_list()
        paragraph.append(stripped)
    flush_paragraph()
    flush_list()
    return "\n".join(blocks)
