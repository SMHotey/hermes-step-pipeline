# -*- coding: utf-8 -*-
"""Каталог партнёрских программ и команда `partners` (план 28, S1).

Проверяется то, что обещает план §S1 и постановка: встроенный каталог из четырёх
карточек валиден по схеме; невалидные значения дают `CatalogError` с именем поля;
пользовательский каталог перекрывает встроенный и не меняет файл в репозитории;
`PIPELINE_PARTNERS_FILE` уводит запись во временный путь; `add`/`show`/`remove`
проходят roundtrip, встроенную запись удалить нельзя; `check` ловит поломки схемы;
`list --json`/`show --json` — валидный JSON; сетевые вызовы не срабатывают.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
import socket
import urllib.request
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
from step_pipeline import partners

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "partners"
VALID = FIXTURES / "valid.json"
INVALID = FIXTURES / "invalid.json"
BUILTIN_IDS = {"ozon", "yandex-market", "aviasales", "ostrovok"}

BASE_ENTRY = {
    "id": "test-programma",
    "name": "Тестовая программа",
    "program": "Партнёрская программа не подтверждена",
    "category": "тест",
    "site": "https://test-programma.example/",
    "model": "cpa",
    "region": "Россия",
    "status": "no_data",
    "checked_at": "2026-12-26",
    "disclosure": "Реклама. Партнёрская ссылка.",
    "ad_marking": {"erid_required": True, "ord": False},
    "payout_note": "",
    "cookie_days": None,
}


def _entry(**changes) -> dict:
    entry = copy.deepcopy(BASE_ENTRY)
    entry.update(changes)
    return entry


def _parse(argv: list[str]) -> argparse.Namespace:
    """Разбор строки тем же парсером, каким её видит `python -m step_pipeline.cli`."""
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


def _run(argv: list[str], capsys) -> tuple[int, str, str]:
    """Вызвать `partners ...` напрямую (не через `cli.run`: он переключает потоки)."""
    args = _parse(["partners", *argv])
    code = cli.cmd_partners(args)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


@pytest.fixture()
def user_file(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "user" / "partners.json"
    monkeypatch.setenv(partners.ENV_FILE, str(path))
    return path


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- встроенный каталог -------------------------------------------------------------

def test_builtin_catalog_loads_four_valid_entries(user_file: Path) -> None:
    catalog = partners.load_catalog()
    assert len(catalog) >= 4
    assert set(catalog) == BUILTIN_IDS
    for entry_id, entry in catalog.items():
        assert entry["id"] == entry_id
        assert entry["status"] in partners.STATUSES
        assert entry["source"] == "builtin"
        assert entry["checked_at"] == "2026-12-26"
        assert entry["model"] == "other"
        assert entry["region"] == "Россия"
        assert entry["payout_note"] == ""
        assert entry["cookie_days"] is None
        assert entry["ad_marking"] == {"erid_required": True, "ord": False}
        assert entry["disclosure"].strip()
        assert "signup_url" not in entry and "terms_url" not in entry
        partners.validate_entry(entry)


def test_builtin_catalog_values() -> None:
    catalog = partners.load_catalog()
    assert {key: value["name"] for key, value in catalog.items()} == {
        "ozon": "Ozon",
        "yandex-market": "Яндекс Маркет",
        "aviasales": "Aviasales",
        "ostrovok": "Островок",
    }
    assert {key: value["category"] for key, value in catalog.items()} == {
        "ozon": "маркетплейс",
        "yandex-market": "маркетплейс",
        "aviasales": "авиабилеты",
        "ostrovok": "отели",
    }
    for entry in catalog.values():
        assert entry["site"].startswith("https://")
        assert entry["program"] == "Партнёрская программа не подтверждена"


# --- схема: невалидные значения ------------------------------------------------------

@pytest.mark.parametrize("field, bad", [
    ("name", ""), ("name", "   "),
    ("program", ""), ("program", " \t "),
    ("category", ""), ("category", "  "),
    ("region", ""), ("region", " "),
    ("disclosure", ""), ("disclosure", "  "),
    ("site", "ftp://x.ru"), ("site", "ozon.ru"), ("site", "http://"),
    ("site", " https://a.ru"),
    ("checked_at", "26.12.2026"), ("checked_at", "20261226"),
    ("checked_at", "2026-13-01"),
    ("status", "published"),
    ("id", "Ozon"), ("id", "o"), ("id", "a" * 42),
    ("model", "fix"),
    ("signup_url", "ftp://x.ru"),
    ("payout_note", 7),
])
def test_invalid_field_raises_catalog_error_with_field(field: str, bad) -> None:
    with pytest.raises(partners.CatalogError) as info:
        partners.validate_entry(_entry(**{field: bad}))
    assert field in str(info.value)


@pytest.mark.parametrize("bad", [True, -1, "7", 1.5])
def test_invalid_cookie_days(bad) -> None:
    with pytest.raises(partners.CatalogError) as info:
        partners.validate_entry(_entry(cookie_days=bad))
    assert "cookie_days" in str(info.value)


def test_invalid_ad_marking_values() -> None:
    for key, bad in (("erid_required", "true"), ("ord", 1)):
        entry = _entry()
        entry["ad_marking"] = {"erid_required": True, "ord": False}
        entry["ad_marking"][key] = bad
        with pytest.raises(partners.CatalogError) as info:
            partners.validate_entry(entry)
        assert f"ad_marking.{key}" in str(info.value)


def test_extra_key_rejected_by_name() -> None:
    with pytest.raises(partners.CatalogError) as info:
        partners.validate_entry(_entry(disclousre="лишний ключ"))
    assert "disclousre" in str(info.value)


def test_missing_required_key_named() -> None:
    entry = _entry()
    del entry["region"]
    with pytest.raises(partners.CatalogError) as info:
        partners.validate_entry(entry)
    assert "region" in str(info.value)


@pytest.mark.parametrize("raw", ["строка", ["список"], None, 42])
def test_non_object_entry_rejected(raw) -> None:
    with pytest.raises(partners.CatalogError) as info:
        partners.validate_entry(raw, index=0)
    assert "запись" in str(info.value)


# --- пользовательский каталог --------------------------------------------------------

def test_user_catalog_overrides_builtin_without_touching_builtin_file(user_file: Path) -> None:
    before = _sha(partners.BUILTIN_PATH)
    override = _entry()
    override["id"] = "ozon"
    override["name"] = "Ozon (своя запись)"
    override["source"] = "builtin"
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_text(json.dumps([override], ensure_ascii=False), encoding="utf-8")

    catalog = partners.load_catalog()
    assert catalog["ozon"]["name"] == "Ozon (своя запись)"
    assert catalog["ozon"]["source"] == "user"
    assert len(catalog) == len(BUILTIN_IDS)
    assert catalog["aviasales"]["source"] == "builtin"
    assert _sha(partners.BUILTIN_PATH) == before

    user_file.unlink()
    restored = partners.load_catalog()
    assert restored["ozon"]["name"] == "Ozon"
    assert restored["ozon"]["source"] == "builtin"
    assert _sha(partners.BUILTIN_PATH) == before


def test_user_file_without_two_entries_is_not_broken(user_file: Path) -> None:
    user_file.parent.mkdir(parents=True, exist_ok=True)
    base = _entry()
    second = _entry(id="second-programma", name="Вторая программа")
    user_file.write_text(json.dumps([base, second], ensure_ascii=False), encoding="utf-8")
    catalog = partners.load_catalog()
    assert len(catalog) == len(BUILTIN_IDS) + 2
    assert catalog["test-programma"]["source"] == "user"
    assert catalog["second-programma"]["source"] == "user"


# --- команда: add / show / list / remove --------------------------------------------

def test_env_moves_write_to_temp_and_load_catalog_sees_it(user_file: Path, capsys) -> None:
    code, out, err = _run(["add", str(VALID)], capsys)
    assert (code, err) == (0, "")
    assert "добавлено: test-programma" in out
    assert user_file.is_file()
    home_file = partners.project.install_home() / "partners.json"
    assert not home_file.exists()
    catalog = partners.load_catalog()
    assert catalog["test-programma"]["source"] == "user"
    assert catalog["test-programma"]["name"] == "Тестовая программа"


def test_add_show_list_remove_roundtrip(user_file: Path, capsys) -> None:
    code, out, _ = _run(["add", str(VALID)], capsys)
    assert code == 0 and "добавлено: test-programma" in out

    code, out, _ = _run(["show", "test-programma"], capsys)
    assert code == 0 and "name: Тестовая программа" in out

    code, out, _ = _run(["list"], capsys)
    assert code == 0
    lines = [line for line in out.splitlines() if line.strip()]
    assert len(lines) >= 5
    assert "test-programma" in out
    assert lines[0].split() == ["id", "name", "program", "category", "model", "status",
                                "checked_at"]

    code, out, _ = _run(["remove", "test-programma"], capsys)
    assert code == 0 and "удалено: test-programma" in out
    assert json.loads(user_file.read_text(encoding="utf-8")) == []

    code, out, err = _run(["show", "test-programma"], capsys)
    assert code == 1 and "ошибка:" in err
    assert "test-programma" not in partners.load_catalog()


def test_remove_builtin_entry_refused(user_file: Path, capsys) -> None:
    code, out, err = _run(["remove", "ozon"], capsys)
    assert code == 1 and "ошибка:" in err
    assert not user_file.exists()
    catalog = partners.load_catalog()
    assert catalog["ozon"]["source"] == "builtin"


def test_remove_unknown_and_show_unknown_codes(user_file: Path, capsys) -> None:
    for argv in (["show", "nope"], ["remove", "nope"]):
        code, out, err = _run(argv, capsys)
        assert code == 1
        assert "ошибка:" in err
        assert "Traceback" not in err
    assert not user_file.exists()


def test_remove_restores_builtin_after_user_override(user_file: Path, capsys) -> None:
    override = _entry(id="ozon", name="Ozon (своя запись)")
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_text(json.dumps([override], ensure_ascii=False), encoding="utf-8")
    code, out, _ = _run(["remove", "ozon"], capsys)
    assert code == 0 and "удалено: ozon" in out
    assert partners.load_catalog()["ozon"]["name"] == "Ozon"


# --- check ---------------------------------------------------------------------------

def test_check_valid_and_invalid_files(user_file: Path, capsys) -> None:
    code, out, err = _run(["check", str(VALID)], capsys)
    assert code == 0 and "ошибок нет" in out

    code, out, err = _run(["check", str(INVALID)], capsys)
    assert code == 1
    assert str(INVALID) in out
    assert "site" in out

    code, out, err = _run(["check"], capsys)
    assert code == 0 and "записей 4" in out


def test_check_missing_path_and_broken_json(user_file: Path, tmp_path: Path, capsys) -> None:
    missing = tmp_path / "nope.json"
    code, out, err = _run(["check", str(missing)], capsys)
    assert code == 1 and "ошибка:" in err
    assert "Traceback" not in err

    broken = tmp_path / "broken.json"
    broken.write_text("{не json", encoding="utf-8")
    code, out, err = _run(["check", str(broken)], capsys)
    assert code == 1
    assert str(broken) in out and "каталог" in out


def test_check_without_arg_reports_broken_user_catalog(user_file: Path, capsys) -> None:
    user_file.parent.mkdir(parents=True, exist_ok=True)
    user_file.write_text("{}", encoding="utf-8")
    code, out, err = _run(["check"], capsys)
    assert code == 1
    assert "ошибка:" in err and "каталог" in err


# --- json ----------------------------------------------------------------------------

def test_list_json_and_show_json(user_file: Path, capsys) -> None:
    code, out, _ = _run(["list", "--json"], capsys)
    assert code == 0
    data = json.loads(out)
    assert isinstance(data, list) and len(data) >= 4
    for item in data:
        assert {"id", "name", "status", "source"} <= set(item)

    code, out, _ = _run(["show", "ozon", "--json"], capsys)
    assert code == 0
    entry = json.loads(out)
    assert isinstance(entry, dict) and entry["id"] == "ozon"
    assert entry["source"] == "builtin"


# --- отказы add ----------------------------------------------------------------------

def test_add_invalid_file_refused_and_user_file_unchanged(user_file: Path, capsys) -> None:
    code, out, err = _run(["add", str(INVALID)], capsys)
    assert code == 1 and "ошибка:" in err and "site" in err
    assert not user_file.exists()

    code, out, _ = _run(["add", str(VALID)], capsys)
    assert code == 0
    snapshot = user_file.read_bytes()
    code, out, err = _run(["add", str(INVALID)], capsys)
    assert code == 1
    assert user_file.read_bytes() == snapshot


def test_add_array_file_refused(user_file: Path, tmp_path: Path, capsys) -> None:
    array_file = tmp_path / "two.json"
    base = _entry()
    array_file.write_text(json.dumps([base, _entry(id="second-programma")], ensure_ascii=False),
                          encoding="utf-8")
    code, out, err = _run(["add", str(array_file)], capsys)
    assert code == 1
    assert "ошибка:" in err and "запись" in err
    assert not user_file.exists()


def test_add_single_object_file_accepted(user_file: Path, tmp_path: Path, capsys) -> None:
    object_file = tmp_path / "one.json"
    object_file.write_text(json.dumps(_entry(), ensure_ascii=False), encoding="utf-8")
    code, out, _ = _run(["add", str(object_file)], capsys)
    assert code == 0 and "добавлено: test-programma" in out
    assert partners.load_catalog()["test-programma"]["source"] == "user"


def test_add_missing_file_refused(user_file: Path, tmp_path: Path, capsys) -> None:
    code, out, err = _run(["add", str(tmp_path / "missing.json")], capsys)
    assert code == 1 and "ошибка:" in err
    assert not user_file.exists()


# --- коды разбора --------------------------------------------------------------------

def test_parse_errors_codes(capsys) -> None:
    code, out, err = _run(["zzz"], capsys)
    assert code == 2 and "usage:" in err
    code, out, err = _run([], capsys)
    assert code == 2 and "usage:" in err
    for action in ("show", "add", "remove"):
        code, out, err = _run([action], capsys)
        assert code == 2 and "usage:" in err


# --- сеть не используется ------------------------------------------------------------

def test_no_network_calls(user_file: Path, capsys, monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise AssertionError("сеть не должна вызываться")

    monkeypatch.setattr(socket, "socket", boom)
    monkeypatch.setattr(urllib.request, "urlopen", boom)

    catalog = partners.load_catalog()
    assert "ozon" in catalog
    for entry in catalog.values():
        partners.validate_entry(entry)
    assert _run(["add", str(VALID)], capsys)[0] == 0
    assert _run(["list"], capsys)[0] == 0
    assert _run(["show", "test-programma"], capsys)[0] == 0
    assert _run(["check"], capsys)[0] == 0
    assert _run(["check", str(VALID)], capsys)[0] == 0
    assert _run(["remove", "test-programma"], capsys)[0] == 0


# --- встроенный файл не меняется командами -------------------------------------------

def test_builtin_partners_json_unchanged_by_commands(user_file: Path, capsys) -> None:
    before = _sha(partners.BUILTIN_PATH)
    assert _run(["add", str(VALID)], capsys)[0] == 0
    assert _run(["list"], capsys)[0] == 0
    assert _run(["show", "ozon"], capsys)[0] == 0
    assert _run(["check"], capsys)[0] == 0
    assert _run(["remove", "test-programma"], capsys)[0] == 0
    assert _sha(partners.BUILTIN_PATH) == before
