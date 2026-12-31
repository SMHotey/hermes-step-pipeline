# -*- coding: utf-8 -*-
"""Гейт юридических реквизитов и обязательных маркеров собранного сайта (`dist/`).

Читает `site.json`, `data/partners.json` и страницы `dist/`. Проверяет:
- `site.json.legal.operator` непустой, `site.json.legal.email` похож на адрес почты,
  `site.json.url` начинается с `https://`;
- в `dist` есть четыре юридические страницы: политика конфиденциальности, согласие на
  обработку персональных данных, раскрытие рекламы и контакты;
- в видимом тексте страниц есть обязательные маркеры (152-ФЗ: «персональн», «cookie»,
  «цел», «согласи», «прав», «оператор», «отзыв»; 38-ФЗ: «реклама», «партнёрск»,
  «рекламодател»; плюс «erid», если есть активная партнёрская ссылка с `erid_required`);
- в видимом тексте контактов и политики есть точные значения оператора и e-mail.

Только stdlib, без сети и аргументов командной строки. Корень проекта — родитель каталога
`scripts`. Находки печатаются строками `ФАЙЛ: ПРАВИЛО: СООБЩЕНИЕ`; код 0 — находок нет
(итоговая строка `check_legal: ok — страниц: 4, маркеров: 13`), код 1 — есть.
Запуск из корня проекта: `python scripts/check_legal.py`.
"""
from __future__ import annotations

import html
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
BODY_RE = re.compile(r"<body[^>]*>(.*?)</body>", re.S | re.I)
TAG_RE = re.compile(r"<[^>]+>")

LEGAL_PAGES = (
    "politika-konfidencialnosti",
    "soglasie-na-obrabotku",
    "reklama-i-partnerskie-ssylki",
    "kontakty",
)
POLICY_MARKERS = ("персональн", "cookie", "цел", "согласи", "прав", "оператор", "отзыв")
CONSENT_MARKERS = ("согласи", "цел", "отзыв")
DISCLOSURE_MARKERS = ("реклама", "партнёрск", "рекламодател")
ERID_MARKER = "erid"
REQUISITES_PAGES = ("kontakty", "politika-konfidencialnosti")


def _setup_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _add(findings: list[str], path: str, rule: str, message: str) -> None:
    findings.append(f"{path}: {rule}: {message}")


def _visible_text(raw_html: str) -> str:
    """Видимый текст страницы: содержимое `body`, теги сняты, сущности раскрыты."""
    match = BODY_RE.search(raw_html)
    chunk = match.group(1) if match else raw_html
    stripped = TAG_RE.sub(" ", chunk)
    return " ".join(html.unescape(stripped).split())


def _load_json(path: Path) -> tuple[object | None, str]:
    """Прочитать JSON-файл; вернуть (данные, текст ошибки)."""
    if not path.is_file():
        return None, f"нет файла {path.name}"
    try:
        return json.loads(path.read_text(encoding="utf-8")), ""
    except (OSError, json.JSONDecodeError) as exc:
        return None, f"не читается {path.name}: {exc}"


def _check_site(findings: list[str], site: object
                ) -> tuple[str, str, bool]:
    """Проверить `site.json`: вернуть (оператор, e-mail, флаг заполненности)."""
    if not isinstance(site, dict):
        _add(findings, "site.json", "файл", "site.json: ожидается JSON-объект")
        return "", "", False
    legal = site.get("legal")
    operator = ""
    email = ""
    if not isinstance(legal, dict):
        _add(findings, "site.json", "оператор",
             "в site.json нет объекта legal с реквизитами оператора")
    else:
        raw_operator = legal.get("operator")
        if not isinstance(raw_operator, str) or not raw_operator.strip():
            _add(findings, "site.json", "оператор",
                 "site.json: legal.operator пуст — укажите оператора сайта")
        else:
            operator = raw_operator
        raw_email = legal.get("email")
        if not isinstance(raw_email, str) or not raw_email.strip():
            _add(findings, "site.json", "email", "site.json: legal.email пуст")
        elif not EMAIL_RE.match(raw_email):
            _add(findings, "site.json", "email",
                 f"site.json: legal.email не похож на адрес почты: {raw_email!r}")
            email = raw_email
        else:
            email = raw_email
    raw_url = site.get("url")
    if not isinstance(raw_url, str) or not raw_url.strip():
        _add(findings, "site.json", "url", "site.json: url не задан")
    elif not raw_url.startswith("https://"):
        _add(findings, "site.json", "url",
             f"site.json: url должен начинаться с https://, получено {raw_url!r}")
    return operator, email, True


def _erid_required(partners: object) -> bool:
    if not isinstance(partners, list):
        return False
    for entry in partners:
        if not isinstance(entry, dict):
            continue
        marking = entry.get("ad_marking")
        if (entry.get("status") == "active" and isinstance(marking, dict)
                and marking.get("erid_required") is True):
            return True
    return False


def check(root: Path) -> tuple[list[str], str]:
    findings: list[str] = []

    site, site_error = _load_json(root / "site.json")
    if site_error:
        _add(findings, "site.json", "файл", f"site.json: {site_error}")
        operator, email = "", ""
    else:
        operator, email, _loaded = _check_site(findings, site)

    dist = root / "dist"
    dist_ok = dist.is_dir()
    if not dist_ok:
        _add(findings, "dist", "файл", "каталог dist не найден — сначала соберите сайт")

    partners, partners_error = _load_json(root / "data" / "partners.json")
    if partners_error:
        _add(findings, "data/partners.json", "файл", f"data/partners.json: {partners_error}")
        partners = None
    elif not isinstance(partners, list):
        _add(findings, "data/partners.json", "файл",
             "data/partners.json: ожидается JSON-список партнёрских программ")
        partners = None

    erid_needed = _erid_required(partners)
    markers_total = len(POLICY_MARKERS) + len(CONSENT_MARKERS) + len(DISCLOSURE_MARKERS)
    if erid_needed:
        markers_total += 1

    pages: dict[str, str] = {}
    if dist_ok:
        for slug in LEGAL_PAGES:
            page = dist / slug / "index.html"
            if not page.is_file():
                _add(findings, f"dist/{slug}/index.html", "страница",
                     f"нет страницы dist/{slug}/index.html")
                continue
            try:
                pages[slug] = _visible_text(page.read_text(encoding="utf-8", errors="replace"))
            except OSError as exc:
                _add(findings, f"dist/{slug}/index.html", "страница",
                     f"не читается dist/{slug}/index.html: {exc}")

    marker_sets: dict[str, tuple[str, ...]] = {
        "politika-konfidencialnosti": POLICY_MARKERS,
        "soglasie-na-obrabotku": CONSENT_MARKERS,
        "reklama-i-partnerskie-ssylki": DISCLOSURE_MARKERS,
    }
    for slug, markers in marker_sets.items():
        if slug not in pages:
            continue
        folded = pages[slug].casefold()
        required = list(markers)
        if slug == "reklama-i-partnerskie-ssylki" and erid_needed:
            required.append(ERID_MARKER)
        for marker in required:
            if marker not in folded:
                _add(findings, f"dist/{slug}/index.html", "маркер",
                     f"на странице {slug} нет обязательного маркера «{marker}»")

    for slug in REQUISITES_PAGES:
        if slug not in pages:
            continue
        page_path = f"dist/{slug}/index.html"
        page_text = pages[slug]
        for label, value in (("legal.operator", operator), ("legal.email", email)):
            if not isinstance(value, str) or not value.strip():
                continue
            if value not in page_text:
                _add(findings, page_path, "реквизиты",
                     f"на странице {slug} нет значения {label}: {value!r}")

    if findings:
        return findings, ""
    summary = f"check_legal: ok — страниц: {len(LEGAL_PAGES)}, маркеров: {markers_total}"
    return findings, summary


def main() -> int:
    _setup_stdio()
    findings, summary = check(ROOT)
    if findings:
        for line in findings:
            print(line)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
