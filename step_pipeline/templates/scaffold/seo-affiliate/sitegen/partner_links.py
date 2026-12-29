# -*- coding: utf-8 -*-
"""Партнёрские директивы `partner:ID`: анкоры, блок «Реклама» и загрузка каталога.

Пост-обработка HTML после рендера markdown: `<a href="partner:ID">текст</a>`
превращается в партнёрскую ссылку с разметкой (`rel`, `target`, `data-partner`)
или в `span` без `href`, если запись не активна; для активных программ в начало
страницы ставятся видимые блоки раскрытия с рекламодателем и erid.
Сеть и внешние пакеты не используются.
"""
from __future__ import annotations

import html
import json
import re
from pathlib import Path

_DIRECTIVE_RE = re.compile(r'<a href="partner:([^"]*)">(.*?)</a>', re.S)
_REL = "sponsored nofollow noopener"


class PartnerError(Exception):
    """Ошибка партнёрских директив: неизвестный партнёр или нечитаемый каталог."""


def load_partners(root) -> list[dict]:
    """Прочитать `data/partners.json` проекта; ошибка — `PartnerError` с путём файла.

    Файла нет, файл не читается, не JSON или верх не список — `PartnerError`
    с путём `data/partners.json`; схему записей проверяет гейт публикации.
    """
    path = Path(root) / "data" / "partners.json"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PartnerError(f"data/partners.json: не читается файл: {exc}") from exc
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise PartnerError(f"data/partners.json: битый JSON: {exc}") from exc
    if not isinstance(raw, list):
        raise PartnerError("data/partners.json: ожидается JSON-массив записей")
    return raw


def _disclosure_text(entry: dict) -> str:
    """Текст блока раскрытия по полям записи (HTML-экранирование значений)."""
    marking = entry.get("ad_marking")
    if not isinstance(marking, dict):
        marking = {}
    advertiser = str(marking.get("advertiser") or "")
    erid = str(marking.get("erid") or "")
    erid_required = bool(marking.get("erid_required"))
    disclosure = str(entry.get("disclosure") or "")
    text = f"Реклама. Рекламодатель: {html.escape(advertiser)}."
    if erid_required or erid:
        text += f" erid: {html.escape(erid)}."
    return f"{text} {html.escape(disclosure)}"


def apply(html_text: str, partners: list[dict]) -> str:
    """Заменить директивы `partner:ID` в HTML на анкор, `span` или `PartnerError`.

    Активная запись с непустым `offer_url` даёт `a` с `rel="sponsored nofollow
    noopener"`, `target="_blank"` и `data-partner`; иначе — `span` с
    `class="partner-text"` без `href`. Неизвестный (в том числе пустой) id —
    `PartnerError` «неизвестный партнёр: ID». Перед содержимым идут блоки
    `aside class="disclosure"` для активных ссылок страницы в порядке первого
    появления, без дублей.
    """
    by_id: dict[str, dict] = {}
    for entry in partners or []:
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            by_id.setdefault(entry["id"], entry)
    blocks: list[str] = []
    seen: set[str] = set()

    def replace(match: re.Match) -> str:
        partner_id = html.unescape(match.group(1))
        inner = match.group(2)
        entry = by_id.get(partner_id)
        if entry is None:
            raise PartnerError(f"неизвестный партнёр: {partner_id}")
        status = str(entry.get("status") or "")
        offer_url = str(entry.get("offer_url") or "")
        escaped_id = html.escape(partner_id, quote=True)
        if status == "active" and offer_url:
            if partner_id not in seen:
                seen.add(partner_id)
                blocks.append(
                    f'<aside class="disclosure" data-disclosure="{escaped_id}">'
                    f"{_disclosure_text(entry)}</aside>")
            return (
                f'<a href="{html.escape(offer_url, quote=True)}" rel="{_REL}"'
                f' target="_blank" data-partner="{escaped_id}">{inner}</a>')
        return (
            f'<span class="partner-text" data-partner="{escaped_id}"'
            f' data-partner-status="{html.escape(status, quote=True)}">{inner}</span>')

    body = _DIRECTIVE_RE.sub(replace, html_text)
    if blocks:
        return "\n".join(blocks) + "\n" + body
    return body
