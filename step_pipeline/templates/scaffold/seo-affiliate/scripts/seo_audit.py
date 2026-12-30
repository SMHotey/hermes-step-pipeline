# -*- coding: utf-8 -*-
"""Гейт SEO-вывода собранного сайта (`dist/`): метаданные, JSON-LD, sitemap, robots, RSS.

Читает `site.json`, `content/**/*.md` (только `updated` и `noindex`), `dist/**/*.html`,
`dist/sitemap.xml`, `dist/robots.txt`, `dist/feed.xml`. Только stdlib, без сети.
Находки печатаются строками `ФАЙЛ: ПРАВИЛО: СООБЩЕНИЕ` в stdout; код 0 — находок нет,
код 1 — есть. Запуск без аргументов из корня проекта: `python scripts/seo_audit.py`.
"""
from __future__ import annotations

import calendar
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

SITEMAP_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"
SKIP_TAGS = ("script", "style")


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


def _norm(text: str) -> str:
    return " ".join(html.unescape(text).split())


class _PageParser(HTMLParser):
    """Собрать из HTML-страницы метаданные, ссылки, скрипты, заголовки и видимый текст."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.has_html_lang = False
        self.lang = ""
        self.has_title = False
        self.title = ""
        self._in_title = False
        self._title_parts: list[str] = []
        self.metas: list[tuple[str, str]] = []
        self.links: list[dict[str, str]] = []
        self.scripts: list[dict] = []
        self._script: dict | None = None
        self.imgs: list[dict[str, str]] = []
        self.h1_count = 0
        self.headings: list[tuple[int, str]] = []
        self._heading: tuple[int, list[str]] | None = None
        self._skip_depth = 0
        self._text_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: (value or "") for name, value in attrs}
        if tag == "html":
            if "lang" in data:
                self.has_html_lang = True
                self.lang = data["lang"]
        elif tag == "title":
            self.has_title = True
            self._in_title = True
            self._title_parts = []
        elif tag == "meta":
            key = data.get("name") or data.get("property")
            if key:
                self.metas.append((key.lower(), data.get("content") or ""))
        elif tag == "link":
            self.links.append(data)
        elif tag == "script":
            entry = {"attrs": data, "text": ""}
            self.scripts.append(entry)
            self._script = entry
            self._skip_depth += 1
        elif tag == "style":
            self._skip_depth += 1
        elif tag == "img":
            self.imgs.append(data)
        elif tag == "h1":
            self.h1_count += 1
        elif tag in ("h2", "h3"):
            self._heading = (int(tag[1]), [])

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self._in_title = False
            self.title = _norm("".join(self._title_parts))
        elif tag == "script":
            self._script = None
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag == "style":
            self._skip_depth = max(0, self._skip_depth - 1)
        elif tag in ("h2", "h3") and self._heading is not None:
            level, parts = self._heading
            if level == int(tag[1]):
                self.headings.append((level, _norm("".join(parts))))
                self._heading = None

    def handle_data(self, data: str) -> None:
        if self._in_title:
            self._title_parts.append(data)
            return
        if self._script is not None:
            self._script["text"] += data
            return
        if self._heading is not None:
            self._heading[1].append(data)
        if self._skip_depth == 0:
            self._text_parts.append(data)

    def visible_text(self) -> str:
        return _norm("".join(self._text_parts))


def _front_matter(text: str) -> dict[str, str]:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    meta: dict[str, str] = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip()
    return meta


def _content_meta(root: Path) -> dict[str, dict]:
    """Метаданные контента по маршруту: только `updated` и `noindex`."""
    result: dict[str, dict] = {}
    content_dir = root / "content"
    if not content_dir.is_dir():
        return result
    for md in sorted(content_dir.rglob("*.md"), key=lambda item: item.as_posix()):
        try:
            meta = _front_matter(md.read_text(encoding="utf-8"))
        except OSError:
            continue
        parts = list(md.relative_to(content_dir).with_suffix("").parts)
        if parts and parts[-1] == "index":
            parts = parts[:-1]
        route = "/" + "/".join(parts) + "/" if parts else "/"
        result[route] = {
            "updated": (meta.get("updated") or "").strip(),
            "noindex": (meta.get("noindex") or "").strip().lower() == "true",
        }
    return result


def _route_from_rel(rel: str) -> str:
    if rel == "index.html":
        return "/"
    if rel == "404.html":
        return "/404.html"
    if rel.endswith("/index.html"):
        return "/" + rel[:-len("index.html")]
    return "/" + rel


def _route_class(route: str) -> str:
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


def _valid_site_url(value: object) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    if any(ch.isspace() for ch in value):
        return False
    lowered = value.lower()
    if not (lowered.startswith("http://") or lowered.startswith("https://")):
        return False
    if value.endswith("/"):
        return False
    rest = value[8:] if lowered.startswith("https://") else value[7:]
    host = re.split(r"[/?#]", rest, maxsplit=1)[0]
    return bool(host)


def _load_site(site_path: Path, findings: list[str]) -> dict | None:
    if not site_path.is_file():
        _add(findings, "site.json", "файл", "файл site.json не найден")
        return None
    try:
        data = json.loads(site_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _add(findings, "site.json", "файл", f"site.json не читается как JSON: {exc}")
        return None
    if not isinstance(data, dict):
        _add(findings, "site.json", "файл", "site.json должен быть JSON-объектом")
        return None
    if not _valid_site_url(data.get("url")):
        _add(findings, "site.json", "файл",
             f"url должен быть адресом http/https без завершающего /: {data.get('url')!r}")
        return None
    return data


def _first_meta(parser: _PageParser, key: str) -> str | None:
    for meta_key, value in parser.metas:
        if meta_key == key:
            return value
    return None


def _has_noindex(parser: _PageParser) -> bool:
    for meta_key, value in parser.metas:
        if meta_key == "robots" and "noindex" in value.lower().split():
            return True
    return False


def _rfc822(updated: str) -> str:
    try:
        value = date.fromisoformat(updated)
    except ValueError:
        return ""
    return (f"{calendar.day_abbr[value.weekday()]}, {value.day:02d} "
            f"{calendar.month_abbr[value.month]} {value.year:04d} 00:00:00 +0000")


def _parse_jsonld(parser: _PageParser) -> tuple[dict[str, list[dict]] | None, str]:
    scripts = [item for item in parser.scripts
               if (item["attrs"].get("type") or "").lower() == "application/ld+json"]
    if not scripts:
        return None, "нет script type=application/ld+json"
    raw = scripts[0]["text"].strip()
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        return None, f"JSON-LD не разбирается: {exc}"
    if not isinstance(data, dict):
        return None, "JSON-LD должен быть объектом"
    if data.get("@context") != "https://schema.org":
        return None, f"@context={data.get('@context')!r}, ожидается https://schema.org"
    graph = data.get("@graph")
    if not isinstance(graph, list):
        return None, "в JSON-LD нет @graph"
    nodes: dict[str, list[dict]] = {}
    for node in graph:
        if isinstance(node, dict) and isinstance(node.get("@type"), str):
            nodes.setdefault(node["@type"], []).append(node)
    return nodes, ""


def _has_type(nodes: dict[str, list[dict]], node_type: str, **fields: object) -> bool:
    for node in nodes.get(node_type, []):
        if all(node.get(key) == value for key, value in fields.items()):
            return True
    return False


def _has_breadcrumb(nodes: dict[str, list[dict]], home: str, canonical: str) -> bool:
    for node in nodes.get("BreadcrumbList", []):
        items = node.get("itemListElement")
        if not isinstance(items, list) or len(items) < 2:
            continue
        first = items[0] if isinstance(items[0], dict) else {}
        last = items[-1] if isinstance(items[-1], dict) else {}
        if first.get("item") == home and last.get("item") == canonical:
            return True
    return False


def _check_jsonld(parser: _PageParser, info: dict, site: dict, cls: str, canonical: str,
                  updated: str, findings: list[str]) -> tuple[bool, bool]:
    """Проверить JSON-LD страницы; вернуть (есть Article, есть FAQPage)."""
    path = info["path"]
    nodes, error = _parse_jsonld(parser)
    if nodes is None:
        _add(findings, path, "jsonld", error)
        return False, False
    has_article = "Article" in nodes
    has_faq = "FAQPage" in nodes
    site_url = str(site["url"])
    home = site_url + "/"
    site_name = str(site.get("name") or "")
    if not _has_type(nodes, "WebSite", **{"name": site_name, "url": home}):
        _add(findings, path, "jsonld", "нет WebSite с name и url сайта")
    if cls == "main":
        if not _has_type(nodes, "Organization", **{"name": site_name, "url": home}):
            _add(findings, path, "jsonld", "нет Organization с name и url сайта")
    elif cls in ("page", "article", "collection"):
        if not _has_breadcrumb(nodes, home, canonical):
            _add(findings, path, "jsonld", "нет BreadcrumbList с Главной и текущей страницей")
    if cls == "article":
        expected = {"headline": info["title"], "description": info["description"] or "",
                    "dateModified": updated, "datePublished": updated}
        article_ok = False
        for node in nodes.get("Article", []):
            page_ref = node.get("mainEntityOfPage")
            if (all(node.get(key) == value for key, value in expected.items())
                    and isinstance(page_ref, dict) and page_ref.get("@id") == canonical):
                article_ok = True
                break
        if not article_ok:
            _add(findings, path, "jsonld",
                 "нет Article с headline, description, датами и mainEntityOfPage для страницы")
    if cls == "collection":
        if not _has_type(nodes, "CollectionPage", url=canonical):
            _add(findings, path, "jsonld", "нет CollectionPage с url страницы")
        itemlist_ok = any(
            isinstance(node.get("itemListElement"), list)
            and node.get("numberOfItems") == len(node["itemListElement"])
            for node in nodes.get("ItemList", []))
        if not itemlist_ok:
            _add(findings, path, "jsonld", "нет ItemList с numberOfItems по itemListElement")
    return has_article, has_faq


def _check_faq(parser: _PageParser, info: dict, has_faq: bool, findings: list[str]) -> None:
    path = info["path"]
    faq_index = -1
    for index, (level, text) in enumerate(parser.headings):
        if level == 2 and text.casefold() == "частые вопросы":
            faq_index = index
            break
    visible_faq = faq_index != -1
    if visible_faq and not has_faq:
        _add(findings, path, "faq", "есть раздел «Частые вопросы», но нет FAQPage в JSON-LD")
    if has_faq and not visible_faq:
        _add(findings, path, "faq", "есть FAQPage, но нет видимого заголовка «Частые вопросы»")
    if visible_faq:
        h3_count = 0
        for level, _text in parser.headings[faq_index + 1:]:
            if level == 2:
                break
            if level == 3:
                h3_count += 1
        if h3_count < 2:
            _add(findings, path, "faq",
                 f"в разделе «Частые вопросы» вопросов h3: {h3_count}, нужно не меньше двух")
    nodes, _error = _parse_jsonld(parser)
    if nodes is None:
        return
    visible = parser.visible_text().casefold()
    for node in nodes.get("FAQPage", []):
        questions = node.get("mainEntity")
        count = len(questions) if isinstance(questions, list) else 0
        if not isinstance(questions, list) or count < 2:
            _add(findings, path, "faq", f"в FAQPage вопросов: {count}, нужно не меньше двух")
            continue
        for question in questions:
            if not isinstance(question, dict):
                _add(findings, path, "faq", "вопрос FAQPage не объект")
                continue
            name = str(question.get("name") or "").strip()
            answer = question.get("acceptedAnswer")
            answer_text = str(answer.get("text") or "").strip() if isinstance(answer, dict) else ""
            if not name:
                _add(findings, path, "faq", "пустой name вопроса в FAQPage")
            elif " ".join(name.casefold().split()) not in visible:
                _add(findings, path, "faq",
                     f"вопрос {name!r} не найден в видимом тексте страницы")
            if not answer_text:
                _add(findings, path, "faq", f"пустой acceptedAnswer.text у вопроса {name!r}")


def _check_page(info: dict, site: dict, content_meta: dict, findings: list[str],
                first_titles: dict[str, str], first_descriptions: dict[str, str]) -> tuple[bool, bool]:
    parser: _PageParser = info["parser"]
    path = info["path"]
    route = info["route"]
    cls = info["cls"]
    site_url = str(site["url"])
    site_name = str(site.get("name") or "")
    lang = str(site.get("lang") or "ru") or "ru"
    canonical = site_url + route
    title = info["title"]
    description = info["description"]

    if not parser.has_title:
        _add(findings, path, "title", "нет тега title")
    elif not title:
        _add(findings, path, "title", "пустой тег title")
    elif not 10 <= len(title) <= 70:
        _add(findings, path, "title", f"длина title {len(title)} вне 10–70: {title!r}")
    if title:
        if title in first_titles:
            _add(findings, path, "title",
                 f"дубль title {title!r}, впервые у {first_titles[title]}")
        else:
            first_titles[title] = path

    if description is None:
        _add(findings, path, "description", "нет meta name=description")
    elif not description.strip():
        _add(findings, path, "description", "пустое значение description")
    elif not 50 <= len(description) <= 200:
        _add(findings, path, "description",
             f"длина description {len(description)} вне 50–200: {description!r}")
    if description:
        if description in first_descriptions:
            _add(findings, path, "description",
                 f"дубль description, впервые у {first_descriptions[description]}")
        else:
            first_descriptions[description] = path

    canon_links = [link for link in parser.links
                   if "canonical" in (link.get("rel") or "").lower().split()]
    if not canon_links:
        _add(findings, path, "canonical", "нет link rel=canonical")
    elif len(canon_links) > 1:
        _add(findings, path, "canonical",
             f"link rel=canonical встречается {len(canon_links)} раз")
    else:
        href = canon_links[0].get("href") or ""
        if href != canonical:
            _add(findings, path, "canonical", f"href {href!r} не равен {canonical!r}")

    if parser.h1_count != 1:
        _add(findings, path, "h1", f"элементов h1: {parser.h1_count}, ожидается 1")

    if not parser.has_html_lang:
        _add(findings, path, "lang", "у элемента html нет атрибута lang")
    elif parser.lang != lang:
        _add(findings, path, "lang", f"lang={parser.lang!r}, ожидается {lang!r}")

    og_type = "article" if cls == "article" else "website"
    for prop, expected in (
        ("og:title", title),
        ("og:description", description or ""),
        ("og:url", canonical),
        ("og:type", og_type),
        ("og:site_name", site_name),
        ("og:locale", "ru_RU"),
    ):
        actual = _first_meta(parser, prop)
        if actual is None:
            _add(findings, path, "og", f"нет meta {prop}")
        elif actual != expected:
            _add(findings, path, "og", f"{prop}={actual!r}, ожидается {expected!r}")

    twitter = _first_meta(parser, "twitter:card")
    if twitter is None:
        _add(findings, path, "twitter", "нет meta name=twitter:card")
    elif twitter != "summary":
        _add(findings, path, "twitter", f"twitter:card={twitter!r}, ожидается 'summary'")

    updated = content_meta.get(route, {}).get("updated", "")
    has_article, has_faq = _check_jsonld(parser, info, site, cls, canonical, updated, findings)
    _check_faq(parser, info, has_faq, findings)

    for img in parser.imgs:
        missing = [attr for attr in ("alt", "width", "height")
                   if not (img.get(attr) or "").strip()]
        if missing:
            _add(findings, path, "img",
                 f"у img пусты или отсутствуют атрибуты: {', '.join(missing)}")

    content_info = content_meta.get(route, {})
    if route == "/404.html" or content_info.get("noindex"):
        if not info["noindex_meta"]:
            _add(findings, path, "noindex", "страница должна иметь meta robots noindex")
    elif info["noindex_meta"]:
        _add(findings, path, "noindex", "meta robots noindex у индексируемой страницы")

    for link in parser.links:
        if "canonical" in (link.get("rel") or "").lower().split():
            continue
        href = link.get("href") or ""
        if href.lower().startswith(("http://", "https://")):
            _add(findings, path, "external-asset", f"внешний ресурс link href={href}")
    for script in parser.scripts:
        src = script["attrs"].get("src") or ""
        if src.lower().startswith(("http://", "https://")):
            _add(findings, path, "external-asset", f"внешний скрипт src={src}")

    return has_article, has_faq


def _qname(name: str) -> str:
    """Квалифицированное имя элемента Sitemap в namespace `SITEMAP_NS`."""
    return "{" + SITEMAP_NS + "}" + name


def _check_sitemap(dist: Path, site_url: str, page_infos: list[dict],
                   content_meta: dict, findings: list[str]) -> int:
    path = dist / "sitemap.xml"
    if not path.is_file():
        return 0
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError) as exc:
        _add(findings, "dist/sitemap.xml", "sitemap", f"не парсится: {exc}")
        return 0
    if root.tag != _qname("urlset"):
        _add(findings, "dist/sitemap.xml", "sitemap",
             f"корень {root.tag!r}, ожидается urlset с namespace {SITEMAP_NS}")
        return 0
    entries: list[tuple[str, str | None]] = []
    for url_el in root.findall(_qname("url")):
        loc = (url_el.findtext(_qname("loc")) or "").strip()
        lastmod_el = url_el.find(_qname("lastmod"))
        lastmod = None if lastmod_el is None else (lastmod_el.text or "").strip()
        entries.append((loc, lastmod))
    indexed = [info for info in page_infos
               if info["rel"] != "404.html" and not info["noindex_meta"]]
    expected = {site_url + info["route"]: info for info in indexed}
    seen: set[str] = set()
    for loc, lastmod in entries:
        if loc in seen:
            _add(findings, "dist/sitemap.xml", "sitemap", f"повтор loc: {loc}")
            continue
        seen.add(loc)
        if loc not in expected:
            _add(findings, "dist/sitemap.xml", "sitemap", f"лишний loc: {loc}")
            continue
        info = expected[loc]
        updated = content_meta.get(info["route"], {}).get("updated", "")
        if lastmod is not None:
            if not updated:
                _add(findings, "dist/sitemap.xml", "sitemap",
                     f"lastmod у страницы без updated: {loc}")
            elif lastmod != updated:
                _add(findings, "dist/sitemap.xml", "sitemap",
                     f"lastmod {lastmod!r} не равен updated {updated!r}: {loc}")
    for loc in sorted(expected):
        if loc not in seen:
            _add(findings, "dist/sitemap.xml", "sitemap", f"нет loc: {loc}")
    return len(entries)


def _check_robots(dist: Path, site_url: str, findings: list[str]) -> None:
    path = dist / "robots.txt"
    if not path.is_file():
        return
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        _add(findings, "dist/robots.txt", "robots", f"не читается: {exc}")
        return
    lines = [line.strip() for line in text.splitlines()]
    for required in ("User-agent: *", "Allow: /", f"Sitemap: {site_url}/sitemap.xml"):
        if required not in lines:
            _add(findings, "dist/robots.txt", "robots", f"нет строки {required!r}")


def _check_feed(dist: Path, site: dict, page_infos: list[dict],
                content_meta: dict, findings: list[str]) -> None:
    path = dist / "feed.xml"
    if not path.is_file():
        return
    try:
        root = ET.fromstring(path.read_text(encoding="utf-8"))
    except (OSError, ET.ParseError) as exc:
        _add(findings, "dist/feed.xml", "feed", f"не парсится: {exc}")
        return
    if root.tag != "rss" or root.get("version") != "2.0":
        _add(findings, "dist/feed.xml", "feed", "корень должен быть rss с version=2.0")
        return
    channel = root.find("channel")
    if channel is None:
        _add(findings, "dist/feed.xml", "feed", "нет элемента channel")
        return
    for tag in ("title", "link", "description"):
        if not (channel.findtext(tag) or "").strip():
            _add(findings, "dist/feed.xml", "feed", f"пустой channel/{tag}")
    titles = {info["route"]: info["title"] for info in page_infos}
    site_url = str(site["url"])
    expected: dict[str, dict] = {}
    for route, meta in sorted(content_meta.items()):
        if _route_class(route) != "article" or not route.startswith("/stati/"):
            continue
        if meta.get("noindex"):
            continue
        url = site_url + route
        expected[url] = {"url": url, "updated": meta.get("updated", ""),
                         "title": titles.get(route, "")}
    expected_order = [item["url"] for item in sorted(
        sorted(expected.values(), key=lambda entry: entry["url"]),
        key=lambda entry: entry["updated"], reverse=True)]
    seen: list[str] = []
    for item in channel.findall("item"):
        fields = {tag: (item.findtext(tag) or "").strip()
                  for tag in ("title", "link", "guid", "description", "pubDate")}
        link = fields["link"]
        if link in seen:
            _add(findings, "dist/feed.xml", "feed", f"повтор item: {link!r}")
            continue
        seen.append(link)
        entry = expected.get(link)
        if entry is None:
            _add(findings, "dist/feed.xml", "feed", f"лишний item: {link!r}")
            continue
        if fields["guid"] != link:
            _add(findings, "dist/feed.xml", "feed",
                 f"guid {fields['guid']!r} не равен canonical {link!r}")
        if fields["title"] != entry["title"]:
            _add(findings, "dist/feed.xml", "feed",
                 f"title item {fields['title']!r} не равен title страницы "
                 f"{entry['title']!r}: {link}")
        pub_date = _rfc822(entry["updated"])
        if fields["pubDate"] != pub_date:
            _add(findings, "dist/feed.xml", "feed",
                 f"pubDate {fields['pubDate']!r} не соответствует updated "
                 f"{entry['updated']!r}: {link}")
    for url in expected:
        if url not in seen:
            _add(findings, "dist/feed.xml", "feed", f"пропал item статьи: {url}")
    if len(seen) == len(expected) and set(seen) == set(expected) and seen != expected_order:
        _add(findings, "dist/feed.xml", "feed",
             "порядок item не по updated убыванию (при равенстве — canonical по возрастанию)")


def audit(root: Path) -> tuple[list[str], str]:
    findings: list[str] = []
    site = _load_site(root / "site.json", findings)
    if site is None:
        return findings, ""
    dist = root / "dist"
    html_files = (sorted(dist.rglob("*.html"), key=lambda item: item.relative_to(dist).as_posix())
                  if dist.is_dir() else [])
    if not html_files:
        _add(findings, "dist", "файл", "каталог dist не найден или в нём нет HTML-страниц")
        return findings, ""
    for name in ("sitemap.xml", "robots.txt", "feed.xml", "404.html"):
        if not (dist / name).is_file():
            _add(findings, f"dist/{name}", "файл", "файл не найден")

    content_meta = _content_meta(root)
    site_url = str(site["url"])
    page_infos: list[dict] = []
    for path in html_files:
        rel = path.relative_to(dist).as_posix()
        parser = _PageParser()
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
        parser.close()
        route = _route_from_rel(rel)
        page_infos.append({
            "path": f"dist/{rel}",
            "rel": rel,
            "route": route,
            "cls": _route_class(route),
            "parser": parser,
            "title": parser.title,
            "description": _first_meta(parser, "description"),
            "noindex_meta": _has_noindex(parser),
        })

    first_titles: dict[str, str] = {}
    first_descriptions: dict[str, str] = {}
    article_pages = 0
    faq_pages = 0
    for info in page_infos:
        has_article, has_faq = _check_page(info, site, content_meta, findings,
                                           first_titles, first_descriptions)
        article_pages += 1 if has_article else 0
        faq_pages += 1 if has_faq else 0

    indexed_count = _check_sitemap(dist, site_url, page_infos, content_meta, findings)
    _check_robots(dist, site_url, findings)
    _check_feed(dist, site, page_infos, content_meta, findings)

    if findings:
        return findings, ""
    summary = (f"seo_audit: ok — страниц: {len(page_infos)}, индексируемых: {indexed_count}, "
               f"карточек Article: {article_pages}, FAQPage: {faq_pages}")
    return findings, summary


def main() -> int:
    _setup_stdio()
    findings, summary = audit(Path(__file__).resolve().parent.parent)
    if findings:
        for line in findings:
            print(line)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
