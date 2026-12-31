# -*- coding: utf-8 -*-
"""Тесты шага 28-S4: SEO-вывод каркаса `seo-affiliate` и машинные гейты.

Чёрный ящик: проект генерируется CLI в `tmp_path`, сборка и скрипты
`scripts/seo_audit.py` / `scripts/check_links.py` запускаются подпроцессами.
Позитив — свежий проект с двумя партнёрами проходит оба гейта; мутации
исходников и `dist` проверяют каждое правило обоих гейтов.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli

BASE = ["--stack", "seo-affiliate", "--partner", "ozon,aviasales",
        "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид"]
SITE_URL = "https://example.ru"

AUDIT_RULES = {"файл", "title", "description", "canonical", "h1", "lang", "og",
               "twitter", "jsonld", "faq", "img", "noindex", "sitemap", "robots",
               "feed", "external-asset"}
LINK_RULES = {"файл", "href", "scheme", "link", "anchor", "orphan"}

JSONLD_RE = re.compile(r'<script type="application/ld\+json">\s*(.*?)\s*</script>', re.S)
ITEM_RE = re.compile(r"\s*<item>.*?</item>", re.S)

ARTICLE = """---
title: Как выбрать партнёрскую программу
description: Пошагово разбираем, на что смотреть при выборе партнёрской программы и какие условия проверять.
updated: 2026-12-27
---

## Частые вопросы

### На что смотреть в первую очередь

На условия выплат, сроки и правила участия в программе.

### Где проверить условия

На официальном сайте партнёрской программы в дату проверки.
"""

SECOND_ARTICLE = """---
title: Вторая статья о партнёрских программах
description: Второе описание для проверки порядка элементов в RSS-ленте и sitemap сайта.
updated: 2026-12-20
---

## О чём статья

Текст второй статьи для проверки порядка элементов в ленте.
"""


def _parse(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _disable_project(monkeypatch) -> None:
    monkeypatch.setattr(cli.proj, "configured_project_root", lambda: None)

    def boom():
        raise AssertionError("ветка каркаса не должна искать проект")

    monkeypatch.setattr(cli.proj, "find_project", boom)
    for key in ("PIPELINE_PROJECT_ROOT", "PIPELINE_REPO"):
        monkeypatch.delenv(key, raising=False)


def _project(tmp_path: Path, monkeypatch, capsys, name: str = "gid",
             extra: list[str] | None = None,
             files: dict[str, str] | None = None) -> Path:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    target = tmp_path / name
    code = cli.run(_parse(["start", "--scaffold", str(target),
                           *(BASE if extra is None else extra)]))
    captured = capsys.readouterr()
    assert code == 0, (captured.out, captured.err)
    for relative, text in (files or {}).items():
        path = target / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return target


def _sub(cmd: list[str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def _build(project: Path) -> subprocess.CompletedProcess:
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return result


def _audit(project: Path) -> subprocess.CompletedProcess:
    return _sub([sys.executable, "scripts/seo_audit.py"], project)


def _links(project: Path) -> subprocess.CompletedProcess:
    return _sub([sys.executable, "scripts/check_links.py"], project)


def _findings(result: subprocess.CompletedProcess) -> list[tuple[str, str, str]]:
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "Traceback" not in result.stderr, result.stderr
    rows: list[tuple[str, str, str]] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split(": ", 2)
        assert len(parts) == 3, line
        rows.append((parts[0], parts[1], parts[2]))
    assert rows, (result.stdout, result.stderr)
    return rows


def _assert_format(project: Path, rows: list[tuple[str, str, str]],
                   allowed: set[str]) -> None:
    for file_part, rule_part, _message in rows:
        assert rule_part in allowed, rule_part
        assert not file_part.startswith("/") and "\\" not in file_part, file_part
        assert (project / file_part).is_file(), file_part


def _assert_ok(result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 0, (result.stdout, result.stderr)
    return result.stdout.strip()


def _jsonld(text: str) -> dict[str, dict]:
    match = JSONLD_RE.search(text)
    assert match, "нет script type=application/ld+json"
    data = json.loads(match.group(1))
    assert data.get("@context") == "https://schema.org"
    return {node["@type"]: node for node in data["@graph"]}


def _stand(tmp_path: Path, monkeypatch, capsys, name: str = "stand",
           files: dict[str, str] | None = None) -> Path:
    project = _project(tmp_path, monkeypatch, capsys, name=name,
                       files=files or {"content/stati/kak-vybrat.md": ARTICLE})
    _build(project)
    return project


# --- «Готово =» A: свежий проект с двумя партнёрами ---------------------------------

def test_ready_project_passes_both_gates(tmp_path: Path, monkeypatch,
                                         capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    result = _build(project)
    assert "Собрано страниц: 13" in result.stdout

    audit = _assert_ok(_audit(project))
    assert audit == ("seo_audit: ok — страниц: 13, индексируемых: 12, "
                     "карточек Article: 3, FAQPage: 3")
    links = _assert_ok(_links(project))
    assert links.startswith("check_links: ok — страниц: 13, ссылок: ")
    assert links.endswith(", сирот: 0")
    match = re.search(r"ссылок: (\d+)", links)
    assert match is not None, links
    refs = int(match.group(1))
    assert refs > 0

    tests = _sub([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                 project)
    assert tests.returncode == 0, (tests.stdout, tests.stderr)
    assert "OK" in tests.stderr
    assert "test_seo" in tests.stderr

    dist = project / "dist"
    for name in ("sitemap.xml", "robots.txt", "feed.xml", "404.html"):
        assert (dist / name).is_file(), name
    assert "test_seo" in tests.stderr

    sitemap = (dist / "sitemap.xml").read_text(encoding="utf-8")
    locs = re.findall(r"<loc>([^<]+)</loc>", sitemap)
    assert locs == [
        SITE_URL + "/",
        SITE_URL + "/kak-my-proveryaem/",
        SITE_URL + "/kontakty/",
        SITE_URL + "/o-proekte/",
        SITE_URL + "/politika-konfidencialnosti/",
        SITE_URL + "/programy/",
        SITE_URL + "/programy/aviasales/",
        SITE_URL + "/programy/ozon/",
        SITE_URL + "/reklama-i-partnerskie-ssylki/",
        SITE_URL + "/soglasie-na-obrabotku/",
        SITE_URL + "/stati/",
        SITE_URL + "/stati/kak-vybrat-partnerskuyu-programmu/",
    ]
    assert "404.html" not in sitemap
    assert "<lastmod>2026-12-26</lastmod>" in sitemap

    index = (dist / "index.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://example.ru/">' in index
    assert '<meta property="og:type" content="website">' in index
    assert '<meta name="twitter:card" content="summary">' in index
    index_ld = _jsonld(index)
    assert "WebSite" in index_ld and "Organization" in index_ld
    assert index_ld["WebSite"]["url"] == SITE_URL + "/"
    assert index_ld["Organization"]["url"] == SITE_URL + "/"
    assert "mc.yandex.ru" not in index
    assert "window.METRIKA_ID" not in index

    ozon = (dist / "programy" / "ozon" / "index.html").read_text(encoding="utf-8")
    assert '<meta property="og:type" content="article">' in ozon
    ozon_ld = _jsonld(ozon)
    assert "Article" in ozon_ld and "BreadcrumbList" in ozon_ld
    assert ozon_ld["Article"]["headline"] == "Ozon — обзор партнёрской программы"
    assert ozon_ld["Article"]["dateModified"] == "2026-12-26"

    listing = (dist / "programy" / "index.html").read_text(encoding="utf-8")
    listing_ld = _jsonld(listing)
    assert listing_ld["CollectionPage"]["url"] == SITE_URL + "/programy/"
    assert listing_ld["ItemList"]["numberOfItems"] == 2

    not_found = (dist / "404.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in not_found
    assert '<link rel="canonical" href="https://example.ru/404.html">' in not_found
    nf_ld = _jsonld(not_found)
    assert "WebSite" in nf_ld and "BreadcrumbList" in nf_ld
    for absent in ("Organization", "Article", "FAQPage"):
        assert absent not in nf_ld
    crumbs = nf_ld["BreadcrumbList"]["itemListElement"]
    assert crumbs[0]["item"] == SITE_URL + "/"
    assert crumbs[-1]["item"] == SITE_URL + "/404.html"


# --- «Готово =» B: дубль title и битая внутренняя ссылка ----------------------------

def test_duplicate_title_and_broken_link_fail_both_gates(tmp_path: Path, monkeypatch,
                                                         capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    index_md = project / "content" / "index.md"
    text = index_md.read_text(encoding="utf-8")
    text = re.sub(r"^title: .*$", "title: Ozon — обзор партнёрской программы",
                  text, count=1, flags=re.M)
    text += "\n[Нет](/net-takoy/)\n"
    index_md.write_text(text, encoding="utf-8")
    _build(project)

    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    title_rows = [row for row in rows if row[1] == "title"]
    assert title_rows, rows
    assert any("dist/index.html" in row[2] for row in title_rows), title_rows
    assert all(row[0].endswith(".html") for row in title_rows)

    link_rows = _findings(_links(project))
    _assert_format(project, link_rows, LINK_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "link"
               and "/net-takoy/" in row[2] for row in link_rows), link_rows


def test_description_out_of_range(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    index_md = project / "content" / "index.md"
    text = re.sub(r"^description: .*$", "description: Коротко",
                  index_md.read_text(encoding="utf-8"), count=1, flags=re.M)
    index_md.write_text(text, encoding="utf-8")
    _build(project)
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "description"
               for row in rows), rows


# --- мутации готового dist ---------------------------------------------------------

def test_missing_canonical(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    page = project / "dist" / "index.html"
    text = re.sub(r'<link rel="canonical"[^>]*>\n', "", page.read_text(encoding="utf-8"),
                  count=1)
    assert "rel=\"canonical\"" not in text
    page.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "canonical"
               for row in rows), rows


def test_two_h1(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    page = project / "dist" / "index.html"
    text = page.read_text(encoding="utf-8").replace(
        "</main>", "<h1>Второй заголовок</h1>\n</main>", 1)
    page.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[1] == "h1" and row[0] == "dist/index.html" for row in rows), rows


def test_broken_anchor(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    index_md = project / "content" / "index.md"
    index_md.write_text(index_md.read_text(encoding="utf-8")
                        + "\n[Нет](/programy/ozon/#net-ankora)\n", encoding="utf-8")
    _build(project)
    rows = _findings(_links(project))
    _assert_format(project, rows, LINK_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "anchor" for row in rows), rows


def test_orphan_page(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys, files={
        "content/ne-link.md": (
            "---\n"
            "title: Страница без ссылок\n"
            "description: Описание страницы, на которую нет ни одной ссылки с других страниц сайта.\n"
            "updated: 2026-12-26\n"
            "---\n\nТекст.\n"),
    })
    _build(project)
    rows = _findings(_links(project))
    _assert_format(project, rows, LINK_RULES)
    assert any(row[0] == "dist/ne-link/index.html" and row[1] == "orphan"
               for row in rows), rows
    assert _audit(project).returncode == 0


def test_empty_href_and_bad_scheme(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    page = project / "dist" / "index.html"
    original = page.read_text(encoding="utf-8")

    page.write_text(original.replace(
        "</main>", '<a href="">пусто</a>\n</main>', 1), encoding="utf-8")
    rows = _findings(_links(project))
    _assert_format(project, rows, LINK_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "href" for row in rows), rows

    page.write_text(original.replace(
        "</main>", '<a href="javascript:alert(1)">скрипт</a>\n</main>', 1),
        encoding="utf-8")
    rows = _findings(_links(project))
    _assert_format(project, rows, LINK_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "scheme" for row in rows), rows


def test_external_schemes_are_allowed(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    index_md = project / "content" / "index.md"
    index_md.write_text(index_md.read_text(encoding="utf-8")
                        + "\n[Сайт](https://example.org/полезно) "
                          "[Почта](mailto:owner@example.ru) "
                          "[Телефон](tel:+70000000000)\n", encoding="utf-8")
    _build(project)
    assert _links(project).returncode == 0


def test_img_without_attributes(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    page = project / "dist" / "index.html"
    original = page.read_text(encoding="utf-8")

    page.write_text(original.replace(
        "</main>", '<img src="/static/site.css">\n</main>', 1), encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "img" for row in rows), rows

    page.write_text(original.replace(
        "</main>", '<img src="/static/site.css" alt="Схема" width="100">\n</main>', 1),
        encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "img"
               and "height" in row[2] for row in rows), rows


def test_page_missing_from_sitemap(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys)
    sitemap_path = project / "dist" / "sitemap.xml"
    text = re.sub(r"\s*<url>\s*<loc>https://example\.ru/stati/kak-vybrat/</loc>.*?</url>",
                  "", sitemap_path.read_text(encoding="utf-8"), flags=re.S)
    assert "/stati/kak-vybrat/\x3c/loc\x3e" not in text
    sitemap_path.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/sitemap.xml" and row[1] == "sitemap"
               and "kak-vybrat" in row[2] for row in rows), rows


def test_noindex_page_in_sitemap(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    sitemap_path = project / "dist" / "sitemap.xml"
    text = sitemap_path.read_text(encoding="utf-8").replace(
        "</urlset>",
        "  <url>\n    <loc>https://example.ru/404.html</loc>\n  </url>\n</urlset>", 1)
    sitemap_path.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/sitemap.xml" and row[1] == "sitemap"
               and "404.html" in row[2] for row in rows), rows


def test_robots_without_sitemap_line(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    robots = project / "dist" / "robots.txt"
    text = "\n".join(line for line in robots.read_text(encoding="utf-8").splitlines()
                     if not line.startswith("Sitemap:"))
    robots.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/robots.txt" and row[1] == "robots" for row in rows), rows


def test_external_stylesheet_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    page = project / "dist" / "index.html"
    page.write_text(page.read_text(encoding="utf-8").replace(
        "</head>",
        '<link rel="stylesheet" href="https://cdn.example.com/site.css">\n</head>', 1),
        encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/index.html" and row[1] == "external-asset"
               and "cdn.example.com" in row[2] for row in rows), rows


# --- статья с FAQ, sitemap и RSS ---------------------------------------------------

def test_article_with_faq_passes_both_gates(tmp_path: Path, monkeypatch,
                                            capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys)
    audit = _assert_ok(_audit(project))
    assert audit == ("seo_audit: ok — страниц: 14, индексируемых: 13, "
                     "карточек Article: 4, FAQPage: 4")
    _assert_ok(_links(project))

    page = (project / "dist" / "stati" / "kak-vybrat" / "index.html").read_text(
        encoding="utf-8")
    match = JSONLD_RE.search(page)
    assert match
    graph = {node["@type"]: node for node in json.loads(match.group(1))["@graph"]}
    assert "Article" in graph and "FAQPage" in graph
    questions = graph["FAQPage"]["mainEntity"]
    assert len(questions) == 2
    for question in questions:
        assert question["name"]
        assert question["name"] in page

    sitemap = (project / "dist" / "sitemap.xml").read_text(encoding="utf-8")
    assert "<loc>https://example.ru/stati/kak-vybrat/</loc>" in sitemap
    assert "<lastmod>2026-12-27</lastmod>" in sitemap

    feed = (project / "dist" / "feed.xml").read_text(encoding="utf-8")
    root = ET.fromstring(feed)
    items = root.findall("channel/item")
    assert len(items) == 2
    assert items[0].findtext("guid") == \
        "https://example.ru/stati/kak-vybrat-partnerskuyu-programmu/"
    assert items[0].findtext("link") == \
        "https://example.ru/stati/kak-vybrat-partnerskuyu-programmu/"
    assert items[0].findtext("pubDate") == "Wed, 30 Dec 2026 00:00:00 +0000"
    assert items[1].findtext("guid") == "https://example.ru/stati/kak-vybrat/"
    assert items[1].findtext("link") == "https://example.ru/stati/kak-vybrat/"
    assert items[1].findtext("pubDate") == "Sun, 27 Dec 2026 00:00:00 +0000"


def test_feed_order_newer_article_first(tmp_path: Path, monkeypatch,
                                        capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys, files={
        "content/stati/kak-vybrat.md": ARTICLE,
        "content/stati/vtoraya.md": SECOND_ARTICLE,
    })
    _assert_ok(_audit(project))
    root = ET.fromstring((project / "dist" / "feed.xml").read_text(encoding="utf-8"))
    links = [item.findtext("link") for item in root.findall("channel/item")]
    assert links == [
        "https://example.ru/stati/kak-vybrat-partnerskuyu-programmu/",
        "https://example.ru/stati/kak-vybrat/",
        "https://example.ru/stati/vtoraya/",
    ]


def test_missing_faqpage_when_section_present(tmp_path: Path, monkeypatch,
                                              capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys)
    page = project / "dist" / "stati" / "kak-vybrat" / "index.html"
    text = page.read_text(encoding="utf-8").replace('"FAQPage"', '"Thing"', 1)
    assert '"FAQPage"' not in text
    page.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/stati/kak-vybrat/index.html" and row[1] == "faq"
               for row in rows), rows


def test_wrong_article_type(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys)
    page = project / "dist" / "stati" / "kak-vybrat" / "index.html"
    text = page.read_text(encoding="utf-8").replace(
        '"@type": "Article"', '"@type": "NewsArticle"', 1)
    assert "NewsArticle" in text
    page.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/stati/kak-vybrat/index.html" and row[1] == "jsonld"
               and "Article" in row[2] for row in rows), rows


def test_article_missing_from_feed(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _stand(tmp_path, monkeypatch, capsys)
    feed = project / "dist" / "feed.xml"
    text = ITEM_RE.sub("", feed.read_text(encoding="utf-8"))
    assert "<item>" not in text
    feed.write_text(text, encoding="utf-8")
    rows = _findings(_audit(project))
    _assert_format(project, rows, AUDIT_RULES)
    assert any(row[0] == "dist/feed.xml" and row[1] == "feed" for row in rows), rows


# --- Метрика, site.url, отсутствие dist --------------------------------------------

def test_metrika_scripts_appear_when_id_set(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    site_path = project / "site.json"
    site = json.loads(site_path.read_text(encoding="utf-8"))
    site["analytics"]["metrika_id"] = "12345678"
    site_path.write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    _build(project)
    index = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert "window.METRIKA_ID" in index
    assert "12345678" in index
    assert "mc.yandex.ru/metrika/tag.js" in index
    assert _audit(project).returncode == 0


def test_site_url_is_required(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    site_path = project / "site.json"
    site = json.loads(site_path.read_text(encoding="utf-8"))
    site.pop("url")
    site_path.write_text(json.dumps(site, ensure_ascii=False, indent=2) + "\n",
                         encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 1, result.stdout
    assert "ошибка:" in result.stderr
    assert "site.json" in result.stderr
    assert "url" in result.stderr
    assert "Traceback" not in result.stderr


def test_missing_dist(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    shutil.rmtree(project / "dist")
    for result in (_audit(project), _links(project)):
        assert result.returncode == 1, result.stdout
        assert "Traceback" not in result.stderr
        first = result.stdout.strip().splitlines()[0]
        assert first.startswith("dist: файл:"), first
