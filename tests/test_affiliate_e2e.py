# -*- coding: utf-8 -*-
"""Демо-приёмка плана 28 (шаг S7): путь владельца подпроцессами, без сети.

Каталог партнёрских программ -> готовый проект `seo-affiliate` -> сборка
`python -m sitegen --out dist` -> пять гейтов -> unittest проекта -> бриф.
Плюс `--dry-run` (ничего не пишет) и активная ссылка: без маркировки красная
в `scripts/check_partner.py`, после записи `advertiser`/`erid` и пересборки —
зелёная. Проекты живут только в `tmp_path`, точное число файлов не утверждается.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
from step_pipeline import brief

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parent.parent
BUILTIN_IDS = ("ozon", "yandex-market", "aviasales", "ostrovok")


def _run(args: list[str], cwd: Path = REPO) -> subprocess.CompletedProcess[str]:
    """Запуск дочернего интерпретатора: байты читаются как utf-8, таймаут на висяк."""
    return subprocess.run(
        [sys.executable, *args], cwd=str(cwd), capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=180,
    )


def _cli(*args: str) -> subprocess.CompletedProcess[str]:
    """CLI плагина из корня репозитория: `--scaffold` проект в окружении не ищет."""
    return _run(["-m", "step_pipeline.cli", *args])


def _project(tmp_path: Path, name: str, extra: list[str]) -> Path:
    """Создать проект `seo-affiliate` командой владельца и вернуть его путь."""
    target = tmp_path / name
    proc = _cli(
        "start", "--scaffold", str(target), "--stack", "seo-affiliate",
        "--url", "https://example.ru", "--email", "owner@example.ru", *extra,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "Каркас seo-affiliate:" in proc.stdout, proc.stdout
    return target


def test_partners_list_shows_builtin_programs(isolated_hermes_home: Path) -> None:
    """`partners list` и `list --json` показывают встроенный каталог (не меньше 4 записей)."""
    as_json = _cli("partners", "list", "--json")
    assert as_json.returncode == 0, as_json.stdout + as_json.stderr
    entries = json.loads(as_json.stdout)
    assert isinstance(entries, list)
    assert len(entries) >= 4, entries
    assert set(BUILTIN_IDS) <= {entry["id"] for entry in entries}

    as_table = _cli("partners", "list")
    assert as_table.returncode == 0, as_table.stdout + as_table.stderr
    lines = [line for line in as_table.stdout.splitlines() if line.strip()]
    assert len(lines) >= 5, lines
    for program_id in BUILTIN_IDS:
        assert program_id in as_table.stdout, program_id


def test_demo_project_builds_and_passes_all_five_gates(tmp_path: Path) -> None:
    """Главный «Готово =»: проект с двумя партнёрами собирается и проходит пять гейтов."""
    project = _project(tmp_path, "demo", ["--partner", "ozon,aviasales", "--name", "Демо"])
    for relative in ("site.json", "data/partners.json", "content/programy/ozon.md",
                     "content/programy/aviasales.md", "docs/BRIEF.md"):
        assert (project / relative).exists(), relative
    entries = json.loads((project / "data" / "partners.json").read_text(encoding="utf-8"))
    assert len(entries) == 2, entries
    for entry in entries:
        assert entry["status"] == "no_data", entry
        assert not entry["offer_url"], entry

    build = _run(["-m", "sitegen", "--out", "dist"], project)
    assert build.returncode == 0, build.stdout + build.stderr
    assert "Собрано страниц:" in build.stdout, build.stdout

    gates = (
        ("scripts/seo_audit.py", "seo_audit: ok"),
        ("scripts/check_links.py", "check_links: ok"),
        ("scripts/check_partner.py", "check_partner: ok — активных партнёрских ссылок нет"),
        ("scripts/check_content.py", "check_content: ok"),
        ("scripts/check_legal.py", "check_legal: ok"),
    )
    for script, expected in gates:
        gate = _run([script], project)
        assert gate.returncode == 0, (script, gate.stdout + gate.stderr)
        assert expected in gate.stdout, (script, gate.stdout)

    for relative in ("dist/index.html", "dist/programy/ozon/index.html",
                     "dist/programy/aviasales/index.html", "dist/404.html"):
        assert (project / relative).exists(), relative

    unit = _run(["-m", "unittest", "discover", "-s", "tests"], project)
    assert unit.returncode == 0, unit.stdout + unit.stderr


def test_generated_brief_is_valid(tmp_path: Path) -> None:
    """`docs/BRIEF.md` от генератора проходит проверку брифа и содержит стек и партнёра."""
    project = _project(tmp_path, "briefed", ["--partner", "ozon"])
    path = project / "docs" / "BRIEF.md"
    assert path.exists(), path
    text = path.read_text(encoding="utf-8")
    assert brief.validate_text(text) == []
    assert len(brief.parse_brief(text)) == 7
    assert "Стек: seo-affiliate" in text
    assert "Партнёрская программа: ozon — Ozon" in text


def test_dry_run_prints_files_and_writes_nothing(tmp_path: Path) -> None:
    """`--dry-run` печатает план файлов и не создаёт каталог проекта."""
    target = tmp_path / "dry"
    proc = _cli(
        "start", "--scaffold", str(target), "--stack", "seo-affiliate",
        "--partner", "ozon", "--url", "https://example.ru",
        "--email", "owner@example.ru", "--name", "Демо", "--dry-run",
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "dry-run: файлы не записаны" in proc.stdout, proc.stdout
    assert "sitegen/build.py" in proc.stdout, proc.stdout
    assert "docs/BRIEF.md" in proc.stdout, proc.stdout
    assert not target.exists()


def test_active_referral_link_is_red_until_marking_filled(tmp_path: Path) -> None:
    """Активная ссылка без маркировки красная; после записи advertiser/erid и пересборки — зелёная."""
    project = _project(tmp_path, "red", [
        "--partner", "ozon",
        "--referral-link", "ozon=https://ozon.example/r/demo",
    ])
    index = project / "content" / "index.md"
    index.write_text(index.read_text(encoding="utf-8") + "\n[Ozon](partner:ozon)\n",
                     encoding="utf-8")

    build = _run(["-m", "sitegen", "--out", "dist"], project)
    assert build.returncode == 0, build.stdout + build.stderr
    red = _run(["scripts/check_partner.py"], project)
    assert red.returncode == 1, red.stdout + red.stderr
    assert "data/partners.json: advertiser:" in red.stdout, red.stdout
    assert "data/partners.json: erid:" in red.stdout, red.stdout
    assert "Traceback" not in red.stdout and "Traceback" not in red.stderr

    partners_path = project / "data" / "partners.json"
    entries = json.loads(partners_path.read_text(encoding="utf-8"))
    for entry in entries:
        if entry["id"] == "ozon":
            entry["ad_marking"]["advertiser"] = "ООО Демо"
            entry["ad_marking"]["erid"] = "2VtzqxDemo"
    partners_path.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n",
                             encoding="utf-8")

    rebuild = _run(["-m", "sitegen", "--out", "dist"], project)
    assert rebuild.returncode == 0, rebuild.stdout + rebuild.stderr
    green = _run(["scripts/check_partner.py"], project)
    assert green.returncode == 0, green.stdout + green.stderr
    assert "check_partner: ok — активных партнёров: 1, ссылок: 1" in green.stdout, green.stdout
    for html in (project / "dist").rglob("*.html"):
        assert "partner:" not in html.read_text(encoding="utf-8"), html
