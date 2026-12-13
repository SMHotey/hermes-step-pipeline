# -*- coding: utf-8 -*-
"""Журнал доставки и проверка канала: план 24, шаг S3 (случаи T1–T5).

Стенд — фикстура `project` (`tests/engine/conftest.py`): копия движка, демо-план,
`pipeline.json`, запись утверждения. Канал включается в `pipeline.json` стенда,
переменные канала ставятся и снимаются `monkeypatch`, сеть и паузы подменяются:
`urllib.request.urlopen` и `time.sleep` в тестах не настоящие.

Что держат случаи:

- T1 — у успешной отправки есть строка исхода `ok: true` и пустой код;
- T2 — нет чата: отказ `notify_unreachable`, в журнале нет ни токена, ни текста;
- T3 — HTTP 401: `notify_rejected`, тело обрезано, повтора нет (Д3);
- T4 — `unreachable_since` — начало непрерывной серии отказов (Д9);
- T5 — `health --notify` зовёт только `getMe`, кэш 10 минут, сообщение не шлётся.
"""
from __future__ import annotations

import io
import json
import time
import urllib.error
from pathlib import Path

import pytest

from engine_kit import make_project  # noqa: F401 - импорт ставит движок на sys.path

import config as config_mod  # noqa: E402
import gate  # noqa: E402
import health  # noqa: E402

#: Имя файла журнала: литерал в тесте второй раз не пишется.
JOURNAL = health.NOTIFY_FILE

#: Значение токена в тестах: оно обязано не попасть в журнал ни в каком виде.
SECRET = "SECRET-TOKEN-VALUE"


# ─────────────────────────────── стенд ───────────────────────────────


@pytest.fixture()
def no_board(monkeypatch, tmp_path: Path) -> Path:
    """Борды нет вовсе: `kanban_db` указывает на несуществующий файл."""
    path = tmp_path / "no-board.db"
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(path))
    return path


def enable_notify(project: Path) -> config_mod.Config:
    """Включить канал в `pipeline.json` стенда и вернуть конфигурацию проекта."""
    path = Path(project) / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.setdefault("notify", {})["enabled"] = True
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return config_mod.load(project)


def journal_path(project: Path) -> Path:
    return Path(project) / ".pipeline" / "state" / JOURNAL


def journal_rows(project: Path) -> list[dict]:
    """Все разобранные строки журнала доставки (файла нет — пустой список)."""
    path = journal_path(project)
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def write_journal(project: Path, rows: list[dict]) -> Path:
    """Записать журнал руками: случай T4 проверяет правило витрины, а не запись."""
    path = journal_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows),
                    encoding="utf-8")
    return path


class FakeResponse:
    """Ответ Bot API для подмены `urlopen`: контекст-менеджер со `status` и `read()`."""

    def __init__(self, status: int = 200, body: bytes = b'{"ok":true}') -> None:
        self.status = status
        self._body = body

    def __enter__(self) -> "FakeResponse":
        return self

    def __exit__(self, *exc) -> bool:
        return False

    def read(self) -> bytes:
        return self._body


def ok_urlopen(body: bytes = b'{"ok":true}', status: int = 200):
    """Подмена `urlopen`: любой вызов отвечает заданным телом."""
    def opener(request, timeout=None, context=None):
        return FakeResponse(status, body)
    return opener


def no_sleep(monkeypatch) -> None:
    """Паузы между попытками в тестах не стоят секунд."""
    monkeypatch.setattr(gate.time, "sleep", lambda seconds: None)


# ─────────────────────────────── случаи ───────────────────────────────


def test_successful_send_writes_ok_line(project: Path, monkeypatch, no_board: Path) -> None:
    """T1: успешная отправка — ровно одна строка `ok: true` с пустым кодом.

    `text_len` — длина фактически отправленного текста (префикс пуст в шаблоне),
    `ts` — число epoch секунд, а не строка: витрина понимает число.
    """
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    cfg = enable_notify(project)
    monkeypatch.setenv(str(cfg.notify["token_env"]), "123:ABC")
    monkeypatch.setenv(str(cfg.notify["chat_env"]), "42")
    monkeypatch.setattr(gate.urllib.request, "urlopen", ok_urlopen())
    no_sleep(monkeypatch)
    started = time.time()

    assert gate.notify(cfg, "текст сообщения") is True

    rows = journal_rows(project)
    assert len(rows) == 1, rows
    row = rows[0]
    assert row["ok"] is True
    assert row["code"] == ""
    assert row["error"] == ""
    assert row["text_len"] == len("текст сообщения")
    assert isinstance(row["ts"], (int, float)) and not isinstance(row["ts"], bool)
    assert abs(float(row["ts"]) - started) <= 60, row["ts"]


def test_missing_chat_writes_unreachable_without_secret(project: Path, monkeypatch,
                                                        no_board: Path) -> None:
    """T2: нет чата — отказ `notify_unreachable`, сеть не нужна, секретов в журнале нет."""
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    cfg = enable_notify(project)
    monkeypatch.setenv(str(cfg.notify["token_env"]), SECRET)
    monkeypatch.delenv(str(cfg.notify["chat_env"]), raising=False)

    def forbidden(*args, **kwargs):
        pytest.fail("сеть не нужна: при отсутствии чата отправки нет")

    monkeypatch.setattr(gate.urllib.request, "urlopen", forbidden)
    no_sleep(monkeypatch)

    assert gate.notify(cfg, "секретный текст сообщения") is False

    rows = journal_rows(project)
    assert len(rows) == 1, rows
    assert rows[0]["ok"] is False
    assert rows[0]["code"] == "notify_unreachable"
    assert rows[0]["error"]
    raw = journal_path(project).read_text(encoding="utf-8")
    assert SECRET not in raw
    assert "секретный текст сообщения" not in raw


def test_http_401_writes_rejected_and_truncated_error(project: Path, monkeypatch,
                                                      no_board: Path) -> None:
    """T3: HTTP-ответ 401 — `notify_rejected`, тело обрезано, повтора нет (Д3)."""
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    cfg = enable_notify(project)
    monkeypatch.setenv(str(cfg.notify["token_env"]), SECRET)
    monkeypatch.setenv(str(cfg.notify["chat_env"]), SECRET)

    body = b'{"ok":false,"description":"Unauthorized"}' + b"x" * 500
    calls: list[str] = []

    def rejected(request, timeout=None, context=None):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {},
                                     io.BytesIO(body))

    monkeypatch.setattr(gate.urllib.request, "urlopen", rejected)
    no_sleep(monkeypatch)

    assert gate.notify(cfg, "текст") is False

    rows = journal_rows(project)
    assert len(rows) == 1, rows
    assert rows[0]["code"] == "notify_rejected"
    assert len(rows[0]["error"]) <= 200, len(rows[0]["error"])
    assert "Unauthorized" in rows[0]["error"]
    assert SECRET not in rows[0]["error"]
    assert len(calls) == 1, f"HTTP-ответ не повторяется, а попыток было {len(calls)}"


def test_three_failures_unreachable_since_is_first(project: Path, monkeypatch,
                                                   no_board: Path) -> None:
    """T4: `unreachable_since` — время первой строки серии, успех серию обнуляет (Д9)."""
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    cfg = config_mod.load(project)
    moment = time.time()
    write_journal(project, [
        {"ts": moment - 300, "ok": False, "code": "notify_unreachable",
         "text_len": 5, "error": "нет связи"},
        {"ts": moment - 240, "ok": False, "code": "notify_unreachable",
         "text_len": 5, "error": "нет связи"},
        {"ts": moment - 180, "ok": False, "code": "notify_unreachable",
         "text_len": 5, "error": "нет связи"},
    ])

    data = health.collect(project, cfg, now=moment)
    notify = data["notify"]
    assert notify["journal"] is True
    assert notify["last_error_at"] == health.stamp(moment - 180)
    assert notify["failed_24h"] == 3
    assert notify["unreachable_since"] == health.stamp(moment - 300), \
        "серия начинается с первой строки, а не с последней"

    row = {"ts": moment - 60, "ok": True, "code": "", "text_len": 3, "error": ""}
    path = journal_path(project)
    path.write_text(path.read_text(encoding="utf-8") + json.dumps(row) + "\n", encoding="utf-8")

    again = health.collect(project, cfg, now=moment)["notify"]
    assert again["unreachable_since"] is None
    assert again["last_ok_at"] == health.stamp(moment - 60)
    assert again["sent_24h"] == 1


def test_channel_check_calls_get_me_only_and_caches(project: Path, monkeypatch,
                                                    no_board: Path) -> None:
    """T5: проверка канала — один `getMe`, без `sendMessage`, кэш 600 секунд (Д7)."""
    monkeypatch.delenv("PIPELINE_STATE_DIR", raising=False)
    cfg = enable_notify(project)
    monkeypatch.setenv(str(cfg.notify["token_env"]), "123:ABC")
    monkeypatch.delenv(str(cfg.notify["chat_env"]), raising=False)

    calls: list[str] = []

    def get_me(request, timeout=None, context=None):
        calls.append(request.full_url)
        return FakeResponse(200, b'{"ok":true,"result":{"id":1}}')

    monkeypatch.setattr(gate.urllib.request, "urlopen", get_me)
    no_sleep(monkeypatch)
    moment = time.time()

    res = gate.notify_check(cfg, now=moment)
    assert res["ok"] is True
    assert res["cached"] is False
    assert len(calls) == 1, calls
    assert "/getMe" in calls[0], calls[0]
    assert not any("sendMessage" in url for url in calls), calls

    cache_path = Path(project) / ".pipeline" / "state" / "notify_check.json"
    assert cache_path.is_file()
    cache = json.loads(cache_path.read_text(encoding="utf-8"))
    assert cache["ok"] is True
    assert cache["method"] == "getMe"
    assert not journal_path(project).exists(), "проверка канала журнал не пишет"

    second = gate.notify_check(cfg, now=moment + 60)
    assert second["cached"] is True
    assert len(calls) == 1, "свежий кэш второго вызова не делает"

    third = gate.notify_check(cfg, now=moment + 700)
    assert third["cached"] is False
    assert len(calls) == 2, "кэш старше 600 секунд обновляется"
