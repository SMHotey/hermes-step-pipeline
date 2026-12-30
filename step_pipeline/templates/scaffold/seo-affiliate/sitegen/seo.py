# -*- coding: utf-8 -*-
"""SEO-вывод статического сайта: мета-теги, JSON-LD, sitemap, robots и RSS.

Модуль формирует `<head>` страницы (canonical, robots, Open Graph, Twitter-карточку
и JSON-LD `@graph`), сниппет Метрики, файлы `sitemap.xml`, `robots.txt` и `feed.xml`,
а также разбирает раздел «Частые вопросы» из markdown в список пар вопрос/ответ.
Файлы не читает, сеть и внешние пакеты не использует.
"""
from __future__ import annotations

import calendar
import html
import json
import re
from datetime import date
from xml.sax.saxutils import escape

try:
    from .markdown import render_inline
except ImportError:  # pragma: no cover - запуск файлом
    from markdown import render_inline  # type: ignore

SCHEMA_CONTEXT = "https://schema.org"
SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"

_PAGE_DEFAULTS: dict[str, dict[str, str]] = {
    "programy": {
        "title": "Партнёрские программы",
        "description": "Партнёрские программы проекта: список, дата проверки условий и раскрытие рекламы.",
    },
    "stati": {
        "title": "Статьи и обзоры",
        "description": "Статьи и обзоры проекта: как читать материалы, что проверяем и на что смотреть.",
    },
    "404": {
        "title": "Страница не найдена",
        "description": "Запрошенная страница не найдена или перемещена: вернитесь на главную страницу сайта.",
    },
}


class SeoError(Exception):
    """Ошибка SEO-части сборки: причина одной строкой для человека."""


def canonical_url(site: dict, route: str) -> str:
    """Канонический адрес страницы: адрес сайта плюс маршрут."""
    return str(site.get("url") or "") + route


def route_class(route: str) -> str:
    """Класс страницы по маршруту: main, not-found, collection, article или page."""
    if route == "/":
        return "main"
    if route == "/404.html":
        return "not-found"
    parts = [part for part in route.strip("/").split("/") if part]
    if len(parts) == 1 and parts[0] in ("programy", "stati"):
        return "collection"
    if len(parts) == 2 and parts[0] in ("programy", "stati"):
        return "article"
    return "page"


def page_defaults(kind: str) -> dict:
    """Тексты title и description для авто-страниц (`programy`, `stati`) и `404`."""
    try:
        value = _PAGE_DEFAULTS[kind]
    except KeyError as exc:
        raise SeoError(f"неизвестный вид страницы для умолчаний: {kind}") from exc
    return dict(value)


def _plain_text(text: str) -> str:
    """Плоский текст: инлайн-markdown отрендерен, теги сняты, сущности раскрыты, пробелы схлопнуты."""
    rendered = render_inline(text)
    stripped = re.sub(r"<[^>]+>", "", rendered)
    return " ".join(html.unescape(stripped).split())


def faq_from_markdown(body: str) -> list[dict]:
    """Пары вопрос/ответ из раздела `## Частые вопросы`: вопрос — `### ...`, ответ — текст до следующего заголовка."""
    lines = body.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    start = -1
    for index, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().casefold() == "частые вопросы":
            start = index + 1
            break
    if start == -1:
        return []
    end = len(lines)
    for index in range(start, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    result: list[dict] = []
    question = ""
    answer_lines: list[str] = []
    for line in lines[start:end]:
        if line.startswith("### "):
            if question:
                result.append({"question": question,
                               "answer": _plain_text(" ".join(answer_lines))})
            question = _plain_text(line[4:].strip())
            answer_lines = []
            continue
        if not question:
            continue
        stripped = line.strip()
        if stripped:
            answer_lines.append(stripped)
    if question:
        result.append({"question": question, "answer": _plain_text(" ".join(answer_lines))})
    return result


def _attr(value: str) -> str:
    return html.escape(str(value), quote=True)


def _jsonld_graph(site: dict, page: dict, canonical: str, cls: str, title: str,
                  description: str, updated: str) -> list[dict]:
    """Граф schema.org для страницы: WebSite всегда и добавки по классу страницы."""
    name = str(site.get("name") or "")
    home = str(site.get("url") or "") + "/"
    lang = str(site.get("lang") or "ru")
    graph: list[dict] = [
        {"@type": "WebSite", "name": name, "url": home, "inLanguage": lang},
    ]
    if cls == "main":
        graph.append({"@type": "Organization", "name": name, "url": home})
    else:
        graph.append({
            "@type": "BreadcrumbList",
            "itemListElement": [
                {"@type": "ListItem", "position": 1, "name": "Главная", "item": home},
                {"@type": "ListItem", "position": 2, "name": title, "item": canonical},
            ],
        })
    if cls == "article":
        graph.append({
            "@type": "Article",
            "headline": title,
            "description": description,
            "dateModified": updated,
            "datePublished": updated,
            "mainEntityOfPage": {"@type": "WebPage", "@id": canonical},
        })
    if cls == "collection":
        items = page.get("items") or []
        graph.append({"@type": "CollectionPage", "name": title, "url": canonical})
        graph.append({
            "@type": "ItemList",
            "numberOfItems": len(items),
            "itemListElement": [
                {"@type": "ListItem", "position": index,
                 "url": str(item.get("url") or ""), "name": str(item.get("name") or "")}
                for index, item in enumerate(items, start=1)
            ],
        })
    faq = page.get("faq") or []
    if faq:
        graph.append({
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": str(item.get("question") or ""),
                    "acceptedAnswer": {"@type": "Answer",
                                       "text": str(item.get("answer") or "")},
                }
                for item in faq
            ],
        })
    return graph


def head_html(site: dict, page: dict) -> str:
    """Строки `<head>` страницы: canonical, robots-meta, Open Graph, Twitter и JSON-LD."""
    route = str(page.get("route") or "/")
    title = str(page.get("title") or "")
    description = str(page.get("description") or "")
    updated = str(page.get("updated") or "")
    canonical = canonical_url(site, route)
    cls = route_class(route)
    lines = [f'<link rel="canonical" href="{_attr(canonical)}">']
    if page.get("noindex"):
        lines.append('<meta name="robots" content="noindex">')
    og_type = "article" if cls == "article" else "website"
    for prop, value in (
        ("og:title", title),
        ("og:description", description),
        ("og:url", canonical),
        ("og:type", og_type),
        ("og:site_name", str(site.get("name") or "")),
        ("og:locale", "ru_RU"),
    ):
        lines.append(f'<meta property="{prop}" content="{_attr(value)}">')
    lines.append('<meta name="twitter:card" content="summary">')
    data = {"@context": SCHEMA_CONTEXT,
            "@graph": _jsonld_graph(site, page, canonical, cls, title, description, updated)}
    payload = json.dumps(data, ensure_ascii=False, indent=2).replace("</", "<\\/")
    lines.append('<script type="application/ld+json">\n' + payload + "\n</script>")
    return "\n".join(lines)


def metrika_html(site: dict) -> str:
    """Два инлайн-скрипта Метрики при непустом `analytics.metrika_id`, иначе пустая строка."""
    analytics = site.get("analytics")
    metrika_id = ""
    if isinstance(analytics, dict):
        value = analytics.get("metrika_id")
        if isinstance(value, str):
            metrika_id = value.strip()
    if not metrika_id:
        return ""
    id_json = json.dumps(str(metrika_id))
    loader = (
        "(function(m,e,t,r,i,k,a){m[i]=m[i]||function(){(m[i].a=m[i].a||[]).push(arguments)};"
        "m[i].l=1*new Date();k=e.createElement(t),a=e.getElementsByTagName(t)[0],"
        "k.async=1,k.src=r,a.parentNode.insertBefore(k,a)})"
        '(window, document, "script", "https://mc.yandex.ru/metrika/tag.js", "ym");'
        "ym(" + id_json + ', "init", {"clickmap": true, "trackLinks": true, '
        '"accurateTrackBounce": true});'
    )
    return (
        "<script>window.METRIKA_ID = " + id_json + ";</script>\n"
        "<script>" + loader + "</script>"
    )


def sitemap_xml(site: dict, entries: list[dict]) -> str:
    """`sitemap.xml`: по `url` на запись (`loc`, необязательный `lastmod`), сортировка по `loc`."""
    rows = sorted(entries, key=lambda item: str(item.get("loc") or ""))
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<urlset xmlns="{SITEMAP_NS}">',
    ]
    for entry in rows:
        lines.append("  <url>")
        lines.append(f"    <loc>{escape(str(entry.get('loc') or ''))}</loc>")
        lastmod = str(entry.get("lastmod") or "")
        if lastmod:
            lines.append(f"    <lastmod>{escape(lastmod)}</lastmod>")
        lines.append("  </url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def robots_txt(site: dict) -> str:
    """`robots.txt`: три строки с указанием sitemap."""
    url = str(site.get("url") or "")
    return "User-agent: *\nAllow: /\nSitemap: " + url + "/sitemap.xml\n"


def _rfc822(updated: str) -> str:
    """Дата `YYYY-MM-DD` в формате RFC 822 с английскими названиями дня и месяца."""
    try:
        value = date.fromisoformat(updated)
    except ValueError:
        return ""
    day_name = calendar.day_abbr[value.weekday()]
    month_name = calendar.month_abbr[value.month]
    return f"{day_name}, {value.day:02d} {month_name} {value.year:04d} 00:00:00 +0000"


def feed_xml(site: dict, articles: list[dict]) -> str:
    """RSS 2.0: статьи по `updated` убыв., при равенстве — по canonical возрастанию."""
    name = str(site.get("name") or "")
    url = str(site.get("url") or "")
    description = str(site.get("description") or "")
    lang = str(site.get("lang") or "ru")
    rows = sorted(articles, key=lambda item: str(item.get("url") or ""))
    rows.sort(key=lambda item: str(item.get("updated") or ""), reverse=True)
    lines = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "  <channel>",
        f"    <title>{escape(name)}</title>",
        f"    <link>{escape(url + '/')}</link>",
        f"    <description>{escape(description)}</description>",
        f"    <language>{escape(lang)}</language>",
    ]
    for item in rows:
        link = str(item.get("url") or "")
        lines.append("    <item>")
        lines.append(f"      <title>{escape(str(item.get('title') or ''))}</title>")
        lines.append(f"      <link>{escape(link)}</link>")
        lines.append(f'      <guid isPermaLink="true">{escape(link)}</guid>')
        lines.append(
            f"      <description>{escape(str(item.get('description') or ''))}</description>")
        lines.append(
            f"      <pubDate>{escape(_rfc822(str(item.get('updated') or '')))}</pubDate>")
        lines.append("    </item>")
    lines.append("  </channel>")
    lines.append("</rss>")
    return "\n".join(lines) + "\n"
