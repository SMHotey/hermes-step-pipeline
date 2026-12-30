# -*- coding: utf-8 -*-
"""Тесты шага 28-S3: партнёрские директивы, блок «Реклама» и гейт `check_partner.py`.

Проверяется «Готово =» плана: свежий проект без ссылок проходит гейт; активная
ссылка получает `rel="sponsored nofollow noopener"`, `target="_blank"`,
`data-partner` и видимый блок раскрытия; неактивная директива даёт `span` без
`href`; мутации маркировки, разметки и каталога ловятся гейтом с кодом 1.
Всё — чёрный ящик: CLI генератора, сборка `python -m sitegen` и скрипт гейта
подпроцессами, без сети.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli

BASE = ["--stack", "seo-affiliate", "--partner", "ozon", "--url", "https://example.ru",
        "--email", "owner@example.ru", "--name", "Гид"]
LINK = "https://example.ru/go/ozon"
AVIA_LINK = "https://example.ru/go/aviasales"
RULES = {"файл", "схема", "erid", "advertiser", "disclosure", "offer_url", "rel",
         "target", "href", "text", "aside", "aside-состав", "direct-link", "partner-остаток"}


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


def _project(tmp_path: Path, monkeypatch, capsys, extra: list[str] | None = None,
             name: str = "gid") -> Path:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    args = ["start", "--scaffold", str(tmp_path / name), *(BASE if extra is None else extra)]
    code = cli.run(_parse(args))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    return tmp_path / name


def _build(project: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-m", "sitegen", "--out", "dist"],
                          cwd=str(project), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def _gate(project: Path) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "scripts/check_partner.py"],
                          cwd=str(project), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=120)


def _partners(project: Path) -> list[dict]:
    return json.loads((project / "data" / "partners.json").read_text(encoding="utf-8"))


def _save_partners(project: Path, entries: list[dict]) -> None:
    (project / "data" / "partners.json").write_text(
        json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def _add_directive(project: Path, directive: str = "[Ozon](partner:ozon)") -> None:
    path = project / "content" / "index.md"
    path.write_text(path.read_text(encoding="utf-8") + "\n" + directive + "\n",
                    encoding="utf-8")


def _fill_ozon(project: Path, advertiser: str = "ООО Ромашка",
               erid: str = "2VtzqxTEST") -> None:
    entries = _partners(project)
    for entry in entries:
        if entry["id"] == "ozon":
            entry["ad_marking"]["advertiser"] = advertiser
            entry["ad_marking"]["erid"] = erid
    _save_partners(project, entries)


def _linked(tmp_path: Path, monkeypatch, capsys) -> Path:
    """Проект с активной ссылкой ozon, директивой и заполненной маркировкой."""
    project = _project(tmp_path, monkeypatch, capsys,
                       extra=list(BASE) + ["--referral-link", f"ozon={LINK}"])
    _add_directive(project)
    _fill_ozon(project)
    return project


def _linked_built(tmp_path: Path, monkeypatch, capsys) -> Path:
    project = _linked(tmp_path, monkeypatch, capsys)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    return project


def _finding_lines(result: subprocess.CompletedProcess) -> list[str]:
    return [line for line in result.stdout.splitlines() if line.strip()]


def _lines_with(result: subprocess.CompletedProcess, needle: str) -> list[str]:
    return [line for line in _finding_lines(result) if needle in line]


# --- «Готово =» A и B ----------------------------------------------------------------

def test_fresh_project_without_links_gate_ok(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    gate = _gate(project)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "активных партнёрских ссылок нет" in gate.stdout
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert "data-partner" not in html
    assert "partner:" not in html
    assert 'src="/static/app.js"' in html
    js = project / "dist" / "static" / "app.js"
    assert js.is_file()
    for path in (project / "dist").rglob("*"):
        if path.is_file():
            assert "partner:" not in path.read_text(encoding="utf-8", errors="replace"), path


def test_active_link_and_marking_build_and_gate_ok(tmp_path: Path, monkeypatch,
                                                   capsys) -> None:
    project = _linked(tmp_path, monkeypatch, capsys)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert f'href="{LINK}"' in html
    assert 'rel="sponsored nofollow noopener"' in html
    assert 'target="_blank"' in html
    assert 'data-partner="ozon"' in html
    assert 'data-disclosure="ozon"' in html
    assert "Реклама" in html
    assert "Рекламодатель: ООО Ромашка" in html
    assert "erid: 2VtzqxTEST" in html
    assert "Мы можем получить вознаграждение" in html
    anchor = html.split(f'<a href="{LINK}"', 1)[1].split("</a>", 1)[0]
    assert ">Ozon" in anchor
    for path in (project / "dist").rglob("*"):
        if path.is_file():
            assert "partner:" not in path.read_text(encoding="utf-8", errors="replace"), path
    gate = _gate(project)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "активных партнёров: 1" in gate.stdout
    assert "ссылок: 1" in gate.stdout


def test_two_active_programs_on_one_page(tmp_path: Path, monkeypatch, capsys) -> None:
    extra = ["--stack", "seo-affiliate", "--partner", "ozon,aviasales",
             "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид",
             "--referral-link", f"ozon={LINK}",
             "--referral-link", f"aviasales={AVIA_LINK}"]
    project = _project(tmp_path, monkeypatch, capsys, extra=extra)
    entries = _partners(project)
    for entry in entries:
        entry["ad_marking"]["advertiser"] = "Рекламодатель " + entry["id"]
        entry["ad_marking"]["erid"] = "erid-" + entry["id"]
    _save_partners(project, entries)
    path = project / "content" / "index.md"
    path.write_text(path.read_text(encoding="utf-8")
                    + "\n[Ozon](partner:ozon)\n\n[Авиа](partner:aviasales)\n",
                    encoding="utf-8")
    build = _build(project)
    assert build.returncode == 0, build.stderr
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert html.count('data-partner="') == 2
    assert 'data-partner="ozon"' in html
    assert 'data-partner="aviasales"' in html
    assert f'href="{LINK}"' in html
    assert f'href="{AVIA_LINK}"' in html
    assert html.count('class="disclosure"') == 2
    assert html.index('data-disclosure="ozon"') < html.index('data-disclosure="aviasales"')
    assert "Рекламодатель: Рекламодатель ozon" in html
    assert "erid: erid-aviasales" in html
    gate = _gate(project)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "активных партнёров: 2" in gate.stdout
    assert "ссылок: 2" in gate.stdout


def test_repeated_directive_one_aside_two_anchors(tmp_path: Path, monkeypatch,
                                                  capsys) -> None:
    project = _linked(tmp_path, monkeypatch, capsys)
    _add_directive(project)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert html.count('data-partner="ozon"') == 2
    assert html.count('data-disclosure="ozon"') == 1
    gate = _gate(project)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "ссылок: 2" in gate.stdout


def test_inactive_directive_renders_span_without_href(tmp_path: Path, monkeypatch,
                                                      capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _add_directive(project)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    span = ('<span class="partner-text" data-partner="ozon" data-partner-status="no_data">'
            "Ozon</span>")
    assert span in html
    assert 'data-disclosure="ozon"' not in html
    assert 'href="partner:' not in html
    assert "partner:" not in html
    gate = _gate(project)
    assert gate.returncode == 0, gate.stdout + gate.stderr
    assert "активных партнёрских ссылок нет" in gate.stdout


def test_unknown_partner_in_directive_build_fails(tmp_path: Path, monkeypatch,
                                                  capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    _add_directive(project, "[Нет](partner:nope)")
    build = _build(project)
    assert build.returncode == 1
    assert "ошибка:" in build.stderr
    assert "nope" in build.stderr
    assert "неизвестн" in build.stderr
    assert "Traceback" not in build.stderr


# --- мутации маркировки в data/partners.json -----------------------------------------

def test_active_without_erid_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["ad_marking"]["erid"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "erid")
    assert lines
    assert "data/partners.json" in lines[0] and "ozon" in lines[0]


def test_active_without_advertiser_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["ad_marking"]["advertiser"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "advertiser")
    assert lines
    assert "ozon" in lines[0]


def test_active_without_disclosure_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["disclosure"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": disclosure:")
    assert lines
    assert "ozon" in lines[0]


def test_inactive_record_with_offer_url_gate_fails(tmp_path: Path, monkeypatch,
                                                   capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["status"] = "no_data"
    entries[0]["offer_url"] = LINK
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": offer_url:")
    assert lines
    assert "ozon" in lines[0]


def test_direct_link_in_markdown_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys,
                       extra=list(BASE) + ["--referral-link", f"ozon={LINK}"])
    _fill_ozon(project)
    _add_directive(project, f"[Ozon]({LINK})")
    build = _build(project)
    assert build.returncode == 0, build.stderr
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert f'href="{LINK}"' in html
    assert 'data-partner="ozon"' not in html
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "direct-link")
    assert lines
    assert "content/index.md" in lines[0]
    assert LINK in lines[0]


# --- мутации собранного HTML ----------------------------------------------------------

def test_html_without_rel_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    path = project / "dist" / "index.html"
    text = path.read_text(encoding="utf-8")
    assert ' rel="sponsored nofollow noopener"' in text
    path.write_text(text.replace(' rel="sponsored nofollow noopener"', ""), encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "dist/index.html")
    rel_lines = [line for line in lines if ": rel:" in line]
    assert rel_lines
    assert "ozon" in rel_lines[0]


def test_html_without_target_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    path = project / "dist" / "index.html"
    text = path.read_text(encoding="utf-8")
    assert ' target="_blank"' in text
    path.write_text(text.replace(' target="_blank"', ""), encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": target:")
    assert lines
    assert "dist/index.html" in lines[0]


def test_html_without_disclosure_block_gate_fails(tmp_path: Path, monkeypatch,
                                                  capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    path = project / "dist" / "index.html"
    text = path.read_text(encoding="utf-8")
    start = text.index('<aside class="disclosure" data-disclosure="ozon">')
    end = text.index("</aside>", start) + len("</aside>")
    path.write_text(text[:start] + text[end:], encoding="utf-8")
    assert 'data-disclosure="ozon"' not in path.read_text(encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": aside:")
    assert lines
    assert "ozon" in lines[0]


def test_partner_colon_left_in_dist_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    path = project / "dist" / "index.html"
    path.write_text(path.read_text(encoding="utf-8") + "\n<!-- partner:ozon -->\n",
                    encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "partner-остаток")
    assert lines
    assert "dist/index.html" in lines[0]


# --- формат находки, схема и отсутствие dist -----------------------------------------

def test_finding_line_format_on_broken_json_and_removed_rel(tmp_path: Path, monkeypatch,
                                                             capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    (project / "data" / "partners.json").write_text("{не json", encoding="utf-8")
    path = project / "dist" / "index.html"
    path.write_text(path.read_text(encoding="utf-8").replace(
        ' rel="sponsored nofollow noopener"', ""), encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _finding_lines(gate)
    assert lines
    seen_rules: set[str] = set()
    for line in lines:
        parts = line.split(": ")
        assert len(parts) >= 3, line
        assert (project / parts[0]).exists(), line
        assert parts[1] in RULES, line
        seen_rules.add(parts[1])
    assert "файл" in seen_rules
    assert "rel" in seen_rules


def test_schema_missing_checked_at_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    del entries[0]["checked_at"]
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert lines
    assert "ozon" in lines[0]
    assert "checked_at" in lines[0]


def test_schema_duplicate_id_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries.append(dict(entries[0]))
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert lines
    assert "повтор id ozon" in gate.stdout


def test_schema_empty_id_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["id"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert any("пустой id" in line for line in lines), gate.stdout


def test_schema_empty_checked_at_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["checked_at"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert any("ozon" in line and "checked_at" in line for line in lines), gate.stdout


def test_schema_empty_site_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["site"] = ""
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert any("ozon" in line and "site" in line for line in lines), gate.stdout


def test_schema_site_with_space_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _linked_built(tmp_path, monkeypatch, capsys)
    entries = _partners(project)
    entries[0]["site"] = "https://example.ru/ a"
    _save_partners(project, entries)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, ": схема:")
    assert any("site не http/https" in line for line in lines), gate.stdout


def test_broken_json_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    (project / "data" / "partners.json").write_text("{не json", encoding="utf-8")
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "data/partners.json:")
    assert lines
    assert ": файл:" in lines[0]
    assert "Traceback" not in gate.stderr


def test_missing_dist_gate_fails(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    gate = _gate(project)
    assert gate.returncode == 1
    lines = _lines_with(gate, "dist")
    assert lines
    assert any(line.startswith("dist: файл:") for line in lines)


# --- static/app.js --------------------------------------------------------------------

def test_app_js_contract_and_script_tag(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _project(tmp_path, monkeypatch, capsys)
    build = _build(project)
    assert build.returncode == 0, build.stderr
    js = (project / "dist" / "static" / "app.js").read_text(encoding="utf-8")
    for needle in ("data-partner", "reachGoal", "partner_click", "window.ym", "METRIKA_ID"):
        assert needle in js, needle
    assert "partner:" not in js
    html = (project / "dist" / "index.html").read_text(encoding="utf-8")
    assert 'src="/static/app.js"' in html
