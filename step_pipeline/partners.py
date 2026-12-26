# -*- coding: utf-8 -*-
"""Каталог партнёрских программ: данные, а не скрейпинг.

Встроенный каталог лежит рядом с модулем (`partners.json`), пользовательский — по
переменной `PIPELINE_PARTNERS_FILE` или в `<install_home>/partners.json`. Сеть не
используется: запись проверяется только по схеме и дате `checked_at`, а наличие
программы, условия и выплаты подтверждает владелец.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    from . import project
except ImportError:  # pragma: no cover - отладка файлом
    import project  # type: ignore

BUILTIN_PATH = Path(__file__).resolve().parent / "partners.json"
ENV_FILE = "PIPELINE_PARTNERS_FILE"

MODELS = ("cpa", "referral", "revshare", "other")
STATUSES = ("active", "none", "no_data")
SOURCES = ("builtin", "user")

ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,40}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

REQUIRED_KEYS = ("id", "name", "program", "category", "site", "model", "region",
                 "status", "checked_at", "disclosure", "ad_marking")
OPTIONAL_KEYS = ("signup_url", "terms_url", "payout_note", "cookie_days")
ALLOWED_KEYS = frozenset(REQUIRED_KEYS + OPTIONAL_KEYS + ("source",))
TEXT_KEYS = ("name", "program", "category", "region", "disclosure")
URL_KEYS = ("site", "signup_url", "terms_url")


class CatalogError(ValueError):
    """Ошибка схемы записи или файла каталога (текст — для человека, одной строкой)."""

    def __init__(self, detail: str, *, field: str = "", record: str | None = None,
                 path: str | Path | None = None) -> None:
        self.detail = detail
        self.field = field
        self.record = record
        self.path = str(path) if path is not None else ""
        body = f"{field or 'каталог'}: {detail}"
        if record is not None:
            body = f"запись {record or 'без id'}: {body}"
        super().__init__((f"каталог {self.path}: " if self.path else "") + body)


def _fail(field: str, detail: str, record: str | None) -> None:
    raise CatalogError(detail, field=field, record=record)


def _check_url(field: str, value: Any, record: str | None) -> None:
    if not isinstance(value, str) or not value or any(ch.isspace() for ch in value):
        return _fail(field, "ожидается URL http/https без пробельных символов", record)
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        _fail(field, "ожидается URL http/https с непустым доменом", record)


def validate_entry(entry: Any, *, index: int | None = None) -> dict:
    """Проверить одну запись каталога по схеме; вернуть её копию или `CatalogError`."""
    if not isinstance(entry, dict):
        raise CatalogError("ожидается объект JSON", field="запись")
    raw_id = entry.get("id")
    if isinstance(raw_id, str) and ID_RE.fullmatch(raw_id):
        record = raw_id
    elif index is not None:
        record = f"#{index + 1}"
    else:
        record = ""

    extra = sorted(set(entry) - ALLOWED_KEYS)
    if extra:
        _fail(extra[0], "лишний ключ", record)
    for key in REQUIRED_KEYS:
        if key not in entry:
            _fail(key, "обязательное поле отсутствует", record)
    if not isinstance(raw_id, str) or not ID_RE.fullmatch(raw_id):
        _fail("id", "ожидается строка вида ^[a-z][a-z0-9-]{1,40}$", record)
    for key in TEXT_KEYS:
        value = entry.get(key)
        if not isinstance(value, str) or not value.strip():
            _fail(key, "ожидается непустая строка", record)
    model = entry.get("model")
    if not isinstance(model, str) or model not in MODELS:
        _fail("model", f"ожидается одно из {', '.join(MODELS)}", record)
    status = entry.get("status")
    if not isinstance(status, str) or status not in STATUSES:
        _fail("status", f"ожидается одно из {', '.join(STATUSES)}", record)
    _check_url("site", entry.get("site"), record)
    checked_at = entry.get("checked_at")
    if not isinstance(checked_at, str) or not DATE_RE.fullmatch(checked_at):
        _fail("checked_at", "ожидается дата YYYY-MM-DD", record)
    try:
        datetime.date.fromisoformat(checked_at)
    except ValueError:
        _fail("checked_at", "несуществующая дата", record)
    marking = entry.get("ad_marking")
    if not isinstance(marking, dict):
        _fail("ad_marking", "ожидается объект с erid_required и ord", record)
    marking_extra = sorted(set(marking) - {"erid_required", "ord"})
    if marking_extra:
        _fail(f"ad_marking.{marking_extra[0]}", "лишний ключ", record)
    for key in ("erid_required", "ord"):
        if key not in marking:
            _fail(f"ad_marking.{key}", "обязательное поле отсутствует", record)
        if not isinstance(marking[key], bool):
            _fail(f"ad_marking.{key}", "ожидается true или false (булево)", record)
    for key in ("signup_url", "terms_url"):
        if key in entry and entry[key] is not None:
            _check_url(key, entry[key], record)
    if "payout_note" in entry and not isinstance(entry["payout_note"], str):
        _fail("payout_note", "ожидается строка (пустая допустима)", record)
    if "cookie_days" in entry and entry["cookie_days"] is not None:
        days = entry["cookie_days"]
        if isinstance(days, bool) or not isinstance(days, int) or days < 0:
            _fail("cookie_days", "ожидается целое неотрицательное число или null", record)
    return dict(entry)


def user_catalog_path() -> Path:
    """Путь пользовательского каталога: env `PIPELINE_PARTNERS_FILE`, иначе установка."""
    env = os.environ.get(ENV_FILE)
    if env:
        return Path(env).expanduser()
    return project.install_home() / "partners.json"


def _read_file(path: Path, *, missing_ok: bool) -> list:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if missing_ok:
            return []
        raise CatalogError("файл не найден", field="файл", path=path) from None
    except OSError as exc:
        raise CatalogError(f"файл не прочитан: {exc}", field="файл", path=path) from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise CatalogError(f"битый JSON: {exc}", field="каталог", path=path) from None
    if not isinstance(data, list):
        raise CatalogError("ожидается JSON-массив записей", field="каталог", path=path)
    return data


def _validated_records(path: Path, *, missing_ok: bool) -> list[dict]:
    records: list[dict] = []
    for index, raw in enumerate(_read_file(path, missing_ok=missing_ok)):
        try:
            records.append(validate_entry(raw, index=index))
        except CatalogError as exc:
            raise CatalogError(exc.detail, field=exc.field, record=exc.record,
                               path=path) from None
    return records


def check_file(path: Path | str) -> list[CatalogError]:
    """Проверить один файл каталога и вернуть все находки (пусто — чисто)."""
    target = Path(path).expanduser()
    if not target.is_file():
        return [CatalogError("файл не найден", field="файл", path=target)]
    try:
        data = _read_file(target, missing_ok=False)
    except CatalogError as exc:
        return [exc]
    findings: list[CatalogError] = []
    for index, raw in enumerate(data):
        try:
            validate_entry(raw, index=index)
        except CatalogError as exc:
            findings.append(CatalogError(exc.detail, field=exc.field, record=exc.record,
                                         path=target))
    return findings


def load_catalog() -> dict[str, dict]:
    """Слить встроенный и пользовательский каталог: id -> запись, порядок по id.

    Пользовательская запись с тем же id перекрывает встроенную; отсутствие
    пользовательского файла — пустой пользовательский каталог, не ошибка.
    """
    merged: dict[str, dict] = {}
    sources = (("builtin", BUILTIN_PATH, False),
               ("user", user_catalog_path(), True))
    for source, path, missing_ok in sources:
        for raw in _validated_records(path, missing_ok=missing_ok):
            raw["source"] = source
            merged[raw["id"]] = raw
    return {key: merged[key] for key in sorted(merged)}


def _write_records(path: Path, records: list[dict]) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp",
                                        dir=str(path.parent))
    except OSError as exc:
        raise CatalogError(f"каталог не подготовлен: {exc}", field="файл", path=path) from None
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(records, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        os.replace(tmp, path)
    except OSError as exc:
        raise CatalogError(f"файл не записан: {exc}", field="файл", path=path) from None
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _user_records(path: Path) -> list[dict]:
    records = _validated_records(path, missing_ok=True)
    for record in records:
        record.pop("source", None)
    return records


def add_entry(entry: dict, *, path: Path | None = None) -> dict:
    """Добавить/заменить запись в пользовательском каталоге (upsert по id).

    Запись сначала проверяется схемой; при отказе пользовательский файл не трогается.
    `source` срезается; запись файла атомарна (временный файл рядом + `os.replace`).
    """
    record = validate_entry(entry)
    record.pop("source", None)
    target = path or user_catalog_path()
    records = _user_records(target)
    for index, existing in enumerate(records):
        if existing.get("id") == record["id"]:
            records[index] = record
            break
    else:
        records.append(record)
    _write_records(target, records)
    return record


def remove_entry(entry_id: str, *, path: Path | None = None) -> str:
    """Удалить пользовательскую запись по id; встроенную удалить нельзя."""
    target = path or user_catalog_path()
    records = _user_records(target)
    kept = [record for record in records if record.get("id") != entry_id]
    if len(kept) == len(records):
        builtin = _validated_records(BUILTIN_PATH, missing_ok=False)
        if any(record.get("id") == entry_id for record in builtin):
            raise CatalogError("встроенную запись удалить нельзя", field="id",
                               record=entry_id)
        raise CatalogError("запись не найдена", field="id", record=entry_id)
    _write_records(target, kept)
    return entry_id
