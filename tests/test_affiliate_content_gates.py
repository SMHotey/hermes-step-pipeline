# -*- coding: utf-8 -*-
"""Тесты шага 28-S5: контент-кит, юридические страницы и гейты check_content/check_legal.

Чёрный ящик: проект генерируется CLI в `tmp_path`, сборка и гейты
`scripts/check_content.py`, `scripts/check_legal.py`, `scripts/seo_audit.py`,
`scripts/check_links.py`, `scripts/check_partner.py` запускаются подпроцессами.
Позитив — свежий проект проходит все пять гейтов и тесты шаблона; мутации
исходников и `dist` проверяют каждое правило обоих гейтов и тексты кита.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli

BASE = ["--stack", "seo-affiliate", "--partner", "ozon,aviasales",
        "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид"]

CONTENT_RULES = {"файл", "страница", "front-matter", "объём", "заголовки", "faq",
                 "партнёр", "заглушка"}
LEGAL_RULES = {"файл", "оператор", "email", "url", "страница", "маркер", "реквизиты"}

ARTICLE_REL = "content/stati/kak-vybrat-partnerskuyu-programmu.md"
PAGE_REL = "content/o-proekte.md"
POLICY_REL = "content/politika-konfidencialnosti.md"
DISCLOSURE_REL = "content/reklama-i-partnerskie-ssylki.md"
OPEN_BRACES = chr(123) * 2

ARTICLE_TITLE = "title: Как выбрать партнёрскую программу: чек-лист\n"
ARTICLE_DESCRIPTION = ("description: Чек-лист выбора партнёрской программы: на что смотреть "
                       "в условиях, выплатах и правилах и чего мы не обещаем.\n")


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


def _gate(project: Path, script: str) -> subprocess.CompletedProcess:
    return _sub([sys.executable, f"scripts/{script}.py"], project)


def _findings(result: subprocess.CompletedProcess,
              allowed: set[str]) -> list[tuple[str, str, str]]:
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "Traceback" not in result.stderr, result.stderr
    rows: list[tuple[str, str, str]] = []
    for line in result.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.split(": ", 2)
        assert len(parts) == 3, line
        assert parts[1] in allowed, line
        assert not parts[0].startswith("/") and "\\" not in parts[0], line
        rows.append((parts[0], parts[1], parts[2]))
    assert rows, (result.stdout, result.stderr)
    return rows


def _write(project: Path, relative: str, text: str) -> None:
    (project / relative).write_text(text, encoding="utf-8")


def _read(project: Path, relative: str) -> str:
    return (project / relative).read_text(encoding="utf-8")


def _article(body: str) -> str:
    return ("---\n" + ARTICLE_TITLE + ARTICLE_DESCRIPTION
            + "updated: 2026-12-30\n---\n\n" + body)


def _page(body: str) -> str:
    return ("---\n"
            "title: О проекте и редакции сайта\n"
            "description: Кто ведёт сайт, зачем мы собираем обзоры партнёрских программ "
            "и как устроена редакция.\n"
            "updated: 2026-12-30\n"
            "---\n\n" + body)


def _faq_block(questions: int) -> str:
    lines = ["## Частые вопросы", ""]
    for index in range(questions):
        lines.append(f"### Вопрос номер {index + 1} о партнёрской программе")
        lines.append("")
        lines.append("Ответ на вопрос с подробностями об условиях партнёрской программы.")
        lines.append("")
    return "\n".join(lines)


def _site_json(project: Path) -> dict:
    return json.loads(_read(project, "site.json"))


def _write_site(project: Path, site: dict) -> None:
    _write(project, "site.json", json.dumps(site, ensure_ascii=False, indent=2) + "\n")


# --- «Готово =» A: свежий проект проходит все пять гейтов -----------------------------

def test_fresh_project_passes_all_five_gates(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)

    content = _gate(project, "check_content")
    assert content.returncode == 0, (content.stdout, content.stderr)
    assert "Traceback" not in content.stderr
    assert content.stdout.strip() == "check_content: ok — 10 страниц, 1 статья"

    legal = _gate(project, "check_legal")
    assert legal.returncode == 0, (legal.stdout, legal.stderr)
    assert legal.stdout.strip() == "check_legal: ok — страниц: 4, маркеров: 13"

    for script in ("seo_audit", "check_links", "check_partner"):
        result = _gate(project, script)
        assert result.returncode == 0, (script, result.stdout, result.stderr)

    tests = _sub([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
                 project)
    assert tests.returncode == 0, (tests.stdout, tests.stderr)
    assert "OK" in tests.stderr
    assert "test_content" in tests.stderr


# --- статьи: объём, разделы, FAQ -----------------------------------------------------

def test_article_shorter_than_300_words_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _write(project, ARTICLE_REL, _article(
        "## Короткий раздел\n\n"
        "Статья стала короткой, но дата и «Частые вопросы» на месте.\n\n"
        + _faq_block(2)))
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    volume = [row for row in rows if row[1] == "объём"]
    assert volume, rows
    assert any(row[0] == ARTICLE_REL for row in volume), volume
    assert any("300" in row[2] for row in volume), volume


def test_article_without_faq_section_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    filler = "Условия программы сверяем с официальным сайтом и записываем дату проверки. "
    _write(project, ARTICLE_REL, _article(
        "## Первый раздел\n\n" + filler * 20 + "\n\n"
        "## Второй раздел\n\n" + filler * 20 + "\n"))
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[0] == ARTICLE_REL and row[1] == "faq" for row in rows), rows
    assert not any(row[1] == "объём" for row in rows), rows


def test_article_with_single_faq_question_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    filler = "Условия программы сверяем с официальным сайтом и записываем дату проверки. "
    _write(project, ARTICLE_REL, _article(
        "## Первый раздел\n\n" + filler * 20 + "\n\n"
        + _faq_block(1)))
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    faq_rows = [row for row in rows if row[0] == ARTICLE_REL and row[1] == "faq"]
    assert faq_rows, rows
    assert any("1" in row[2] for row in faq_rows), faq_rows


def test_article_with_single_h2_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    filler = "Условия программы сверяем с официальным сайтом и записываем дату проверки. "
    _write(project, ARTICLE_REL, _article(filler * 40 + "\n\n" + _faq_block(2)))
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert {row[1] for row in rows} == {"заголовки"}, rows


# --- заглушки в тексте ---------------------------------------------------------------

def test_todo_stub_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _write(project, PAGE_REL, _read(project, PAGE_REL) + "\ntodo: дописать позже\n")
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[0] == PAGE_REL and row[1] == "заглушка" for row in rows), rows


def test_lorem_ipsum_stub_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _write(project, PAGE_REL, _read(project, PAGE_REL) + "\nLorem ipsum dolor sit amet.\n")
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[0] == PAGE_REL and row[1] == "заглушка" for row in rows), rows


def test_open_braces_stub_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _write(project, PAGE_REL, _read(project, PAGE_REL) + f"\n{OPEN_BRACES} заглушка }}\n")
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[0] == PAGE_REL and row[1] == "заглушка" for row in rows), rows


# --- обязательные страницы, front matter, объём страницы -----------------------------

def test_missing_required_page_fails_both_gates(tmp_path: Path, monkeypatch,
                                                 capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    (project / "content" / "kontakty.md").unlink()
    _build(project)

    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    page_rows = [row for row in rows if row[1] == "страница"]
    assert page_rows, rows
    assert any("kontakty" in row[2] for row in page_rows), page_rows

    legal_rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    assert any(row[1] == "страница" and "kontakty" in row[0] for row in legal_rows), legal_rows


def test_missing_updated_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    text = re.sub(r"^updated: .*\n", "", _read(project, PAGE_REL), count=1, flags=re.M)
    _write(project, PAGE_REL, text)
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[0] == PAGE_REL and row[1] == "front-matter" for row in rows), rows
    assert any("updated" in row[2] for row in rows if row[1] == "front-matter"), rows


def test_bad_updated_date_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    text = _read(project, PAGE_REL).replace("updated: 2026-12-30", "updated: 30.12.2026", 1)
    _write(project, PAGE_REL, text)
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    fm_rows = [row for row in rows if row[0] == PAGE_REL and row[1] == "front-matter"]
    assert fm_rows, rows
    assert any("30.12.2026" in row[2] for row in fm_rows), fm_rows


def test_short_page_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _write(project, PAGE_REL, _page("Страница сократилась до одной строки."))
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    volume = [row for row in rows if row[0] == PAGE_REL and row[1] == "объём"]
    assert volume, rows
    assert any("100" in row[2] for row in volume), volume


# --- check_legal: реквизиты site.json ------------------------------------------------

def test_empty_operator_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    site = _site_json(project)
    site["legal"]["operator"] = ""
    _write_site(project, site)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    assert {row[1] for row in rows} == {"оператор"}, rows


def test_bad_email_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    site = _site_json(project)
    site["legal"]["email"] = "bad"
    _write_site(project, site)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    email_rows = [row for row in rows if row[1] == "email"]
    assert email_rows, rows
    assert any("bad" in row[2] for row in email_rows), email_rows


def test_http_url_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    site = _site_json(project)
    site["url"] = "http://example.ru"
    _write_site(project, site)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    assert any(row[1] == "url" for row in rows), rows


def test_requisites_mismatch_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    site = _site_json(project)
    site["legal"]["operator"] = "ИП Другой"
    _write_site(project, site)
    _build(project)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    requisites = [row for row in rows if row[1] == "реквизиты"]
    assert requisites, rows
    assert any("ИП Другой" in row[2] for row in requisites), requisites


# --- check_legal: маркеры 152-ФЗ и 38-ФЗ ---------------------------------------------

def test_policy_without_cookie_marker_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    text = re.sub(r"(?i)cookie", "куки", _read(project, POLICY_REL))
    _write(project, POLICY_REL, text)
    _build(project)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    marker_rows = [row for row in rows if row[1] == "маркер"]
    assert marker_rows, rows
    assert any("cookie" in row[2] for row in marker_rows), marker_rows
    assert any("politika-konfidencialnosti" in row[0] for row in marker_rows), marker_rows


def test_disclosure_without_reklama_marker_fails(tmp_path: Path, monkeypatch,
                                                  capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    text = re.sub(r"(?i)реклам", "продвижен", _read(project, DISCLOSURE_REL))
    _write(project, DISCLOSURE_REL, text)
    _build(project)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    marker_rows = [row for row in rows if row[1] == "маркер"]
    assert marker_rows, rows
    assert any("реклама" in row[2] for row in marker_rows), marker_rows


def test_erid_marker_required_for_active_partner(tmp_path: Path, monkeypatch,
                                                 capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys, name="erid",
                       extra=BASE + ["--referral-link", "ozon=https://example.ru/go/ozon"])
    text = re.sub(r"(?i)erid", "идентификатор", _read(project, DISCLOSURE_REL))
    _write(project, DISCLOSURE_REL, text)
    _build(project)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    marker_rows = [row for row in rows if row[1] == "маркер"]
    assert any("erid" in row[2] for row in marker_rows), marker_rows


def test_erid_marker_not_required_without_active_partner(tmp_path: Path, monkeypatch,
                                                         capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys, name="noerid")
    text = re.sub(r"(?i)erid", "идентификатор", _read(project, DISCLOSURE_REL))
    _write(project, DISCLOSURE_REL, text)
    _build(project)
    legal = _gate(project, "check_legal")
    assert legal.returncode == 0, (legal.stdout, legal.stderr)


# --- две программы, страницы в dist и «Готово =» B -----------------------------------

def test_two_partners_have_two_program_pages(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    for relative in ("content/programy/ozon.md", "content/programy/aviasales.md",
                     "dist/programy/ozon/index.html", "dist/programy/aviasales/index.html"):
        assert (project / relative).is_file(), relative
    content = _gate(project, "check_content")
    assert content.returncode == 0, (content.stdout, content.stderr)

    (project / "content" / "programy" / "aviasales.md").unlink()
    _build(project)
    rows = _findings(_gate(project, "check_content"), CONTENT_RULES)
    assert any(row[1] == "партнёр" and "aviasales" in row[2] for row in rows), rows


def test_missing_legal_page_in_dist_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    (project / "dist" / "politika-konfidencialnosti" / "index.html").unlink()
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    assert any(row[1] == "страница"
               and row[0] == "dist/politika-konfidencialnosti/index.html"
               for row in rows), rows


def test_removing_policy_file_fails_legal(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    (project / "content" / "politika-konfidencialnosti.md").unlink()
    _build(project)
    rows = _findings(_gate(project, "check_legal"), LEGAL_RULES)
    assert any(row[1] == "страница"
               and "politika-konfidencialnosti" in row[2] for row in rows), rows


def test_missing_dist_fails_both_gates(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _build(project)
    shutil.rmtree(project / "dist")
    for script, allowed in (("check_content", CONTENT_RULES), ("check_legal", LEGAL_RULES)):
        rows = _findings(_gate(project, script), allowed)
        assert rows[0][0] == "dist" and rows[0][1] == "файл", (script, rows)
