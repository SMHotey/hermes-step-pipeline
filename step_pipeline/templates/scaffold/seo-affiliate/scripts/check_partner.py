# -*- coding: utf-8 -*-
"""Гейт публикации партнёрских ссылок: проверяет `data/partners.json` и `dist`.

Правила: схема каталога, маркировка активных записей (erid, advertiser,
disclosure, offer_url), разметка анкоров `data-partner` в собранном HTML
(`rel`, `target`, `href`, текст), блоки раскрытия `aside data-disclosure`,
прямые ссылки `offer_url` в `content/**/*.md` и остаток подстроки `partner:`
в `dist/**`. Запуск без аргументов из любого каталога; код возврата 0 —
находок нет, 1 — есть (каждая находка печатается строкой
`ФАЙЛ: ПРАВИЛО: СООБЩЕНИЕ`). Сеть и внешние пакеты не используются.
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent.parent
PARTNERS_FILE = "data/partners.json"
ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

STRING_FIELDS = ("id", "name", "program", "category", "site", "status",
                 "offer_url", "disclosure", "checked_at", "terms_url")
MARKING_BOOL_FIELDS = ("erid_required", "ord")
MARKING_STRING_FIELDS = ("advertiser", "erid")
STATUSES = ("active", "no_data", "none")
REL_TOKENS = ("sponsored", "nofollow", "noopener")


def _is_http_url(value: str) -> bool:
    """Проверить, что строка — абсолютный http/https URL (без сети)."""
    if not isinstance(value, str) or not value.strip() or any(ch.isspace() for ch in value):
        return False
    try:
        parsed = urlparse(value)
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def _valid_date(value: str) -> bool:
    """Проверить дату формата YYYY-MM-DD."""
    if not DATE_RE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _validate_entries(entries: list) -> list[tuple[str, str]]:
    """Проверить структуру записей каталога; вернуть пары (правило, сообщение)."""
    findings: list[tuple[str, str]] = []
    seen: set[str] = set()
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict):
            findings.append(("схема", f"запись #{index} не объект"))
            continue
        entry_id = entry.get("id")
        has_id = isinstance(entry_id, str) and bool(entry_id.strip())
        label = f"запись {entry_id}" if has_id else f"запись #{index}"
        for field in STRING_FIELDS:
            if field not in entry:
                findings.append(("схема", f"{label}: нет поля {field}"))
            elif not isinstance(entry[field], str):
                findings.append(("схема", f"{label}: поле {field} должно быть строкой"))
        if isinstance(entry_id, str):
            if not entry_id.strip():
                findings.append(("схема", f"{label}: пустой id"))
            else:
                if not ID_RE.match(entry_id):
                    findings.append(("схема", f"{label}: неверный id {entry_id}"))
                if entry_id in seen:
                    findings.append(("схема", f"{label}: повтор id {entry_id}"))
                seen.add(entry_id)
        status = entry.get("status")
        if isinstance(status, str) and status not in STATUSES:
            findings.append(("схема", f"{label}: недопустимый status {status}"))
        checked = entry.get("checked_at")
        if isinstance(checked, str):
            if not checked.strip():
                findings.append(("схема", f"{label}: пустой checked_at"))
            elif not _valid_date(checked):
                findings.append(("схема", f"{label}: checked_at не дата YYYY-MM-DD: {checked}"))
        site = entry.get("site")
        if isinstance(site, str):
            if not site.strip():
                findings.append(("схема", f"{label}: пустой site"))
            elif not _is_http_url(site):
                findings.append(("схема", f"{label}: site не http/https: {site}"))
        terms = entry.get("terms_url")
        if isinstance(terms, str) and terms and not _is_http_url(terms):
            findings.append(("схема", f"{label}: terms_url не http/https: {terms}"))
        if "ad_marking" not in entry:
            findings.append(("схема", f"{label}: нет поля ad_marking"))
            continue
        marking = entry.get("ad_marking")
        if not isinstance(marking, dict):
            findings.append(("схема", f"{label}: поле ad_marking должно быть объектом"))
            continue
        for field in MARKING_BOOL_FIELDS:
            if field not in marking:
                findings.append(("схема", f"{label}: нет поля ad_marking.{field}"))
            elif not isinstance(marking[field], bool):
                findings.append(("схема", f"{label}: ad_marking.{field} должно быть булевым"))
        for field in MARKING_STRING_FIELDS:
            if field not in marking:
                findings.append(("схема", f"{label}: нет поля ad_marking.{field}"))
            elif not isinstance(marking[field], str):
                findings.append(("схема", f"{label}: ad_marking.{field} должно быть строкой"))
    return findings


def _marking_findings(entries: list) -> list[tuple[str, str]]:
    """Проверить маркировку записей: erid, advertiser, disclosure, offer_url."""
    findings: list[tuple[str, str]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        entry_id = raw_id if isinstance(raw_id, str) and raw_id else "?"
        status = entry.get("status")
        marking = entry.get("ad_marking")
        if not isinstance(marking, dict):
            marking = {}
        offer = entry.get("offer_url") if isinstance(entry.get("offer_url"), str) else ""
        if status == "active":
            erid = marking.get("erid") if isinstance(marking.get("erid"), str) else ""
            advertiser = (marking.get("advertiser")
                          if isinstance(marking.get("advertiser"), str) else "")
            disclosure = entry.get("disclosure") if isinstance(entry.get("disclosure"), str) else ""
            if bool(marking.get("erid_required")) and not erid.strip():
                findings.append(("erid", f"у активной записи {entry_id} пустой ad_marking.erid"))
            if not advertiser.strip():
                findings.append(("advertiser", f"у активной записи {entry_id} пустой ad_marking.advertiser"))
            if not disclosure.strip():
                findings.append(("disclosure", f"у активной записи {entry_id} пустой disclosure"))
            if not offer.strip():
                findings.append(("offer_url", f"у активной записи {entry_id} пустой offer_url"))
            elif not _is_http_url(offer):
                findings.append(("offer_url", f"у активной записи {entry_id} offer_url не http/https: {offer}"))
        elif isinstance(status, str) and status != "active" and offer.strip():
            findings.append(("offer_url", f"у неактивной записи {entry_id} (status {status}) заполнен offer_url"))
    return findings


class _PageParser(HTMLParser):
    """Собрать анкоры `data-partner` и блоки `aside data-disclosure` со страницы."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.anchors: list[dict] = []
        self.asides: list[dict] = []
        self._open_anchors: list[dict] = []
        self._open_asides: list[dict] = []

    def handle_starttag(self, tag, attrs):  # noqa: ANN001 - сигнатура HTMLParser
        attr_map = {name.lower(): (value or "") for name, value in attrs}
        if tag == "a" and "data-partner" in attr_map:
            record = {"attrs": attr_map, "text": []}
            self.anchors.append(record)
            self._open_anchors.append(record)
        elif tag == "aside" and "data-disclosure" in attr_map:
            record = {"attrs": attr_map, "text": []}
            self.asides.append(record)
            self._open_asides.append(record)

    def handle_endtag(self, tag):
        if tag == "a" and self._open_anchors:
            self._open_anchors.pop()
        elif tag == "aside" and self._open_asides:
            self._open_asides.pop()

    def handle_data(self, data):
        if self._open_anchors:
            self._open_anchors[-1]["text"].append(data)
        if self._open_asides:
            self._open_asides[-1]["text"].append(data)


def _normalize(text: str) -> str:
    """Схлопнуть пробельные символы текста в один пробел."""
    return " ".join(text.split())


def _html_findings(parser: _PageParser, all_by_id: dict, active_by_id: dict) -> list[tuple[str, str]]:
    """Проверить анкоры и блоки раскрытия одной HTML-страницы."""
    findings: list[tuple[str, str]] = []
    aside_ids = {item["attrs"].get("data-disclosure", "") for item in parser.asides}
    for anchor in parser.anchors:
        attrs = anchor["attrs"]
        partner_id = attrs.get("data-partner", "")
        rel_tokens = attrs.get("rel", "").split()
        missing = [token for token in REL_TOKENS if token not in rel_tokens]
        if missing:
            findings.append(("rel", f"анкор партнёра {partner_id}: в rel нет токена {missing[0]}"))
        if attrs.get("target", "") != "_blank":
            findings.append(("target", f"анкор партнёра {partner_id}: target не _blank"))
        if not _normalize("".join(anchor["text"])):
            findings.append(("text", f"анкор партнёра {partner_id}: пустой текст"))
        entry = active_by_id.get(partner_id)
        href = attrs.get("href", "")
        if entry is None:
            findings.append(("href", f"анкор партнёра {partner_id}: нет активной записи с таким id"))
        else:
            offer = entry.get("offer_url") or ""
            if href != offer:
                findings.append(
                    ("href", f"анкор партнёра {partner_id}: href {href!r} не равен offer_url {offer!r}"))
        if partner_id not in aside_ids:
            findings.append(
                ("aside", f"для анкора партнёра {partner_id} нет блока aside с data-disclosure"))
    for aside in parser.asides:
        disclosure_id = aside["attrs"].get("data-disclosure", "")
        text = _normalize("".join(aside["text"]))
        if "Реклама" not in text:
            findings.append(("aside-состав", f"блок раскрытия {disclosure_id}: нет слова «Реклама»"))
        entry = all_by_id.get(disclosure_id)
        if entry is None:
            continue
        marking = entry.get("ad_marking")
        if not isinstance(marking, dict):
            marking = {}
        advertiser = str(marking.get("advertiser") or "")
        erid = str(marking.get("erid") or "")
        disclosure = str(entry.get("disclosure") or "")
        if advertiser and advertiser not in text:
            findings.append(
                ("aside-состав", f"блок раскрытия {disclosure_id}: нет рекламодателя {advertiser}"))
        if bool(marking.get("erid_required")) and erid and erid not in text:
            findings.append(("aside-состав", f"блок раскрытия {disclosure_id}: нет erid {erid}"))
        if disclosure and _normalize(disclosure) not in text:
            findings.append(
                ("aside-состав", f"блок раскрытия {disclosure_id}: нет текста disclosure"))
    return findings


def main() -> int:
    """Проверить проект и напечатать находки или итог; 0 — чисто, 1 — находки."""
    findings: list[str] = []

    def add(file_rel: str, rule: str, message: str) -> None:
        findings.append(f"{file_rel}: {rule}: {message}")

    entries: list | None = None
    partners_path = ROOT / PARTNERS_FILE
    if not partners_path.is_file():
        add(PARTNERS_FILE, "файл", f"файл {PARTNERS_FILE} не найден")
    else:
        try:
            raw_text = partners_path.read_text(encoding="utf-8")
        except OSError as exc:
            add(PARTNERS_FILE, "файл", f"файл {PARTNERS_FILE} не читается: {exc}")
        else:
            try:
                raw = json.loads(raw_text)
            except json.JSONDecodeError as exc:
                add(PARTNERS_FILE, "файл", f"файл {PARTNERS_FILE} — битый JSON: {exc}")
            else:
                if isinstance(raw, list):
                    entries = raw
                else:
                    add(PARTNERS_FILE, "схема", f"{PARTNERS_FILE}: верх JSON — не массив")

    all_by_id: dict[str, dict] = {}
    active_by_id: dict[str, dict] = {}
    if entries is not None:
        for rule, message in _validate_entries(entries):
            add(PARTNERS_FILE, rule, message)
        for rule, message in _marking_findings(entries):
            add(PARTNERS_FILE, rule, message)
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("id"), str):
                all_by_id.setdefault(entry["id"], entry)
                if entry.get("status") == "active":
                    active_by_id.setdefault(entry["id"], entry)

    dist_dir = ROOT / "dist"
    links_count = 0
    if not dist_dir.is_dir():
        add("dist", "файл", "каталог dist не найден")
    else:
        html_files = sorted(dist_dir.rglob("*.html"), key=lambda item: item.as_posix())
        for path in html_files:
            rel = path.relative_to(ROOT).as_posix()
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError as exc:
                add(rel, "файл", f"файл {rel} не читается: {exc}")
                continue
            parser = _PageParser()
            parser.feed(text)
            parser.close()
            links_count += len(parser.anchors)
            for rule, message in _html_findings(parser, all_by_id, active_by_id):
                add(rel, rule, message)
        dist_files = sorted((item for item in dist_dir.rglob("*") if item.is_file()),
                            key=lambda item: item.as_posix())
        for path in dist_files:
            rel = path.relative_to(ROOT).as_posix()
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            if "partner:" in text:
                add(rel, "partner-остаток", f"файл {rel} содержит подстроку partner:")

    content_dir = ROOT / "content"
    if content_dir.is_dir():
        offers = [(entry_id, str(entry.get("offer_url") or ""))
                  for entry_id, entry in all_by_id.items() if str(entry.get("offer_url") or "")]
        content_files = sorted(content_dir.rglob("*.md"), key=lambda item: item.as_posix())
        for path in content_files:
            rel = path.relative_to(ROOT).as_posix()
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            for entry_id, offer in offers:
                if offer in text:
                    add(rel, "direct-link",
                        f"прямая ссылка {offer} (партнёр {entry_id}) вместо директивы")

    if findings:
        for line in findings:
            print(line)
        return 1

    active_total = sum(1 for entry in (entries or [])
                       if isinstance(entry, dict) and entry.get("status") == "active")
    if active_total == 0:
        print("check_partner: ok — активных партнёрских ссылок нет")
    else:
        print(f"check_partner: ok — активных партнёров: {active_total}, ссылок: {links_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
