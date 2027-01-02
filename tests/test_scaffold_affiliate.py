# -*- coding: utf-8 -*-
"""Тесты каркаса `seo-affiliate` (план 28, шаг S2): генератор, sitegen, CLI и отказы.

Проверяется обещанное постановкой: «Готово =» плана, один и два партнёра, отказы
ключей (код 1 и имя ключа в stderr), непустой каталог, `--dry-run`, прежний
`python-web` (14 файлов шаблона и маркер и код 2 на новые ключи), сборка проекта на stdlib и тесты
проекта, рендер markdown, маршруты и чистая пересборка, ошибки `sitegen`, контекст
`scaffold`, отсутствие сети.
"""
from __future__ import annotations

import argparse
import importlib
import json
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from step_pipeline import affiliate, scaffold, update

EXPECTED_PYTHON_WEB = {
    ".gitignore",
    ".github/workflows/ci.yml",
    ".pipeline-scaffold.json",
    "README.md",
    "app/__init__.py",
    "app/main.py",
    "app/static/app.js",
    "app/templates/index.html",
    "docs/BRIEF.md",
    "pyproject.toml",
    "requirements.txt",
    "run.py",
    "scripts/check.py",
    "tests/__init__.py",
    "tests/test_app.py",
}

BASE = ["--stack", "seo-affiliate", "--partner", "ozon,aviasales",
        "--url", "https://example.ru", "--email", "owner@example.ru", "--name", "Гид"]

TEMPLATE_PAGE = (Path(__file__).resolve().parent.parent / "step_pipeline" / "templates"
                 / "affiliate" / "program-page.md")

DISCLOSURE = "Реклама. Партнёрская ссылка."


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


def _run_cli(tmp_path: Path, monkeypatch, capsys, extra: list[str],
             name: str = "gid") -> tuple[int, str, str]:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    code = cli.run(_parse(["start", "--scaffold", str(tmp_path / name), *extra]))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _generate(tmp_path: Path, monkeypatch, capsys, extra: list[str] | None = None,
              name: str = "gid") -> Path:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys,
                              list(BASE if extra is None else extra), name)
    assert code == 0, (out, err)
    return tmp_path / name


def _sub(cmd: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def _catalog_record(entry_id: str, status: str = "no_data") -> dict:
    return {
        "id": entry_id,
        "name": f"Программа {entry_id}",
        "program": "Партнёрская программа",
        "category": "категория",
        "site": f"https://{entry_id}.example/",
        "model": "cpa",
        "region": "Россия",
        "status": status,
        "checked_at": "2026-12-26",
        "disclosure": DISCLOSURE,
        "ad_marking": {"erid_required": True, "ord": False},
    }


# --- «Готово =» плана и состав файлов ------------------------------------------------

def test_ready_cli_generates_project_from_empty_dir(tmp_path: Path, monkeypatch,
                                                    capsys) -> None:
    monkeypatch.chdir(tmp_path)
    _disable_project(monkeypatch)
    target = tmp_path / "gid"
    code = cli.run(_parse(["start", "--scaffold", str(target), *BASE]))
    captured = capsys.readouterr()
    assert code == 0, captured.err
    assert "Каркас seo-affiliate: 44 файлов" in captured.out
    assert "Traceback" not in captured.err
    files = [item for item in target.rglob("*") if item.is_file()]
    assert len(files) == 44
    site = json.loads((target / "site.json").read_text(encoding="utf-8"))
    assert site["name"] == "Гид"
    assert site["url"] == "https://example.ru"
    assert site["lang"] == "ru"
    assert site["legal"] == {"operator": "Гид", "email": "owner@example.ru"}
    assert site["analytics"] == {"metrika_id": ""}
    assert site["partners"] == ["ozon", "aviasales"]
    assert site["description"] == "Гид: обзоры партнёрских программ, условия и даты проверки"
    for path in files:
        text = path.read_text(encoding="utf-8")
        assert "{{" not in text, path
    for path in target.rglob("*.py"):
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
    assert not list(target.rglob("__pycache__"))


def test_owner_goes_to_legal_operator(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, BASE + ["--owner", "  ИП Иванов  "])
    site = json.loads((project / "site.json").read_text(encoding="utf-8"))
    assert site["legal"]["operator"] == "ИП Иванов"


# --- партнёры: один, два, порядок, дубли ---------------------------------------------

def test_one_partner_gives_one_record_and_one_page(tmp_path: Path, monkeypatch,
                                                   capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon",
        "--url", "https://example.ru", "--email", "owner@example.ru"])
    entries = json.loads((project / "data" / "partners.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in entries] == ["ozon"]
    pages = sorted((project / "content" / "programy").glob("*.md"))
    assert [page.name for page in pages] == ["ozon.md"]


def test_two_partners_order_and_duplicates(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    entries = json.loads((project / "data" / "partners.json").read_text(encoding="utf-8"))
    assert [entry["id"] for entry in entries] == ["ozon", "aviasales"]
    names = sorted(page.name for page in (project / "content" / "programy").glob("*.md"))
    assert names == ["aviasales.md", "ozon.md"]

    repeated = _generate(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon", "--partner", "aviasales",
        "--partner", "ozon", "--url", "https://example.ru",
        "--email", "owner@example.ru"], name="repeated")
    assert (repeated / "data" / "partners.json").read_text(encoding="utf-8") == \
        (project / "data" / "partners.json").read_text(encoding="utf-8")


# --- записи data/partners.json и ссылки ----------------------------------------------

def test_partners_json_without_referral_link(tmp_path: Path, monkeypatch,
                                             capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    entries = json.loads((project / "data" / "partners.json").read_text(encoding="utf-8"))
    assert len(entries) == 2
    for entry in entries:
        assert entry["status"] == "no_data"
        assert entry["offer_url"] == ""
        assert entry["ad_marking"] == {"erid_required": True, "advertiser": "",
                                       "erid": "", "ord": False}
        assert entry["disclosure"]
        assert entry["checked_at"] == "2026-12-26"
        assert entry["terms_url"] == ""
        for absent in ("model", "region", "source", "signup_url", "payout_note",
                       "cookie_days"):
            assert absent not in entry
        assert list(entry) == ["id", "name", "program", "category", "site", "status",
                               "offer_url", "disclosure", "checked_at", "ad_marking",
                               "terms_url"]


def test_referral_link_makes_one_partner_active(tmp_path: Path, monkeypatch,
                                                capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, BASE + [
        "--referral-link", "ozon=https://example.ru/go/ozon"])
    entries = {entry["id"]: entry for entry in json.loads(
        (project / "data" / "partners.json").read_text(encoding="utf-8"))}
    assert entries["ozon"]["status"] == "active"
    assert entries["ozon"]["offer_url"] == "https://example.ru/go/ozon"
    assert entries["aviasales"]["status"] == "no_data"
    assert entries["aviasales"]["offer_url"] == ""


# --- страницы программ, главная и меню ------------------------------------------------

def test_program_page_has_date_phrase_and_disclosure(tmp_path: Path, monkeypatch,
                                                     capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    page = (project / "content" / "programy" / "ozon.md").read_text(encoding="utf-8")
    assert "2026-12-26" in page
    assert "условия проверяйте на сайте программы" in page
    assert DISCLOSURE in page
    assert "{{" not in page
    assert page.startswith("---\n")
    assert "title: Ozon" in page
    assert "description:" in page
    assert "updated: 2026-12-26" in page


def test_program_page_template_has_eight_single_placeholders() -> None:
    text = TEMPLATE_PAGE.read_text(encoding="utf-8")
    assert text.count("{{") == 8
    for key in ("id", "name", "program", "category", "site", "status", "checked_at",
                "disclosure"):
        assert text.count("{{" + key + "}}") == 1, key


def test_index_and_nav(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    index = (project / "content" / "index.md").read_text(encoding="utf-8")
    assert "title: Гид" in index
    assert "updated: 2026-12-26" in index
    assert "[Ozon](/programy/ozon/)" in index
    assert "[Aviasales](/programy/aviasales/)" in index
    nav = json.loads((project / "data" / "nav.json").read_text(encoding="utf-8"))
    assert [item["url"] for item in nav[:3]] == ["/", "/programy/", "/stati/"]
    assert nav[3:] == [{"title": "Ozon", "url": "/programy/ozon/"},
                       {"title": "Aviasales", "url": "/programy/aviasales/"}]


# --- отказы ключей: код 1, имя ключа, каталог не создан ------------------------------

@pytest.mark.parametrize("args, expected", [
    (["--stack", "seo-affiliate", "--url", "https://example.ru",
      "--email", "owner@example.ru"], "--partner"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru"], "--email"),
    (["--stack", "seo-affiliate", "--partner", "nope",
      "--url", "https://example.ru", "--email", "owner@example.ru"], "nope"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "ftp://example.ru", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru/", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "example.ru", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", " https://example.ru", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru ", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru/a b", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", " https://example.ru ", "--email", "owner@example.ru"], "--url"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru", "--email", "owner"], "--email"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru", "--email", "owner@example"], "--email"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru", "--email", "owner@example.ru",
      "--referral-link", "ozon"], "--referral-link"),
    (["--stack", "seo-affiliate", "--partner", "ozon",
      "--url", "https://example.ru", "--email", "owner@example.ru",
      "--referral-link", "nope=https://example.ru/x"], "nope"),
])
def test_bad_keys_exit_one_without_traceback(tmp_path: Path, monkeypatch, capsys,
                                             args: list[str], expected: str) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, args, name="bad")
    assert code == 1, (out, err)
    assert expected in err
    assert "Traceback" not in err
    assert not (tmp_path / "bad").exists()


def test_catalog_status_none_is_refused(tmp_path: Path, monkeypatch, capsys) -> None:
    catalog_file = tmp_path / "partners-local.json"
    catalog_file.write_text(json.dumps([
        _catalog_record("dead", status="none"),
        _catalog_record("good", status="no_data"),
    ], ensure_ascii=False), encoding="utf-8")
    monkeypatch.setenv("PIPELINE_PARTNERS_FILE", str(catalog_file))
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "dead",
        "--url", "https://example.ru", "--email", "owner@example.ru"], name="dead")
    assert code == 1
    assert "dead" in err
    assert "Traceback" not in err
    assert not (tmp_path / "dead").exists()
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "good",
        "--url", "https://example.ru", "--email", "owner@example.ru"], name="good")
    assert code == 0, err


# --- scaffold: контекст и остаток плейсхолдера ----------------------------------------

def _fake_templates(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "templates"
    folder = root / "python-web"
    folder.mkdir(parents=True)
    for relative, text in files.items():
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def test_scaffold_context_substitutes_and_name_wins(tmp_path: Path,
                                                     monkeypatch) -> None:
    root = _fake_templates(tmp_path, {
        "readme.txt": "Имя: {{name}}, слаг: {{project_slug}}, имя из контекста: {{name}}",
    })
    monkeypatch.setattr(scaffold, "TEMPLATES_DIR", root)
    project = tmp_path / "demo"
    paths = scaffold.scaffold(project, "Демо", context={"project_slug": "demo-1",
                                                       "name": "Чужое"})
    assert paths == [".pipeline-scaffold.json", "readme.txt"]
    text = (project / "readme.txt").read_text(encoding="utf-8")
    assert text == "Имя: Демо, слаг: demo-1, имя из контекста: Демо"


def test_scaffold_leftover_placeholder_refuses_and_writes_nothing(tmp_path: Path,
                                                                  monkeypatch) -> None:
    root = _fake_templates(tmp_path, {
        "a.txt": "{{name}} — {{oops}}",
        "b.txt": "{{name}}",
    })
    monkeypatch.setattr(scaffold, "TEMPLATES_DIR", root)
    project = tmp_path / "demo"
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(project, "Демо", context={"other": "x"})
    assert "a.txt" in str(exc.value)
    assert "{{oops}}" in str(exc.value)
    assert not project.exists()


def test_scaffold_bad_context_key_refused(tmp_path: Path, monkeypatch) -> None:
    root = _fake_templates(tmp_path, {"a.txt": "{{name}}"})
    monkeypatch.setattr(scaffold, "TEMPLATES_DIR", root)
    with pytest.raises(scaffold.ScaffoldError) as exc:
        scaffold.scaffold(tmp_path / "demo", "Демо", context={"Bad-Key": "x"})
    assert "Bad-Key" in str(exc.value)
    assert not (tmp_path / "demo").exists()


# --- непустой каталог и --dry-run -----------------------------------------------------

def test_nonempty_directory_is_refused_by_cli(tmp_path: Path, monkeypatch,
                                              capsys) -> None:
    target = tmp_path / "taken"
    target.mkdir()
    (target / "keep.txt").write_text("не трогать", encoding="utf-8")
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, BASE, name="taken")
    assert code == 1
    assert str(target) in err
    assert "1" in err
    assert "Traceback" not in err
    assert (target / "keep.txt").read_text(encoding="utf-8") == "не трогать"
    assert sorted(item.name for item in target.iterdir()) == ["keep.txt"]


def test_dry_run_lists_files_and_creates_nothing(tmp_path: Path, monkeypatch,
                                                 capsys) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, BASE + ["--dry-run"],
                              name="dry")
    assert code == 0, err
    assert "dry-run: файлы не записаны" in out
    for path in ("site.json", "data/partners.json", "content/programy/ozon.md",
                 "sitegen/build.py", "content/index.md"):
        assert path in out
    assert not (tmp_path / "dry").exists()


# --- python-web и неизвестный стек ----------------------------------------------------

def test_python_web_still_generates_fifteen_files(tmp_path: Path, monkeypatch,
                                                  capsys) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, ["--name", "demo"],
                              name="demo")
    assert code == 0, err
    assert "Каркас python-web: 15 файлов" in out
    project = tmp_path / "demo"
    paths = {item.relative_to(project).as_posix() for item in project.rglob("*")
             if item.is_file()}
    assert paths == EXPECTED_PYTHON_WEB


@pytest.mark.parametrize("args", [
    ["--partner", "ozon"],
    ["--stack", "python-web", "--partner", "ozon"],
    ["--url", "https://example.ru"],
    ["--email", "owner@example.ru"],
    ["--owner", "ИП"],
    ["--referral-link", "ozon=https://example.ru/go"],
])
def test_affiliate_keys_on_python_web_are_usage_error(tmp_path: Path, monkeypatch,
                                                      capsys, args: list[str]) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, args, name="web")
    assert code == 2, (out, err)
    assert "seo-affiliate" in err
    assert not (tmp_path / "web").exists()


def test_unknown_stack_and_missing_url_for_affiliate(tmp_path: Path, monkeypatch,
                                                     capsys) -> None:
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, ["--stack", "foo"],
                              name="foo")
    assert code == 1
    assert "python-web" in err and "seo-affiliate" in err
    assert not (tmp_path / "foo").exists()
    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon",
        "--email", "owner@example.ru"], name="seo")
    assert code == 1
    assert "--url" in err


# --- сборка проекта, тесты проекта, markdown -----------------------------------------

def test_generated_project_builds_and_tests_pass(tmp_path: Path, monkeypatch,
                                                 capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    build = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert build.returncode == 0, build.stderr
    dist = project / "dist"
    for relative in ("index.html", "programy/index.html", "programy/ozon/index.html",
                     "programy/aviasales/index.html", "stati/index.html", "404.html",
                     "static/site.css"):
        assert (dist / relative).is_file(), relative
    index = (dist / "index.html").read_text(encoding="utf-8")
    assert '<meta name="description" content="Гид: обзоры партнёрских программ, ' \
           'условия и даты проверки">' in index
    for page in dist.rglob("*.html"):
        text = page.read_text(encoding="utf-8")
        assert "{{" not in text, page
        assert "<title>" in text, page
        assert text.count("<h1") == 1, page
    tests = _sub([sys.executable, "-m", "unittest", "discover", "-s", "tests"], project)
    assert tests.returncode == 0, (tests.stdout, tests.stderr)
    assert "OK" in tests.stderr


def test_sitegen_errors(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    index = project / "content" / "index.md"
    original = index.read_text(encoding="utf-8")
    index.write_text(original.replace("title: Гид — обзоры партнёрских программ\n", ""), encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 1
    assert "index.md" in result.stderr
    assert "Traceback" not in result.stderr
    index.write_text(original, encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "."], project)
    assert result.returncode == 1
    assert "Traceback" not in result.stderr
    assert (project / "site.json").is_file()


def test_markdown_render_through_build(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    page = project / "content" / "o-proekte.md"
    page.write_text(
        "---\n"
        "title: О проекте\n"
        "description: Описание страницы\n"
        "updated: 2026-12-26\n"
        "---\n\n"
        "## Заголовок раздела\n\n"
        "Текст с **жирным**, `кодом` и <тегом>.\n\n"
        "### Подраздел\n\n"
        "#### Мелкий раздел\n\n"
        "- пункт один\n"
        "- пункт два\n\n"
        "1. первый\n"
        "2. второй\n\n"
        "Ссылка [текст](https://x.example/) и картинка ![alt](img.png).\n\n"
        "# Не заголовок\n",
        encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 0, result.stderr
    html = (project / "dist" / "o-proekte" / "index.html").read_text(encoding="utf-8")
    assert '<h2 id="заголовок-раздела">Заголовок раздела</h2>' in html
    assert "<h3" in html and "<h4" in html
    assert "<strong>жирным</strong>" in html
    assert "<code>кодом</code>" in html
    assert "&lt;тегом&gt;" in html
    assert "<ul><li>пункт один</li><li>пункт два</li></ul>" in html
    assert "<ol><li>первый</li><li>второй</li></ol>" in html
    assert '<a href="https://x.example/">текст</a>' in html
    assert '<img src="img.png" alt="alt">' in html
    assert "<p># Не заголовок</p>" in html
    assert html.count("<h1") == 1


def test_routes_and_clean_rebuild(tmp_path: Path, monkeypatch, capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    (project / "content" / "o-proekte.md").write_text(
        "---\ntitle: О проекте\nupdated: 2026-12-26\n---\n\nТекст.\n", encoding="utf-8")
    (project / "content" / "stati").mkdir(exist_ok=True)
    (project / "content" / "stati" / "kak.md").write_text(
        "---\ntitle: Как выбрать\nupdated: 2026-12-27\n---\n\nТекст.\n", encoding="utf-8")
    (project / "content" / "chernovik.md").write_text(
        "---\ntitle: Черновик\nnoindex: true\nupdated: 2026-12-27\n---\n\nТекст.\n",
        encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 0, result.stderr
    dist = project / "dist"
    assert (dist / "o-proekte" / "index.html").is_file()
    assert (dist / "stati" / "kak" / "index.html").is_file()
    assert (dist / "programy" / "ozon" / "index.html").is_file()
    draft = (dist / "chernovik" / "index.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in draft
    stati = (dist / "stati" / "index.html").read_text(encoding="utf-8")
    assert "/stati/kak/" in stati
    (dist / "stale.html").write_text("старьё", encoding="utf-8")
    result = _sub([sys.executable, "-m", "sitegen", "--out", "dist"], project)
    assert result.returncode == 0, result.stderr
    assert not (dist / "stale.html").exists()


def test_generation_and_build_do_not_use_network(tmp_path: Path, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("сеть запрещена")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)
    project = tmp_path / "gid"
    paths = affiliate.generate(project, "Гид", ["ozon"], "https://example.ru",
                               "owner@example.ru", referral_links={})
    assert "site.json" in paths
    monkeypatch.syspath_prepend(str(project))
    sys.modules.pop("sitegen", None)
    for name in list(sys.modules):
        if name.startswith("sitegen."):
            sys.modules.pop(name, None)
    build_mod = importlib.import_module("sitegen.build")
    result = build_mod.build(project, project / "dist")
    assert result["pages"] >= 4
    assert (project / "dist" / "index.html").is_file()


# --- разбор аргументов ----------------------------------------------------------------

def test_parse_partners_and_links() -> None:
    assert affiliate.parse_partners(["ozon, aviasales", "ozon", " ostrovok ",
                                     ",,"]) == ["ozon", "aviasales", "ostrovok"]
    with pytest.raises(affiliate.AffiliateError) as exc:
        affiliate.parse_partners([])
    assert "--partner" in str(exc.value)
    links = affiliate.parse_referral_links(["ozon=https://example.ru/go",
                                            "aviasales=https://example.ru/go2"])
    assert links == {"ozon": "https://example.ru/go",
                     "aviasales": "https://example.ru/go2"}
    with pytest.raises(affiliate.AffiliateError) as exc:
        affiliate.parse_referral_links(["ozon=https://example.ru/a",
                                        "ozon=https://example.ru/b"])
    assert "--referral-link" in str(exc.value) and "ozon" in str(exc.value)
    with pytest.raises(affiliate.AffiliateError) as exc:
        affiliate.parse_referral_links(["=https://example.ru/a"])
    assert "--referral-link" in str(exc.value)
    with pytest.raises(affiliate.AffiliateError) as exc:
        affiliate.parse_referral_links(["ozon=ftp://example.ru/a"])
    assert "--referral-link" in str(exc.value) and "ozon" in str(exc.value)


# --- контракт каркаса: check.py и маркер (план 30, S2) --------------------------------

def test_template_files_include_check_script() -> None:
    files = [item.as_posix() for item in scaffold.template_files("seo-affiliate")]
    assert "scripts/check.py" in files


def test_marker_and_dry_run_for_seo_affiliate(tmp_path: Path, monkeypatch,
                                              capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys)
    payload = json.loads((project / ".pipeline-scaffold.json").read_text(encoding="utf-8"))
    assert list(payload) == ["name", "stack", "version"]
    assert payload == {"name": "Гид", "stack": "seo-affiliate",
                       "version": update.local_version()}

    code, out, err = _run_cli(tmp_path, monkeypatch, capsys, BASE + ["--dry-run"],
                              name="dry")
    assert code == 0, err
    assert ".pipeline-scaffold.json" in out
    assert not (tmp_path / "dry").exists()


def test_check_script_green_on_generated_affiliate_project(tmp_path: Path, monkeypatch,
                                                            capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon",
        "--url", "https://example.ru", "--email", "owner@example.ru"])
    result = _sub([sys.executable, "scripts/check.py"], project, timeout=180)
    assert result.returncode == 0, (result.stdout, result.stderr)
    assert result.stdout.strip().splitlines()[-1] == "check: ok"
    assert "шаг sitegen: ok" in result.stdout


def test_check_script_fails_with_step_name_on_broken_project(tmp_path: Path, monkeypatch,
                                                             capsys) -> None:
    project = _generate(tmp_path, monkeypatch, capsys, [
        "--stack", "seo-affiliate", "--partner", "ozon",
        "--url", "https://example.ru", "--email", "owner@example.ru"])
    (project / "content" / "kontakty.md").unlink()
    result = _sub([sys.executable, "scripts/check.py"], project, timeout=180)
    assert result.returncode == 1, (result.stdout, result.stderr)
    assert "check: провал:" in result.stdout
    failed = result.stdout.strip().splitlines()[-1]
    assert failed.startswith("check: провал:")
    assert any(name in failed for name in ("unittest", "sitegen", "seo_audit",
                                           "check_links", "check_partner",
                                           "check_content", "check_legal"))
