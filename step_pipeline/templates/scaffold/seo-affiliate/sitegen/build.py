# -*- coding: utf-8 -*-
"""Сборка статического сайта: front matter, маршруты, авто-страницы и чистый вывод.

Читает `site.json`, `data/nav.json`, `data/partners.json`, `content/**/*.md` и `static/**`,
рендерит HTML через шаблоны `sitegen/templates/` (`string.Template`, плейсхолдеры `$имя`)
и копирует `static/` в `dist/static/`. Сеть не используется.
"""
from __future__ import annotations

import html
import json
import shutil
from pathlib import Path
from string import Template
from typing import Any

try:
    from . import partner_links
    from .markdown import render_markdown
except ImportError:  # pragma: no cover - запуск файлом
    import partner_links  # type: ignore
    from markdown import render_markdown  # type: ignore

TEMPLATES_DIR = Path(__file__).resolve().parent / "templates"
TEMPLATE_FILES = ("base.html", "page.html", "article.html", "program.html", "404.html")


class BuildError(Exception):
    """Ошибка сборки сайта: путь файла и причина, одной строкой для человека."""


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        raise BuildError(f"{path}: не читается файл: {exc}") from exc


def parse_front_matter(text: str, path: Path | str = "") -> tuple[dict[str, str], str]:
    """Отделить front matter (`---` в начале файла) от тела.

    Каждая строка внутри блока делится по первому `:`, значение обрезается по краям;
    значение может содержать `:` (например, `description`). Нет блока — пустые метаданные.
    """
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, normalized
    meta: dict[str, str] = {}
    end = -1
    for index in range(1, len(lines)):
        line = lines[index]
        if line.strip() == "---":
            end = index
            break
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip()
    if end == -1:
        raise BuildError(f"{path}: front matter не закрыт строкой ---")
    return meta, "\n".join(lines[end + 1:])


def _json_file(path: Path) -> Any:
    try:
        return json.loads(_read(path))
    except json.JSONDecodeError as exc:
        raise BuildError(f"{path}: битый JSON: {exc}") from exc


def _load_templates() -> dict[str, str]:
    templates: dict[str, str] = {}
    for name in TEMPLATE_FILES:
        path = TEMPLATES_DIR / name
        if not path.is_file():
            raise BuildError(f"{path}: шаблон не найден")
        templates[name] = _read(path)
    return templates


def _render(template: str, values: dict[str, str]) -> str:
    try:
        return Template(template).substitute(values)
    except (KeyError, ValueError) as exc:
        raise BuildError(f"шаблон страницы: не подставлено значение {exc}") from exc


def _route_for(content_dir: Path, path: Path) -> tuple[list[str], str, str, str]:
    """Путь файла контента -> части маршрута, маршрут, файл вывода и вид страницы."""
    parts = list(path.relative_to(content_dir).with_suffix("").parts)
    if parts and parts[-1] == "index":
        parts = parts[:-1]
    kind = "page"
    if len(parts) >= 2 and parts[0] == "programy":
        kind = "program"
    elif len(parts) >= 2 and parts[0] == "stati":
        kind = "article"
    if parts:
        route = "/" + "/".join(parts) + "/"
        output = "/".join(parts + ["index.html"])
    else:
        route = "/"
        output = "index.html"
    return parts, route, output, kind


def _link_list(items: list[tuple[str, str]], empty_text: str) -> str:
    if not items:
        return f"<p>{html.escape(empty_text)}</p>"
    rows = "".join(
        f'<li><a href="{html.escape(href, quote=True)}">{html.escape(title)}</a></li>'
        for href, title in items)
    return f"<ul>{rows}</ul>"


def _render_base(templates: dict[str, str], *, lang: str, site_name: str, title: str,
                 description: str, robots: str, nav_html: str, body: str) -> str:
    return _render(templates["base.html"], {
        "lang": html.escape(lang, quote=True),
        "site_name": html.escape(site_name),
        "title": html.escape(title),
        "description": html.escape(description, quote=True),
        "robots": robots,
        "nav": nav_html,
        "body": body,
    })


def build(root: Path | str, out: Path | str) -> dict[str, int]:
    """Собрать сайт из `root` в каталог `out`; вернуть счётчики страниц и файлов.

    Каталог вывода пересобирается целиком; каталог, совпадающий с корнем проекта
    или являющийся его предком, отвергается `BuildError` до удаления файлов.
    """
    root_path = Path(root).expanduser().resolve()
    out_path = Path(out).expanduser()
    if not out_path.is_absolute():
        out_path = root_path / out_path
    out_resolved = out_path.resolve()
    if out_resolved == root_path or out_resolved in root_path.parents:
        raise BuildError(
            f"каталог вывода не может быть корнем проекта или его предком: {out_path}")

    site_path = root_path / "site.json"
    if not site_path.is_file():
        raise BuildError(f"{site_path}: файл site.json не найден")
    site = _json_file(site_path)
    if not isinstance(site, dict):
        raise BuildError(f"{site_path}: ожидается JSON-объект")
    site_name = str(site.get("name") or "")
    lang = str(site.get("lang") or "ru")
    site_description = str(site.get("description") or "")

    nav: list[dict] = []
    nav_path = root_path / "data" / "nav.json"
    if nav_path.is_file():
        raw_nav = _json_file(nav_path)
        if isinstance(raw_nav, list):
            nav = [item for item in raw_nav if isinstance(item, dict)]
    nav_items = "".join(
        f'<li><a href="{html.escape(str(item.get("url") or ""), quote=True)}">'
        f'{html.escape(str(item.get("title") or ""))}</a></li>' for item in nav)
    nav_html = f"<nav><ul>{nav_items}</ul></nav>" if nav_items else ""

    try:
        raw_partners = partner_links.load_partners(root_path)
    except partner_links.PartnerError as exc:
        raise BuildError(str(exc)) from exc
    partners = [item for item in raw_partners if isinstance(item, dict)]

    templates = _load_templates()

    content_dir = root_path / "content"
    docs: list[dict[str, Any]] = []
    if content_dir.is_dir():
        for md in sorted(content_dir.rglob("*.md"), key=lambda item: item.as_posix()):
            meta, body = parse_front_matter(_read(md), md)
            title = (meta.get("title") or "").strip()
            if not title:
                raise BuildError(f"{md}: нет title во front matter")
            parts, route, output, kind = _route_for(content_dir, md)
            docs.append({
                "source": md,
                "parts": parts,
                "route": route,
                "output": output,
                "kind": kind,
                "title": title,
                "description": (meta.get("description") or "").strip(),
                "updated": (meta.get("updated") or "").strip(),
                "noindex": (meta.get("noindex") or "").strip().lower() == "true",
                "body": body,
            })

    pages: dict[str, str] = {}
    for doc in docs:
        partial = {"page": "page.html", "article": "article.html",
                   "program": "program.html"}[doc["kind"]]
        try:
            content_html = partner_links.apply(render_markdown(doc["body"]), partners)
        except partner_links.PartnerError as exc:
            source = doc["source"].relative_to(root_path).as_posix()
            raise BuildError(f"{source}: {exc}") from exc
        inner = _render(templates[partial], {
            "title": html.escape(doc["title"]),
            "updated": html.escape(str(doc["updated"])),
            "content": content_html,
        })
        pages[doc["output"]] = _render_base(
            templates, lang=lang, site_name=site_name, title=doc["title"],
            description=str(doc["description"]),
            robots='<meta name="robots" content="noindex">' if doc["noindex"] else "",
            nav_html=nav_html, body=inner)

    program_docs = sorted((d for d in docs if d["kind"] == "program"),
                          key=lambda d: d["route"])
    if partners:
        program_links = [
            (f"/programy/{item.get('id')}/", str(item.get("name") or item.get("id") or ""))
            for item in partners]
    else:
        program_links = [(d["route"], d["title"]) for d in program_docs]
    article_docs = sorted((d for d in docs if d["kind"] == "article"),
                          key=lambda d: d["route"])
    article_links = [(d["route"], d["title"]) for d in article_docs]

    auto_pages = (
        ("programy/index.html", "Партнёрские программы",
         _link_list(program_links, "Программ пока нет.")),
        ("stati/index.html", "Статьи",
         _link_list(article_links, "Статей пока нет.")),
    )
    for output, title, content in auto_pages:
        if output in pages:
            continue
        inner = _render(templates["page.html"], {
            "title": html.escape(title), "updated": "", "content": content})
        pages[output] = _render_base(
            templates, lang=lang, site_name=site_name, title=title,
            description=site_description, robots="", nav_html=nav_html, body=inner)

    not_found_inner = _render(templates["404.html"], {"title": "Страница не найдена"})
    pages["404.html"] = _render_base(
        templates, lang=lang, site_name=site_name, title="Страница не найдена",
        description="", robots='<meta name="robots" content="noindex">',
        nav_html=nav_html, body=not_found_inner)

    if out_path.exists() and not out_path.is_dir():
        raise BuildError(f"каталог вывода — файл, а не каталог: {out_path}")
    static_dir = root_path / "static"
    if out_path.exists():
        shutil.rmtree(out_path)
    out_path.mkdir(parents=True, exist_ok=True)
    for output, text in pages.items():
        target = out_path / output
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
    if static_dir.is_dir():
        shutil.copytree(static_dir, out_path / "static")
    files = sum(1 for item in out_path.rglob("*") if item.is_file())
    return {"pages": len(pages), "files": files}
