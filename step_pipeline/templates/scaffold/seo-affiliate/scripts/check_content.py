# -*- coding: utf-8 -*-
"""Гейт контента проекта: обязательные страницы, front matter, объём, статьи и заглушки.

Проверяет каталог `content/**/*.md` и собранный сайт `dist/`:
- у каждой страницы есть front matter с непустыми `title`, `description` и `updated`
  (дата в формате `YYYY-MM-DD`);
- объём тела: страница — не меньше 100 слов, статья (`content/stati/*.md`) — не меньше 300;
- у статьи не меньше двух разделов `## ` и раздел «Частые вопросы» с двумя вопросами
  `### ` и непустыми ответами;
- обязательные страницы контент-кита есть и в `content/`, и в `dist/`;
- у каждой записи `data/partners.json` есть страница программы в `content` и `dist`;
- в `content` и `dist` нет заглушек: двух подряд открывающих фигурных скобок, слов
  `todo`/`tbd` и `lorem ipsum`.

Только stdlib, без сети и без аргументов командной строки. Корень проекта — родитель
каталога `scripts`. Находки печатаются строками `ФАЙЛ: ПРАВИЛО: СООБЩЕНИЕ`; код 0 —
находок нет (итоговая строка `check_content: ok — N страниц, M статей`), код 1 — есть.
Запуск из корня проекта: `python scripts/check_content.py`.
"""
from __future__ import annotations

import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORD_RE = re.compile(r"[0-9A-Za-zА-Яа-яЁё]+")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
STUB_WORD_RE = re.compile(r"(?i)(?<![a-z])(todo|tbd)(?![a-z])")
OPEN_BRACES = chr(123) * 2
LATIN_STUB = "lorem ipsum"

PAGE_MIN_WORDS = 100
ARTICLE_MIN_WORDS = 300
REQUIRED_PAGES = (
    ("index.md", "dist/index.html", "/"),
    ("o-proekte.md", "dist/o-proekte/index.html", "/o-proekte/"),
    ("kak-my-proveryaem.md", "dist/kak-my-proveryaem/index.html", "/kak-my-proveryaem/"),
    ("kontakty.md", "dist/kontakty/index.html", "/kontakty/"),
    ("politika-konfidencialnosti.md", "dist/politika-konfidencialnosti/index.html",
     "/politika-konfidencialnosti/"),
    ("soglasie-na-obrabotku.md", "dist/soglasie-na-obrabotku/index.html",
     "/soglasie-na-obrabotku/"),
    ("reklama-i-partnerskie-ssylki.md", "dist/reklama-i-partnerskie-ssylki/index.html",
     "/reklama-i-partnerskie-ssylki/"),
)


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


def _plural(count: int, one: str, few: str, many: str) -> str:
    """Русская форма существительного при числе: 1 страница, 2 страницы, 5 страниц."""
    tail = count % 100
    if 11 <= tail <= 14:
        return many
    last = count % 10
    if last == 1:
        return one
    if 2 <= last <= 4:
        return few
    return many


def _is_date(value: str) -> bool:
    if not DATE_RE.match(value):
        return False
    try:
        datetime.date.fromisoformat(value)
    except ValueError:
        return False
    return True


def _parse_front_matter(text: str) -> tuple[dict[str, str] | None, str]:
    """Отделить front matter (`---` с первой строки) от тела; нет блока — `(None, текст)`."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, normalized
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
        return None, normalized
    return meta, "\n".join(lines[end + 1:])


def _stub_problems(text: str) -> list[str]:
    """Найти в тексте заглушки: две открывающие фигурные скобки, `todo`, `tbd`, `lorem ipsum`."""
    problems: list[str] = []
    if OPEN_BRACES in text:
        problems.append("две открывающие фигурные скобки (неподставленный плейсхолдер)")
    match = STUB_WORD_RE.search(text)
    if match:
        problems.append(f"слово-заглушка {match.group(0)!r}")
    if LATIN_STUB in text.casefold():
        problems.append("заглушка lorem ipsum")
    return problems


def _faq_findings(findings: list[str], rel: str, body: str) -> None:
    """Проверить раздел «Частые вопросы» статьи: не меньше двух вопросов с ответами."""
    lines = body.split("\n")
    start = -1
    for index, line in enumerate(lines):
        if line.startswith("## ") and line[3:].strip().casefold() == "частые вопросы":
            start = index + 1
            break
    if start == -1:
        _add(findings, rel, "faq", f"у статьи {rel} нет раздела «## Частые вопросы»")
        return
    end = len(lines)
    for index in range(start, len(lines)):
        if lines[index].startswith("## "):
            end = index
            break
    questions: list[tuple[str, list[str]]] = []
    current: tuple[str, list[str]] | None = None
    for line in lines[start:end]:
        if line.startswith("### "):
            current = (line[4:].strip(), [])
            questions.append(current)
            continue
        if current is None:
            continue
        if line.strip():
            current[1].append(line.strip())
    if len(questions) < 2:
        _add(findings, rel, "faq",
             f"в разделе «Частые вопросы» статьи {rel} вопросов: {len(questions)}, "
             "нужно не меньше двух")
    for question, answer_lines in questions:
        if not any(text.strip() for text in answer_lines):
            _add(findings, rel, "faq",
                 f"у вопроса {question!r} в статье {rel} нет текста ответа")


def _check_markdown(findings: list[str], rel: str, text: str) -> None:
    """Проверить один файл контента: front matter, объём, разделы, FAQ и заглушки."""
    for problem in _stub_problems(text):
        _add(findings, rel, "заглушка", f"в {rel} найдено: {problem}")
    meta, body = _parse_front_matter(text)
    if meta is None:
        _add(findings, rel, "front-matter",
             f"в {rel} нет блока front matter (строки title, description, updated между ---)")
        return
    for key in ("title", "description", "updated"):
        if not (meta.get(key) or "").strip():
            _add(findings, rel, "front-matter", f"в {rel} нет или пусто поле {key}")
    updated = (meta.get("updated") or "").strip()
    if updated and not _is_date(updated):
        _add(findings, rel, "front-matter",
             f"в {rel} updated не дата YYYY-MM-DD: {updated!r}")
    is_article = rel.startswith("content/stati/")
    threshold = ARTICLE_MIN_WORDS if is_article else PAGE_MIN_WORDS
    words = len(WORD_RE.findall(body))
    if words < threshold:
        _add(findings, rel, "объём",
             f"в {rel} слов: {words}, нужно не меньше {threshold}")
    if not is_article:
        return
    h2_count = sum(1 for line in body.split("\n") if line.startswith("## "))
    if h2_count < 2:
        _add(findings, rel, "заголовки",
             f"у статьи {rel} разделов «## »: {h2_count}, нужно не меньше двух")
    _faq_findings(findings, rel, body)


def _load_partners(root: Path, findings: list[str]) -> list | None:
    path = root / "data" / "partners.json"
    if not path.is_file():
        _add(findings, "data/partners.json", "файл", "нет файла data/partners.json")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        _add(findings, "data/partners.json", "файл", f"не читается data/partners.json: {exc}")
        return None
    if not isinstance(data, list):
        _add(findings, "data/partners.json", "файл",
             "data/partners.json: ожидается JSON-список партнёрских программ")
        return None
    return data


def check(root: Path) -> tuple[list[str], str]:
    findings: list[str] = []
    content_dir = root / "content"
    md_files = (sorted(content_dir.rglob("*.md"), key=lambda item: item.as_posix())
                if content_dir.is_dir() else [])
    if not md_files:
        _add(findings, "content", "файл",
             "каталог content не найден или в нём нет ни одного .md")
    partners = _load_partners(root, findings)
    dist = root / "dist"
    dist_ok = dist.is_dir()
    if not dist_ok:
        _add(findings, "dist", "файл", "каталог dist не найден — сначала соберите сайт")

    articles = 0
    for path in md_files:
        rel = path.relative_to(root).as_posix()
        if rel.startswith("content/stati/"):
            articles += 1
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            _add(findings, rel, "файл", f"не читается {rel}: {exc}")
            continue
        _check_markdown(findings, rel, text)

    for content_rel, dist_rel, route in REQUIRED_PAGES:
        if not (root / "content" / content_rel).is_file():
            _add(findings, f"content/{content_rel}", "страница",
                 f"нет обязательной страницы {route}: нет файла content/{content_rel}")
        elif dist_ok and not (root / dist_rel).is_file():
            _add(findings, dist_rel, "страница",
                 f"нет обязательной страницы {route}: нет файла {dist_rel} в dist")

    if partners is not None:
        for entry in partners:
            if not isinstance(entry, dict):
                continue
            entry_id = entry.get("id")
            if not isinstance(entry_id, str) or not entry_id.strip():
                continue
            content_rel = f"content/programy/{entry_id}.md"
            dist_rel = f"dist/programy/{entry_id}/index.html"
            if not (root / content_rel).is_file():
                _add(findings, content_rel, "партнёр",
                     f"нет страницы программы {entry_id}: нет файла {content_rel}")
            if dist_ok and not (root / dist_rel).is_file():
                _add(findings, dist_rel, "партнёр",
                     f"нет страницы программы {entry_id}: нет файла {dist_rel} в dist")

    if dist_ok:
        for path in sorted(dist.rglob("*"), key=lambda item: item.as_posix()):
            if not path.is_file():
                continue
            rel = path.relative_to(root).as_posix()
            text = path.read_text(encoding="utf-8", errors="replace")
            for problem in _stub_problems(text):
                _add(findings, rel, "заглушка", f"в {rel} найдено: {problem}")

    if findings:
        return findings, ""
    pages_word = _plural(len(md_files), "страница", "страницы", "страниц")
    articles_word = _plural(articles, "статья", "статьи", "статей")
    summary = f"check_content: ok — {len(md_files)} {pages_word}, {articles} {articles_word}"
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
