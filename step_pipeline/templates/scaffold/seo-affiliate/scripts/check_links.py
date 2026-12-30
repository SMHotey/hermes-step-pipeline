# -*- coding: utf-8 -*-
"""Гейт внутренних ссылок, анкоров и сирот собранного сайта (`dist/`).

Разбирает HTML-страницы каталога `dist` через `html.parser`, проверяет атрибуты
`href`/`src` (пустые значения, недопустимые схемы, существование цели, якоря `#id`)
и обходит сайт от `dist/index.html` по внутренним ссылкам `a[href]`, находя сирот.
Только stdlib, без сети. Находки печатаются строками `ФАЙЛ: ПРАВИЛО: СООБЩЕНИЕ`;
код 0 — находок нет, код 1 — есть. Запуск без аргументов: `python scripts/check_links.py`.
"""
from __future__ import annotations

import posixpath
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ALLOWED_SCHEMES = ("http", "https", "mailto", "tel")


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


class _LinkParser(HTMLParser):
    """Собрать ссылки `href`/`src`, идентификаторы `id` и ссылки `a[href]` страницы."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.refs: list[tuple[str, str, str]] = []
        self.ids: set[str] = set()
        self.anchors: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        data = {name: (value or "") for name, value in attrs}
        if "id" in data:
            self.ids.add(data["id"])
        for attr in ("href", "src"):
            if attr in data:
                value = data[attr]
                self.refs.append((tag, attr, value))
                if tag == "a" and attr == "href":
                    self.anchors.append(value)


def _classify(value: str) -> str:
    """Класс адреса: external, scheme (недопустимая схема или `//`) либо internal."""
    if value.startswith("//"):
        return "scheme"
    if value.startswith("#"):
        return "internal"
    scheme = urlsplit(value).scheme.lower()
    if scheme:
        return "external" if scheme in ALLOWED_SCHEMES else "scheme"
    return "internal"


def _resolve_path(dist: Path, current_rel: str, address: str) -> tuple[str | None, str | None, str]:
    """Разрешить внутренний адрес: (rel-цель в dist, фрагмент, текст ошибки)."""
    if "#" in address:
        base, fragment = address.split("#", 1)
    else:
        base, fragment = address, None
    base = base.split("?", 1)[0]
    if not base:
        return current_rel, fragment, ""
    if base.startswith("/"):
        candidate = base.lstrip("/")
    else:
        current_dir = posixpath.dirname(current_rel)
        candidate = posixpath.join(current_dir, base) if current_dir else base
    candidate = posixpath.normpath(candidate)
    if candidate == ".":
        candidate = ""
    if candidate == ".." or candidate.startswith("../"):
        return None, fragment, f"выход за корень dist: {address}"
    if base.endswith("/") or candidate == "" or (dist / candidate).is_dir():
        candidate = posixpath.join(candidate, "index.html") if candidate else "index.html"
    if not (dist / candidate).is_file():
        return None, fragment, f"файл не найден: {address}"
    return candidate, fragment, ""


def _check_anchor(findings: list[str], path: str, pages: dict[str, _LinkParser],
                  dist: Path, target_rel: str, fragment: str, value: str) -> None:
    if fragment == "":
        _add(findings, path, "anchor", f"пустой фрагмент: {value!r}")
        return
    target_parser = pages.get(target_rel)
    if target_parser is None:
        if (dist / target_rel).is_file():
            _add(findings, path, "anchor", f"фрагмент у не-HTML цели: {value!r}")
        return
    wanted = unquote(fragment)
    if wanted not in target_parser.ids:
        _add(findings, path, "anchor",
             f"якорь не найден: {value!r} (id {wanted!r} нет в {target_rel})")


def _check_ref(findings: list[str], path: str, pages: dict[str, _LinkParser],
               rel: str, dist: Path, tag: str, attr: str, value: str) -> None:
    if not value.strip():
        _add(findings, path, "href", f"{tag}[{attr}] пустое значение")
        return
    kind = _classify(value)
    if kind == "scheme":
        _add(findings, path, "scheme", f"{tag}[{attr}]={value!r}: недопустимая схема")
        return
    if kind == "external":
        return
    if value.startswith("#"):
        _check_anchor(findings, path, pages, dist, rel, value[1:], value)
        return
    target, fragment, error = _resolve_path(dist, rel, value)
    if error or target is None:
        _add(findings, path, "link", f"{tag}[{attr}]={value!r}: {error}")
        return
    if fragment is not None:
        _check_anchor(findings, path, pages, dist, target, fragment, value)


def _reachable(pages: dict[str, _LinkParser], dist: Path) -> set[str]:
    edges: dict[str, list[str]] = {}
    for rel, parser in pages.items():
        targets: list[str] = []
        for href in parser.anchors:
            if not href.strip() or _classify(href) != "internal":
                continue
            target, _fragment, error = _resolve_path(dist, rel, href)
            if error or target is None or target not in pages:
                continue
            if target not in targets:
                targets.append(target)
        edges[rel] = targets
    seen = {"index.html"}
    queue = ["index.html"]
    while queue:
        current = queue.pop(0)
        for target in edges.get(current, []):
            if target not in seen:
                seen.add(target)
                queue.append(target)
    return seen


def check(root: Path) -> tuple[list[str], str]:
    findings: list[str] = []
    dist = root / "dist"
    html_files = (sorted(dist.rglob("*.html"), key=lambda item: item.relative_to(dist).as_posix())
                  if dist.is_dir() else [])
    if not html_files:
        _add(findings, "dist", "файл", "каталог dist не найден или в нём нет HTML-страниц")
        return findings, ""
    pages: dict[str, _LinkParser] = {}
    for path in html_files:
        rel = path.relative_to(dist).as_posix()
        parser = _LinkParser()
        parser.feed(path.read_text(encoding="utf-8", errors="replace"))
        parser.close()
        pages[rel] = parser
    total_refs = sum(len(parser.refs) for parser in pages.values())

    for rel in sorted(pages):
        parser = pages[rel]
        for tag, attr, value in parser.refs:
            _check_ref(findings, f"dist/{rel}", pages, rel, dist, tag, attr, value)

    if "index.html" not in pages:
        _add(findings, "dist/index.html", "файл",
             "файл не найден, обход достижимости не построен")
    else:
        seen = _reachable(pages, dist)
        for rel in sorted(pages):
            if rel == "404.html":
                continue
            if rel not in seen:
                _add(findings, f"dist/{rel}", "orphan",
                     "страница недостижима из dist/index.html")

    if findings:
        return findings, ""
    summary = (f"check_links: ok — страниц: {len(pages)}, ссылок: {total_refs}, сирот: 0")
    return findings, summary


def main() -> int:
    _setup_stdio()
    findings, summary = check(Path(__file__).resolve().parent.parent)
    if findings:
        for line in findings:
            print(line)
        return 1
    print(summary)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
