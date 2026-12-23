# -*- coding: utf-8 -*-
"""UI-сервер: снимок, действия, настройки. Без модели и без настоящей борды."""
from __future__ import annotations

import hashlib
import gzip
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import (KANBAN_SCHEMA, _write_approval, install_project, run_gate,  # noqa: E402
                     stub_cards, complete_card)
import panel_pause  # noqa: E402
import project  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

# Терпение клиента к ответу панели, секунды. Сервер отвечает после двух-трёх запусков
# движка подпроцессом (снимок, сводка реестра, проверки), а на загруженной машине один
# запуск идёт секунды: 20 с хватало только на простаивающий хост, и прогон шага под
# нагрузкой падал `TimeoutError` на `/api/checks`, `/api/projects` и `/api/events`
# (прогоны 14-S2, F03). Это терпение теста, а не утверждение о поведении панели:
# ожидание кончается сразу, как только пришёл ответ, а таймаут остаётся границей
# «сервер не ответил вовсе».
REQUEST_TIMEOUT = 120.0


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка и планов — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "ui-project", board="uiboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"url": url, "root": root, "db": hermes_stub, "httpd": httpd,
               "state": httpd.RequestHandlerClass.state}
    finally:
        # `close_server` ставит флаг жизни: поток событий этого сервера не переживает
        # тест и не запускает движок в счётчиках соседних (F03 прогонов 14-S2).
        ui_server.close_server(httpd)


def get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read()
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if (exc.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, json.loads(raw.decode("utf-8") or "{}")


def post(url: str, payload: dict, headers: dict | None = None) -> tuple[int, dict]:
    """POST действия панели: по умолчанию JSON, переданные заголовки перекрывают."""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{url}/api/action", data=data,
                                     headers={"Content-Type": "application/json",
                                              **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read()
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if (exc.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, json.loads(raw.decode("utf-8") or "{}")


def stop_file(server) -> Path:
    """Файл стоп-флага плана 1: его появление значит, что действие выполнилось."""
    return server["root"] / ".pipeline" / "state" / "plan_1_stop.json"


def engine_counter(monkeypatch) -> list:
    """Счётчик запусков движка: `project.run_engine` — единственная точка всех запусков."""
    calls: list = []
    original = project.run_engine

    def counting(*args, **kwargs):
        calls.append(args)
        return original(*args, **kwargs)

    monkeypatch.setattr(project, "run_engine", counting)
    return calls


def get_raw(url: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """GET с заголовками: 304 приходит HTTPError'ом с пустым телом. Заголовки — в нижнем регистре.

    Сжатое тело (`Content-Encoding: gzip`) разжимается: хелпер читает ответ, а не байты
    провода; заголовки не меняются.
    """
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            raw = response.read()
            heads = {k.lower(): v for k, v in response.headers.items()}
            if heads.get("content-encoding") == "gzip":
                raw = gzip.decompress(raw)
            return response.status, heads, raw
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        heads = {k.lower(): v for k, v in exc.headers.items()}
        if heads.get("content-encoding") == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, heads, raw


#: Страховка от зависания ожидания кадра, секунды. Это НЕ ожидание по часам: кадр будит
#: ожидающего сам, поэтому срок не зависит от загрузки машины, — предел нужен только на
#: случай, когда поток открыт, а кадра нет вовсе (тогда тест обязан кончиться, а не висеть).
#: Прежние пределы (15–20 с) были ожиданием по часам, и под нагрузкой прогона одна сборка
#: снимка (три запуска движка) в них не укладывалась — тест мигал (F13 реестра плана 21).
EVENT_HANG_GUARD = 180.0


def open_events(url: str, timeout: float = REQUEST_TIMEOUT) -> dict:
    """Открыть поток событий в потоке-демоне и копить разобранные кадры (строки `data:`).

    Тайм-аут сокета длинный: сервер молчит между кадрами (пинг раз в 10 с), а терпение
    теста задаёт `wait_frames`, а не чтение.
    """
    frames: list[dict] = []
    headers: dict = {}
    errors: list[BaseException] = []
    holder: dict = {}
    # Одна переменная условия на кадры: читатель будит ожидающего сразу после разбора
    # кадра, поэтому ожидание событийное, без опроса по часам.
    cond = threading.Condition()
    stop = threading.Event()
    done = threading.Event()

    def worker() -> None:
        try:
            response = urllib.request.urlopen(url, timeout=timeout)
            holder["response"] = response
            headers.update({k.lower(): v for k, v in response.headers.items()})
            for raw in response:
                line = raw.decode("utf-8", "replace").rstrip()
                if line.startswith("data:"):
                    frame = json.loads(line[5:].strip())
                    with cond:
                        frames.append(frame)
                        cond.notify_all()
                if stop.is_set():
                    break
        except BaseException as exc:            # noqa: BLE001 — поток не должен ронять прогон
            errors.append(exc)
        finally:
            # Поток чтения вышел: новых кадров не будет, и ожидающий обязан это узнать,
            # иначе он ждал бы до страховочного предела.
            with cond:
                done.set()
                cond.notify_all()

    thread = threading.Thread(target=worker, daemon=True, name="sse-reader")
    thread.start()
    return {"frames": frames, "headers": headers, "errors": errors, "stop": stop,
            "cond": cond, "done": done, "thread": thread, "holder": holder}


def _wait_stream(event: dict, enough, limit: float = EVENT_HANG_GUARD) -> list[dict]:
    """Ждать кадры, пока не сбудется `enough(frames)`, читатель не выйдет или не выйдет срок.

    Время здесь — только страховка от зависания (`EVENT_HANG_GUARD`): нормальный выход
    приходит уведомлением читателя в тот же миг, когда кадр разобран, поэтому загрузка
    машины на исход не влияет.
    """
    deadline = time.monotonic() + float(limit)
    with event["cond"]:
        while True:
            frames = list(event["frames"])
            if enough(frames):
                return frames
            if event["done"].is_set():
                return frames               # поток чтения закрыт — кадров больше не будет
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return frames               # страховка: поток жив, а кадра нет вовсе
            event["cond"].wait(min(remaining, 0.5))


def wait_frames(event: dict, count: int, limit: float = EVENT_HANG_GUARD) -> list[dict]:
    """Дождаться count кадров: возврат сразу по приходу кадра, предел — против зависания."""
    return _wait_stream(event, lambda frames: len(frames) >= count, limit)


def wait_event_frame(event: dict, predicate, limit: float = EVENT_HANG_GUARD):
    """Дождаться кадра (кроме первого), который удовлетворяет предикату. None — не дождались.

    Пересборка снимка — три запуска движка, поэтому между изменением на диске и кадром
    проходит несколько секунд; промежуточные изменения дают лишние кадры, поэтому ждём
    именно нужный, а не «второй по счёту».
    """
    def enough(frames: list[dict]) -> bool:
        return any(predicate(frame) for frame in frames[1:])

    for frame in _wait_stream(event, enough, limit)[1:]:
        if predicate(frame):
            return frame
    return None


def write_atomic(path: Path, text: str) -> Path:
    """Записать файл через временный сосед и `os.replace`: наблюдатель видит один переход.

    Голый `write_text` рождает два состояния (файл создан пустым → файл дописан), и поток
    событий мог поймать промежуточное: снимок пересобирался дважды, а счётчик запусков
    движка в `test_events_stream_pushes_on_change` становился случайным.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)
    return path


def close_events(event: dict) -> None:
    """Закрыть читателя и соединение: обработчик сервера получит закрытый сокет и выйдет."""
    event["stop"].set()
    response = event["holder"].get("response")
    if response is not None:
        try:
            response.close()
        except OSError:
            pass


def test_index_page(server):
    with urllib.request.urlopen(server["url"] + "/", timeout=10) as response:
        html = response.read().decode("utf-8")
    assert response.status == 200
    assert "Конвейер шагов" in html
    assert "/api/snapshot" in html


def test_snapshot_lists_plans_and_steps(server):
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200 and data["ok"]
    assert data["project"] == "demo"
    assert data["board"] == "uiboard"
    assert [p["id"] for p in data["plans"]] == ["1"]
    assert [s["id"] for s in data["plan"]["steps"]] == ["S1", "S2"]
    assert data["plan"]["next"]["id"] == "S1"
    assert data["decision"]["action"] == "create_step"


def test_tick_creates_prompt_card(server):
    status, data = post(server["url"], {"action": "tick"})
    assert status == 200 and data["ok"]
    cards = stub_cards(server["db"])
    assert any(c["key"] == "planloop:1:S1:prompt" for c in cards)
    assert data["snapshot"]["plan"]["id"] == "1"


def test_stop_and_resume(server):
    status, data = post(server["url"], {"action": "stop", "reason": "переезд"})
    assert status == 200 and data["ok"]
    stop = json.loads((server["root"] / ".pipeline" / "state" /
                       "plan_1_stop.json").read_text(encoding="utf-8"))
    assert stop["kind"] == "owner"
    status, data = post(server["url"], {"action": "resume"})
    assert status == 200 and data["ok"]
    assert not (server["root"] / ".pipeline" / "state" / "plan_1_stop.json").exists()


def test_hold_and_unhold(server):
    assert post(server["url"], {"action": "hold", "step": "S1"})[0] == 200
    state = json.loads((server["root"] / ".pipeline" / "state" /
                        "plan_1_state.json").read_text(encoding="utf-8"))
    assert state["hold_steps"] == ["S1"]
    assert post(server["url"], {"action": "unhold", "step": "S1"})[0] == 200
    state = json.loads((server["root"] / ".pipeline" / "state" /
                        "plan_1_state.json").read_text(encoding="utf-8"))
    assert state["hold_steps"] == []


def test_hold_without_step_is_error(server):
    status, data = post(server["url"], {"action": "hold"})
    assert status == 400 and not data["ok"]


def write_questions(root: Path, rows: list[str]) -> Path:
    """Файл вопросов плана 1 в проекте панели: шапка нормативна (план 8, S5)."""
    path = root / "docs" / "reviews" / "plan-1-questions.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# Вопросы плана 1\n\n"
                    "| ID | Шаг | Вопрос | Варианты | Рекомендация | Статус | Ответ |\n"
                    "|---|---|---|---|---|---|---|\n" + "\n".join(rows) + "\n", encoding="utf-8")
    return path


def test_answer_action_closes_question(server):
    """Действие `answer` панели (8-S5): ответ пишется тем же путём, что у `/answer`."""
    root = server["root"]
    write_questions(root, ["| Q-1 | S1 | какой лимит карточек | A) две / B) три | A | открыт |  |"])
    status, data = post(server["url"], {"action": "answer", "plan": "1",
                                        "question": "Q-1", "value": "B"})
    assert status == 200 and data["ok"], data
    assert "вопрос Q-1 закрыт" in data["stdout"]
    text = (root / "docs" / "reviews" / "plan-1-questions.md").read_text(encoding="utf-8")
    assert "| закрыт |" in text and "B" in text


def test_answer_action_needs_question_and_value(server):
    """Действие `answer` без номера или без варианта — ошибка панели, файл не тронут."""
    status, data = post(server["url"], {"action": "answer", "plan": "1", "question": "Q-1"})
    assert status == 400 and not data["ok"]
    assert data["error"] == "нужен вопрос и вариант"
    assert not (server["root"] / "docs" / "reviews" / "plan-1-questions.md").exists()


def test_snapshot_carries_questions_with_deadline(server):
    """Снимок несёт `questions` (8-S5): варианты, рекомендация и дедлайн автовыбора.

    Дедлайн считает движок из `asked_at` в состоянии плана: времени вопроса в файле
    вопросов нет, поэтому одно другого не подменяет.
    """
    root = server["root"]
    write_questions(root, ["| Q-1 | S1 | какой лимит карточек | A) две / B) три | A | открыт |  |"])
    asked = 1_700_000_000
    state_path = root / ".pipeline" / "state" / "plan_1_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    state["questions"] = {"Q-1": {"asked_at": asked}}
    state_path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")

    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200 and data["ok"], data
    rows = data["questions"]
    assert [row["id"] for row in rows] == ["Q-1"] and rows[0]["step"] == "S1"
    assert [option["letter"] for option in rows[0]["options"]] == ["A", "B"]
    assert rows[0]["recommend"] == "A" and rows[0]["status"] == "открыт"
    assert rows[0]["asked_at"] and rows[0]["deadline_at"]


def test_answer_in_preview_is_refused(tmp_path: Path, hermes_stub: Path):
    """Предпросмотр: окно вопроса действие `answer` не проводит, файл вопросов цел (8-S5)."""
    root = install_project(tmp_path / "ui-preview-answer", board="uiboard")
    path = write_questions(root, ["| Q-1 | S1 | какой лимит карточек | A) две / B) три | A | "
                                  "открыт |  |"])
    before = path.read_bytes()
    with running(root, preview=True) as (url, _httpd):
        status, data = post(url, {"action": "answer", "plan": "1", "question": "Q-1", "value": "B"})
    assert status == 400 and "предпросмотр" in data["error"], data
    assert path.read_bytes() == before


def test_save_config(server):
    status, data = post(server["url"], {"action": "save_config", "config": {
        "board": "newboard", "driven_plans": "1,2", "require_prompt": False,
        "runtimes": {"step": "5h"}}, "confirm": True})
    assert status == 200 and data["ok"]
    cfg = json.loads((server["root"] / "pipeline.json").read_text(encoding="utf-8"))
    assert cfg["board"] == "newboard"
    assert cfg["driven_plans"] == ["1", "2"]
    assert cfg["require_prompt"] is False
    assert cfg["runtimes"]["step"] == "5h"
    assert cfg["runtimes"]["review"] == "150m"     # остальные значения не потерялись


def test_save_config_rejects_empty_board(server):
    status, data = post(server["url"], {"action": "save_config", "config": {"board": "  "}})
    assert status == 400 and not data["ok"]


def test_unknown_action(server):
    status, data = post(server["url"], {"action": "launch"})
    assert status == 400


def test_cards_and_journal_in_snapshot(server):
    run_gate(server["root"], "--run")            # карточка постановки
    (server["root"] / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text("# p\n", encoding="utf-8")
    run_gate(server["root"], "--run")            # карточка шага
    complete_card(server["db"], ":step")
    run_gate(server["root"], "--run")            # карточка ревью
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    keys = [c["idempotency_key"] for c in data["cards"]]
    assert any(k.endswith(":review:1") for k in keys)
    assert data["plan"]["steps"][0]["closed"] is False


def card_stamp(ts: int) -> str:
    """Метка карточки так, как её пишет снимок: «05.11.2026 12:47» в локальной зоне."""
    return time.strftime("%d.%m.%Y %H:%M", time.localtime(ts))


def test_overview_cards_show_work_start_and_end(server):
    """Блок «Карточки ролей»: у закрытой карточки начало и окончание, у идущей — только начало.

    Начало — время, когда карточку взяли в работу (`started_at`); у карточки, которая ещё
    не начиналась, — создание, чтобы строка не осталась без времени. Окончание — только
    `completed_at`: карточка в работе его не имеет.
    """
    now = int(time.time())
    done_key = "planloop:1:S1:step"
    live_key = "planloop:1:S1:review"
    add_step_card(server["db"], done_key, "demo", now - 5000)
    set_card_times(server["db"], ":step", started=now - 4000, completed=now - 600)
    add_step_card(server["db"], live_key, "demo", now - 900, status="running")

    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    shown = {card["idempotency_key"]: card for card in data["cards"]}
    assert shown[done_key]["start"] == card_stamp(now - 4000)
    assert shown[done_key]["end"] == card_stamp(now - 600)
    assert shown[live_key]["start"] == card_stamp(now - 900)
    assert shown[live_key]["end"] == ""

    html = index_html()
    assert "начало ${c.start}" in html and "окончание ${c.end}" in html


def test_overview_card_without_times_has_no_1970(server):
    """Пустые метки — пустые строки, а не 1970 год: нули в колонке меткой не считаются."""
    now = int(time.time())
    key = "planloop:1:S2:step"
    add_step_card(server["db"], key, "demo", now - 100)
    set_card_times(server["db"], ":step", started=0, completed=0)

    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    card = next(item for item in data["cards"] if item["idempotency_key"] == key)
    assert card["start"] == card_stamp(now - 100)     # от создания
    assert card["end"] == ""


def test_post_with_text_plain_is_rejected(server):
    status, data = post(server["url"], {"action": "stop", "reason": "csrf"},
                        headers={"Content-Type": "text/plain"})
    assert status == 415
    assert data["ok"] is False
    assert "application/json" in data["error"]
    assert not stop_file(server).exists()                # действие не выполнилось
    assert server["state"].tail() == []                   # движок не запускался


def test_post_with_foreign_origin_is_rejected(server):
    status, data = post(server["url"], {"action": "stop", "reason": "csrf"},
                        headers={"Origin": "http://evil.example"})
    assert status == 403
    assert data["ok"] is False
    assert not stop_file(server).exists()
    assert server["state"].tail() == []


def test_post_with_cross_site_fetch_site_is_rejected(server):
    status, data = post(server["url"], {"action": "stop", "reason": "csrf"},
                        headers={"Sec-Fetch-Site": "cross-site"})
    assert status == 403
    assert data["ok"] is False
    assert not stop_file(server).exists()
    assert server["state"].tail() == []


def test_post_without_origin_works_like_curl(server):
    status, data = post(server["url"], {"action": "stop", "reason": "curl"})
    assert status == 200 and data["ok"]
    assert stop_file(server).exists()
    stop = json.loads(stop_file(server).read_text(encoding="utf-8"))
    assert stop["kind"] == "owner"
    assert stop["reason"] == "curl"


def test_post_from_panel_origin_works(server):
    status, data = post(server["url"], {"action": "stop", "reason": "панель"},
                        headers={"Origin": server["url"], "Sec-Fetch-Site": "same-origin"})
    assert status == 200 and data["ok"]
    assert stop_file(server).exists()


def test_security_headers_on_page(server):
    with urllib.request.urlopen(server["url"] + "/", timeout=10) as response:
        assert response.headers["X-Content-Type-Options"] == "nosniff"
        policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy
    assert "frame-ancestors 'none'" in policy
    with urllib.request.urlopen(server["url"] + "/api/health", timeout=10) as response:
        assert response.headers["X-Content-Type-Options"] == "nosniff"


# ── кэш снимка, ETag/304 и поток событий (план 3 S1) ──

def test_snapshot_cache_skips_engine_when_nothing_changed(server, monkeypatch):
    calls = engine_counter(monkeypatch)
    url = server["url"] + "/api/snapshot?plan=1"
    status, first = get(url)
    assert status == 200 and first["ok"]
    assert len(calls) == 1                      # один вызов движка --snapshot
    status, second = get(url)
    assert status == 200 and second["ok"]
    assert len(calls) == 1                      # второй запрос собран из кэша
    assert [p["id"] for p in second["plans"]] == [p["id"] for p in first["plans"]]
    assert second["plan"]["id"] == first["plan"]["id"]
    assert second["decision"] == first["decision"]


def test_snapshot_cache_rebuilds_after_state_change(server, monkeypatch):
    calls = engine_counter(monkeypatch)
    url = server["url"] + "/api/snapshot?plan=1"
    assert get(url)[0] == 200
    assert len(calls) == 1
    stop = server["root"] / ".pipeline" / "state" / "plan_1_stop.json"
    stop.write_text(json.dumps({"kind": "owner", "reason": "тест"}, ensure_ascii=False),
                    encoding="utf-8")
    status, data = get(url)
    assert status == 200
    assert data["stop"] is True
    assert len(calls) == 2                      # инвалидация отпечатком, а не по TTL


def test_snapshot_cache_rebuilds_after_plan_edit(server, monkeypatch):
    calls = engine_counter(monkeypatch)
    url = server["url"] + "/api/snapshot?plan=1"
    assert get(url)[0] == 200
    assert len(calls) == 1
    plan_file = server["root"] / "docs" / "plans" / "1-demo.md"
    text = plan_file.read_text(encoding="utf-8")
    edited = text.replace("| — | S1 | — | — | открыт |",
                          "| 03.11.2026 | S1 (Таблица счетов) | abc1234 | ревью APPROVE | ЗАКРЫТ |")
    assert edited != text
    plan_file.write_text(edited, encoding="utf-8")
    status, data = get(url)
    assert status == 200
    assert data["plan"]["closed"] == ["S1"]
    assert data["plan"]["next"]["id"] == "S2"
    assert len(calls) == 2


def test_snapshot_etag_and_304_do_not_touch_engine(server, monkeypatch):
    calls = engine_counter(monkeypatch)
    url = server["url"] + "/api/snapshot?plan=1"
    status, headers, body = get_raw(url)
    assert status == 200
    assert body
    assert headers["cache-control"] == "no-cache"
    assert len(calls) == 1
    # Первый GET холодный и медленный: после ответа в журнал State ложится строка
    # «медленный запрос: …», а журнал входит в тело снимка и его ETag. Тёплый повтор
    # даёт ETag уже с этой строкой — по нему и проверяем 304.
    status, headers, body = get_raw(url)
    assert status == 200
    tag = headers["etag"]
    assert tag and tag.startswith('"') and tag.endswith('"')
    assert body
    assert headers["cache-control"] == "no-cache"
    assert len(calls) == 1
    status, headers, body = get_raw(url, {"If-None-Match": tag})
    assert status == 304
    assert body == b""
    assert headers["etag"] == tag
    assert len(calls) == 1                      # 304 движок не запускает


@pytest.mark.slow
def test_events_stream_first_frame_is_snapshot(server):
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        # Холодный поток — это одна полная сборка снимка (три запуска движка: 5–6 с на этой
        # машине, под нагрузкой прогона дольше). Ждём по приходу кадра, а не по часам:
        # предел 20 с под нагрузкой не выдерживала сама сборка (F13 реестра плана 21).
        # Ждать очередного опроса из страницы при этом не надо — его и нет.
        frames = wait_frames(event, 1)
        assert frames, f"первый кадр не пришёл: {event['errors']}"
        assert event["headers"]["content-type"].startswith("text/event-stream")
        first = frames[0]
        assert first["ok"] is True
        assert [p["id"] for p in first["plans"]] == ["1"]
        assert first["plan"]["next"]["id"] == "S1"
    finally:
        close_events(event)


@pytest.mark.slow
def test_events_stream_rebuilds_at_most_once_per_window(server, monkeypatch):
    """Поток не пересобирает снимок чаще `EVENTS_MIN_BUILD`: залп правок — один кадр.

    Иначе на работающем конвейере (источники меняются чаще, чем собирается снимок) поток
    превращался в непрерывную очередь сборок и панель переставала отвечать.
    """
    monkeypatch.setattr(ui_server, "EVENTS_MIN_BUILD", 3.0)
    # Время жизни потока в тесте снято: предмет проверки — окно пересборки, а не
    # `EVENTS_MAX_SECONDS`. С 25 с под нагрузкой вторая сборка (три запуска движка) в срок
    # не укладывалась и тест краснел не по делу (F13 реестра плана 21).
    monkeypatch.setattr(ui_server, "EVENTS_MAX_SECONDS", 600.0)
    calls = engine_counter(monkeypatch)
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(event, 1), f"первый кадр не пришёл: {event['errors']}"
        stop = server["root"] / ".pipeline" / "state" / "plan_1_stop.json"
        for reason in ("первый", "второй", "третий"):     # окно не истекло — пересборка одна
            write_atomic(stop, json.dumps({"kind": "owner", "reason": reason},
                                          ensure_ascii=False))
            time.sleep(0.2)
        pushed = wait_event_frame(event, lambda frame: frame["stop"] is True)
        assert pushed is not None, f"кадр со стоп-флагом не пришёл: {event['errors']}"
        assert len(calls) == 2, f"залп правок дал {len(calls)} запусков движка вместо двух"
    finally:
        close_events(event)


@pytest.mark.slow
def test_events_stream_pushes_on_change(server, monkeypatch):
    """Поток шлёт кадр на изменение файла — без опроса из страницы.

    Ожидание кадра событийное (будит читатель), а не по часам: предел 20 с под нагрузкой
    прогона не выдерживала сама сборка снимка (F13 реестра плана 21). Срок жизни потока
    в тесте снят по той же причине: вторая сборка не обязана укладываться в
    `EVENTS_MAX_SECONDS`, её срок — предмет отдельного правила, а не этого теста.
    """
    monkeypatch.setattr(ui_server, "EVENTS_MAX_SECONDS", 600.0)
    calls = engine_counter(monkeypatch)
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(event, 1), f"первый кадр не пришёл: {event['errors']}"
        # `os.replace`, а не голый `write_text`: промежуточное «файл создан пустым» давало
        # второй отпечаток, то есть вторую пересборку и случайный счёт запусков движка.
        write_atomic(server["root"] / ".pipeline" / "state" / "plan_1_stop.json",
                     json.dumps({"kind": "owner", "reason": "тест"}, ensure_ascii=False))
        frames = wait_frames(event, 2)
        assert len(frames) >= 2, f"кадр на изменение не пришёл: {event['errors']}"
        pushed = wait_event_frame(event, lambda frame: frame["stop"] is True)
        assert pushed is not None, f"кадр со стоп-флагом не пришёл: {event['errors']}"
        assert len(calls) == 2                  # ровно одна пересборка, без опроса из страницы
    finally:
        close_events(event)


@pytest.mark.slow
def test_tick_pushes_event_with_new_card(server, monkeypatch):
    """Кадр после Тика несёт новую карточку — без опроса из страницы.

    Срок жизни потока в тесте снят: кадр после Тика — это ещё одна полная сборка снимка,
    и в `EVENTS_MAX_SECONDS` = 25 с она под нагрузкой не укладывалась (F13 реестра плана 21).
    """
    monkeypatch.setattr(ui_server, "EVENTS_MAX_SECONDS", 600.0)
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(event, 1), f"первый кадр не пришёл: {event['errors']}"
        status, data = post(server["url"], {"action": "tick", "plan": "1"})
        assert status == 200 and data["ok"]
        frames = wait_frames(event, 2)
        assert len(frames) >= 2, f"кадр после Тика не пришёл: {event['errors']}"
        pushed = wait_event_frame(
            event, lambda frame: "planloop:1:S1:prompt" in
            [c["idempotency_key"] for c in frame["cards"]])
        assert pushed is not None, f"кадр с новой карточкой не пришёл: {event['errors']}"
    finally:
        close_events(event)


def test_index_subscribes_to_events_and_slow_poll():
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "EventSource" in html
    assert "/api/events" in html
    assert "setInterval(refresh, 30000)" in html
    assert "setInterval(refresh, 5000)" not in html


# ── экран «Шаг»: контракт, постановка, вердикт, коммит (план 3 S3) ──

REVIEW_APPROVE = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: APPROVE

## Объект ревью
Объект ревью: коммит `{sha}` (HEAD, ветка main).

## Находки

### Блокирующие
— нет

### Значимые
- Обрезка длинного текста проверена, пометка есть
- Коммит шага совпадает с HEAD
"""

# Отчёт в форматах, которыми реально пишут ревью: строка роли `[класс] file:line — …`,
# нумерованные пункты и жирный пункт с классом в скобках (находка Б1 ревью 3-S3).
REVIEW_FORMATS = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: REQUEST_CHANGES

Объект ревью: коммит `abc1234`

## Находки

### Блокирующие

[блокирующая] `app/a.py:12` — выход не проверяется — ожидается проверка

### Значимые

1. `app/b.py:3` — тихая обрезка
   продолжение пункта
2. **[значимая]** `app/c.py:7` — нет пометки обрезки

### Стилистические

**С1 (стилистическая, расширение объёма).** `app/d.py:9` — лишний помощник
"""


def write_prompt(server, text: str = "## Постановка шага S1\n\n- границы: только app/models\n") -> Path:
    path = server["root"] / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md"
    path.write_text(text, encoding="utf-8")
    return path


def write_review(server, sha: str = "abc1234") -> Path:
    path = server["root"] / "docs" / "reviews" / "1-S1.md"
    path.write_text(REVIEW_APPROVE.format(sha=sha), encoding="utf-8")
    return path


def add_comment(db: Path, task_id: str, body: str, author: str = "reviewer") -> None:
    """Комментарий карточки в поддельной борде: своей схемой, как у настоящей."""
    con = sqlite3.connect(db)
    try:
        con.executescript("CREATE TABLE IF NOT EXISTS task_comments ("
                          "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT,"
                          " author TEXT, body TEXT, created_at INTEGER);")
        con.execute("INSERT INTO task_comments (task_id, author, body, created_at)"
                    " VALUES (?, ?, ?, ?)", (task_id, author, body, 1))
        con.commit()
    finally:
        con.close()


def add_stub_cards(db: Path, key_prefix: str, count: int, created_at: int) -> None:
    """Карточки чужого шага в поддельной борде: они новее карточки проверяемого шага."""
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
        con.executemany(
            "INSERT OR REPLACE INTO tasks (id, title, status, assignee, idempotency_key,"
            " created_at, result, tenant) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(f"t_fill{index:03d}", "чужая карточка", "done", "pipeline",
              f"{key_prefix}{index}", created_at + index + 1, "ok", "plan")
             for index in range(count)])
        con.commit()
    finally:
        con.close()


def set_card_result(db: Path, task_id: str, result: str) -> None:
    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE tasks SET result = ? WHERE id = ?", (result, task_id))
        con.commit()
    finally:
        con.close()


def test_step_screen_shows_contract_and_prompt(server):
    write_prompt(server)
    status, data = get(server["url"] + "/api/step?plan=1&id=s1")
    assert status == 200 and data["ok"]
    assert data["plan"] == "1" and data["step"] == "S1"
    assert data["title"].startswith("Таблица счетов")
    contract = data["contract"]
    assert contract["found"] is True
    assert contract["files"] == ["app/models/invoice.py", "tests/test_invoice.py"]
    assert contract["gates"] == ["python -m pytest tests/test_invoice.py -q"]
    assert contract["done"].startswith("таблица `invoice` создана")
    assert data["prompt"]["exists"] is True
    assert data["prompt"]["path"] == "docs/prompts/2026-11-01_1-S1_prompt.md"
    assert "Постановка шага S1" in data["prompt"]["text"]
    # Отчёта ревью нет — экран это пишет, а не выдумывает вердикт.
    assert data["review"]["exists"] is False and data["review"]["verdict"] == "NONE"
    assert data["commit"]["available"] is False


def test_step_screen_shows_verdict_and_findings(server):
    write_review(server)
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    review = data["review"]
    assert review["exists"] is True and review["path"] == "docs/reviews/1-S1.md"
    assert review["verdict"] == "APPROVE" and review["occurrences"] == 1
    assert review["commit"] == "abc1234"
    assert [item["level"] for item in review["findings"]] == ["Значимые", "Значимые"]
    assert "Обрезка" in review["findings"][0]["text"]


def test_step_screen_parses_role_numbered_and_bold_findings(server):
    """Находки разбираются во всех форматах отчётов: роль, нумерация, жирный пункт (Б1)."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(REVIEW_FORMATS,
                                                                 encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    review = data["review"]
    assert [item["level"] for item in review["findings"]] == [
        "блокирующая", "Значимые", "значимая", "стилистическая"]
    assert "app/a.py:12" in review["findings"][0]["text"]
    assert "продолжение пункта" in review["findings"][1]["text"]
    assert "app/c.py:7" in review["findings"][2]["text"]
    assert "app/d.py:9" in review["findings"][3]["text"]
    assert review["findings_note"] == ""


def test_step_screen_marks_unparsed_findings_section(server):
    """Непустой раздел без разобранных пунктов помечается, а не выглядит пустым."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(
        "# Ревью\n\n## ВЕРДИКТ: APPROVE\n\n## Находки\n\n"
        "Сплошной текст без пунктов и меток класса.\n", encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    assert data["review"]["findings"] == []
    assert "разобрать" in data["review"]["findings_note"]


# Итоги прошлого круга перед разделом шага: таблица «Закрытие находок» (1-S2) и пункты
# «Находки круга 1 — закрыты» (1-S4) — разделом находок шага не считаются (Б1 круга 2).
REVIEW_CLOSED_TABLE = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: REQUEST_CHANGES

## 5. Закрытие находок круга 1

| находка | итог |
|---|---|
| закрытая первая | закрыта |
| закрытая вторая | закрыта |

## 7. Находки

- `app/a.py:12` — текущая находка первая
- `app/b.py:13` — текущая находка вторая
"""

REVIEW_CLOSED_HEADING = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: REQUEST_CHANGES

## 5. Находки круга 1 — закрыты

- `app/old.py:1` — закрытая находка первая
- `app/old.py:2` — закрытая находка вторая

## 6. Находки этого круга

- `app/c.py:7` — текущая находка третья
- `app/d.py:9` — текущая находка четвёртая
"""

# Точный «Находки» идёт позже разделов-кандидатов: он и должен победить.
REVIEW_EXACT_LATER = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: REQUEST_CHANGES

## 5. Находки этого круга

- `app/e.py:5` — не тот раздел

## 7. Находки

- `app/f.py:6` — точный раздел
"""


@pytest.mark.parametrize("report,expected,marker", [(REVIEW_CLOSED_TABLE, 2, "текущая"),
                                                   (REVIEW_CLOSED_HEADING, 2, "текущая"),
                                                   (REVIEW_EXACT_LATER, 1, "точный")])
def test_step_findings_skip_closed_rounds(server, report, expected, marker):
    """Раздел находок — «Находки» шага, а не итоги круга 1 (Б1 ревью 3-S3)."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(report, encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    review = data["review"]
    assert len(review["findings"]) == expected
    assert all(marker in item["text"] for item in review["findings"])
    assert review["findings_note"] == ""


def test_step_finding_text_clips_with_note(server):
    """Длинный текст находки обрезается с пометкой, а не молча (Б2 ревью 3-S3)."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(
        "# Ревью\n\n## ВЕРДИКТ: REQUEST_CHANGES\n\n## Находки\n\n- начало находки "
        + "я" * 1500 + "\n", encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    item = data["review"]["findings"][0]
    assert len(item["text"]) == 1200 and item["truncated"] is True
    assert item["total"] > 1200
    assert item["note"] == f"показаны первые 1200 символов, всего {item['total']}"
    # Страница обязана донести пометку обрезки до блока находок.
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "item.note" in html


@pytest.mark.parametrize("line", ["", "Находок нет.", "Блокирующих и значимых находок нет.",
                                  "Замечаний нет."])
def test_step_findings_absence_forms_are_not_an_error(server, line):
    """«Находок нет.» — не ошибка разбора, пометки быть не должно (значимая 1 ревью 3-S3)."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(
        "# Ревью\n\n## ВЕРДИКТ: APPROVE\n\n## Находки\n\n" + (line + "\n" if line else ""),
        encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    assert data["review"]["findings"] == []
    assert data["review"]["findings_note"] == ""


def test_step_finding_continuation_starting_with_net_is_kept(server):
    """Строка «Нет …» продолжает жирный пункт, а не отбрасывается (значимая 2 ревью 3-S3)."""
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(
        "# Ревью\n\n## ВЕРДИКТ: REQUEST_CHANGES\n\n## Находки\n\n"
        "**[стилистическая] формат отчёта — неполон.**\n"
        "Нет пофайловых адресов `path:line` и нет остатка владельцу.\n", encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    findings = data["review"]["findings"]
    assert len(findings) == 1
    assert "Нет пофайловых адресов" in findings[0]["text"]
    assert findings[0]["level"] == "стилистическая"


def test_step_cards_found_beyond_last_200_board_cards(server):
    """Карточки шага ищутся по префиксу ключа, а не окном последних задач борды (З1)."""
    run_gate(server["root"], "--run")            # карточка постановки
    (server["root"] / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text(
        "# p\n", encoding="utf-8")
    run_gate(server["root"], "--run")            # карточка шага
    mine = {str(card["key"]) for card in stub_cards(server["db"])
            if str(card["key"]).startswith("planloop:1:S1:")}
    assert mine, "фикстура не создала карточек шага"
    add_stub_cards(server["db"], "planloop:1:S9:step:", 250, int(time.time()))
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    assert {card["key"] for card in data["cards"]} == mine


def test_step_hold_available_under_owner_stop_flag(server):
    """Стоп-флаг не гасит допуск: правило живёт в снимке (`hold.allowed`), а не в разметке."""
    stop = server["root"] / ".pipeline" / "state" / "plan_1_stop.json"
    stop.parent.mkdir(parents=True, exist_ok=True)
    stop.write_text(json.dumps({"reason": "остановка владельца", "source": "owner",
                                "kind": "owner"}, ensure_ascii=False), encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    assert data["hold"]["held"] is False and data["hold"]["allowed"] is True
    assert data["hold"]["stop"] == "owner"
    assert data["hold"]["stop_reason"] == "остановка владельца"


def test_step_card_result_and_comments_clip_with_note(server):
    """Результат и комментарии карточки обрезаются с пометкой, а не тихо (З3)."""
    run_gate(server["root"], "--run")            # карточка постановки
    (server["root"] / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text(
        "# p\n", encoding="utf-8")
    run_gate(server["root"], "--run")            # карточка шага
    step_card = next(card for card in stub_cards(server["db"])
                     if str(card["key"]).endswith(":step"))
    set_card_result(server["db"], step_card["id"], "я" * 2500)
    for number in range(25):
        add_comment(server["db"], step_card["id"], f"замечание {number}")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    shown = next(card for card in data["cards"] if card["id"] == step_card["id"])
    assert len(shown["result"]) == 2000 and shown["result_truncated"] is True
    assert shown["result_note"] == "показаны первые 2000 символов, всего 2500"
    assert len(shown["comments"]) == 20
    assert shown["comments_note"] == "показаны первые 20 комментариев, всего 25"


def test_file_route_rejects_scheme_and_names_directory(server):
    """Схема — не путь проекта, а каталог получает своё сообщение (стилистическая С2)."""
    status, data = get(server["url"] + "/api/file?path=" +
                       urllib.parse.quote("file:///C:/Windows/win.ini"))
    assert status == 400 and "вне корня" in data["error"]
    status, data = get(server["url"] + "/api/file?path=docs/plans")
    assert status == 400 and "каталог" in data["error"]


def test_step_screen_marks_ambiguous_verdict(server):
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(
        "## ВЕРДИКТ: APPROVE\n\n## ВЕРДИКТ: REQUEST_CHANGES\n", encoding="utf-8")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    assert data["review"]["verdict"] == "AMBIGUOUS" and data["review"]["occurrences"] == 2


def test_step_screen_clips_long_text_with_note(server):
    write_prompt(server, "\n".join(f"строка {number}" for number in range(1, 501)))
    status, data = get(server["url"] + "/api/step?plan=1&id=S1&lines=5")
    assert status == 200
    prompt = data["prompt"]
    assert prompt["truncated"] is True
    assert prompt["shown"] == 5 and prompt["total"] == 500
    assert prompt["note"] == "показаны первые 5 строк, всего 500"
    assert prompt["text"].splitlines()[-1] == "строка 5"


def test_step_screen_unknown_plan_and_step(server):
    status, data = get(server["url"] + "/api/step?plan=1&id=S99")
    assert status == 404 and data["ok"] is False and "S99" in data["error"]
    status, data = get(server["url"] + "/api/step?plan=1")
    assert status == 400 and "plan" in data["error"]
    status, data = get(server["url"] + "/api/step?plan=9&id=S1")
    assert status == 404 and "9" in data["error"] and "не найден" in data["error"]


def test_step_screen_shows_git_show_of_step_commit(server):
    if not shutil.which("git"):
        pytest.skip("git недоступен")

    def git(*args: str) -> subprocess.CompletedProcess:
        return subprocess.run(["git", "-C", str(server["root"]), *args], capture_output=True,
                              text=True, encoding="utf-8", errors="replace")

    assert git("init").returncode == 0
    assert git("add", "docs/plans/1-demo.md", "pipeline.json").returncode == 0
    commit = git("-c", "user.name=Тест", "-c", "user.email=test@example.com",
                 "commit", "-m", "feat: шаг 1-S1 (тест)")
    assert commit.returncode == 0, commit.stderr
    sha = git("rev-parse", "HEAD").stdout.strip()
    write_review(server, sha)
    status, data = get(server["url"] + "/api/step?plan=1&id=S1&lines=10")
    assert status == 200
    assert data["commit"]["available"] is True, data["commit"]["error"]
    assert data["commit"]["sha"] == sha
    assert "1-demo.md" in data["commit"]["stat"]
    assert data["commit"]["diff"]["text"], "дифф коммита пуст"


def test_step_screen_cards_results_and_hold(server):
    run_gate(server["root"], "--run")            # карточка постановки
    (server["root"] / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text(
        "# p\n", encoding="utf-8")
    run_gate(server["root"], "--run")            # карточка шага
    complete_card(server["db"], ":step")
    step_card = next(card for card in stub_cards(server["db"])
                     if str(card["key"]).endswith(":step"))
    add_comment(server["db"], step_card["id"], "замечание ревьюера")
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    shown = {card["key"]: card for card in data["cards"]}
    assert shown[step_card["key"]]["status"] == "done"
    assert shown[step_card["key"]]["result"] == "ok"
    assert shown[step_card["key"]]["comments"][0]["body"] == "замечание ревьюера"
    assert shown["planloop:1:S1:prompt"]["result"] == ""
    assert data["hold"] == {"steps": [], "held": False, "allowed": True, "stop": "",
                            "stop_reason": ""}

    # Допуск идёт с номером плана: иначе записался бы плану по умолчанию.
    status, payload = post(server["url"], {"action": "hold", "step": "S1", "plan": "1"})
    assert status == 200 and payload["ok"]
    assert any("--plan 1" in line for line in server["state"].tail())
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert data["hold"] == {"steps": ["S1"], "held": True, "allowed": False, "stop": "",
                            "stop_reason": ""}


def test_file_route_reads_inside_root_with_clip(server):
    status, data = get(server["url"] + "/api/file?path=docs/plans/1-demo.md&lines=3")
    assert status == 200 and data["ok"] and data["exists"] is True
    assert data["path"] == "docs/plans/1-demo.md"
    assert data["shown"] == 3 and data["truncated"] is True
    assert data["note"] == f"показаны первые 3 строки, всего {data['total']}"
    assert data["text"].splitlines()[0].startswith("# 1.")


def test_file_route_rejects_paths_outside_root(server, tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("чужое", encoding="utf-8")
    for path in ("../secret.txt", "docs/../../secret.txt", str(secret), "/etc/passwd",
                 "C:/Windows/win.ini", ".env", ".git/config"):
        status, data = get(server["url"] + "/api/file?path=" + urllib.parse.quote(path))
        assert status == 400, path
        assert data["ok"] is False
        assert "вне корня" in data["error"] or "служебный" in data["error"], data["error"]


def test_file_route_rejects_symlink_outside_root(server, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("чужое", encoding="utf-8")
    link = server["root"] / "docs" / "link.md"
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("симлинки на этой машине недоступны")
    status, data = get(server["url"] + "/api/file?path=docs/link.md")
    assert status == 400 and "вне корня" in data["error"]


def test_index_has_step_screen_markup():
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('id="tab-step"', 'data-tab="step"', "/api/step", 'id="step-contract"',
                   'id="step-prompt"', 'id="step-review"', 'id="step-commit"',
                   'id="step-verdict"', 'id="step-findings"', 'id="step-findings-note"',
                   'id="btn-hold"', 'id="btn-unhold"', "data-comments", "renderStep(data)",
                   # Экран шага перезагружается по паре «план + шаг», а доступность допуска
                   # приходит из снимка (находки Б2 и З4 ревью 3-S3).
                   "stepPairLoaded", "hold.allowed !== false"):
        assert anchor in html


def test_health_reports_version_and_ui_sha(server):
    """Панель должна знать, какую версию и какую страницу ей отдал сервер."""
    base = server["url"]
    with urllib.request.urlopen(base + "/api/health", timeout=5) as res:
        data = json.loads(res.read().decode("utf-8"))
    assert data["ok"] is True
    assert data["version"] and data["version"] != "0"
    assert data["ui_sha"] == ui_server.ui_sha()
    assert len(data["ui_sha"]) == 12


def test_busy_port_is_reported_not_silently_reused(tmp_path, hermes_stub):
    """Двойная привязка на Windows: старый UI отвечает, новый молчит — это ловим."""
    root = install_project(tmp_path / "busy-project", board="busyboard")
    httpd = ui_server.make_server(root, port=0)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    host, port = httpd.server_address[0], httpd.server_address[1]
    try:
        assert ui_server.busy_version(host, port) == ui_server.plugin_version()
        with pytest.raises(RuntimeError) as err:
            ui_server.serve(root, host=host, port=port, open_browser=False)
        assert "занят" in str(err.value)
    finally:
        httpd.shutdown()
        httpd.server_close()


def test_busy_version_none_on_free_port():
    """Свободный порт — не ошибка: проверка не должна мешать запуску."""
    assert ui_server.busy_version("127.0.0.1", 9) is None


def test_snapshot_carries_ui_version(server):
    """Версия и отпечаток страницы — в самом снимке: панель читает их из любого кадра."""
    code, data = get(server["url"] + "/api/snapshot")
    assert code == 200
    assert data["version"] == ui_server.plugin_version()
    assert data["ui_sha"] == ui_server.ui_sha()


def test_events_frame_carries_ui_version(server):
    """SSE-кадр собирается тем же путём: иначе версия «?» на живой панели."""
    url = server["url"] + "/api/events"
    # Первый кадр — полная сборка снимка (движок подпроцессом), поэтому терпение то же,
    # что у обычного запроса: 10 с хватало только на простаивающий хост (F03 прогонов 14-S2).
    with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as res:
        buf: list[str] = []
        while len(buf) < 200:
            line = res.readline().decode("utf-8", "replace")
            if not line:
                break
            buf.append(line)
            if line.strip() == "":
                break
    chunk = "".join(buf)
    frame = None
    for ln in chunk.splitlines():
        if ln.startswith("data: "):
            frame = json.loads(ln[6:])
            break
    assert frame is not None, chunk[:300]
    assert frame["version"] == ui_server.plugin_version()


# ───────────────────────── проверки в панели (план 3 S5) ─────────────────────────

BROKEN_PLAN = """# 3. Кривой план

## Шаги

### S1. Шаг без критерия готовности (1 дн)

- Файл: `app/x.py`
- Тесты/гейты: `python -m pytest tests/test_x.py -q` → 1 passed

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
"""


def _line_of(text: str, needle: str) -> int:
    for number, line in enumerate(text.splitlines(), 1):
        if needle in line:
            return number
    raise AssertionError(f"в тексте нет строки с {needle!r}")


def test_checks_count_only_active_plan_findings(server, monkeypatch):
    """Находки закрытых планов уходят в архив: бейдж считает только текущий план."""
    from step_pipeline import ui_server as ui
    # Активный план задаём явно: в тестовом проекте номер выводится из снимка,
    # а проверяем мы именно разбивку, а не выбор плана.
    monkeypatch.setattr(ui, "active_plan_id", lambda *args, **kwargs: "3")
    root = server["root"]
    (root / "docs" / "plans" / "3-broken.md").write_text(BROKEN_PLAN, encoding="utf-8")
    (root / "docs" / "plans" / "5-old.md").write_text(BROKEN_PLAN, encoding="utf-8")
    status, data = get(server["url"] + "/api/checks?refresh=1")
    assert status == 200 and data["ok"] is True
    lint = data["lint"]
    assert lint["active_plan"] == "3"
    assert len(lint["problems"]) == 2
    assert lint["active"] == 1 and lint["archive"] == 1
    assert data["critical"] == len(data["problems"]) + 1


def test_checks_start_in_not_checked_state(server):
    """«Не проверяли» — отдельное состояние, а не пустой список находок."""
    status, data = get(server["url"] + "/api/checks")
    assert status == 200 and data["ok"] is True
    assert data["checked_at"] == "" and data["critical"] is None
    assert data["busy"] is False
    assert data["notes"] == [] and data["problems"] == []
    assert data["lint"] == {"files": 0, "problems": [], "active_plan": "", "active": 0,
                            "archive": 0}


def test_checks_refresh_reports_line_plan_and_step(server):
    """Находка линтера приходит с номером строки, планом и шагом — для перехода."""
    root = server["root"]
    (root / "docs" / "plans" / "3-broken.md").write_text(BROKEN_PLAN, encoding="utf-8")
    status, data = get(server["url"] + "/api/checks?refresh=1")
    assert status == 200 and data["ok"] is True
    assert data["checked_at"] and data["busy"] is False
    findings = data["lint"]["problems"]
    assert len(findings) == 1
    finding = findings[0]
    assert finding["file"] == "docs/plans/3-broken.md"
    assert finding["plan"] == "3" and finding["step"] == "S1"
    assert finding["line"] == _line_of(BROKEN_PLAN, "### S1. Шаг без критерия")
    assert "нет критерия «Готово =»" in finding["text"]
    # Критичные = проблемы доктора плюс находки только активного плана (архив не в счёт).
    assert data["critical"] == len(data["problems"]) + data["lint"]["active"] > 0
    # Доктор сюда свой линтер не подмешивает: находки живут в одном месте.
    assert not any("Готово" in problem for problem in data["problems"])

    # Ограничение одним планом: у чистого плана 1 находок нет.
    scoped = get(server["url"] + "/api/checks?refresh=1&plan=1")[1]
    assert scoped["lint"]["files"] == 1 and scoped["lint"]["problems"] == []


def test_checks_never_expose_bot_token(server, monkeypatch, tmp_path):
    """Отказ Telegram идёт в панель как текст, но токен в ответ не попадает."""
    token = "123456:AAzz-secret-token"
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(project, "profile_dir", lambda name: profiles / name)
    env = profiles / "demo" / ".env"
    env.parent.mkdir(parents=True, exist_ok=True)
    env.write_text("STEP_PIPELINE_TELEGRAM_BOT_TOKEN=" + token + "\n"
                   "STEP_PIPELINE_TELEGRAM_CHAT_ID=42\n", encoding="utf-8")

    def boom(_token, **__):
        raise ui_server.telegram.TelegramError("сеть недоступна: таймаут")

    monkeypatch.setattr(ui_server.telegram, "get_me", boom)
    # Канал в фикстуре проекта выключен, а телеграм-пинг бывает только у включённого канала
    # (шаг 15-S5): включаем его в конфиге тестового проекта, чтобы проверка осталась прежней.
    cfg_path = server["root"] / "pipeline.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["notify"] = {**(cfg.get("notify") or {}), "enabled": True}
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    status, _headers, body = get_raw(server["url"] + "/api/checks?refresh=1")
    assert status == 200
    assert token.encode("utf-8") not in body
    data = json.loads(body.decode("utf-8"))
    assert any(problem.startswith("Telegram:") for problem in data["problems"])


def test_checks_perform_no_actions_and_write_no_files(server, monkeypatch):
    """Проверки — только чтение: ни одного действия и ни одного нового файла.

    Читающие запуски движка (снимок для строки «решение стража») допустимы — это
    `gate.py --plans/--status/next_step.py --json`. Запрещены действия.
    """
    root = server["root"]

    def tree() -> list[str]:
        # `__pycache__` — след самого python у движка, а не запись проекта.
        return sorted(path.relative_to(root).as_posix() for path in root.rglob("*")
                      if "__pycache__" not in path.parts and path.suffix != ".pyc")

    calls = engine_counter(monkeypatch)
    before = tree()
    status, data = get(server["url"] + "/api/checks?refresh=1")
    after = tree()
    assert status == 200 and data["ok"] is True
    mutating = ["--run", "--stop", "--resume", "--hold", "--unhold", "--approve",
                "--resume"]
    assert not [call for call in calls
                if any(str(arg) in mutating for arg in call[2:])]
    assert before == after


def test_checks_refresh_does_not_start_second_run(server, monkeypatch):
    """Пока проверка идёт, повторный запрос возвращает busy и прежние данные."""
    started: list[str] = []

    def slow(state, plan=""):
        started.append(plan)
        payload = ui_server._blank_checks()
        payload["checked_at"] = "2026-11-04T10:00:00"
        return payload

    monkeypatch.setattr(ui_server, "collect_checks", slow)
    state = server["state"]
    assert state.checks_lock.acquire(blocking=False)
    try:
        status, data = get(server["url"] + "/api/checks?refresh=1")
    finally:
        state.checks_lock.release()
    assert status == 200 and data["busy"] is True
    assert started == [], "второй прогон поверх идущего не запускается"


def test_checks_failure_is_visible_instead_of_empty(server, monkeypatch):
    """Отказ проверки виден как проблема, а не как «проверено, чисто»."""
    def boom(state, plan=""):
        raise RuntimeError("диск отвалился")

    monkeypatch.setattr(ui_server, "collect_checks", boom)
    status, data = get(server["url"] + "/api/checks?refresh=1")
    assert status == 200 and data["ok"] is True
    assert data["problems"] == ["проверка не удалась: RuntimeError: диск отвалился"]
    assert data["critical"] is None and data["busy"] is False
    assert any("проверка не удалась" in line for line in server["state"].tail())


def test_snapshot_carries_checks_summary_for_badge(server):
    """Снимок несёт короткую форму §3.6: до проверки — None, после — четыре поля."""
    _, before = get(server["url"] + "/api/snapshot")
    assert before["overview"]["checks"] is None

    get(server["url"] + "/api/checks?refresh=1")
    _, after = get(server["url"] + "/api/snapshot")
    summary = after["overview"]["checks"]
    assert set(summary) == {"checked_at", "critical", "problems", "notes"}
    assert summary["checked_at"] and summary["critical"] > 0
    assert isinstance(summary["problems"], list) and summary["notes"]


def test_checks_work_in_preview_and_create_nothing(tmp_path: Path, hermes_stub: Path):
    """Предпросмотр: вкладка проверок работает и ничего не пишет в проект."""
    root = tmp_path / "bare"
    (root / "docs" / "plans").mkdir(parents=True)
    (root / "docs" / "plans" / "7-real.md").write_text(BROKEN_PLAN.replace("# 3.", "# 7."),
                                                       encoding="utf-8")
    httpd = ui_server.make_server(root, port=0, preview=True)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        status, data = get(url + "/api/checks?refresh=1")
    finally:
        httpd.shutdown()
        httpd.server_close()
    assert status == 200 and data["ok"] is True
    assert data["notes"], "доктор обязан отчитаться даже без установленного конвейера"
    assert data["critical"] and data["critical"] > 0
    assert not (root / ".pipeline").exists()
    assert not (root / "pipeline.json").exists()


def test_index_has_checks_tab_markup():
    """Вкладка «Проверки»: опоры §4.1/§4.2, бейдж в шапке, переход к шагу (§5.1)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('data-tab="checks"', 'id="tab-checks"', "/api/checks", "refresh=1",
                   'id="btn-checks-refresh"', 'id="checks-badge"', 'id="checks-empty"',
                   'id="checks-clean"', 'id="checks-when"', 'id="checks-doctor"',
                   'id="checks-lint"', 'id="checks-lint-note"', "Диагностика (doctor)",
                   "renderChecks(data)", "gotoSighting", "ov.checks", "не проверяли",
                   # автозапуск один раз на загрузку (§4.6) и оба поля контекста (§4.4)
                   "checksStarted", "loadChecks(true)", "window.__planId = String(plan)",
                   "currentStep = step"):
        assert anchor in html, anchor
    # §4.1: вкладки в порядке «Обзор, Шаг, Проверки, Установка».
    tabs = [html.index(f'data-tab="{name}"') for name in ("overview", "step", "checks",
                                                          "setup")]
    assert tabs == sorted(tabs), tabs
    # §4.1: панель «Проверок» — сразу после панели «Шаг», до «Установки».
    panels = [html.index(f'id="tab-{name}"') for name in ("step", "checks", "setup")]
    assert panels == sorted(panels), panels


def test_index_makes_only_step_findings_clickable():
    """§4.2: находка без шага — обычный текст; с шагом — title и переход (ревью 3-S5)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    start = html.index('$("checks-lint").innerHTML = findings.map')
    end = html.index("// Идущая чужая проверка", start)
    block = html[start:end]
    # Обработчик вешается только на строки с шагом: у находки без step переходить некуда.
    assert 'querySelectorAll("#checks-lint .finding.goto")' in block
    assert 'querySelectorAll("#checks-lint .finding")' not in block
    # Класс кликабельности и title — условно по непустому step.
    assert 'step ? "bad goto" : "wait"' in block
    assert 'title="открыть шаг ${esc(step)} в плане ${esc(plan || "?")}"' in block
    # Строка без шага не притворяется переходом: ни стрелки, ни подсказки.
    assert 'step ? "→ " + step : (plan ? "план " + plan : "")' in block
    assert "function gotoSighting(plan, step)" in html
    assert "if (!step)" in html
    # CSS: курсор и подсветка — только у кликабельных строк.
    assert ".checks-lint .finding.goto { cursor: pointer; }" in html
    assert ".checks-lint .finding { cursor: pointer; }" not in html

# ───────────────────────── реестр проектов (план 3 S6) ─────────────────────────

# Тринадцать полей строки плана в `/api/projects` (план 6 S2). Литерал, а не импорт из
# `ui_server`: тест, читающий набор из кода, ничего не фиксирует.
EXPECTED_PLAN_FIELDS = ("action", "approval", "closed", "driven", "hold", "id",
                        "idle", "name", "next", "state", "state_label", "stop", "total")

PLAN2_TEMPLATE = """# 2. {title}

Цель: второй план проекта для реестра панели.

## Шаги
{steps}
## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
"""


def second_plan(title: str, steps: int) -> str:
    """Второй план проекта: свой заголовок и своё число шагов (форма — `helpers.PLAN`)."""
    body = "".join(
        f"\n### S{i}. Шаг {i} плана (1 дн)\n\n"
        f"- Файл: `app/mod{i}.py`\n"
        f"- Тесты/гейты: `python -m pytest tests/test_mod{i}.py -q` → {i} passed\n"
        f"- Готово = строка {i} на месте\n"
        for i in range(1, steps + 1))
    return PLAN2_TEMPLATE.format(title=title, steps=body)


def add_plan(root: Path, title: str, steps: int, number: int = 2) -> Path:
    """Положить в проект второй файл плана: номер в имени, заголовок и число шагов свои."""
    path = root / "docs" / "plans" / f"{number}-extra.md"
    path.write_text(second_plan(title, steps), encoding="utf-8")
    return path


def write_registry(home: Path, entries: list[dict]) -> Path:
    """Реестр в home профиля: панель читает его, но никогда не пишет (D4)."""
    path = home / "projects.json"
    path.write_text(json.dumps({"projects": entries}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def running(root: Path, **kwargs):
    """Сервер в потоке: нужен там, где фикстура `server` не подходит (свой реестр)."""
    import contextlib

    @contextlib.contextmanager
    def manager():
        httpd = ui_server.make_server(root, port=0, **kwargs)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{httpd.server_address[1]}", httpd
        finally:
            ui_server.close_server(httpd)

    return manager()


def test_projects_route_lists_two_projects(tmp_path: Path, hermes_stub: Path,
                                           isolated_hermes_home: Path):
    """Два репозитория видны на одном экране: строка несёт все поля сводки (§4.2)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    second = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(second)}])
    with running(first) as (url, _httpd):
        status, data = get(url + "/api/projects")
    assert status == 200 and data["ok"] is True
    rows = {row["id"]: row for row in data["projects"]}
    assert sorted(rows) == ["alpha", "beta"]
    assert data["default"] == "alpha"
    assert rows["alpha"]["source"] == "default"
    assert rows["beta"]["source"] == "registry"
    assert rows["beta"]["name"] == "Бета" and rows["beta"]["installed"] is True
    for row in rows.values():
        assert set(row) >= {"id", "name", "root", "installed", "plan", "next", "closed",
                            "total", "stop", "idle", "source"}
    assert rows["alpha"]["next"] == "S1" and rows["alpha"]["total"] == 2
    assert rows["beta"]["plan"] == "1" and rows["beta"]["stop"] is None


def test_projects_plan_rows_have_thirteen_fields(tmp_path: Path, hermes_stub: Path,
                                                isolated_hermes_home: Path):
    """Строки всех планов реестра: по строке на план, ровно тринадцать полей (план 6 S2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    add_plan(alpha, "Второй план панели", 3)
    add_plan(beta, "Второй план беты", 2)
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(beta)}])
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/projects")
    assert status == 200 and data["ok"] is True
    rows = {row["id"]: row for row in data["projects"]}
    pairs = sorted((row_id, plan["id"]) for row_id, row in rows.items()
                   for plan in row["plans"])
    # Четыре строки планов: по два плана в каждом из двух проектов.
    assert pairs == [("alpha", "1"), ("alpha", "2"), ("beta", "1"), ("beta", "2")]
    for row in rows.values():
        for plan in row["plans"]:
            assert tuple(sorted(plan)) == EXPECTED_PLAN_FIELDS
            assert plan["next"] == "S1" and plan["closed"] == 0
            assert plan["driven"] is True and plan["hold"] == []
            assert plan["stop"] is None and plan["idle"] is None
            assert plan["state"] == "running" and plan["state_label"] == "идёт"
            assert plan["action"], "поле действия обязано быть у каждого плана"
    plans = {row_id: {plan["id"]: plan for plan in row["plans"]}
             for row_id, row in rows.items()}
    assert plans["alpha"]["1"]["name"] == "Демо-план конвейера"
    assert plans["beta"]["1"]["name"] == "Демо-план конвейера"
    assert plans["alpha"]["2"]["name"] == "Второй план панели"
    assert plans["beta"]["2"]["name"] == "Второй план беты"
    assert (plans["alpha"]["1"]["total"], plans["alpha"]["2"]["total"]) == (2, 3)
    assert (plans["beta"]["1"]["total"], plans["beta"]["2"]["total"]) == (2, 2)
    # Утверждение проходит из движка как есть: план 2 никто не утверждал.
    assert plans["alpha"]["1"]["approval"]["state"] == "approved"
    assert plans["alpha"]["2"]["approval"]["state"] == "missing"
    assert plans["alpha"]["2"]["approval"]["label"] == "не утверждён"
    assert plans["alpha"]["2"]["approval"]["ok"] is False


def test_plan_row_idle_is_a_dictionary_like_project_idle(tmp_path: Path, hermes_stub: Path):
    """Простой плана — тот же словарь, что у строки проекта; нет простоя — `None` (S2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    add_plan(alpha, "Второй план панели", 3)
    state_path = alpha / ".pipeline" / "state" / "plan_1_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps({"waiting_since": time.time() - 3900}), encoding="utf-8")
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/projects")
    assert status == 200
    row = data["projects"][0]
    assert row["idle"] == {"text": "1 ч 5 мин"}
    assert row["plans"][0]["idle"] == {"text": "1 ч 5 мин"}
    assert "idle" in row["plans"][1] and row["plans"][1]["idle"] is None


def test_plan_row_stop_flag_appears_after_action(tmp_path: Path, hermes_stub: Path,
                                                 isolated_hermes_home: Path):
    """Стоп-флаг плана виден на втором запросе: кэш планов сбрасывается действием (S2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    add_plan(alpha, "Второй план панели", 3)
    with running(alpha) as (url, _httpd):
        status, before = get(url + "/api/projects")
        action_status, action = post(url, {"action": "stop", "reason": "стоп по альфе",
                                           "project": "alpha"})
        second_status, after = get(url + "/api/projects")
    assert status == 200
    first = {plan["id"]: plan for plan in before["projects"][0]["plans"]}
    assert first["1"]["stop"] is None and first["1"]["state"] == "running"
    assert action_status == 200 and action["ok"] is True, action
    assert second_status == 200
    later = {plan["id"]: plan for plan in after["projects"][0]["plans"]}
    assert later["1"]["stop"]["kind"] == "owner"
    assert later["1"]["stop"]["reason"] == "стоп по альфе"
    assert later["1"]["state"] == "stopped" and later["1"]["state_label"] == "остановлен"
    assert later["2"]["stop"] is None


def test_project_without_pipeline_has_empty_plans(tmp_path: Path, hermes_stub: Path,
                                                  isolated_hermes_home: Path):
    """Каталог без конвейера: `installed: false` и пустые планы, а не выдуманное состояние."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    bare = tmp_path / "bare"
    bare.mkdir()
    write_registry(isolated_hermes_home,
                   [{"id": "bare", "name": "Голый", "root": str(bare)}])
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/projects")
    assert status == 200 and data["ok"] is True
    row = {item["id"]: item for item in data["projects"]}["bare"]
    assert row["installed"] is False
    assert row["plans"] == [] and "plans" in row
    assert row["next"] == "—" and row["total"] == 0
    assert row["state"] == "" and row["error"] == ""


def test_engine_failure_keeps_other_projects_rows(tmp_path: Path, hermes_stub: Path,
                                                 isolated_hermes_home: Path):
    """Упавший движок пишет причину в `error` и не роняет строки соседей (S2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    (beta / ".pipeline" / "gate.py").write_text("raise SystemExit(3)\n", encoding="utf-8")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(beta)}])
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/projects")
    assert status == 200 and data["ok"] is True
    rows = {row["id"]: row for row in data["projects"]}
    assert rows["beta"]["installed"] is True
    assert rows["beta"]["plans"] == []
    assert "gate.py вышел с 3" in rows["beta"]["error"]
    assert len(rows["alpha"]["plans"]) == 1
    assert tuple(sorted(rows["alpha"]["plans"][0])) == EXPECTED_PLAN_FIELDS
    assert rows["beta"]["plan"] == "" and rows["beta"]["next"] == "—"


def test_plans_cache_prevents_second_engine_launch(tmp_path: Path, hermes_stub: Path,
                                                   isolated_hermes_home: Path, monkeypatch):
    """Второй запрос страницы берёт строки из кэша планов: движок не поднимается (S2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(beta)}])
    calls = engine_counter(monkeypatch)
    with running(alpha) as (url, httpd):
        handler_state = httpd.RequestHandlerClass.state
        handler_state.projects_cache = None
        panel_pause.clear_cache()
        status, _data = get(url + "/api/projects")
        assert status == 200
        assert len(calls) == 2, "по одному `--plans` на проект за запрос страницы"
        # Кэш ответа сброшен, кэш планов жив: движок не поднимается вовсе.
        handler_state.projects_cache = None
        status, _data = get(url + "/api/projects")
        assert status == 200
        assert len(calls) == 2, "живой кэш планов обязан отдать строки без запуска движка"
        # Оба кэша сброшены: движок поднимается заново — тест меряет именно кэш.
        handler_state.projects_cache = None
        panel_pause.clear_cache()
        status, _data = get(url + "/api/projects")
        assert status == 200
        assert len(calls) == 4


def test_snapshot_shares_plans_cache_with_projects(tmp_path: Path, hermes_stub: Path,
                                                   isolated_hermes_home: Path, monkeypatch):
    """Снимок и сводка реестра делят один `--plans`: на страницу движок поднимается раз.

    До правки снимок запускал `gate.py --plans` своим путём, мимо кэша паузы: одна
    загрузка страницы поднимала движок дважды, а каждый кадр потока — снова. На живом
    проекте это десятки секунд на запрос и очередь на замке сборки.
    """
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    calls = engine_counter(monkeypatch)
    panel_pause.clear_cache()
    with running(alpha) as (url, _httpd):
        assert get(url + "/api/snapshot")[0] == 200
        status, data = get(url + "/api/projects")
        assert status == 200 and data["projects"], data
    plans_calls = [call for call in calls
                   if len(call) > 1 and call[1] == "gate.py" and "--plans" in call]
    assert len(plans_calls) == 1, f"`--plans` поднят {len(plans_calls)} раз вместо одного"


def test_panel_snapshot_lives_by_fingerprint_not_by_ttl(project: Path, monkeypatch):
    """Панель держит снимок до своего срока, агент без `max_age` — видит правку сразу.

    Страница опрашивает сервер раз в 30 с, поток переподключается раз в 25 с; при прежнем
    сроке 2.5 с каждый вопрос стоил полной сборки, хотя источники не менялись.
    """
    builds: list[int] = []
    real = snapshot._build_snapshot

    def counting(*args, **kwargs):
        builds.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(snapshot, "_build_snapshot", counting)
    monkeypatch.setattr(snapshot, "CACHE_TTL", 0.0)      # «обычный» срок истёк
    snapshot._CACHE.clear()
    snapshot.snapshot(project)
    assert len(builds) == 1
    snapshot.snapshot(project, max_age=60)               # отпечаток тот же — сборки нет
    assert len(builds) == 1
    # Источники поменялись: отпечаток снимает запись у всех, срок тут ни при чём.
    plan = project / "docs" / "plans" / "1-demo.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\n", encoding="utf-8")
    snapshot.snapshot(project, max_age=60)
    assert len(builds) == 2, "правка обязана быть видна на следующем запросе"


def test_snapshot_serves_stale_while_another_build_is_in_flight(project: Path, monkeypatch):
    """Панель не ждёт чужую сборку: одна сборка на ключ, остальные получают прошлый снимок.

    Раньше сборка шла под общим замком: заклинившая (движок ждёт борду или чужой процесс)
    держала замок, и панель переставала отвечать вовсе — 24.11.2026 `/api/snapshot` не
    отвечал минутами при живом `/api/health`. Агент без `max_age` по-прежнему ждёт свежий
    ответ, панель — нет.
    """
    snapshot._CACHE.clear()
    started = threading.Event()
    release = threading.Event()
    builds: list[int] = []

    def fake_build(*args, **kwargs):
        number = len(builds) + 1
        builds.append(number)
        if number > 1:                       # вторая сборка «висит», как заклинившая
            started.set()
            release.wait(timeout=30.0)
        return {"plans": [], "marker": number}

    monkeypatch.setattr(snapshot, "_build_snapshot", fake_build)
    monkeypatch.setattr(snapshot, "BUILD_WAIT_SECONDS", 5.0)
    assert snapshot.snapshot(project)["marker"] == 1        # прогрев кэша
    plan = project / "docs" / "plans" / "1-demo.md"
    plan.write_text(plan.read_text(encoding="utf-8") + "\n", encoding="utf-8")

    builder = threading.Thread(target=lambda: snapshot.snapshot(project), daemon=True)
    builder.start()
    assert started.wait(timeout=10.0), "сборщик не стартовал"

    began = time.monotonic()
    stale = snapshot.snapshot(project, max_age=60)          # панель: прошлый снимок
    waited = time.monotonic() - began
    assert stale["marker"] == 1, "панель получила чужую сборку вместо прошлого снимка"
    assert waited < 3.0, f"панель ждала сборку {waited:.1f} с"
    assert len(builds) == 2, "ключ собрали дважды: второго сборщика быть не должно"

    release.set()
    builder.join(timeout=15.0)
    assert snapshot.snapshot(project)["marker"] == 2        # агент: свежий ответ из кэша
    assert len(builds) == 2


def test_registry_entry_without_pipeline_is_installed_false(tmp_path: Path, hermes_stub: Path,
                                                           isolated_hermes_home: Path):
    """Каталог без `.pipeline` — «не установлен», а снимок по нему всё равно 200 (D9)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    bare = tmp_path / "bare"
    bare.mkdir()
    write_registry(isolated_hermes_home,
                   [{"id": "bare", "name": "Голый", "root": str(bare)}])
    with running(first) as (url, _httpd):
        status, data = get(url + "/api/projects")
        snap_status, snapshot = get(url + "/api/snapshot?project=bare")
        action_status, action = post(url, {"action": "tick", "project": "bare"})
    rows = {row["id"]: row for row in data["projects"]}
    assert status == 200 and rows["bare"]["installed"] is False
    assert rows["bare"]["next"] == "—" and rows["bare"]["total"] == 0
    assert snap_status == 200 and snapshot["ok"] is True
    assert snapshot["installed"] is False and snapshot["plans"] == []
    assert snapshot["errors"], "неустановленный проект обязан объяснить, чего не хватает"
    assert action_status == 400 and "не установлен" in action["error"]
    assert action["project"] == {"id": "bare", "name": "Голый"}
    assert not (bare / ".pipeline").exists()


def test_registry_skips_duplicate_and_missing_roots(tmp_path: Path, hermes_stub: Path,
                                                    isolated_hermes_home: Path):
    """Дубли по каталогу, запись без root и несуществующий каталог в реестр не попадают."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    second = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home, [
        {"id": "first-again", "root": str(first)},
        {"id": "no-root"},
        {"id": "gone", "root": str(tmp_path / "нет-такого-каталога")},
        {"id": "beta", "name": "Бета", "root": str(second)},
    ])
    with running(first) as (url, _httpd):
        _, data = get(url + "/api/projects")
    assert [row["id"] for row in data["projects"]] == ["alpha", "beta"]


def test_extra_project_joins_registry_from_command_line(tmp_path: Path, hermes_stub: Path):
    """Разовый путь из `--extra-project` — такая же строка реестра (D3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    extra = install_project(tmp_path / "gamma", board="uiboard")
    with running(first, extra_projects=[str(extra)]) as (url, _httpd):
        _, data = get(url + "/api/projects")
    rows = {row["id"]: row for row in data["projects"]}
    assert sorted(rows) == ["alpha", "gamma"]
    assert rows["gamma"]["source"] == "command line"


@pytest.mark.slow
def test_action_by_one_project_does_not_touch_another(tmp_path: Path, hermes_stub: Path,
                                                      isolated_hermes_home: Path):
    """Действие адресуется выбранному проекту и подписано его именем (§4.3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    second = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(second)}])
    with running(first) as (url, httpd):
        status, action = post(url, {"action": "stop", "reason": "стоп по альфе",
                                    "project": "alpha"})
        _, alpha_snapshot = get(url + "/api/snapshot")
        _, beta_snapshot = get(url + "/api/snapshot?project=beta")
        _, rows = get(url + "/api/projects")
    assert status == 200 and action["ok"] is True, action
    # Подпись ответа — имя проекта, к которому отнеслись: у A оно своё, у B — «Бета».
    assert action["project"] == {"id": "alpha", "name": "demo"}
    assert httpd.RequestHandlerClass.registry[0]["state"] is httpd.RequestHandlerClass.state
    assert (first / ".pipeline" / "state" / "plan_1_stop.json").is_file()
    # Сосед не тронут: ни стоп-флага, ни изменений в снимке B.
    assert not (second / ".pipeline" / "state" / "plan_1_stop.json").exists()
    assert alpha_snapshot["root"] == str(first.resolve())
    assert beta_snapshot["root"] == str(second.resolve())
    assert beta_snapshot["overview"]["step"] == "S1"
    assert beta_snapshot["overview"]["stop"] is None
    beta_row = {row["id"]: row for row in rows["projects"]}["beta"]
    assert beta_row["stop"] is None


def test_unknown_project_is_400_and_missing_project_is_default(tmp_path: Path, hermes_stub: Path,
                                                               isolated_hermes_home: Path):
    """Неизвестный id — 400 с перечнем; без параметра — проект сервера (D7)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    ghost = "чужой"
    with running(first) as (url, httpd):
        status, data = get(url + "/api/snapshot?project=" + urllib.parse.quote(ghost))
        action_status, action = post(url, {"action": "stop", "project": ghost})
        default_status, default = get(url + "/api/snapshot")
    assert status == 400 and "неизвестный проект" in data["error"]
    assert "alpha" in data["error"] and data["projects"] == ["alpha"]
    assert action_status == 400 and "неизвестный проект" in action["error"]
    assert default_status == 200
    assert default["root"] == str(httpd.RequestHandlerClass.state.project.resolve())


def test_preview_refuses_actions_for_every_project(tmp_path: Path, hermes_stub: Path,
                                                   isolated_hermes_home: Path):
    """Предпросмотр гасит действия всем проектам, а сводку отдаёт (D10)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    second = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(second)}])
    with running(first, preview=True) as (url, _httpd):
        status, data = get(url + "/api/projects")
        own_status, own = post(url, {"action": "tick"})
        other_status, other = post(url, {"action": "tick", "project": "beta"})
    assert status == 200 and len(data["projects"]) == 2 and data["preview"] is True
    for code, body in ((own_status, own), (other_status, other)):
        assert code == 400 and "предпросмотр" in body["error"]
    assert not (second / ".pipeline" / "state" / "plan_1_stop.json").exists()


def test_helpers_read_registry_and_ignore_broken_file(tmp_path: Path, isolated_hermes_home: Path,
                                                      monkeypatch):
    """`read_projects`: битый файл — пусто, дубли id разводятся, root остаётся Path."""
    monkeypatch.delenv("PIPELINE_PROJECTS_FILE", raising=False)
    (isolated_hermes_home / "projects.json").write_text("{не json", encoding="utf-8")
    assert project.read_projects() == []
    one = tmp_path / "one"
    two = tmp_path / "two"
    one.mkdir()
    two.mkdir()
    write_registry(isolated_hermes_home, [{"id": "same", "root": str(one)},
                                          {"id": "same", "root": str(two)}])
    rows = project.read_projects()
    assert [row["id"] for row in rows] == ["same", "same-2"]
    assert all(isinstance(row["root"], Path) for row in rows)
    assert rows[0]["name"] == "one", "без имени берётся имя каталога"


def test_configured_project_root_reads_manifest_key(tmp_path: Path, isolated_hermes_home: Path,
                                                    monkeypatch):
    """Ключ `project_root` из `config.yaml` home профиля читается без PyYAML."""
    monkeypatch.delenv("PIPELINE_PROJECT_ROOT", raising=False)
    root = tmp_path / "configured"
    root.mkdir()
    (isolated_hermes_home / "config.yaml").write_text(
        "agent:\n  max_turns: 10\nplugins:\n  entries:\n    step_pipeline:\n      settings:\n"
        f"        project_root: {root}\n        ui_theme: dark\n", encoding="utf-8")
    assert project.configured_project_root() == root.resolve()

    (isolated_hermes_home / "config.yaml").write_text(
        "plugins:\n  enabled:\n    - step_pipeline\n", encoding="utf-8")
    assert project.configured_project_root() is None


def test_configured_project_root_env_wins(tmp_path: Path, isolated_hermes_home: Path,
                                          monkeypatch):
    """`PIPELINE_PROJECT_ROOT` важнее файла; несуществующий каталог — `None`."""
    from_yaml = tmp_path / "from-yaml"
    from_env = tmp_path / "from-env"
    from_yaml.mkdir()
    from_env.mkdir()
    (isolated_hermes_home / "config.yaml").write_text(
        "plugins:\n  entries:\n    step_pipeline:\n      settings:\n"
        f"        project_root: {from_yaml}\n", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_PROJECT_ROOT", str(from_env))
    assert project.configured_project_root() == from_env.resolve()
    monkeypatch.setenv("PIPELINE_PROJECT_ROOT", str(tmp_path / "нет-такого"))
    assert project.configured_project_root() is None


def test_index_has_project_registry_markup():
    """Шапка, сводка и состояние страницы: опоры задачи 7 (§4.2)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('id="project-switch"', 'id="projects-summary"', 'id="projects-table"',
                   "/api/projects", "function withProject", "function switchProject",
                   "currentProject", "renderProjects", "loadProjects()",
                   "data.installed === false", "не установлен"):
        assert anchor in html, anchor
    # Переключение сбрасывает контекст прежнего проекта целиком (§4.4).
    start = html.index("function switchProject(id)")
    end = html.index("function renderProjects", start)
    block = html[start:end]
    for anchor in ("etag = null", "currentPlan = null", "currentStep = null",
                   'stepPairLoaded = ""', "checksStarted = false",
                   "refresh();", "startEvents();"):
        assert anchor in block, anchor
    # GET-адреса идут через withProject: без него запрос ушёл бы чужому проекту.
    for call in ('withProject("/api/snapshot"', 'withProject("/api/events"',
                 'withProject("/api/step?', 'withProject("/api/checks"',
                 'withProject("/api/setup"'):
        assert call in html, call


# ───────────────────── правка конфигурации (план 3 S7) ─────────────────────

def config_file(server) -> Path:
    """Конфигурация tmp-проекта: тот самый файл, что читает и пишет панель."""
    return server["root"] / "pipeline.json"


def test_config_preview_returns_diff_and_writes_nothing(server):
    """Предпросмотр отдаёт дифф со старым и новым значением и файл не трогает (D4)."""
    path = config_file(server)
    before = path.read_bytes()
    status, data = post(server["url"], {"action": "preview_config",
                                       "config": {"runtimes": {"step": "45m"}}})
    assert status == 200 and data["ok"] and data["changed"] == ["runtimes"]
    assert '"step": "3h"' in data["diff"], data["diff"]
    assert '"step": "45m"' in data["diff"], data["diff"]
    assert data["content"].endswith("\n") and data["notes"] == []
    assert path.read_bytes() == before, "предпросмотр файл не пишет"


def test_config_preview_matches_saved_bytes(server):
    """Дифф не врёт: `content` предпросмотра равен записанному тексту (D4)."""
    patch = {"board": "newboard", "runtimes": {"step": "45m"}}
    preview_status, preview = post(server["url"], {"action": "preview_config", "config": patch})
    save_status, saved = post(server["url"], {"action": "save_config", "config": patch})
    assert preview_status == 200 and save_status == 200
    assert preview["ok"] and saved["ok"]
    assert preview["content"] == config_file(server).read_text(encoding="utf-8")
    assert json.loads(preview["content"])["board"] == "newboard"


def test_save_config_rejects_bad_runtime(server):
    """Некорректный таймаут отклоняется с объяснением по ключу, файл не меняется (D2)."""
    path = config_file(server)
    before = path.read_bytes()
    for bad in ("5 часов", "45", "3ч", "0m", "-5m", ""):
        status, data = post(server["url"], {"action": "save_config",
                                            "config": {"runtimes": {"step": bad}}})
        assert status == 400 and not data["ok"], bad
        assert data["error"].startswith("runtimes.step"), (bad, data["error"])
    assert path.read_bytes() == before
    # Годное значение той же формы проходит.
    ok, saved = post(server["url"], {"action": "save_config",
                                     "config": {"runtimes": {"step": "45m"}}})
    assert ok == 200 and saved["ok"] and saved["changed"] == ["runtimes"]


def test_save_config_rejects_path_outside_project(server):
    """Некорректный путь отклоняется с объяснением по ключу, корректный проходит (D3)."""
    path = config_file(server)
    before = path.read_bytes()
    for bad in ("../outside", "/etc", "C:/Windows", "docs/../../.."):
        status, data = post(server["url"], {"action": "save_config",
                                            "config": {"paths": {"plans": bad}}})
        assert status == 400 and not data["ok"], bad
        assert data["error"].startswith("paths.plans"), (bad, data["error"])
        assert "корня" in data["error"] or ".." in bad, (bad, data["error"])
    assert path.read_bytes() == before
    ok, saved = post(server["url"], {"action": "save_config",
                                     "config": {"paths": {"plans": "docs/plans"}}})
    assert ok == 200 and saved["ok"] and saved["changed"] == ["paths"]
    assert json.loads(path.read_text(encoding="utf-8"))["paths"]["plans"] == "docs/plans"


def test_save_config_accepts_hidden_state_path(server):
    """`.pipeline/state` — законное умолчание движка, а не выход за корень (D3, факт 12)."""
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"paths": {"state": ".pipeline/state"}}})
    assert status == 200 and data["ok"]
    cfg = json.loads(config_file(server).read_text(encoding="utf-8"))
    assert cfg["paths"]["state"] == ".pipeline/state"
    assert cfg["paths"]["plans"] == "docs/plans", "соседние пути не тронуты"


def test_save_config_keeps_unknown_keys(server):
    """Неизвестные панели ключи файла и лишние подключи не теряются (C6, D1)."""
    path = config_file(server)
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["custom_x"] = {"a": 1}
    cfg["profiles"]["driver"] = "так-так"
    cfg["runtimes"]["extra"] = "9m"
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"board": "newboard",
                                                   "runtimes": {"step": "45m"}}})
    assert status == 200 and data["ok"]
    after = json.loads(path.read_text(encoding="utf-8"))
    assert after["custom_x"] == {"a": 1}
    assert after["profiles"]["driver"] == "так-так"
    assert after["runtimes"]["extra"] == "9m"
    assert after["runtimes"]["step"] == "45m" and after["board"] == "newboard"


def test_save_config_refuses_broken_json(server):
    """Битый `pipeline.json` — отказ с объяснением, файл байт в байт не тронут (D7)."""
    path = config_file(server)
    path.write_text("{битый", encoding="utf-8")
    before = path.read_bytes()
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"board": "newboard"}})
    assert status == 400 and not data["ok"]
    assert "не разбирается" in data["error"], data["error"]
    assert path.read_bytes() == before


def test_revert_config_restores_bytes(server):
    """Откат возвращает прежний файл побайтово: в исходнике нет перевода строки (D5)."""
    path = config_file(server)
    original = path.read_bytes()
    save_status, saved = post(server["url"], {"action": "save_config",
                                              "config": {"board": "newboard"}})
    assert save_status == 200 and saved["ok"] and path.read_bytes() != original
    status, data = post(server["url"], {"action": "revert_config"})
    assert status == 200 and data["ok"] and data["bytes"] == len(original)
    assert data["sha256"] == hashlib.sha256(original).hexdigest()
    assert path.read_bytes() == original, "откат побайтовый"


def test_revert_config_without_backup(server):
    """Без сохранений копии нет: отказ понятный, а не 500 (§6.4)."""
    status, data = post(server["url"], {"action": "revert_config"})
    assert status == 400 and not data["ok"]
    assert "копии нет" in data["error"], data["error"]


def test_save_config_noop_keeps_file(server):
    """Повтор с теми же значениями: файл и копию не трогаем (D6)."""
    path = config_file(server)
    # Файл приводим к канону сериализации: иначе правкой стал бы один перевод строки.
    path.write_text(json.dumps(json.loads(path.read_text(encoding="utf-8")),
                               ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    before = path.read_bytes()
    stamp = path.stat().st_mtime_ns
    patch = {"board": "uiboard", "runtimes": {"step": "3h"}}
    preview_status, preview = post(server["url"], {"action": "preview_config", "config": patch})
    status, data = post(server["url"], {"action": "save_config", "config": patch})
    assert preview_status == 200 and preview["diff"] == "", preview["diff"]
    assert status == 200 and data["ok"] and data["noop"] is True
    assert data["changed"] == [] and data["note"] == "изменений нет"
    assert data["backup"]["exists"] is False, "копия при пустой правке не создаётся"
    assert path.read_bytes() == before and path.stat().st_mtime_ns == stamp


def test_config_reports_file_version(server):
    """`GET /api/config` и предпросмотр отдают одну версию файла (0.46.0).

    По этой версии сохранение понимает, что проверяло ровно то содержимое, которое пишет.
    """
    path = config_file(server)
    raw = path.read_bytes()
    status, data = get(server["url"] + "/api/config")
    assert status == 200 and data["sha256"] == hashlib.sha256(raw).hexdigest()
    ok, preview = post(server["url"], {"action": "preview_config",
                                       "config": {"board": "newboard"}})
    assert ok == 200 and preview["ok"] and preview["base_sha256"] == data["sha256"]


def test_save_config_refuses_stale_preview(server):
    """Файл изменили после проверки — сохранение отказывает и чужую правку не затирает."""
    path = config_file(server)
    ok, preview = post(server["url"], {"action": "preview_config",
                                       "config": {"board": "newboard"}})
    assert ok == 200 and preview["ok"] and preview["base_sha256"]
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["require_prompt"] = False
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    changed = path.read_bytes()
    status, saved = post(server["url"], {"action": "save_config",
                                         "config": {"board": "newboard"},
                                         "base_sha256": preview["base_sha256"]})
    assert status == 400 and not saved["ok"] and saved["stale"] is True, saved
    assert "изменился" in saved["error"], saved["error"]
    assert path.read_bytes() == changed, "чужая правка не затёрта"
    assert not (server["root"] / ".pipeline" / "state" / "pipeline.json.bak").is_file(), \
        "отказ не пишет резервную копию"


def test_save_config_accepts_check_version(server):
    """Совпавшая версия — обычное сохранение: проверенный дифф и запись об одном файле."""
    ok, preview = post(server["url"], {"action": "preview_config",
                                       "config": {"board": "newboard"}})
    assert ok == 200 and preview["ok"]
    status, saved = post(server["url"], {"action": "save_config",
                                         "config": {"board": "newboard"},
                                         "base_sha256": preview["base_sha256"]})
    assert status == 200 and saved["ok"] and "stale" not in saved
    assert json.loads(config_file(server).read_text(encoding="utf-8"))["board"] == "newboard"


def test_save_config_without_version_is_unchanged(server):
    """Без `base_sha256` (CLI, старые клиенты) — прежнее поведение, без сверки."""
    status, saved = post(server["url"], {"action": "save_config",
                                         "config": {"board": "newboard"}})
    assert status == 200 and saved["ok"]


def test_config_endpoint_serves_config_and_backup(server):
    """`GET /api/config`: конфигурация формы и состояние резервной копии (§6.5)."""
    path = config_file(server)
    size_before = path.stat().st_size
    status, data = get(server["url"] + "/api/config")
    assert status == 200 and data["ok"]
    assert data["config"]["board"] == "uiboard" and data["errors"] == []
    assert data["backup"] == {"exists": False, "path": ".pipeline/state/pipeline.json.bak",
                              "bytes": 0, "saved_at": ""}
    save_status, saved = post(server["url"], {"action": "save_config",
                                              "config": {"board": "newboard"}})
    assert save_status == 200 and saved["ok"]
    status, after = get(server["url"] + "/api/config")
    assert after["backup"]["exists"] is True and after["backup"]["bytes"] == size_before
    assert after["backup"]["path"] == ".pipeline/state/pipeline.json.bak"
    assert after["config"]["board"] == "newboard"
    assert after["project"]["name"], "ответ подписан проектом"


def test_config_endpoint_addresses_project(tmp_path: Path, hermes_stub: Path,
                                           isolated_hermes_home: Path):
    """Конфигурация адресуется проектом: свой файл, и 400 на неизвестный id (C8, D9)."""
    first = install_project(tmp_path / "alpha", board="alpha-board")
    second = install_project(tmp_path / "beta", board="beta-board")
    write_registry(isolated_hermes_home,
                   [{"id": "beta", "name": "Бета", "root": str(second)}])
    with running(first) as (url, _httpd):
        own_status, own = get(url + "/api/config")
        other_status, other = get(url + "/api/config?project=beta")
        bad_status, bad = get(url + "/api/config?project=nope")
        act_status, body = post(url, {"action": "save_config", "project": "nope",
                                      "config": {"board": "новая"}})
    assert own_status == 200 and own["config"]["board"] == "alpha-board"
    assert own["project"]["id"] == "alpha"
    assert other_status == 200 and other["config"]["board"] == "beta-board"
    assert other["project"]["id"] == "beta"
    assert bad_status == 400 and "неизвестный проект" in bad["error"]
    assert bad["projects"] == ["alpha", "beta"]
    # Действие по неизвестному id отказывает, а не уходит в файл серверного проекта.
    assert act_status == 400 and "неизвестный проект" in body["error"]
    assert json.loads((first / "pipeline.json").read_text(encoding="utf-8"))["board"] == \
        "alpha-board"


def test_index_has_config_diff_and_rollback_markup():
    """Опоры задачи в диалоге: дифф, проверка, откат, каталоги и проект (§6.6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('id="config-diff"', 'id="config-check"', 'id="config-revert"',
                   'id="config-error"', 'id="config-hint"', 'id="form-config"',
                   'name="path_plans"', 'name="path_reviews"', 'name="path_prompts"',
                   'name="path_state"', 'id="save-config" disabled'):
        assert anchor in html, anchor
    for call in ('/api/config', 'withProject("/api/config")', "preview_config",
                 "revert_config", 'addEventListener("input"', "clearConfigDiff()"):
        assert call in html, call


# ─────────────── пауза по расписанию (0.28.2) ───────────────

PAUSE_PATCH = {"enabled": True,
               "windows": [{"from": "23:00", "to": "07:00"},
                           {"from": "13:00", "to": "14:00"}]}


def test_save_config_writes_quiet_hours(server):
    """Форма сохраняет два окна как есть: порядок и значения переживают круговой рейс."""
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"quiet_hours": PAUSE_PATCH}})
    assert status == 200 and data["ok"], data
    saved = json.loads(config_file(server).read_text(encoding="utf-8"))["quiet_hours"]
    assert saved == PAUSE_PATCH
    assert data["changed"] == ["quiet_hours"]


def test_preview_config_shows_pause_window(server):
    """Предпросмотр показывает окна в диффе и файл не трогает (D4)."""
    before = config_file(server).read_bytes()
    status, data = post(server["url"], {"action": "preview_config",
                                        "config": {"quiet_hours": PAUSE_PATCH}})
    assert status == 200 and data["ok"], data
    assert '"from": "23:00"' in data["diff"] and '"enabled": true' in data["diff"]
    assert config_file(server).read_bytes() == before


@pytest.mark.parametrize("bad, anchor", [
    ({"enabled": True, "windows": [{"from": "7:00", "to": "07:30"}]}, "windows[1].from"),
    ({"enabled": True, "windows": [{"from": "25:00", "to": "07:00"}]}, "windows[1].from"),
    ({"enabled": True, "windows": [{"from": "23:00", "to": "23:00"}]}, "совпадают"),
    ({"enabled": True, "windows": [{"from": "23:00", "to": "07:00"},
                                   {"from": "23:00", "to": "07:00"}]}, "уже задан"),
    ({"enabled": True, "windows": [{"from": "01:00", "to": "02:00"},
                                   {"from": "03:00", "to": "04:00"},
                                   {"from": "05:00", "to": "06:00"}]}, "не больше 2"),
    ({"enabled": "да", "windows": []}, "quiet_hours.enabled"),
    (["23:00-07:00"], "quiet_hours"),
])
def test_save_config_rejects_bad_quiet_hours(server, bad, anchor: str):
    """Мусор в окнах отклоняется с именем поля: файл, который движок не прочитает, не пишем."""
    before = config_file(server).read_bytes()
    status, data = post(server["url"], {"action": "save_config",
                                       "config": {"quiet_hours": bad}})
    assert status == 400 and not data["ok"], data
    assert anchor in data["error"], data["error"]
    assert config_file(server).read_bytes() == before


def test_quiet_hours_notes_when_pause_is_idle(server):
    """Правка без последствий объясняется запиской, а не тонет в диффе."""
    status, data = post(server["url"], {"action": "preview_config",
                                        "config": {"quiet_hours": {"enabled": True,
                                                                   "windows": []}}})
    assert status == 200 and data["ok"], data
    assert any("интервалы не заданы" in note for note in data["notes"]), data["notes"]
    status, data = post(server["url"], {"action": "preview_config",
                                        "config": {"quiet_hours": {"enabled": False,
                                                                   "windows": PAUSE_PATCH["windows"]}}})
    assert any("пауза выключена" in note for note in data["notes"]), data["notes"]


def test_pause_rules_match_engine():
    """Панель судит окна теми же правилами, что движок: шаблон и предел — не «примерно»."""
    engine = (PLUGIN / "step_pipeline" / "engine" / "config.py").read_text(encoding="utf-8")
    pattern = re.search(r'^PAUSE_TIME_RE = re\.compile\((r".+")\)$', engine, re.M)
    limit = re.search(r"^PAUSE_WINDOWS_MAX = (\d+)$", engine, re.M)
    assert pattern and limit, "в движке нет правил паузы — панель разошлась с ним"
    assert ui_server.PAUSE_TIME_RE.pattern == pattern.group(1).strip('r"')
    assert ui_server.PAUSE_WINDOWS_MAX == int(limit.group(1))


def test_index_has_pause_fields():
    """Поля паузы в диалоге настроек и бейдж «ПАУЗА» в шапке — на месте (§6.6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('name="pause_enabled"', 'id="pause-from-1"', 'name="pause_from_1"',
                   'id="pause-to-2"', 'name="pause_to_2"', 'id="pause-hint"',
                   "quiet_hours:", '"ПАУЗА"', "data.pause"):
        assert anchor in html, anchor


def test_snapshot_carries_pause_state(server):
    """Снимок несёт паузу: по ней панель отличает «окно расписания» от «сломалось»."""
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200 and data["ok"]
    quiet = data.get("quiet_hours") or {}
    assert quiet.get("enabled") is False and quiet.get("paused") is False, quiet
    assert quiet.get("windows") == []
    # `pause` в снимке занят глобальной паузой панели: пауза по расписанию живёт отдельно.
    assert "all_paused" in (data.get("pause") or {})


# ─────────────── подключение проектов (план 3 S8) ───────────────

def post_to(url: str, route: str, payload: dict | None = None,
            headers: dict | None = None) -> tuple[int, dict]:
    """POST произвольного маршрута панели: JSON-тело и метка панели (D2/D3)."""
    data = json.dumps(payload or {}).encode("utf-8")
    request = urllib.request.Request(
        f"{url}{route}", data=data,
        headers={"Content-Type": "application/json", "X-Pipeline-Panel": "1",
                 **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def delete(url: str, route: str, headers: dict | None = None) -> tuple[int, dict]:
    """DELETE маршрута панели: тела нет, метка панели есть (D3)."""
    request = urllib.request.Request(
        f"{url}{route}", method="DELETE",
        headers={"Content-Type": "application/json", "X-Pipeline-Panel": "1",
                 **(headers or {})})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


CAPACITY_COLUMNS = (("worker_pid", "INTEGER"), ("last_heartbeat_at", "INTEGER"),
                    ("max_runtime_seconds", "INTEGER"), ("started_at", "INTEGER"))


def seed_tasks(db: Path, rows: list[dict]) -> None:
    """Карточки в борду теста: недостающие колонки capacity досыпаются (D10)."""
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
        present = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
        for name, kind in CAPACITY_COLUMNS:
            if name not in present:
                con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
        for item in rows:
            fields = dict(item)
            fields.setdefault("title", fields["id"])
            fields.setdefault("status", "running")
            fields.setdefault("assignee", "driver")
            fields.setdefault("created_at", int(time.time()))
            columns = ", ".join(fields)
            marks = ", ".join("?" for _ in fields)
            con.execute(f"INSERT INTO tasks ({columns}) VALUES ({marks})",
                        tuple(fields.values()))
        con.commit()
    finally:
        con.close()


def default_row(data: dict) -> dict:
    """Строка сводки проекта сервера (`default`) — по ней проверяется capacity."""
    return next(row for row in data["projects"] if row["id"] == data["default"])


def test_projects_add_and_persist(tmp_path: Path, hermes_stub: Path,
                                  isolated_hermes_home: Path):
    """Проект из панели виден сразу и остаётся после перезапуска сервера (C1)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    gamma = install_project(tmp_path / "gamma", board="uiboard")
    with running(first) as (url, _httpd):
        status, data = post_to(url, "/api/projects", {"path": str(gamma)})
        assert status == 200 and data["ok"] is True, data
        assert Path(data["project"]["root"]) == gamma.resolve()
        # Без паузы: кэш сводки обязан сброситься самим действием (D4).
        _, listed = get(url + "/api/projects")
        roots = [Path(row["root"]) for row in listed["projects"]]
        assert gamma.resolve() in roots
    # Второй сервер читает уже файл реестра, а не память первого.
    with running(first) as (url, _httpd):
        _, again = get(url + "/api/projects")
    assert gamma.resolve() in [Path(row["root"]) for row in again["projects"]]
    saved = json.loads((isolated_hermes_home / "projects.json").read_text(encoding="utf-8"))
    entry = next(item for item in saved["projects"] if Path(item["root"]) == gamma.resolve())
    assert set(entry) == {"id", "name", "root"}
    assert entry["id"] and entry["name"]


def test_projects_add_rejects_missing_pipeline(tmp_path: Path, hermes_stub: Path,
                                               isolated_hermes_home: Path):
    """Каталог без конвейера и проект без pipeline.json — 400, файл реестра не меняется (C3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    registry = write_registry(isolated_hermes_home,
                              [{"id": "beta", "name": "Бета", "root": str(beta)}])
    before = registry.read_bytes()
    bare = tmp_path / "bare"
    bare.mkdir()
    half = tmp_path / "half"
    (half / ".pipeline").mkdir(parents=True)
    (half / ".pipeline" / "gate.py").write_text("# заглушка\n", encoding="utf-8")
    with running(first) as (url, _httpd):
        bare_status, bare_body = post_to(url, "/api/projects", {"path": str(bare)})
        half_status, half_body = post_to(url, "/api/projects", {"path": str(half)})
    assert bare_status == 400 and "конвейер" in bare_body["error"]
    assert half_status == 400 and "pipeline.json" in half_body["error"]
    assert registry.read_bytes() == before


def test_projects_add_duplicate_path(tmp_path: Path, hermes_stub: Path,
                                     isolated_hermes_home: Path):
    """Повторный путь — 409, и в файле по-прежнему одна запись (C3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    gamma = install_project(tmp_path / "gamma", board="uiboard")
    with running(first) as (url, _httpd):
        first_status, _ = post_to(url, "/api/projects", {"path": str(gamma)})
        status, data = post_to(url, "/api/projects", {"path": str(gamma)})
    assert first_status == 200
    assert status == 409 and data["ok"] is False and "уже в реестре" in data["error"]
    saved = json.loads((isolated_hermes_home / "projects.json").read_text(encoding="utf-8"))
    assert len(saved["projects"]) == 1
    # Путь проекта по умолчанию тоже занят, хотя в файле его нет.
    with running(first) as (url, _httpd):
        own_status, own = post_to(url, "/api/projects", {"path": str(first)})
    assert own_status == 409 and "уже в реестре" in own["error"]


def test_projects_add_refused_in_preview(tmp_path: Path, hermes_stub: Path,
                                         isolated_hermes_home: Path):
    """Предпросмотр только читает: POST проектов — 403, файл реестра не создаётся (C3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    gamma = install_project(tmp_path / "gamma", board="uiboard")
    registry = isolated_hermes_home / "projects.json"
    with running(first, preview=True) as (url, _httpd):
        status, data = post_to(url, "/api/projects", {"path": str(gamma)})
        del_status, del_data = delete(url, "/api/projects?id=gamma")
    assert status == 403 and "предпросмотр" in data["error"]
    assert del_status == 403 and "предпросмотр" in del_data["error"]
    assert not registry.exists()


def test_projects_delete_keeps_directory(tmp_path: Path, hermes_stub: Path,
                                         isolated_hermes_home: Path):
    """Отключение убирает строку реестра, каталог и его файлы остаются целы (C2)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    gamma = install_project(tmp_path / "gamma", board="uiboard")
    config = gamma / "pipeline.json"
    before = hashlib.sha256(config.read_bytes()).hexdigest()
    with running(first) as (url, _httpd):
        added_status, added = post_to(url, "/api/projects",
                                      {"path": str(gamma), "name": "gamma"})
        assert added_status == 200, added
        assert added["project"]["id"] == "gamma"
        status, data = delete(url, "/api/projects?id=gamma")
        _, listed = get(url + "/api/projects")
    assert status == 200 and data["ok"] is True and data["removed"] == "gamma"
    assert gamma.resolve() not in [Path(row["root"]) for row in listed["projects"]]
    assert gamma.is_dir()
    assert hashlib.sha256(config.read_bytes()).hexdigest() == before
    saved = json.loads((isolated_hermes_home / "projects.json").read_text(encoding="utf-8"))
    assert saved["projects"] == []


def test_projects_delete_unknown_id_is_error(tmp_path: Path, hermes_stub: Path,
                                             isolated_hermes_home: Path):
    """Неизвестный id, проект сервера и пустой параметр — 400 с объяснением (C3)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    with running(first) as (url, httpd):
        unknown_status, unknown = delete(url, "/api/projects?id=nope")
        own_status, own = delete(url, "/api/projects?id=alpha")
        empty_status, empty = delete(url, "/api/projects")
        default_id = httpd.RequestHandlerClass.state.id
    assert unknown_status == 400 and "нет записи" in unknown["error"]
    assert own_status == 400 and "нет записи" in own["error"]
    assert empty_status == 400 and "id" in empty["error"]
    assert default_id == "alpha"


def test_capacity_counts_running_and_ready(tmp_path: Path, hermes_stub: Path,
                                           isolated_hermes_home: Path):
    """4 из 6, очередь с причиной, pid и «прошло/лимит» от попытки, а не от создания (C4-C5)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    (isolated_hermes_home / "config.yaml").write_text(
        "kanban:\n  max_in_progress: 6\n  max_in_progress_per_profile: 1\n"
        "  stale_after: 10m\n", encoding="utf-8")
    now = int(time.time())
    staff = ("driver", "prompter", "reviewer", "maintainer")
    seed_tasks(hermes_stub, [
        {"id": f"run{index}", "assignee": who, "worker_pid": 1244 + index,
         "last_heartbeat_at": now - 120, "started_at": now - 600,
         "max_runtime_seconds": 4080, "created_at": now - 999999}
        for index, who in enumerate(staff)
    ] + [
        {"id": "wait-driver", "status": "ready", "assignee": "driver"},
        {"id": "wait-prompter", "status": "ready", "assignee": "prompter"},
    ])
    with running(first) as (url, _httpd):
        status, data = get(url + "/api/projects")
        assert status == 200
        row = default_row(data)
        capacity = row["capacity"]
        assert capacity["limit"] == 6 and capacity["limit_default"] is False
        assert capacity["per_profile"] == 1 and capacity["per_profile_default"] is False
        assert capacity["occupied"] == 4
        assert f"{capacity['occupied']}/{capacity['limit']}" == "4/6"
        assert len(capacity["running"]) == 4
        for index, item in enumerate(capacity["running"]):
            assert item["pid"] == 1244 + index
            assert item["assignee"] == staff[index]
            assert 115 <= item["heartbeat_age"] <= 125, item
            # created_at отстоит на 999999 с: попав в расчёт, он сломал бы границу.
            assert 600 <= item["elapsed"] <= 100000, item
            assert item["limit"] == 4080
            assert item["heartbeat"] and item["elapsed_text"]
        assert len(capacity["queue"]) == 2
        assert {item["reason"] for item in capacity["queue"]} == {"профиль занят"}
        # Глобально 4 из 6 — свободно: причина считается от самих чисел.
        html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
        assert "${p.capacity.occupied}/${p.capacity.limit}" in html
        # Досеиваем два чужих профиля: занято 6 из 6 — причина меняется на общий лимит.
        time.sleep(snapshot.CACHE_TTL + 0.3)     # сводка кэшируется на TTL
        seed_tasks(hermes_stub, [
            {"id": "run-extra-1", "assignee": "writer", "worker_pid": 1300,
             "last_heartbeat_at": now - 60, "started_at": now - 60,
             "max_runtime_seconds": 4080},
            {"id": "run-extra-2", "assignee": "qa", "worker_pid": 1301,
             "last_heartbeat_at": now - 60, "started_at": now - 60,
             "max_runtime_seconds": 4080},
        ])
        _, crowded = get(url + "/api/projects")
    full = default_row(crowded)["capacity"]
    assert full["occupied"] == 6
    assert len(full["queue"]) == 2
    assert {item["reason"] for item in full["queue"]} == {"общий лимит"}


def test_capacity_falls_back_to_defaults(tmp_path: Path, hermes_stub: Path,
                                         isolated_hermes_home: Path):
    """Ключей конфигурации нет — 3 и 3 с пометкой «по умолчанию» (C4)."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    assert not (isolated_hermes_home / "config.yaml").exists()
    now = int(time.time())
    seed_tasks(hermes_stub, [{"id": "run1", "assignee": "driver", "worker_pid": 2001,
                              "last_heartbeat_at": now - 30, "started_at": now - 300,
                              "max_runtime_seconds": 1800}])
    with running(first) as (url, _httpd):
        _, data = get(url + "/api/projects")
    capacity = default_row(data)["capacity"]
    assert capacity["limit"] == 3 and capacity["limit_default"] is True
    assert capacity["per_profile"] == 3 and capacity["per_profile_default"] is True
    assert capacity["occupied"] == 1
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "по умолчанию" in html


# ───────────────────── роли панели (план 19, S6) ─────────────────────

ROLE_ORDER = ["step", "prompt", "review", "scout", "plan_review", "plan_fix"]


def roles_by_kind(data: dict) -> dict:
    """Строки `roles` снимка по метке вида карточки."""
    return {row["kind"]: row for row in data.get("roles") or []}


def write_profile(profile: str, text: str) -> Path:
    """`config.yaml` профиля в изолированном home: живой профиль разработчика не тронется."""
    path = project.profile_dir(profile) / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def test_roles_snapshot_has_six_rows(server):
    """C1: шесть строк в фиксированном порядке, профили и скиллы — от движка."""
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200
    roles = data["roles"]
    assert [row["kind"] for row in roles] == ROLE_ORDER
    assert roles[0]["profile"] == "demo"        # водитель фикстуры
    for row in roles:
        assert row["title"], row
        assert row["profile"], row
        assert row["skills"], row               # умолчания движка, а не пустой список
        assert row["limit"], row
        assert isinstance(row["trusted"], (bool, type(None)))
        assert row["trust_command"].startswith("hermes -p ")
    # Свод этапов пакета шага не переехал и не задвоился: ключ `roles` остался один.
    source = (PLUGIN / "step_pipeline" / "step_view.py").read_text(encoding="utf-8")
    assert source.count('"roles": _plan_roles') == 1


def test_roles_step_row_routes_to_profile(tmp_path: Path, hermes_stub: Path):
    """C1: маршрут предметки виден в строке шага, пустой `routing` маршрутов не выдумывает."""
    root = install_project(tmp_path / "alpha", board="uiboard")
    config = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    config["routing"] = {"backend": "api"}
    (root / "pipeline.json").write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    with running(root) as (url, _httpd):
        _, data = get(url + "/api/snapshot")
    rows = roles_by_kind(data)
    assert rows["step"]["profile"] == "demo"
    assert rows["step"]["routes"] == [{"area": "backend", "profile": "api"}]
    for kind in ROLE_ORDER[1:]:
        assert rows[kind]["routes"] == []


def test_roles_marks_untrusted_profile(tmp_path: Path, hermes_stub: Path):
    """C2: профиль без доверия — `trusted is False` и копируемая команда доверия."""
    root = install_project(tmp_path / "alpha", board="uiboard")
    write_profile("reviewer", "model:\n  provider: opencode-go\n")
    with running(root) as (url, _httpd):
        _, data = get(url + "/api/snapshot")
    row = roles_by_kind(data)["review"]
    assert row["profile"] == "reviewer"
    assert row["trusted"] is False
    assert row["trust_command"] == f'hermes -p reviewer skills trust "{root.resolve()}"'
    assert row["has_key"] is False and row["provider"] == "opencode-go"
    # Профиль проверялся: строки «профиля нет — не проверялись» в причине быть не должно
    # (причиной может остаться только недоступная ёмкость борды).
    assert "не проверялись" not in row["note"]


def test_roles_missing_profile_reads_as_null(server):
    """C2: профиля нет на машине — оба флага `null` и причина, а не выдуманный `False`."""
    _, data = get(server["url"] + "/api/snapshot")
    row = roles_by_kind(data)["step"]
    assert row["profile"] == "demo"
    assert row["trusted"] is None and row["has_key"] is None
    assert "demo" in row["note"] and "не проверялись" in row["note"]


def test_roles_preview_does_not_check_trust(tmp_path: Path, hermes_stub: Path):
    """C2: предпросмотр доверие и ключ не проверяет — `null` даже у доверенного профиля."""
    root = install_project(tmp_path / "alpha", board="uiboard")
    write_profile("reviewer",
                  "model:\n  provider: opencode-go\nskills:\n  trusted_project_dirs:\n"
                  f'    - "{root.resolve()}"\n')
    with running(root, preview=True) as (url, _httpd):
        _, data = get(url + "/api/snapshot")
    row = roles_by_kind(data)["review"]
    assert data["preview"] is True
    assert row["trusted"] is None and row["has_key"] is None
    assert "предпросмотр — только чтение" in row["note"]


def test_roles_capacity_counts_running_and_queue(tmp_path: Path, hermes_stub: Path,
                                                isolated_hermes_home: Path):
    """C3: `queued` и `slot_waiting` различимы — занятый профиль ждёт слота, свободный нет."""
    first = install_project(tmp_path / "alpha", board="uiboard")
    (isolated_hermes_home / "config.yaml").write_text(
        "kanban:\n  max_in_progress: 6\n  max_in_progress_per_profile: 1\n",
        encoding="utf-8")
    now = int(time.time())
    seed_tasks(hermes_stub, [
        {"id": "run-review", "assignee": "reviewer", "worker_pid": 2001,
         "last_heartbeat_at": now - 30, "started_at": now - 300,
         "max_runtime_seconds": 1800},
        {"id": "wait-review", "status": "ready", "assignee": "reviewer"},
        {"id": "wait-prompter", "status": "ready", "assignee": "prompter"},
    ])
    with running(first) as (url, _httpd):
        _, data = get(url + "/api/snapshot")
    rows = roles_by_kind(data)
    review = rows["review"]
    assert review["running"] == 1 and review["queued"] == 1
    assert review["slot_waiting"] == 1 and review["queue_reason"] == "профиль занят"
    prompt = rows["prompt"]
    assert prompt["running"] == 0 and prompt["queued"] == 1
    assert prompt["slot_waiting"] == 0 and prompt["queue_reason"] == ""


def test_roles_trust_shows_without_cache_wait(tmp_path: Path, hermes_stub: Path):
    """C4: `skills trust` поднимает отпечаток — второй GET видит доверие без паузы."""
    root = install_project(tmp_path / "alpha", board="uiboard")
    path = write_profile("reviewer", "model:\n  provider: opencode-go\n")
    with running(root) as (url, _httpd):
        _, before = get(url + "/api/snapshot")
        assert roles_by_kind(before)["review"]["trusted"] is False
        path.write_text("model:\n  provider: opencode-go\nskills:\n  trusted_project_dirs:\n"
                        f'    - "{root.resolve()}"\n', encoding="utf-8")
        _, after = get(url + "/api/snapshot")
    assert roles_by_kind(after)["review"]["trusted"] is True


def test_roles_page_has_table_anchors():
    """C5: якоря таблицы ролей и вызов отрисовки внутри «Обзора»."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('id="roles-table"', 'id="roles-rows"', 'id="roles-note"'):
        assert anchor in html, anchor
    overview = html[html.index("function renderOverview"):html.index("function renderCycle")]
    assert "renderRoles(data)" in overview


def test_roles_page_renders_preview_note():
    """C5: тело функции ролей говорит про предпросмотр и не заводит ни одного действия."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    body = html[html.index("function renderRoles"):]
    body = body[:body.index("\nfunction ", 1)]
    assert "предпросмотр — только чтение" in body
    for hook in ("data-disp-op", "data-plan-actions", "data-plan-act", "data-plan-panel",
                 "data-approve", "data-remove-project", "data-file"):
        assert hook not in body, hook
    assert "act(" not in body and "fetch(" not in body


def test_roles_empty_in_missing_snapshot(tmp_path: Path, hermes_stub: Path):
    """C6: проекта без конвейера — 200, `roles: []` и `installed: false`."""
    root = tmp_path / "bare"
    root.mkdir()
    (root / "pipeline.json").write_text(
        json.dumps({"project": "bare", "board": "uiboard"}), encoding="utf-8")
    with running(root) as (url, _httpd):
        status, data = get(url + "/api/snapshot")
    assert status == 200
    assert data["roles"] == []
    assert data["installed"] is False


def test_roles_engine_unavailable_is_not_error(server, monkeypatch):
    """C7: движка рядом нет — снимок отдаётся, причина строкой в `errors`, код 200."""
    monkeypatch.setattr(snapshot, "_engine_parts", lambda: None)
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200
    assert data["roles"] == []
    assert any("роли" in line for line in data["errors"])


def test_index_hotkeys_markup():
    """Клавиши страницы: один обработчик, поиск, подсказка, Esc и «/» (C6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('document.addEventListener("keydown"', 'id="hotkeys-help"',
                   'id="steps-filter"', '"Escape"', '"/"', '$("btn-tick").click()',
                   '$("btn-stop").click()', '$("btn-resume").click()'):
        assert anchor in html, anchor


def test_index_act_returns_promise():
    """`act()` отдаёт цепочку: иначе `.then` у вызывающего падает с TypeError.

    Ошибка из консоли панели «Cannot read properties of undefined (reading 'then')» —
    это отсутствие `return` в `act`: «Допуск», «Снят допуск» и «Сохранить Telegram»
    ждут результата действия, чтобы перечитать карточку шага или очистить поле.
    """
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    body = html[html.index("function act(action"):]
    body = body[:body.index("\n}\n")]
    assert 'return api("/api/action"' in body
    # Карточку шага перечитываем и после отказа движка: комментарий выше обещает это.
    assert 'act(action, plan ? {step: currentStep, plan} : {step: currentStep})\n    .finally' in html


def test_index_theme_and_density_markup():
    """Тема переключается, плотность одна (компактная) и переключателя у неё нет (C6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in ('dataset.theme', '[data-theme="light"]',
                   'localStorage.getItem("pipeline.theme")',
                   'id="btn-theme"', "table { width: 100%; border-collapse: collapse; font-size: 12px; }"):
        assert anchor in html, anchor
    # Устаревшие органы управления: подпись «со следующей сессии», переключатель
    # плотности и отпечаток страницы в бейдже версии — убраны из панели.
    for gone in ('id="btn-density"', 'id="plan-mode-hint">действует',
                 'localStorage.getItem("pipeline.density")', '· ui '):
        assert gone not in html, gone


def test_index_focus_and_aria_markup():
    """Видимый фокус и aria-метки на кнопках и вкладках (C6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for anchor in (":focus-visible", 'role="tab"', "aria-selected"):
        assert anchor in html, anchor
    assert html.count("aria-label=") >= 5


def test_index_responsive_380_markup():
    """На 380 px: одна колонка у сеток и свои скролл-контейнеры у таблиц (C6)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert "@media (max-width: 380px)" in html
    block = html[html.index("@media (max-width: 380px)"):]
    assert "grid-template-columns: 1fr" in block
    assert "overflow-x" in block


def _luminance(color: str) -> float:
    """Относительная яркость WCAG для `#rrggbb`."""
    def channel(value: int) -> float:
        part = value / 255
        return part / 12.92 if part <= 0.03928 else ((part + 0.055) / 1.055) ** 2.4

    red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
    return 0.2126 * channel(red) + 0.7152 * channel(green) + 0.0722 * channel(blue)


def _contrast(first: str, second: str) -> float:
    """Отношение контраста двух цветов по формуле WCAG."""
    high, low = sorted((_luminance(first), _luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


def _palette(html: str, selector: str) -> dict[str, str]:
    """Переменные палитры из блока селектора: `--имя: #hex`."""
    start = html.index(selector + " {")
    end = html.index("}", start)
    return dict(re.findall(r"(--[a-z0-9-]+):\s*(#[0-9a-fA-F]{6})", html[start:end]))


def test_index_contrast_from_styles():
    """Тексты обеих тем проходят контраст 4.5:1 по вычисленным цветам стилей (C7)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    pairs = [("text", "bg"), ("text", "panel"), ("text", "panel-2"),
             ("muted", "bg"), ("muted", "panel"), ("muted", "panel-2"),
             ("accent", "panel-2")]
    for selector in (":root", '[data-theme="light"]'):
        palette = _palette(html, selector)
        for foreground, background in pairs:
            front, back = f"--{foreground}", f"--{background}"
            assert front in palette and back in palette, (selector, front, back)
            ratio = _contrast(palette[front], palette[back])
            assert ratio >= 4.5, f"{selector} {front}/{back}: {ratio:.2f}"


# ─────────────────── лента действий, время шагов и этапы ролей (план 3 S9) ───────────────────
# Всё сидируется в tmp-проекте и tmp-борде фикстур: настоящая борда, профили и сеть не нужны.
# Карточки шагов вставляются напрямую: страж ведёт только следующий шаг плана.

RUNS_SCHEMA = """
CREATE TABLE IF NOT EXISTS task_runs (
    id TEXT PRIMARY KEY, task_id TEXT, profile TEXT, status TEXT, started_at INTEGER,
    ended_at INTEGER, outcome TEXT, summary TEXT, metadata TEXT, error TEXT,
    last_heartbeat_at INTEGER, max_runtime_seconds INTEGER
);
"""


def write_history(server, rows) -> Path:
    """История тиков в tmp-проекте: словари пишутся JSONL, строки — как есть (битые)."""
    path = server["root"] / ".pipeline" / "state" / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [row if isinstance(row, str) else json.dumps(row, ensure_ascii=False) for row in rows]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    snapshot.clear_cache()      # снимок кэшируется на 2.5 с: иначе тест увидит прежний
    return path


def ensure_card_columns(db: Path) -> None:
    """Колонки времени в тестовой борде: снимок читает их по факту наличия (D6)."""
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
        present = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
        for name, kind in (("started_at", "INTEGER"), ("last_heartbeat_at", "INTEGER"),
                           ("current_run_id", "TEXT"), ("max_runtime_seconds", "INTEGER")):
            if name not in present:
                con.execute(f"ALTER TABLE tasks ADD COLUMN {name} {kind}")
        con.commit()
    finally:
        con.close()


def add_step_card(db: Path, key: str, assignee: str, created: int, status: str = "ready",
                  card_id: str | None = None) -> str:
    """Карточка шага в тестовой борде. Заголовок намеренно общий: этап берётся из ключа."""
    ensure_card_columns(db)
    card_id = card_id or "t_" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:8]
    con = sqlite3.connect(db)
    try:
        con.execute("INSERT OR REPLACE INTO tasks (id, title, status, assignee, idempotency_key,"
                    " created_at, result, tenant) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (card_id, "карточка шага", status, assignee, key, int(created), "", "plan"))
        con.commit()
    finally:
        con.close()
    return card_id


def set_card_times(db: Path, suffix: str, created: int | None = None,
                   started: int | None = None, completed: int | None = None) -> None:
    """Метки времени карточки по хвосту ключа идемпотентности."""
    sets, args = [], []
    for column, value in (("created_at", created), ("started_at", started),
                          ("completed_at", completed)):
        if value is not None:
            sets.append(f"{column} = ?")
            args.append(int(value))
    if not sets:
        return
    con = sqlite3.connect(db)
    try:
        con.execute(f"UPDATE tasks SET {', '.join(sets)} WHERE idempotency_key LIKE ?",
                    (*args, f"%{suffix}"))
        con.commit()
    finally:
        con.close()


def set_heartbeat(db: Path, suffix: str, ts: int) -> None:
    con = sqlite3.connect(db)
    try:
        con.execute("UPDATE tasks SET last_heartbeat_at = ? WHERE idempotency_key LIKE ?",
                    (int(ts), f"%{suffix}"))
        con.commit()
    finally:
        con.close()


def add_runs(db: Path, card_id: str, runs: list[dict]) -> None:
    """Попытки карточки в `task_runs`: в тестовой схеме этой таблицы нет."""
    con = sqlite3.connect(db)
    try:
        con.executescript(RUNS_SCHEMA)
        for index, run in enumerate(runs, start=1):
            con.execute("INSERT INTO task_runs (id, task_id, profile, status, started_at,"
                        " ended_at, outcome, summary, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (run.get("id") or f"r_{card_id}_{index}", card_id,
                         run.get("profile") or "demo", run.get("status") or "done",
                         int(run["started_at"]), run.get("ended_at"), run.get("outcome"),
                         run.get("summary") or "", run.get("error") or ""))
        con.commit()
    finally:
        con.close()


def index_html() -> str:
    return (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")


def test_events_filter_by_plan_step_and_kind(server):
    """Лента: окно строк, счётчики, поля для фильтров и разметка фильтров (C1)."""
    now = int(time.time())
    write_history(server, [
        {"ts": now - 60, "at": "05.11.2026 12:47:00", "plan": "1", "step": "S1",
         "action": "create_step", "duration_s": 1.2, "detail": "карточка шага: t_40bbe197",
         "commit": ""},
        {"ts": now - 50, "plan": "1", "step": "S2", "action": "stop",
         "detail": "план 1: инцидент", "commit": ""},
        {"ts": now - 40, "plan": "2", "step": "S1", "action": "create_prompt",
         "detail": "постановка S1 заказана", "commit": ""},
        {"ts": now - 30, "plan": "2", "step": "S2", "action": "create_step",
         "detail": "шаг 2-S2", "commit": "abc1234"},
        {"ts": now - 20, "plan": "1", "step": "S3", "action": "create_step",
         "detail": "шаг 1-S3", "commit": ""},
        {"ts": now - 10, "plan": "2", "step": "S3", "action": "create_step",
         "detail": "шаг 2-S3", "commit": ""},
        "{битая строка",
    ])
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200
    events = data["events"]
    assert events["total"] == 6 and events["bad"] == 1
    assert events["limit"] == 200
    assert len(events["rows"]) == 6
    # Свежие сверху; поля, по которым фильтрует страница, заполнены у каждой строки.
    assert events["rows"][0]["ts"] == now - 10
    assert {row["plan"] for row in events["rows"]} == {"1", "2"}
    assert "stop" in {row["kind"] for row in events["rows"]}
    for row in events["rows"]:
        assert row["plan"] and row["step"] and row["kind"] and row["label"] and row["at"]
    assert events["rows"][0]["commit"] == ""

    html = index_html()
    for anchor in ("function filterEvents", 'id="events-plan"', 'id="events-step"',
                   'id="events-kind"', 'id="events-search"', 'id="events-count"',
                   'id="events-empty"', "показано", "renderEvents(data)"):
        assert anchor in html, anchor


def test_events_search_matches_reason(server):
    """Причина стопа ищется по `detail`, а строка подсвечена флагом `bad` (C2)."""
    now = int(time.time())
    write_history(server, [{"ts": now, "plan": "1", "step": "S1", "action": "stop",
                            "detail": "план 1: контракт шага не найден — инцидент",
                            "commit": ""}])
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200
    row = data["events"]["rows"][0]
    assert row["flag"] == "bad"
    assert "контракт шага не найден" in row["detail"]
    html = index_html()
    assert 'id="events-search"' in html
    # Поиск идёт по тексту действия, а не по заголовку карточки.
    assert "[row.detail, row.label, row.step]" in html


def test_events_empty_state_text(server):
    """Пустая история объясняется текстом, а не пустым экраном (C1)."""
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200
    events = data["events"]
    assert events["rows"] == [] and events["total"] == 0 and events["bad"] == 0
    assert events["note"] and "истории" in events["note"]
    html = index_html()
    assert 'id="events-empty"' in html
    assert "истории" in html


def test_step_times_closed_and_open(server):
    """Закрытый шаг: начало, окончание и длительность; открытый — от первой карточки (C3)."""
    now = int(time.time())
    t0 = now - 7200
    t1 = t0 + 3600
    add_step_card(server["db"], "planloop:1:S1:prompt", "prompter", t0, status="done")
    add_step_card(server["db"], "planloop:1:S1:step", "demo", t0 + 60, status="done")
    set_card_times(server["db"], "planloop:1:S1:step", completed=t1)
    add_step_card(server["db"], "planloop:1:S2:prompt", "prompter", now - 600,
                  status="running")

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    times = data["times"]
    assert times["live"] is False
    assert times["start"] == snapshot._fmt_ts(t0)
    assert times["end"] == snapshot._fmt_ts(t1)
    assert times["seconds"] == 3600
    assert times["duration"] and times["note"] == ""

    status, data = get(server["url"] + "/api/step?plan=1&id=S2")
    assert status == 200
    times = data["times"]
    assert times["live"] is True
    assert times["end"] == ""
    assert times["seconds"] >= 600
    # Попыток нет: «—», а не ноль, и это не «Invalid Date».
    assert times["attempt_seconds"] is None
    assert times["attempt"] == ""


def test_step_stage_breakdown_by_role(server):
    """Этапы по карточкам: роль из `assignee`, этап из ключа, сумма не больше шага (C4)."""
    now = int(time.time())
    base = now - 9000
    plan = [("prompt", "prompter", 0, 600), ("step", "demo", 600, 5400),
            ("review:1", "reviewer", 5400, 6000), ("fix:1", "demo", 6000, 6900)]
    for suffix, assignee, offset, finish in plan:
        key = f"planloop:1:S1:{suffix}"
        add_step_card(server["db"], key, assignee, base + offset, status="done")
        set_card_times(server["db"], key, created=base + offset,
                       started=base + offset + 10, completed=base + finish)
    # Второй шаг плана: в свод по шагу он попасть не должен.
    add_step_card(server["db"], "planloop:1:S2:prompt", "prompter", base + 7200, status="done")
    set_card_times(server["db"], "planloop:1:S2:prompt", created=base + 7200,
                   completed=base + 7300)

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    stages = {stage["title"]: stage for stage in data["stages"]}
    assert stages["Постановка"]["role_label"] == "постановщик"
    assert stages["Исполнение"]["role_label"] == "исполнитель"
    assert stages["Ревью 1"]["role_label"] == "ревьюер"
    assert stages["Правки 1"]["role_label"] == "исполнитель"
    for stage in data["stages"]:
        assert stage["seconds"] >= 0 and stage["start"]
    assert sum(stage["seconds"] for stage in data["stages"]) <= data["times"]["seconds"]

    roles = {row["label"]: row for row in data["step_roles"]}
    assert roles["постановщик"]["stages"] == 1
    assert roles["исполнитель"]["stages"] == 2
    assert roles["ревьюер"]["stages"] == 1
    assert sum(row["seconds"] for row in data["step_roles"]) == sum(
        stage["seconds"] for stage in data["stages"])
    # Ключи не перепутаны: свод по плану шире, чем свод по шагу.
    assert sum(row["stages"] for row in data["roles"]) > sum(
        row["stages"] for row in data["step_roles"])


def test_open_step_stage_live(server):
    """Идущий этап: длительность от начала попытки, heartbeat — признак живости (C4, C6)."""
    now = int(time.time())
    started = now - 900
    add_step_card(server["db"], "planloop:1:S1:step", "demo", started, status="running")
    set_card_times(server["db"], "planloop:1:S1:step", created=started, started=started)
    set_heartbeat(server["db"], "planloop:1:S1:step", now - 60)

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    stage = next(item for item in data["stages"] if item["stage"] == "step")
    assert stage["live"] is True
    assert stage["end_ts"] is None
    assert stage["seconds"] >= 900
    assert stage["start_ts"] == started
    assert stage["heartbeat_ts"] == now - 60
    assert stage["stale"] is False

    html = index_html()
    for anchor in ("tickTimes", "setInterval(tickTimes, 1000)", "data-live", "liveText"):
        assert anchor in html, anchor


def test_plan_role_totals(server):
    """Сумма по ролям за план равна сумме длительностей этапов всех шагов (C5)."""
    base = int(time.time()) - 20000
    plan = [("planloop:1:S1:prompt", "prompter", 0, 300),
            ("planloop:1:S1:step", "demo", 300, 1500),
            ("planloop:1:S1:review:1", "reviewer", 1500, 600),
            ("planloop:1:S2:prompt", "prompter", 2100, 200),
            ("planloop:1:S2:step", "demo", 2300, 1700),
            ("planloop:1:S2:review:1", "reviewer", 4000, 500)]
    for key, assignee, offset, length in plan:
        add_step_card(server["db"], key, assignee, base + offset, status="done")
        set_card_times(server["db"], key, created=base + offset, started=base + offset,
                       completed=base + offset + length)

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    roles = {row["label"]: row for row in data["roles"]}
    assert roles["постановщик"]["stages"] == 2
    assert roles["исполнитель"]["stages"] == 2
    assert roles["ревьюер"]["stages"] == 2
    for row in data["roles"]:
        assert row["seconds"] > 0 and row["duration"]

    total = 0
    for step in ("S1", "S2"):
        status, payload = get(server["url"] + f"/api/step?plan=1&id={step}")
        assert status == 200
        total += sum(stage["seconds"] for stage in payload["stages"])
    assert sum(row["seconds"] for row in data["roles"]) == total


def test_time_source_is_card_not_journal(server):
    """Время берётся из карточек, а не из даты журнала; нет карточек — «—» и пояснение (C3)."""
    plan_path = server["root"] / "docs" / "plans" / "1-demo.md"
    text = plan_path.read_text(encoding="utf-8")
    plan_path.write_text(text.replace("| — | S1 | — | — | открыт |",
                                      "| 01.01.2020 | S1 | 01.01.2020 | — | открыт |"),
                         encoding="utf-8")
    t0 = int(time.time()) - 3600
    add_step_card(server["db"], "planloop:1:S1:step", "demo", t0, status="done")
    set_card_times(server["db"], "planloop:1:S1:step", created=t0, completed=t0 + 1200)

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    times = data["times"]
    assert times["start"] == snapshot._fmt_ts(t0)
    assert times["seconds"] == 1200
    assert "01.01.2020" not in json.dumps(times, ensure_ascii=False)

    status, data = get(server["url"] + "/api/step?plan=1&id=S2")
    assert status == 200
    times = data["times"]
    assert times["start_ts"] is None and times["end_ts"] is None
    assert times["seconds"] is None and times["start"] == ""
    assert times["note"]


def test_runs_history_for_card(server):
    """История исполнения карточки: две попытки, исход, ожидание слота, вывод (C7)."""
    now = int(time.time())
    created = now - 5000
    key = "planloop:1:S1:step"
    card_id = add_step_card(server["db"], key, "demo", created, status="done")
    set_card_times(server["db"], key, created=created, started=now - 4000,
                   completed=now - 1000)
    t2, t3, t4, t5 = now - 4000, now - 3500, now - 3000, now - 2000
    add_runs(server["db"], card_id, [
        {"started_at": t2, "ended_at": t3, "outcome": "completed", "summary": "шаг сдан"},
        {"started_at": t4, "ended_at": t5, "outcome": "crashed", "error": "упал на импорте"},
    ])

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    card = next(item for item in data["cards"] if item["key"] == key)
    attempts = card["attempts"]
    assert [run["outcome"] for run in attempts] == ["completed", "crashed"]
    assert attempts[0]["label"] == "завершена"
    assert attempts[0]["seconds"] == t3 - t2
    assert attempts[0]["waited"] == t2 - created
    assert attempts[0]["bad"] is False and attempts[1]["bad"] is True
    assert "упал на импорте" in attempts[1]["output"]


def test_runs_history_marks_timeout_and_quota(server):
    """Лимит времени и квота провайдера: исход, подпись и вывод попытки (C7)."""
    now = int(time.time())
    created = now - 4000
    key = "planloop:1:S1:step"
    card_id = add_step_card(server["db"], key, "demo", created, status="done")
    set_card_times(server["db"], key, created=created, completed=now - 100)
    add_runs(server["db"], card_id, [
        {"started_at": now - 3000, "ended_at": now - 2000, "outcome": "timed_out",
         "summary": "лимит 2 ч исчерпан"},
        {"started_at": now - 1500, "ended_at": now - 500, "outcome": "rate_limited",
         "error": "429 Too Many Requests"},
    ])

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    attempts = next(item for item in data["cards"] if item["key"] == key)["attempts"]
    assert attempts[0]["bad"] is True and attempts[0]["label"] == "лимит времени"
    assert attempts[1]["bad"] is True and attempts[1]["rate_limited"] is True
    assert attempts[1]["label"] == "квота провайдера"
    assert "лимит 2 ч" in attempts[0]["output"]
    assert "429" in attempts[1]["output"]


# ───────────────────────── уведомления (план 3 S10) ─────────────────────────
# Всё на tmp-проектах и tmp-реестре фикстур: сеть и Telegram подменяются, всплывающее
# окно проверяется разметкой страницы — настоящий браузер тесту не нужен.

NOTIFY_DEFAULT = ["step_started", "step_closed", "changes_requested", "plan_stopped",
                  "card_crashed", "card_timed_out", "card_rate_limited"]
NOTIFY_ALL = NOTIFY_DEFAULT + ["tick_action", "plan_idle"]


def notify_registry(home: Path, entries: list[dict], global_enabled: bool = True) -> Path:
    """Реестр с глобальным выключателем: контейнер `notify` плюс записи проектов (§4.1)."""
    path = home / "projects.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"notify": {"enabled": global_enabled}, "projects": entries},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_notify_off_by_default(tmp_path: Path, hermes_stub: Path,
                               isolated_hermes_home: Path):
    """Свежий реестр: выключено у всех, девять видов, событий нет (D1, D2)."""
    root = install_project(tmp_path / "alpha", board="uiboard")
    with running(root) as (url, _httpd):
        status, data = get(url + "/api/notify")
        assert status == 200 and data["ok"] is True
        # Ключа `notify` нет — это «выключено», а не «включено по умолчанию».
        assert data["global"]["enabled"] is False
        assert [kind["id"] for kind in data["kinds"]] == NOTIFY_ALL
        assert data["projects"] and all(row["enabled"] is False for row in data["projects"])
        for row in data["projects"]:
            assert row["events"] == NOTIFY_DEFAULT
        snap_status, snap_data = get(url + "/api/snapshot?plan=1")
    assert snap_status == 200
    assert snap_data["notify"]["enabled"] is False
    assert snap_data["notify"]["global_enabled"] is False
    assert snap_data["notify"]["events"] == []
    html = index_html()
    for anchor in ('id="tab-btn-notify"', 'data-tab="notify"', 'id="tab-notify"',
                   "Notification.requestPermission", '"granted"',
                   "только когда вкладка"):
        assert anchor in html, anchor


def test_notify_settings_persist(tmp_path: Path, hermes_stub: Path,
                                 isolated_hermes_home: Path):
    """POST по проекту реестра пишется в файл и переживает перезапуск сервера (D1)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    write_registry(isolated_hermes_home,
                   [{"id": "alpha", "name": "Альфа", "root": str(alpha)},
                    {"id": "beta", "name": "Бета", "root": str(beta)}])
    with running(alpha) as (url, _httpd):
        status, data = post_to(url, "/api/notify",
                               {"project": "beta", "enabled": True,
                                "events": ["step_closed"]})
        # Тело без `project` и без `global` адресата не описывает: 400, а не молчаливая
        # запись проекту по умолчанию (находка ревью 3-S10).
        bad_status, bad = post_to(url, "/api/notify", {"enabled": True})
    assert status == 200 and data["ok"] is True
    assert bad_status == 400 and "project" in bad["error"]
    saved = json.loads((isolated_hermes_home / "projects.json").read_text(encoding="utf-8"))
    entries = {row["id"]: row for row in saved["projects"]}
    assert entries["beta"]["notify"]["enabled"] is True
    assert entries["beta"]["notify"]["events"] == ["step_closed"]
    # Проект по умолчанию правкой чужой записи не задет: ключа `notify` у него нет.
    assert "notify" not in entries["alpha"]
    # Файл читается заново при старте: настройка не живёт в памяти сервера.
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/notify")
    assert status == 200
    rows = {row["id"]: row for row in data["projects"]}
    assert rows["beta"]["enabled"] is True
    assert rows["beta"]["events"] == ["step_closed"]
    assert rows["alpha"]["enabled"] is False


def test_notify_settings_atomic_and_keeps_unknown_fields(tmp_path: Path, hermes_stub: Path,
                                                         isolated_hermes_home: Path):
    """Чужие ключи целы, битый реестр — отказ без записи и объяснение на экране (D2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    path = isolated_hermes_home / "projects.json"
    path.write_text(json.dumps({"panel": {"theme": "dark"},
                                "projects": [{"id": "beta", "name": "Бета",
                                              "root": str(beta), "custom": 42}]},
                               ensure_ascii=False), encoding="utf-8")
    with running(alpha) as (url, _httpd):
        status, data = post_to(url, "/api/notify", {"project": "beta", "enabled": True})
    assert status == 200 and data["ok"] is True
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["panel"] == {"theme": "dark"}
    assert saved["projects"][0]["custom"] == 42
    assert saved["projects"][0]["name"] == "Бета"
    assert saved["projects"][0]["notify"] == {"enabled": True, "events": NOTIFY_DEFAULT}

    # Одна опечатка в файле не должна стоить всех записей реестра.
    path.write_text('{"', encoding="utf-8")
    before = path.read_bytes()
    with running(alpha) as (url, _httpd):
        bad_status, bad = post_to(url, "/api/notify", {"project": "beta", "enabled": False})
        ok_status, listing = get(url + "/api/notify")
    assert bad_status == 400 and "реестр" in bad["error"]
    assert path.read_bytes() == before
    assert ok_status == 200
    assert listing["error"] and "реестр" in listing["error"]
    assert listing["global"]["enabled"] is False


def test_event_kinds_filter_by_project(tmp_path: Path, hermes_stub: Path,
                                       isolated_hermes_home: Path):
    """Галочки одного проекта не протекают в соседний: фильтр по видам (§4.2)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="uiboard")
    notify_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha),
         "notify": {"enabled": True, "events": ["step_closed"]}},
        {"id": "beta", "name": "Бета", "root": str(beta),
         "notify": {"enabled": True, "events": NOTIFY_ALL}},
    ])
    now = int(time.time())
    for root in (alpha, beta):
        write_history({"root": root}, [
            {"ts": now - 60, "plan": "1", "step": "S1", "action": "close_step",
             "detail": "шаг 1-S1 закрыт", "commit": "abc1234"},
            {"ts": now - 30, "plan": "1", "step": "S2", "action": "create_fix",
             "detail": "правки 1-S2", "commit": ""},
        ])
    with running(alpha) as (url, _httpd):
        a_status, a_data = get(url + "/api/snapshot?plan=1&project=alpha")
        b_status, b_data = get(url + "/api/snapshot?plan=1&project=beta")
    assert a_status == 200 and b_status == 200
    assert a_data["notify"]["enabled"] is True
    assert [event["kind"] for event in a_data["notify"]["events"]] == ["step_closed"]
    assert {event["kind"] for event in b_data["notify"]["events"]} == {
        "step_closed", "changes_requested"}


def test_event_dedup_window(tmp_path: Path, hermes_stub: Path,
                            isolated_hermes_home: Path):
    """Три одинаковые попытки — одно событие: ключ «проект+план+шаг+вид» (D4)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    notify_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha),
         "notify": {"enabled": True, "events": NOTIFY_ALL}}])
    now = int(time.time())
    card = add_step_card(hermes_stub, "planloop:1:S1:step", "demo", now - 600)
    add_runs(hermes_stub, card, [
        {"started_at": now - 500, "ended_at": now - 490, "outcome": "rate_limited"},
        {"started_at": now - 400, "ended_at": now - 390, "outcome": "rate_limited"},
        {"started_at": now - 300, "ended_at": now - 290, "outcome": "rate_limited"},
    ])
    snapshot.clear_cache()
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/snapshot?plan=1")
    assert status == 200
    events = [event for event in data["notify"]["events"]
              if event["kind"] == "card_rate_limited"]
    assert len(events) == 1
    assert events[0]["key"].endswith(":card_rate_limited")
    assert events[0]["card"] == card
    assert "квот" in events[0]["text"]


def test_notify_test_endpoint(tmp_path: Path, hermes_stub: Path,
                              isolated_hermes_home: Path):
    """Тестовая кнопка отвечает только браузеру: ни файла истории, ни Telegram (D9)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    history = alpha / ".pipeline" / "state" / ui_server.DELIVERY_FILE
    with running(alpha) as (url, _httpd):
        status, data = post_to(url, "/api/notify/test", {"project": "alpha"})
        list_status, listing = get(url + "/api/notify")
    assert status == 200 and data["ok"] is True and data["test"] is True
    assert data["notice"]["test"] is True
    assert "тест" in data["notice"]["text"].lower()
    assert data["project"]["id"] == "alpha"
    assert not history.exists()
    assert list_status == 200 and listing["deliveries"] == []


def test_notify_telegram_mirrors_feed(tmp_path: Path, hermes_stub: Path,
                                      isolated_hermes_home: Path, monkeypatch):
    """Одно событие — одно сообщение с префиксом; повтор и выключенный канал молчат (D8)."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    notify_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha),
         "notify": {"enabled": True, "events": ["step_closed"]}}])
    cfg = json.loads((alpha / "pipeline.json").read_text(encoding="utf-8"))
    cfg["notify"] = {**(cfg.get("notify") or {}), "enabled": True, "prefix": "[3-S1] "}
    (alpha / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    now = int(time.time())
    write_history({"root": alpha}, [
        {"ts": now - 60, "plan": "1", "step": "S1", "action": "close_step",
         "detail": "шаг 1-S1 закрыт", "commit": "abc1234"}])
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(ui_server.telegram, "send_message",
                        lambda token, chat, text, **__: calls.append((token, chat, text)))
    # Канал проекта живёт в `.env` его профиля; чужой токен в окружении панели не в счёт.
    monkeypatch.setattr(ui_server.proj, "profile_env", lambda root: {
        "STEP_PIPELINE_TELEGRAM_BOT_TOKEN": "token-тест",
        "STEP_PIPELINE_TELEGRAM_CHAT_ID": "42"})
    monkeypatch.setenv("STEP_PIPELINE_TELEGRAM_BOT_TOKEN", "чужой-бот")

    state = ui_server.State(alpha, project_id="alpha", name="Альфа")
    state.notify_primed = True      # кадр прошёл: доставка не первый (D7)
    feed = ui_server.notify_feed(state, "1")
    assert len(feed["events"]) == 1
    event = feed["events"][0]
    delivered = ui_server.notify_deliver(state, feed)
    assert len(delivered) == 1 and len(calls) == 1
    token, chat, text = calls[0]
    assert (token, chat) == ("token-тест", "42")
    assert text == "[3-S1] " + event["text"]

    # Тот же ключ повторно не отправляется: отметка живёт в состоянии сервера.
    assert ui_server.notify_deliver(state, ui_server.notify_feed(state, "1")) == []
    assert len(calls) == 1
    rows = (alpha / ".pipeline" / "state" / ui_server.DELIVERY_FILE).read_text(
        encoding="utf-8").splitlines()
    assert len(rows) == 1 and "шаг S1 закрыт" in rows[0]

    # Канал без токена в профиле проекта: событие есть, вызовов нет.
    monkeypatch.setattr(ui_server.proj, "profile_env", lambda root: {
        "STEP_PIPELINE_TELEGRAM_CHAT_ID": "42"})
    state.notified.clear()
    state.notified_project.clear()
    calls.clear()
    assert ui_server.notify_deliver(state, ui_server.notify_feed(state, "1")) == []
    assert calls == []


def test_first_frame_marks_history_and_second_frame_silent(
        tmp_path: Path, hermes_stub: Path, isolated_hermes_home: Path, monkeypatch):
    """Первый кадр потока «только помечает» историю: вторым кадром она не уходит в Telegram.

    Симптом 26.11.2026 (gapaudit): открыл проект в панели — в Telegram посыпались
    «шаг закрыт: APPROVE» о шагах, закрытых неделю назад, по одному в NOTIFY_GAP секунд.
    Отметки доставки живут в памяти, а первый кадр ставил только `notify_primed`, сами
    события не помечая, — второй кадр считал их новыми.
    """
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    notify_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha),
         "notify": {"enabled": True, "events": ["step_closed"]}}])
    cfg = json.loads((alpha / "pipeline.json").read_text(encoding="utf-8"))
    cfg["notify"] = {**(cfg.get("notify") or {}), "enabled": True}
    (alpha / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    now = int(time.time())
    write_history({"root": alpha}, [
        {"ts": now - 86400, "plan": "1", "step": "T9", "action": "close_step",
         "detail": "шаг 1-T9 закрыт", "commit": "aaa1111"}])
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(ui_server.telegram, "send_message",
                        lambda token, chat, text, **__: calls.append((token, chat, text)))
    monkeypatch.setattr(ui_server.proj, "profile_env", lambda root: {
        "STEP_PIPELINE_TELEGRAM_BOT_TOKEN": "token-тест",
        "STEP_PIPELINE_TELEGRAM_CHAT_ID": "42"})

    state = ui_server.State(alpha, project_id="alpha", name="Альфа")
    frame = json.dumps({"notify": ui_server.notify_feed(state, "1")}).encode("utf-8")
    ui_server.Handler._deliver_frame(None, state, frame)       # первый кадр: только пометка
    assert calls == [], "история ушла в Telegram первым кадром"

    ui_server.Handler._deliver_frame(None, state, frame)       # второй кадр: те же события
    assert calls == [], "история ушла в Telegram вторым кадром"

    # Новое событие после пометки доставляется как обычно — фикс не глушит канал.
    write_history({"root": alpha}, [
        {"ts": now - 86400, "plan": "1", "step": "T9", "action": "close_step",
         "detail": "шаг 1-T9 закрыт", "commit": "aaa1111"},
        {"ts": now - 30, "plan": "1", "step": "T8", "action": "close_step",
         "detail": "шаг 1-T8 закрыт", "commit": "bbb2222"}])
    fresh = json.dumps({"notify": ui_server.notify_feed(state, "1")}).encode("utf-8")
    ui_server.Handler._deliver_frame(None, state, fresh)
    assert len(calls) == 1 and "T8" in calls[0][2]


def test_plan_stop_notifies_once_per_stop_flag(
        tmp_path: Path, hermes_stub: Path, isolated_hermes_home: Path, monkeypatch):
    """Один стоп плана — одно сообщение, сколько бы строк `stop` ни было в журнале.

    Симптом 24–26.11.2026 (план 34 doorsystem — пять одинаковых «инцидент плана 34»,
    план 1 gapaudit — три «стоп плана 1: остановка владельца»). Текст события берётся из
    стоп-флага и потому одинаков, а ключ нёс шаг журнальной строки: пять строк `stop`
    с разными шагами давали пять разных ключей, и панель отправляла одно и то же
    сообщение по разу в `NOTIFY_GAP` секунд.
    """
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    notify_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha),
         "notify": {"enabled": True, "events": ["plan_stopped"]}}])
    cfg = json.loads((alpha / "pipeline.json").read_text(encoding="utf-8"))
    cfg["notify"] = {**(cfg.get("notify") or {}), "enabled": True}
    (alpha / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                        encoding="utf-8")
    now = int(time.time())
    write_history({"root": alpha}, [
        {"ts": now - 900, "plan": "1", "step": "S5", "action": "stop",
         "detail": "реестр находок S5 не читается", "commit": ""},
        {"ts": now - 600, "plan": "1", "step": "S6", "action": "stop",
         "detail": "реестр находок S6 не читается", "commit": ""},
        {"ts": now - 300, "plan": "1", "step": "S9", "action": "stop",
         "detail": "карточка шага t_618cb5e9 в статусе blocked", "commit": ""}])
    path = stop_file({"root": alpha})
    path.parent.mkdir(parents=True, exist_ok=True)
    stop = {"kind": "incident", "source": "gate",
            "reason": "карточка шага t_f16484ed в статусе blocked", "at": "26.11.2026 07:44:19"}
    path.write_text(json.dumps(stop, ensure_ascii=False), encoding="utf-8")
    snapshot.clear_cache()
    calls: list[tuple[str, str, str]] = []
    monkeypatch.setattr(ui_server.telegram, "send_message",
                        lambda token, chat, text, **__: calls.append((token, chat, text)))
    monkeypatch.setattr(ui_server.proj, "profile_env", lambda root: {
        "STEP_PIPELINE_TELEGRAM_BOT_TOKEN": "token-тест",
        "STEP_PIPELINE_TELEGRAM_CHAT_ID": "42"})

    state = ui_server.State(alpha, project_id="alpha", name="Альфа")
    state.notify_primed = True
    feed = ui_server.notify_feed(state, "1")
    stops = [event for event in feed["events"] if event["kind"] == "plan_stopped"]
    assert len(stops) == 1, [event["key"] for event in feed["events"]]
    assert stops[0]["text"] == "инцидент плана 1: карточка шага t_f16484ed в статусе blocked"
    assert len(ui_server.notify_deliver(state, feed)) == 1
    assert len(calls) == 1

    # Тот же стоп следующими кадрами молчит: ключ один, а не по ключу на строку журнала.
    for _ in range(3):
        assert ui_server.notify_deliver(state, ui_server.notify_feed(state, "1")) == []
    assert len(calls) == 1

    # Сняли стоп — события нет совсем (флаг авторитетен, журнальные строки его не заменяют).
    path.unlink()
    snapshot.clear_cache()
    feed = ui_server.notify_feed(state, "1")
    assert [event for event in feed["events"] if event["kind"] == "plan_stopped"] == []

    # Новый стоп после снятия — новое событие: метка эпохи в ключе сменилась.
    stop["at"] = "26.11.2026 09:10:05"
    path.write_text(json.dumps(stop, ensure_ascii=False), encoding="utf-8")
    snapshot.clear_cache()
    state.notified_project.clear()     # пауза троттлинга NOTIFY_GAP истекла
    feed = ui_server.notify_feed(state, "1")
    stops = [event for event in feed["events"] if event["kind"] == "plan_stopped"]
    assert len(stops) == 1 and "09:10:05" in stops[0]["key"]
    assert len(ui_server.notify_deliver(state, feed)) == 1
    assert len(calls) == 2


def test_pause_push_goes_once_per_chat(
        tmp_path: Path, hermes_stub: Path, isolated_hermes_home: Path, monkeypatch):
    """Три проекта с тремя ботами в одном чате — один пуш, а не три (0.44.2).

    Текст пуша общий (`pause_text`), поэтому «одинаковых сообщений» в чате должно быть
    одно, от кого бы оно ни пришло: адрес считается парой (чат, префикс), а не (токен, чат).
    """
    names = ("alpha", "beta", "gamma")
    roots = {name: install_project(tmp_path / name, board="uiboard") for name in names}
    channels_cfg = {"alpha": ("token-alpha", "42", ""), "beta": ("token-beta", "42", ""),
                    "gamma": ("token-gamma", "42", "")}

    def write_cfg(name: str) -> None:
        _token, chat, prefix = channels_cfg[name]
        cfg = json.loads((roots[name] / "pipeline.json").read_text(encoding="utf-8"))
        cfg["notify"] = {**(cfg.get("notify") or {}), "enabled": True, "chat": chat,
                         "prefix": prefix}
        (roots[name] / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=2),
                                                  encoding="utf-8")

    for name in names:
        write_cfg(name)
    notify_registry(isolated_hermes_home, [
        {"id": name, "name": name, "root": str(roots[name]),
         "notify": {"enabled": True, "events": ["plan_stopped"]}} for name in names])
    monkeypatch.setattr(ui_server.proj, "engine_env", lambda root: {
        "STEP_PIPELINE_TELEGRAM_BOT_TOKEN": channels_cfg[Path(root).name][0],
        "STEP_PIPELINE_TELEGRAM_CHAT_ID": channels_cfg[Path(root).name][1]})
    rows = [{"id": name, "name": name, "root": str(roots[name])} for name in names]

    channels = ui_server.pause_channels(rows)
    assert [channel["project"] for channel in channels] == ["alpha"]
    assert channels[0]["token"] == "token-alpha" and channels[0]["chat"] == "42"

    # Другой чат — свой пуш: это уже не одинаковые сообщения.
    channels_cfg["beta"] = ("token-beta", "77", "")
    snapshot.clear_cache()
    channels = ui_server.pause_channels(rows)
    assert [channel["project"] for channel in channels] == ["alpha", "beta"]

    # Другой префикс — другой текст, значит и своё сообщение.
    channels_cfg["beta"] = ("token-beta", "42", "[доска] ")
    write_cfg("beta")
    snapshot.clear_cache()
    channels = ui_server.pause_channels(rows)
    assert [channel["project"] for channel in channels] == ["alpha", "beta"]
    assert channels[1]["prefix"] == "[доска] "

    # Выключенный проект и неготовый канал пуш не получают.
    channels_cfg["gamma"] = ("", "42", "")
    channels = ui_server.pause_channels(rows)
    assert [channel["project"] for channel in channels] == ["alpha", "beta"]


def test_index_notify_screen_markup():
    """Экран «Уведомления»: выключатель, разрешение браузера, строки, тест и история (§4.4)."""
    html = index_html()
    for anchor in ('id="tab-btn-notify"', 'data-tab="notify"', 'id="tab-notify"',
                   'id="notify-master"', 'id="notify-permission"', 'id="notify-note"',
                   'id="notify-projects"', 'id="notify-test"', 'id="notify-events"',
                   'id="notify-history"', "Notification.requestPermission",
                   "Notification.permission", "data.notify", "/api/notify/test",
                   "X-Pipeline-Panel"):
        assert anchor in html, anchor
    # Виды внимания приходят с сервера: страница не держит свой список галочек.
    assert "kind.label" in html
    assert "/api/notify" in html
    # Всплытие гейтится состоянием сервера, а не чекбоксом notify-master: тот выставляется
    # только при открытии вкладки, и после F5 панель молчала (находка ревью 3-S10).
    assert "notifyGate.global && notifyGate.project" in html
    assert "applyNotifyGate" in html


# ── строки планов в «Обзоре»: статус, причина и действие (план 5 S2A) ──

def test_snapshot_plan_rows_carry_state_and_action(server):
    """Строка плана знает состояние: без метки cron — действие «включить джобу»."""
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    row = data["plans"][0]
    assert row["state"] == "running"
    assert row["state_label"] == "идёт"
    assert row["action"]["kind"] == "cron"
    (server["root"] / ".pipeline" / "cron.json").write_text(
        json.dumps({"driver": "demo", "name": "План: страж шага (конвейер)"},
                   ensure_ascii=False), encoding="utf-8")
    snapshot.clear_cache()
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    assert data["plans"][0]["action"]["kind"] == "none"


def test_stop_flag_status_comes_from_decision_not_file(server):
    """Стоп владельца — «остановлен»; инцидентный без причины — «идёт» с пометкой."""
    path = stop_file(server)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "owner", "source": "owner",
                                "reason": "ждём решения владельца"}, ensure_ascii=False),
                    encoding="utf-8")
    snapshot.clear_cache()
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    row = data["plans"][0]
    assert row["state"] == "stopped"
    assert row["action"]["kind"] == "resume"
    assert "--plan 1 --resume" in row["action"]["command"]
    assert data["stop"] is True and data["overview"]["stop"] is not None

    # Причина инцидента исчезла (шаг открыт, борда жива): файл есть, статус — «идёт».
    path.write_text(json.dumps({"kind": "incident", "source": "gate",
                                "reason": "нет постановки шага S1"}, ensure_ascii=False),
                    encoding="utf-8")
    snapshot.clear_cache()
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200
    row = data["plans"][0]
    assert row["state"] == "running"
    assert row["note"].startswith("стоп снят (было:")
    assert data["stop"] is False
    assert data["overview"]["stop"] is None


def test_index_plan_rows_markup():
    """Панель рисует строки планов из снимка; чипов и своей подписи статуса нет."""
    html = index_html()
    for anchor in ('class="plan-row', "plan-badge", "plan-reason", "plan-note",
                   "plan-action", "state_label"):
        assert anchor in html, anchor
    assert "plan-chip" not in html
    assert "${esc(p.closed)} закрыто ·" not in html
    # Контейнер планов — внутри секции «Обзор», до «Потока текущего шага».
    overview = html[html.index('id="overview"'):html.index('id="flow"')]
    assert 'id="plans"' in overview


def test_update_action_installs_plugin(server, monkeypatch):
    """Бейдж версии: действие update ставит релиз и не требует `.pipeline` в проекте.

    Плагин один на профиль, поэтому обновление не привязано к проекту панели — отказ
    «конвейер не установлен» здесь был бы неправдой.
    """
    calls = {}

    def fake_install(tag=""):
        calls["tag"] = tag
        return {"ok": True, "updated": True, "from": "0.1.0", "to": "0.2.0",
                "message": "плагин обновлён: v0.1.0 → v0.2.0", "backup": "backup",
                "restart": "перезапусти сессию Hermes"}

    monkeypatch.setattr(ui_server.update, "install", fake_install)
    monkeypatch.setattr(ui_server.update, "check", lambda **_: {
        "current": "0.2.0", "latest": "0.2.0", "update_available": False, "error": ""})

    status, data = post(server["url"], {"action": "update"},
                        headers={"X-Pipeline-Panel": "1"})
    assert status == 200
    assert data["updated"] is True and data["to"] == "0.2.0"
    assert data["message"] == "плагин обновлён: v0.1.0 → v0.2.0"
    assert calls["tag"] == ""
    assert server["state"].update_info["current"] == "0.2.0"


def test_update_action_rejects_foreign_origin(server):
    """Чужой сайт не обновляет плагин: 403 с причиной, тело дочитано (не RST)."""
    status, data = post(server["url"], {"action": "update"},
                        headers={"Origin": "http://evil.example"})
    assert status == 403 and data["ok"] is False
    assert "Origin" in data["error"]


def test_index_version_badge_offers_update():
    """Бейдж версии — единственный вход в обновление: без него кнопка «→ vY» мертва."""
    html = index_html()
    for anchor in ('id="ui-ver"', "dataset.latest", "data.update",
                   'action: "update"', "Поставить обновление плагина v"):
        assert anchor in html, anchor


# ─────────── прогресс шага (0.24.0): проценты этапов, находки, остаток ───────────
# Отчёт с явными классами находок: блокирующая считается отдельно от прочих (P6).
PROGRESS_REVIEW = """# Ревью: план 1, шаг S1

## ВЕРДИКТ: REQUEST_CHANGES

## Находки

- [блокирующая] `app/a.py:12` — нет проверки входа
- [значимая] `app/b.py:13` — нет теста на пустой список
- [стилистическая] `app/c.py:14` — имя переменной без смысла
"""


def progress_fixture(server) -> None:
    """Карточки шага S1: постановка закрыта, исполнение идёт, отчёт ревью с находками."""
    db, now = server["db"], int(time.time())
    add_step_card(db, "planloop:1:S1:prompt", "prompter", created=now - 400)
    add_step_card(db, "planloop:1:S1:step", "driver", created=now - 300, status="running")
    set_card_times(db, "S1:prompt", started=now - 400, completed=now - 100)
    set_card_times(db, "S1:step", started=now - 300)
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(PROGRESS_REVIEW,
                                                                encoding="utf-8")
    snapshot.clear_cache()


def test_snapshot_shows_step_progress_and_findings(server):
    """Снимок отдаёт процент шага, плитки этапов, счётчик находок и остаток времени."""
    progress_fixture(server)
    data = snapshot.snapshot(server["root"], plan="1")
    steps = {row["id"]: row for row in data["plan"]["steps"]}
    row = steps["S1"]["progress"]
    # 10% постановки целиком + половина веса исполнения (медианы нет) = 37.5 → 38%.
    assert row["percent"] == 38
    assert [tile["state"] for tile in row["tiles"]] == ["done", "run", "wait", "wait"]
    assert [tile["percent"] for tile in row["tiles"]] == [100, 50, 0, 0]
    assert row["findings"]["total"] == 3 and row["findings"]["blocking"] == 1
    assert row["tiles"][2]["findings"]["label"].startswith("REQUEST_CHANGES")
    assert row["eta"]["seconds"] is not None and row["eta"]["text"].startswith("~")
    # Поток и сводка плана тоже приходят из снимка: страница их не считает.
    assert data["plan"]["flow"]["step"] == "S1"
    assert [tile["title"] for tile in data["plan"]["flow"]["tiles"]] == [
        "Постановка", "Исполнение", "Ревью", "Журнал"]
    assert data["plan"]["progress"]["total"] == 2
    assert data["plan"]["progress"]["percent"] == int(round(row["percent"] / 2))
    assert data["plan"]["progress"]["weights"]


def test_step_screen_shows_progress_and_eta(server):
    """Экран «Шаг» показывает тот же прогресс: процент, находки и остаток с основой."""
    progress_fixture(server)
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200
    row = data["progress"]
    assert row["percent"] == 38
    assert [tile["title"] for tile in row["tiles"]] == [
        "Постановка", "Исполнение", "Ревью", "Журнал"]
    assert row["findings"]["total"] == 3 and row["findings"]["blocking"] == 1
    assert "веса" in row["weights_basis"]
    assert row["eta"]["seconds"] is not None and row["eta"]["basis"]


def test_step_progress_is_hundred_when_journal_closed(server):
    """Строка журнала со статусом ЗАКРЫТ делает шаг 100% без запуска движка (P4)."""
    plan_file = server["root"] / "docs" / "plans" / "1-demo.md"
    text = plan_file.read_text(encoding="utf-8")
    plan_file.write_text(text.replace("| — | S1 | — | — | открыт |",
                                      "| 05.11.2026 | S1 | `abc1234` | тесты | ЗАКРЫТ |"),
                         encoding="utf-8")
    snapshot.clear_cache()
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200 and data["progress"]["percent"] == 100


def test_snapshot_cache_rebuilds_after_review_appears(server):
    """Новый отчёт ревью поднимает отпечаток: иначе панель показывала бы прошлый круг."""
    snapshot.clear_cache()
    before = snapshot.snapshot(server["root"], plan="1")
    assert before["plan"]["steps"][0]["progress"]["findings"]["total"] is None
    (server["root"] / "docs" / "reviews" / "1-S1.md").write_text(PROGRESS_REVIEW,
                                                                encoding="utf-8")
    after = snapshot.snapshot(server["root"], plan="1")
    row = after["plan"]["steps"][0]["progress"]["findings"]
    assert row["total"] == 3 and row["blocking"] == 1


def test_closed_step_with_title_in_journal_is_hundred_percent(server):
    """В журнале номер шага идёт с заголовком — закрытие всё равно узнаётся (реальный формат)."""
    plan_file = server["root"] / "docs" / "plans" / "1-demo.md"
    plan_file.write_text(plan_file.read_text(encoding="utf-8").replace(
        "| — | S1 | — | — | открыт |",
        "| 05.11.2026 | S1 (Демо-шаг с заголовком) | `abc1234` | тесты | ЗАКРЫТ |"),
        encoding="utf-8")
    snapshot.clear_cache()
    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200 and data["progress"]["percent"] == 100


def test_index_has_progress_markup():
    """Разметка прогресса на месте: сводка потока, колонка «Прогресс», плитки шага."""
    html = index_html()
    for anchor in ('id="flow-summary"', 'id="step-progress"', 'id="step-flow"',
                   "<th>Прогресс</th>", "function tileHtml", "function progressCell",
                   "function findingsPill", "function etaText", "function segsHtml",
                   ".segs {", ".seg.done"):
        assert anchor in html, anchor
    # Плитки этапов больше не считаются на странице: их собирает снимок.
    assert "function stageOf" not in html


def test_save_config_sets_answer_timeout_and_keeps_channels(server):
    """Ожидание ответа на вопрос шага (0.33): правится из основных настроек панели.

    Ключ один (`notify.answer_timeout`), поэтому правка числа не должна стирать канал:
    `token_env`, `chat_env`, `prefix` и `enabled` остаются как были — иначе бот замолчал бы
    после первого же сохранения настроек.
    """
    root = server["root"]
    before = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))["notify"]
    status, data = post(server["url"], {"action": "save_config", "config": {
        "notify": {"answer_timeout": 3600}}})
    assert status == 200 and data["ok"], data
    cfg = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    assert cfg["notify"]["answer_timeout"] == 3600
    for key, value in before.items():
        assert cfg["notify"][key] == value, key


def test_save_config_rejects_negative_answer_timeout(server):
    """Отрицательное ожидание — отказ панели: «до вчера» вместо ответа бессмысленно."""
    status, data = post(server["url"], {"action": "save_config", "config": {
        "notify": {"answer_timeout": -60}}})
    assert status == 400 and not data["ok"]
    assert "answer_timeout" in data["error"]
    cfg = json.loads((server["root"] / "pipeline.json").read_text(encoding="utf-8"))
    assert "answer_timeout" not in (cfg.get("notify") or {})


def test_snapshot_carries_answer_timeout(server):
    """Снимок отдаёт ожидание в секундах: форма показывает минуты, считает движок."""
    status, data = get(server["url"] + "/api/snapshot")
    assert status == 200 and data["ok"], data
    assert data["answer_timeout"] == 3600         # умолчание движка, пока ключа нет
    post(server["url"], {"action": "save_config", "config": {"notify": {"answer_timeout": 3600}}})
    status, data = get(server["url"] + "/api/snapshot")
    assert data["answer_timeout"] == 3600


def test_answer_refused_when_tick_holds_the_lock(server, monkeypatch):
    """Неприменённый ответ — не «готово»: отказ движка виден владельцу словами движка.

    Живой случай 17.11.2026: движок писал «тик уже идёт … команда answer не применена»
    и выходил с кодом 0, панель показывала «готово», ответа в файле не было.
    """
    import subprocess

    def fake(project, name, *args, timeout=180, **kwargs):
        return subprocess.CompletedProcess(
            args=[name, *args], returncode=0,
            stdout="тик уже идёт (pid 42, с 10:00, run) — команда answer не применена",
            stderr="")

    monkeypatch.setattr(ui_server.proj, "run_engine", fake)
    root = server["root"]
    write_questions(root, ["| Q-1 | S1 | какой лимит карточек | A) две / B) три | A | открыт |  |"])
    status, data = post(server["url"], {"action": "answer", "plan": "1",
                                        "question": "Q-1", "value": "B"})
    # 400, а не 200: ответ не применён, и панель обязана это увидеть (было «готово»).
    assert status == 400
    assert data["ok"] is False
    assert "не применена" in data["error"]
    text = (root / "docs" / "reviews" / "plan-1-questions.md").read_text(encoding="utf-8")
    assert "| открыт |" in text


def round_history(server) -> list[dict]:
    """Две записи круга по шагу из снимка (13-S5, §4.6): правка кода и круг постановки.

    Шаг берётся из `overview.step`: вторая строка под числом «кругов правок» отвечает про
    текущий шаг, а не про любой. Минуты те же, что у фикстуры §4.6: 10 и 20.
    """
    _status, data = get(server["url"] + "/api/snapshot")
    step = str((data.get("overview") or {}).get("step") or "S1")
    return [
        {"ts": 1000.0, "plan": "1", "step": step, "action": "create_fix", "cause": "блокирующая"},
        {"ts": 1600.0, "plan": "1", "step": step, "action": "create_review"},
        {"ts": 1700.0, "plan": "1", "step": step, "action": "create_prompt_fix"},
        {"ts": 2900.0, "plan": "1", "step": step, "action": "create_prompt_review"},
    ]


def test_snapshot_carries_round_cause_of_step(server):
    """Снимок несёт причину и медиану кругов текущего шага: `overview.rounds_cause` (13-S5).

    Два круга — 10 и 20 минут, медиана 15; причины: блокирующая и постановка. На пустой
    истории — нули и `None`, а не пропавший ключ или исключение.
    """
    write_history(server, round_history(server))

    _status, data = get(server["url"] + "/api/snapshot")
    block = data["overview"]["rounds_cause"]
    assert block["rounds"] == 2
    assert block["causes"] == {"блокирующая": 1, "значимая": 0, "стилистическая": 0,
                               "постановка": 1, "неизвестно": 0}
    assert block["median_min"] == 15
    assert block["open"] == 0
    # История пустая (файла нет) — нули и `None`, а не отсутствие ключа или исключение.
    (server["root"] / ".pipeline" / "state" / "history.jsonl").unlink()
    snapshot.clear_cache()
    _status, empty = get(server["url"] + "/api/snapshot")
    blank = empty["overview"]["rounds_cause"]
    assert (blank["rounds"], blank["median_min"], blank["open"]) == (0, None, 0)


# ── тик по адресу слушается ведения (план 14, S2) ──


def set_driven(root: Path, value) -> None:
    """`driven_plans` проекта: ключ владельца, тест его только читает.

    Значение бывает строкой («1,2» — так его пишет мастер установки) и списком: обе формы
    движок читает по-своему, и панель обязана видеть ту же.
    """
    path = root / "pipeline.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg["driven_plans"] = value
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def drop_driven(root: Path) -> None:
    """Вернуть проект в состояние мастера: ключа `driven_plans` в файле нет."""
    path = root / "pipeline.json"
    cfg = json.loads(path.read_text(encoding="utf-8"))
    cfg.pop("driven_plans", None)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def tick_command(text: str) -> str:
    """Команда включения из текста отказа: всё после «включить: »."""
    return text.split("включить: ", 1)[1]


def tick_runs(calls: list) -> list:
    """Только запуски тика: снимок после действия зовёт другие подкоманды движка."""
    return [call for call in calls if call[1:3] == ("gate.py", "--run")]


def test_tick_refused_for_plan_outside_driven(server, monkeypatch):
    """Тик по плану вне ведения: 400 с причиной и командой, движок не запускается.

    Тот же текст гасит кнопку «Тик» в «Обзоре» и лежит подсказкой в строке плана — иначе
    панель обещала бы работу, которую адресный тик отказал бы делать (план 14, S1).
    """
    set_driven(server["root"], ["1"])
    # План 2 утверждаем: иначе строка плана доходит до «утвердить план», а не до «не ведётся».
    _write_approval(server["root"], add_plan(server["root"], "Второй", steps=1), plan_id="2")
    snapshot.clear_cache()
    calls = engine_counter(monkeypatch)

    status, data = post(server["url"], {"action": "tick", "plan": "2"})
    assert status == 400 and data["ok"] is False
    assert "не в driven_plans" in data["error"]
    assert calls == [], "отказ обязан быть решением панели, без запуска движка"
    # Команда включения: живой список ведения плюс запрошенный номер в конце.
    command = tick_command(data["error"])
    assert command.startswith("hermes pipeline config --set driven_plans '")
    assert json.loads(command.split("'")[1]) == ["1", "2"]

    # Строка плана несёт ту же команду, а «Обзор» гасит кнопку тем же текстом.
    plans = json.loads(run_gate(server["root"], "--plans", "--json").stdout)
    row = next(r for r in plans if str(r["id"]) == "2")
    assert row["action"]["kind"] == "drive"
    assert row["action"]["command"] == command
    _status, snap_data = get(server["url"] + "/api/snapshot?plan=2")
    overview = snap_data["overview"]
    assert overview["tick_available"] is False
    assert overview["tick_disabled_reason"] == data["error"]


def test_tick_on_driven_plan_runs_engine_once(server, monkeypatch):
    """Тик по ведомому плану: 200 и ровно один запуск `--run`; снимок считается отдельно."""
    set_driven(server["root"], ["1"])
    calls = engine_counter(monkeypatch)
    status, data = post(server["url"], {"action": "tick", "plan": "1"})
    assert status == 200 and data["ok"] is True
    assert len(tick_runs(calls)) == 1
    assert tick_runs(calls)[0][1:5] == ("gate.py", "--run", "--plan", "1")


def test_tick_unknown_plan_still_asks_engine(server, monkeypatch):
    """Опечатка в номере — не отказ панели: «план не найден» отвечает движок.

    Порядок проверок движка: неизвестный номер получает «план не найден», а не совет
    «включить в driven_plans» — панель повторяет его, а не подменяет своим отказом.
    """
    calls = engine_counter(monkeypatch)
    status, data = post(server["url"], {"action": "tick", "plan": "99"})
    assert status == 400 and data["ok"] is False
    assert len(tick_runs(calls)) == 1, "неизвестный номер проверяет движок, а не панель"
    text = f"{data.get('stdout') or ''}\n{data.get('stderr') or ''}"
    assert "не найден" in text
    assert "driven_plans" not in text


def test_tick_refusal_reads_string_driven_plans(server, monkeypatch):
    """`driven_plans` строкой («12»): движок итерирует её посимвольно — план 1 ведом.

    Композер считает так же (`config.load`), а не делит строку по запятым: с `split(",")`
    элементом был бы «12», и план 1 получил бы ложный отказ, которого движок не даёт.
    """
    set_driven(server["root"], "12")
    calls = engine_counter(monkeypatch)
    status, data = post(server["url"], {"action": "tick", "plan": "1"})
    assert status == 200 and data["ok"] is True
    assert len(tick_runs(calls)) == 1


def test_tick_respects_env_driven_plans(server, monkeypatch):
    """Ведение берётся из того окружения, что получит движок: `PIPELINE_PLANS` сильнее файла.

    Первая половина — переменная окружения панели (её видит и `config.load`), вторая — `.env`
    профиля драйвера (её видит только подпроцесс): снимок читает тот же источник
    (`proj.engine_env`), поэтому отказ и тик не расходятся.
    """
    set_driven(server["root"], [])

    monkeypatch.setenv("PIPELINE_PLANS", "1")
    status, data = post(server["url"], {"action": "tick", "plan": "1"})
    assert status == 200 and data["ok"] is True, data
    snapshot.clear_cache()

    monkeypatch.delenv("PIPELINE_PLANS", raising=False)
    monkeypatch.setattr(project, "profile_env", lambda root: {"PIPELINE_PLANS": "1"})
    status, data = post(server["url"], {"action": "tick", "plan": "1"})
    assert status == 200 and data["ok"] is True, data


def test_tick_without_driven_key_is_driven(server):
    """Ключа `driven_plans` нет (состояние мастера): ведение по умолчанию — `["*"]`."""
    drop_driven(server["root"])
    snapshot.clear_cache()
    status, data = post(server["url"], {"action": "tick", "plan": "1"})
    assert status == 200 and data["ok"] is True


def test_step_card_shows_metrics_text(server):
    """Карточка шага показывает строку метрики попыток (план 17, S1).

    Панель читает журнал сама (`state/metrics.jsonl`), движок в неё не импортируется:
    поэтому проверяется ровно то, что видит владелец — числа фаз и одна строка-сводка,
    а у карточки без строк журнала ключи на месте и пустые.
    """
    seed_tasks(server["db"], [
        {"id": "t_met001", "title": "шаг S1", "status": "done", "assignee": "driver",
         "idempotency_key": "planloop:1:S1:step", "completed_at": int(time.time())},
        {"id": "t_met002", "title": "шаг S2", "status": "running", "assignee": "driver",
         "idempotency_key": "planloop:1:S2:step"},
    ])
    state = server["root"] / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    rows = [{"ts": time.time(), "at": "24.11.2026 00:30:00", "plan": "1", "step": "S1",
             "card": "t_met001", "attempt": 1, "run_id": "11", "role": "driver",
             "model": "deepseek-v4.1-flash", "calls": 2, "in": 3000, "out": 300,
             "model_ms": 12500, "tools_ms": {"terminal": 308320, "patch": 4000},
             "tools_total_ms": 312320, "tool_timeouts": 1, "wall_ms": 75000,
             "killed_by": "none", "limit_s": 0, "source": "agent.log", "log": "agent.log"}]
    (state / "metrics.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8")

    status, data = get(server["url"] + "/api/step?plan=1&id=S1")
    assert status == 200 and data["ok"]
    card = data["cards"][0]
    assert card["metrics"]["model_ms"] == 12500
    assert card["metrics"]["tools_ms"] == {"terminal": 308320, "patch": 4000}
    assert "модель" in card["metrics_text"] and "terminal" in card["metrics_text"]
    assert "таймаутов 1" in card["metrics_text"]

    status, data = get(server["url"] + "/api/step?plan=1&id=S2")
    assert status == 200 and data["ok"]
    empty = data["cards"][0]
    assert empty["metrics"] == {} and empty["metrics_text"] == ""


# ─────────────── девять ключей поведения из формы (план 19, S8) ───────────────
#
# План 19 / S8: простой, который лечится одной цифрой, лечится из панели, а не правкой
# файла руками. Правила панели повторяют правила движка (движок не импортируется —
# инвариант `project.py`), поэтому у каждого ключа свой тест: сохранение, отказ с адресом
# ключа на битом значении и паритет с `engine/config.py`.

#: Четырнадцать имён полей формы — контракт разметки (на них смотрит проверка C8).
BEHAVIOR_FIELDS = (
    "max_fix_rounds", "max_fix_rounds_high", "max_stale_rebuilds", "max_actions",
    "risk_gate", "prompt_review", "watchdog_enabled", "git_push",
    "budget_step_calls", "budget_step_tokens", "budget_review_calls", "budget_review_tokens",
    "budget_prompt_calls", "budget_prompt_tokens",
)

#: Патч всех девяти ключей разом: круговой рейс и сохранность чужих ключей (C7).
ALL_NINE = {
    "max_fix_rounds": 3,
    "max_fix_rounds_high": 5,
    "max_stale_rebuilds": 1,
    "max_actions": 0,
    "risk_gate": "hold",
    "prompt_review": "always",
    "watchdog": {"enabled": False},
    "git": {"push": False},
    "budgets": {"step": {"max_calls": 12, "max_output_tokens": 9000},
                "review": {"max_calls": 4}},
}


def read_config(server) -> dict:
    """Текущий `pipeline.json` стенда разобранным — то, что панель записала на диск."""
    return json.loads(config_file(server).read_text(encoding="utf-8"))


def write_config(server, cfg: dict) -> Path:
    """Положить конфигу в стенд как есть: тесты готовят файл до правки формой."""
    path = config_file(server)
    path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


# C1. Четыре числовых ключа: целое ≥ 1 (круги правок) и ≥ 0 (пересборки, действия).

@pytest.mark.parametrize("key,value", [
    ("max_fix_rounds", 3),
    ("max_fix_rounds_high", 5),
    ("max_stale_rebuilds", 0),   # ноль законен: «пересборок нет»
    ("max_actions", 2),
])
def test_number_keys_accept_and_persist(server, key, value):
    """Каждое число пишется в файл числом, а не строкой (C1)."""
    status, data = post(server["url"], {"action": "save_config", "config": {key: value}})
    assert status == 200 and data["ok"], data
    cfg = read_config(server)
    assert cfg[key] == value and isinstance(cfg[key], int), (key, cfg.get(key))


@pytest.mark.parametrize("key", ["max_fix_rounds", "max_fix_rounds_high",
                                 "max_stale_rebuilds", "max_actions"])
def test_number_keys_reject_garbage(server, key):
    """Мусор отклоняется с адресом ключа, файл байт в байт не тронут (C1)."""
    path = config_file(server)
    before = path.read_bytes()
    for bad in ("", "два", "1.5", -1, True, None, [1], {"a": 1}, "  "):
        status, data = post(server["url"], {"action": "save_config", "config": {key: bad}})
        assert status == 400 and not data["ok"], (key, bad)
        assert data["error"].startswith(f"{key}:"), (bad, data["error"])
    assert path.read_bytes() == before, "отказ не пишет файл"


def test_number_keys_accept_digit_strings(server):
    """Строка из цифр — та же форма, что у движка: в файл идёт числом (C1)."""
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"max_fix_rounds": "3"}})
    assert status == 200 and data["ok"], data
    cfg = read_config(server)
    assert cfg["max_fix_rounds"] == 3 and isinstance(cfg["max_fix_rounds"], int)


# C2. Два режимных ключа: белый список движка, регистр и пробелы не значимы.

@pytest.mark.parametrize("key,value", [
    ("risk_gate", "spec"), ("risk_gate", "hold"),
    ("prompt_review", "auto"), ("prompt_review", "always"), ("prompt_review", "never"),
])
def test_mode_keys_accept_and_persist(server, key, value):
    """Пять законных режимов сохраняются как есть (C2)."""
    status, data = post(server["url"], {"action": "save_config", "config": {key: value}})
    assert status == 200 and data["ok"], data
    assert read_config(server)[key] == value


def test_mode_keys_normalize_case(server):
    """`" HOLD "` даёт `hold` в файле — как нормализует движок (C2)."""
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"risk_gate": " HOLD ",
                                                   "prompt_review": " Always "}})
    assert status == 200 and data["ok"], data
    cfg = read_config(server)
    assert cfg["risk_gate"] == "hold" and cfg["prompt_review"] == "always", cfg


@pytest.mark.parametrize("key,bad", [
    ("risk_gate", "strict"), ("risk_gate", "off"), ("risk_gate", ""),
    ("prompt_review", "on"), ("prompt_review", ""), ("prompt_review", True),
])
def test_mode_keys_reject_unknown(server, key, bad):
    """Неизвестный режим: адрес ключа и перечень допустимых в тексте (C2)."""
    status, data = post(server["url"], {"action": "save_config", "config": {key: bad}})
    assert status == 400 and not data["ok"], (key, bad)
    assert data["error"].startswith(f"{key}:"), data["error"]
    allowed = ("spec", "hold") if key == "risk_gate" else ("auto", "always", "never")
    for mode in allowed:
        assert mode in data["error"], (mode, data["error"])


# C3. `git.push`: строгий JSON-bool и слияние блока (строка "false" включила бы push).

def test_git_push_is_strict_bool(server):
    """Строка `"false"` и числа отклоняются; настоящие true/false пишутся (C3)."""
    path = config_file(server)
    before = path.read_bytes()
    for bad in ("false", "true", 1, 0, None, [], {"a": 1}):
        status, data = post(server["url"], {"action": "save_config",
                                            "config": {"git": {"push": bad}}})
        assert status == 400 and not data["ok"], bad
        assert data["error"].startswith("git.push"), (bad, data["error"])
    assert path.read_bytes() == before
    for good in (True, False):
        status, data = post(server["url"], {"action": "save_config",
                                            "config": {"git": {"push": good}}})
        assert status == 200 and data["ok"], (good, data)
        assert read_config(server)["git"]["push"] is good


def test_git_push_keeps_sibling_keys(server):
    """Правка `push` не стирает `commit` и незнакомый панели подключ блока (C3)."""
    cfg = read_config(server)
    cfg["git"] = {"commit": False, "push": False, "tag": True}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"git": {"push": True}}})
    assert status == 200 and data["ok"], data
    assert read_config(server)["git"] == {"commit": False, "push": True, "tag": True}


# C4. `watchdog.enabled`: три состояния — false, null (снять), отказ на всё прочее.

def test_watchdog_flag_writes_false_and_keeps_thresholds(server):
    """`false` выводит проект из-под сторожа, пороги блока остаются (C4)."""
    cfg = read_config(server)
    cfg["watchdog"] = {"heartbeat_fresh_minutes": 45, "crash_loop_runs": 4}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"watchdog": {"enabled": False}}})
    assert status == 200 and data["ok"], data
    after = read_config(server)["watchdog"]
    assert after["enabled"] is False
    assert after["heartbeat_fresh_minutes"] == 45 and after["crash_loop_runs"] == 4, after


def test_watchdog_flag_null_removes_key(server):
    """`null` снимает флаг; пустой блок исчезает целиком, чтобы не оставлять `{}` (C4)."""
    cfg = read_config(server)
    cfg["watchdog"] = {"enabled": False, "card_deadline_hours": 6}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"watchdog": {"enabled": None}}})
    assert status == 200 and data["ok"], data
    after = read_config(server)["watchdog"]
    assert "enabled" not in after and after["card_deadline_hours"] == 6, after
    # Второй случай: в блоке был только флаг — ключа `watchdog` в файле не остаётся.
    cfg = read_config(server)
    cfg["watchdog"] = {"enabled": False}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"watchdog": {"enabled": None}}})
    assert status == 200 and data["ok"], data
    assert "watchdog" not in read_config(server)


@pytest.mark.parametrize("bad", [True, "false", 1, [], {"a": 1}])
def test_watchdog_flag_rejects_true_and_strings(server, bad):
    """Явный `true` не пишется: движок ключа не знает и печатает WARNING (C4)."""
    path = config_file(server)
    before = path.read_bytes()
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"watchdog": {"enabled": bad}}})
    assert status == 400 and not data["ok"], bad
    assert data["error"].startswith("watchdog.enabled"), data["error"]
    assert path.read_bytes() == before


# C5. `budgets`: белые списки роли и поля, слияние и удаление опустевшей роли.

def test_budgets_accept_and_merge(server):
    """Правка `step` не стирает `review` и не тронутые поля той же роли (C5)."""
    cfg = read_config(server)
    cfg["budgets"] = {"step": {"max_calls": 5, "max_output_tokens": 100},
                      "review": {"max_calls": 9}}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"budgets": {"step": {"max_calls": 12}}}})
    assert status == 200 and data["ok"], data
    after = read_config(server)["budgets"]
    assert after["review"] == {"max_calls": 9}, after
    assert after["step"] == {"max_calls": 12, "max_output_tokens": 100}, after
    assert isinstance(after["step"]["max_calls"], int)


def test_budgets_reject_unknown_role(server):
    """Неизвестная роль: адрес `budgets.qa` и перечень допустимых (C5)."""
    path = config_file(server)
    before = path.read_bytes()
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"budgets": {"qa": {"max_calls": 3}}}})
    assert status == 400 and not data["ok"]
    assert data["error"].startswith("budgets.qa"), data["error"]
    for role in ("step", "review", "prompt"):
        assert role in data["error"], (role, data["error"])
    assert path.read_bytes() == before


def test_budgets_reject_unknown_field(server):
    """Неизвестное поле: полный путь `budgets.step.max_tokens` в ошибке (C5)."""
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"budgets": {"step": {"max_tokens": 3}}}})
    assert status == 400 and not data["ok"]
    assert data["error"].startswith("budgets.step.max_tokens"), data["error"]


@pytest.mark.parametrize("bad", [0, -1, True, "12", 1.5])
def test_budgets_reject_bad_values(server, bad):
    """Ноль, отрицательное, `bool`, строка и дробное отклоняются с полным путём (C5)."""
    path = config_file(server)
    before = path.read_bytes()
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"budgets": {"step": {"max_calls": bad}}}})
    assert status == 400 and not data["ok"], bad
    assert data["error"].startswith("budgets.step.max_calls"), (bad, data["error"])
    assert path.read_bytes() == before


def test_budgets_empty_role_is_removed(server):
    """Роль без единого поля из блока убирается — как хранит движок (C5)."""
    cfg = read_config(server)
    cfg["budgets"] = {"step": {"max_calls": 4}, "review": {"max_calls": 2}}
    write_config(server, cfg)
    status, data = post(server["url"], {"action": "save_config",
                                        "config": {"budgets": {"step": {}}}})
    assert status == 200 and data["ok"], data
    after = read_config(server)["budgets"]
    assert "step" not in after and after["review"] == {"max_calls": 2}, after


# C6. Панель и движок не расходятся в режимах и белых списках.

def test_new_key_rules_match_engine():
    """Четыре кортежа панели совпадают с движком и по значениям, и по порядку (C6)."""
    engine = (PLUGIN / "step_pipeline" / "engine" / "config.py").read_text(encoding="utf-8")
    pairs = (("RISK_GATE_MODES", ui_server.RISK_GATE_MODES),
             ("PROMPT_REVIEW_MODES", ui_server.PROMPT_REVIEW_MODES),
             ("BUDGET_ROLES", ui_server.BUDGET_ROLES),
             ("BUDGET_FIELDS", ui_server.BUDGET_FIELDS))
    for name, ui_value in pairs:
        found = re.search(rf"^{name} = \((.*?)\)$", engine, re.M)
        assert found, f"в движке нет {name} — панель разошлась с ним"
        assert ui_value == tuple(re.findall(r'"([^"]+)"', found.group(1))), name


# C7. Круговой рейс, версия файла и чужие ключи.

def test_nine_keys_roundtrip_matches_file(server):
    """Девять ключей из формы читаются `GET /api/config` в том же виде, что файл (C7)."""
    status, data = post(server["url"], {"action": "save_config", "config": dict(ALL_NINE)})
    assert status == 200 and data["ok"], data
    file_cfg = read_config(server)
    got_status, view = get(server["url"] + "/api/config")
    assert got_status == 200 and view["ok"]
    served = view["config"]
    for key in ("max_fix_rounds", "max_fix_rounds_high", "max_stale_rebuilds",
                "max_actions", "risk_gate", "prompt_review"):
        assert served[key] == file_cfg[key], key
        assert type(served[key]) is type(file_cfg[key]), key
    assert served["watchdog"] == file_cfg["watchdog"] == {"enabled": False}
    assert served["git"] == file_cfg["git"] and served["git"]["push"] is False
    assert served["budgets"] == file_cfg["budgets"] == ALL_NINE["budgets"]
    assert isinstance(served["max_fix_rounds"], int)


def test_new_keys_respect_base_sha256(server):
    """Чужая правка файла между проверкой и сохранением нового ключа — `stale` (C7)."""
    path = config_file(server)
    ok, preview = post(server["url"], {"action": "preview_config",
                                       "config": {"max_fix_rounds": 4}})
    assert ok == 200 and preview["ok"] and preview["base_sha256"], preview
    cfg = read_config(server)
    cfg["max_actions"] = 7
    write_config(server, cfg)
    changed = path.read_bytes()
    status, saved = post(server["url"], {"action": "save_config",
                                         "config": {"max_fix_rounds": 4},
                                         "base_sha256": preview["base_sha256"]})
    assert status == 400 and not saved["ok"] and saved["stale"] is True, saved
    assert "изменился" in saved["error"], saved["error"]
    assert path.read_bytes() == changed, "чужая правка не затёрта"


def test_unknown_keys_survive_new_key_saves(server):
    """Неизвестные панели ключи и подключи переживают запись всех девяти (C7)."""
    cfg = read_config(server)
    cfg["custom_x"] = {"a": 1}
    cfg["skills"] = {"trust_check": "warn"}
    cfg["git"] = {"commit": False, "push": False}
    cfg["watchdog"] = {"heartbeat_fresh_minutes": 45}
    cfg["budgets"] = {"review": {"max_calls": 7}}
    cfg["runtimes"]["extra"] = "9m"
    cfg["paths"]["extra"] = "docs/extra"
    write_config(server, cfg)
    # `budgets.review` в файле — чужой для этого патча: пишем только `budgets.step`,
    # роль `review` обязана пережить сохранение (C7).
    patch = dict(ALL_NINE)
    patch["budgets"] = {"step": {"max_calls": 12, "max_output_tokens": 9000}}
    status, data = post(server["url"], {"action": "save_config", "config": patch})
    assert status == 200 and data["ok"], data
    after = read_config(server)
    assert after["custom_x"] == {"a": 1}
    assert after["skills"] == {"trust_check": "warn"}
    assert after["profiles"] == cfg["profiles"]
    assert after["git"] == {"commit": False, "push": False}, after["git"]
    assert after["watchdog"] == {"heartbeat_fresh_minutes": 45, "enabled": False}
    assert after["budgets"] == {"step": {"max_calls": 12, "max_output_tokens": 9000},
                                "review": {"max_calls": 7}}, after["budgets"]
    assert after["runtimes"]["extra"] == "9m" and after["paths"]["extra"] == "docs/extra"


# C8. Форма: четырнадцать полей, снимок показанного, только изменённое.

def test_index_has_behavior_fields():
    """Поля девяти ключей, снимок `configLoaded` и правило загрузки флажков (C8)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    for name in BEHAVIOR_FIELDS:
        assert f'name="{name}"' in html, name
    body = html[html.index("function configPatch"):]
    body = body[:body.index("function configAction")]
    for anchor in ("configLoaded", "watchdog_enabled", "git_push", "budgets"):
        assert anchor in body, f"в configPatch нет {anchor}"
    # Загрузка `git_push`: сравнение с `false`, а не приведение истинности — иначе
    # проект без блока `git` показывал бы «не пушить» при работающем push.
    loader = html[html.index("function loadConfigForm"):]
    line = next(ln for ln in loader.splitlines() if "git_push.checked" in ln)
    assert "!== false" in line and "Boolean(" not in line, line
    behavior = "\n".join(ln for ln in html.splitlines()
                         if any(f'name="{name}"' in ln for name in BEHAVIOR_FIELDS))
    assert 'type="number"' not in behavior, "мусор обязан доходить до сервера"


# C9. Записки о последствиях: выключающая правка объясняется в предпросмотре.

@pytest.mark.parametrize("patch,needle", [
    ({"max_actions": 0}, "починки смотрителя выключены"),
    ({"max_stale_rebuilds": 0}, "автоматических пересборок постановки нет"),
    ({"prompt_review": "never"}, "ревью постановки не выполняется"),
    ({"watchdog": {"enabled": False}}, "сторож пропускает проект"),
    ({"git": {"push": False}}, "коммиты шага не пушатся"),
])
def test_preview_notes_explain_switches(server, patch, needle):
    """Пять выключателей дают строку в `notes` предпросмотра (C9)."""
    status, data = post(server["url"], {"action": "preview_config", "config": patch})
    assert status == 200 and data["ok"], data
    assert any(needle in note for note in data["notes"]), (patch, data["notes"])


# ── нагрузка конвейера: тик, вызовы движка, процессы cron (план 19 S11) ──

def _load_tick_line(ts: int, at: str, duration: float, action: str = "create_step") -> str:
    """Строка `history.jsonl` в формате стража: объект JSON с числовым `ts` и `duration_s`."""
    return json.dumps({"ts": ts, "at": at, "plan": "1", "step": "S1", "action": action,
                       "duration_s": duration}, ensure_ascii=False)


def _load_jobs(root: Path, jobs: list) -> Path:
    """`cron/jobs.json` профиля: панель читает его только чтением."""
    path = root / "profiles" / "demo" / "cron" / "jobs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"jobs": jobs}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _load_job(root: Path, **extra) -> dict:
    """Джоба профиля в форме живого `jobs.json`; `extra` перекрывает поля."""
    base = {"id": "job", "name": "джоба", "script": "gate.py", "no_agent": True,
            "schedule": {"kind": "cron"}, "enabled": True, "workdir": str(root)}
    base.update(extra)
    return base


def test_snapshot_load_block_has_three_numbers(server):
    """`GET /api/snapshot` несёт `load` с тремя числами нагрузки и тремя плитками (5.1)."""
    status, data = get(server["url"] + "/api/snapshot?plan=1")
    assert status == 200 and data["ok"]
    load = data["load"]
    assert isinstance(load, dict)
    for key in ("tick_ms", "engine_calls", "cron_per_day"):
        assert isinstance(load[key], int) and load[key] >= 0, (key, load[key])
    assert len(load["tiles"]) == 3
    for tile in load["tiles"]:
        assert tile["label"] and str(tile["value"]), tile


def test_snapshot_load_engine_calls_equal_build_calls(server):
    """Абсолютное чтение `project.calls()` после сборки равно числу вызовов в снимке (5.2)."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    data = snapshot.snapshot(server["root"], plan="1", max_age=0)
    absolute = project.calls()
    assert data["load"]["engine_calls"] == absolute
    assert absolute >= 1, absolute


def test_snapshot_load_empty_history_is_zero(server):
    """Пустая история тиков даёт нули и объяснение в `note`, а не падение снимка (5.4)."""
    history = server["root"] / ".pipeline" / "state" / "history.jsonl"
    history.unlink(missing_ok=True)
    snapshot.clear_cache()
    load = snapshot.snapshot(server["root"], plan="1", max_age=0)["load"]
    assert load["tick_ms"] == 0 and load["tick_at"] == ""
    assert load["note"]
    assert load["tiles"][0]["value"] == "нет истории"


def test_snapshot_load_reads_last_tick(server):
    """Время тика — `duration_s` последней валидной строки `history.jsonl` (5.4)."""
    history = server["root"] / ".pipeline" / "state" / "history.jsonl"
    history.parent.mkdir(parents=True, exist_ok=True)
    history.write_text(_load_tick_line(1765400000, "11.12.2026 20:00:00", 6.373) + "\n"
                       + _load_tick_line(1765400100, "11.12.2026 20:01:40", 1.5,
                                         "create_review") + "\n", encoding="utf-8")
    snapshot.clear_cache()
    load = snapshot.snapshot(server["root"], plan="1", max_age=0)["load"]
    assert load["tick_ms"] == 1500
    assert load["tick_at"] == "11.12.2026 20:01:40"


def test_snapshot_load_cron_per_day_from_profile(server, tmp_path, monkeypatch):
    """Свои включённые джобы дают 145 в сутки; чужая и выключенная не в счёте (5.3)."""
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(project, "profile_dir", lambda name: profiles / name)
    root = server["root"]
    _load_jobs(tmp_path, [
        _load_job(root, id="j1", name="страж", schedule_display="*/10 * * * *"),
        _load_job(root, id="j2", name="аудит", schedule_display="0 5 * * *"),
        _load_job(tmp_path / "elsewhere", id="j3", name="чужая",
                  schedule_display="* * * * *"),
        _load_job(root, id="j4", name="снятая", schedule_display="*/15 * * * *",
                  enabled=False),
    ])
    snapshot.clear_cache()
    load = snapshot.snapshot(root, plan="1", max_age=0)["load"]
    assert load["cron_per_day"] == 145
    assert load["cron_jobs"] == 2


def test_snapshot_load_long_poll_counts_window(server, tmp_path, monkeypatch):
    """Джоба команд считается окном S9: 600 с → 144 в сутки, умолчание 1500 → 58 (5.3, Д2)."""
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(project, "profile_dir", lambda name: profiles / name)
    root = server["root"]
    _load_jobs(tmp_path, [
        _load_job(root, id="cmd", name="бот команды", script="pipeline_commands.py",
                  schedule_display="* * * * *")])
    env = profiles / "demo" / ".env"
    env.write_text("PIPELINE_COMMANDS_WINDOW=600\n", encoding="utf-8")
    snapshot.clear_cache()
    first = snapshot.snapshot(root, plan="1", max_age=0)["load"]
    assert first["cron_per_day"] == 144
    assert first["cron_jobs"] == 1
    env.write_text("# окно не задано: умолчание 1500\n", encoding="utf-8")
    snapshot.clear_cache()
    second = snapshot.snapshot(root, plan="1", max_age=0)["load"]
    assert second["cron_per_day"] == 58
    assert second["cron_jobs"] == 1


def test_load_page_has_section_and_render():
    """«Обзор» содержит секцию «Нагрузка» и её отрисовку из снимка (5.5)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="load-grid"' in html
    assert "function renderLoad" in html
    body = html[html.index("function render(data)"):]
    assert "renderLoad(data)" in body


def test_snapshot_health_block_reads_vitrine(server):
    """Блок «Здоровье» — из health.json, файла нет — «нет данных» (24-S5, P1).

    Два запроса в одном тесте: отпечаток снимка включает `stat` файлов состояния,
    поэтому удаление файла пересобирает снимок, а не отдаёт кэш.
    """
    root = server["root"]
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    payload = {
        "collected_at": "13.12.2026 13:00:00",
        "collected_ts": int(time.time()) - 120,
        "keeper": {"last_scan_at": "13.12.2026 12:50:00", "silent_minutes": 10,
                   "symptoms_last_run": 3, "note": "отметка обхода есть"},
        "notify": {"journal": True, "last_ok_at": "13.12.2026 12:59:00", "code": "",
                   "unreachable_since": None, "sent_24h": 1, "failed_24h": 0,
                   "note": "доставка: жива"},
        "tick": {"at": "13.12.2026 12:59:30", "age_minutes": 0, "plan": "24",
                 "step": "S5", "action": "create_step", "ok": True},
        "stops": [{"plan": "1", "code": "owner", "age_minutes": 45}],
    }
    path = state / "health.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    status, data = get(server["url"] + "/api/snapshot")

    assert status == 200
    health = data["health"]
    assert health["available"] is True
    assert [tile["label"] for tile in health["tiles"]] == [
        "Тик", "Самый старый стоп", "Доставка", "Смотритель"]
    assert "0 мин назад" in health["tiles"][0]["value"]
    assert "45 мин" in health["tiles"][1]["value"]
    assert health["tiles"][2]["value"] == "жива"
    assert "10 мин назад" in health["tiles"][3]["value"]
    assert "данные витрины" in health["note"]

    path.unlink()
    status, data = get(server["url"] + "/api/snapshot")

    assert status == 200
    assert data["health"]["available"] is False
    assert data["health"]["tiles"] == []
    assert "нет данных" in data["health"]["note"]


def test_health_page_has_section_and_render():
    """«Обзор» содержит секцию «Здоровье» и её отрисовку из снимка (24-S5)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="health-grid"' in html
    assert "function renderHealth" in html
    body = html[html.index("function render(data)"):]
    assert "renderHealth(data)" in body


def _js_body(html: str, head: str, tail: str = "\nfunction ") -> str:
    """Тело JS-функции: от объявления до следующего `function ` (или до `\n};`)."""
    start = html.index(head)
    end = html.find(tail, start + len(head))
    return html[start:end if end != -1 else len(html)]


def test_index_jobs_markup_and_async_actions():
    """Статика панели для фоновых заданий (план 25 S3, C8/C9/Д12)."""
    html = (PLUGIN / "step_pipeline" / "ui" / "index.html").read_text(encoding="utf-8")
    assert 'id="jobs-panel"' in html
    assert html.count('id="jobs"') == 1
    assert html.count('id="jobs-rows"') == 1
    assert html.count("function renderJobs") == 1
    assert 'const LONG_ACTIONS = ["tick", "dispatcher", "update"];' in html
    assert "function actAsync(" in html
    async_body = _js_body(html, "function actAsync(")
    assert "async: true" in async_body
    assert "setBusy(true)" not in async_body
    render_body = html[html.index("function render(data)"):]
    render_body = render_body[:render_body.index("\n}\n")]
    assert "renderJobs(data)" in render_body
    jobs_body = _js_body(html, "function renderJobs(data)")
    assert 'paintSection("jobs-rows"' in jobs_body
    for anchor in ("data.jobs", "progress", ".slice(-20)", "job-log"):
        assert anchor in jobs_body, anchor
    for head, tail in (("function runSetupStep(", "\n// D7:"),
                       ("async function dispAction(", "\ndocument.addEventListener"),
                       ('$("ui-ver").onclick', "\n$(\"add-project\")")):
        body = _js_body(html, head, tail)
        assert ("actAsync" in body) or ("async: true" in body), head
    # Короткие действия по-прежнему гасят кнопки общим panelBusy/setBusy.
    assert "function setBusy(" in html
    assert "panelBusy" in html


@pytest.mark.slow
def test_async_job_progress_arrives_in_events_frame(server, monkeypatch):
    """Кадр прогресса задания приходит из кэша снимка; кадр done — после сброса кэша.

    Пока задание идёт при неизменных источниках и живом кэше, кадр прогресса не
    добавляет запусков движка (`build_calls` не растёт); после завершения задания
    его `finally` сбрасывает кэш, и кадр `done` собирает снимок заново.
    """
    monkeypatch.setattr(ui_server, "EVENTS_MAX_SECONDS", 600.0)
    release = threading.Event()
    build_calls: list = []
    original = project.run_engine

    def wrapped(root, name, *args, **kwargs):
        if any(arg in ("--run", "--stop", "--resume") for arg in args):
            release.wait(30.0)
            return subprocess.CompletedProcess([name, *args], 0, "тик выполнен", "")
        build_calls.append((root, name, *args))
        return original(root, name, *args, **kwargs)

    monkeypatch.setattr(project, "run_engine", wrapped)
    event = open_events(server["url"] + "/api/events?plan=1")
    try:
        assert wait_frames(event, 1), f"первый кадр не пришёл: {event['errors']}"
        mark = len(build_calls)
        status, data = post(server["url"],
                            {"action": "tick", "plan": "1", "async": True})
        assert status == 202, f"код {status}, тело: {data}"
        job_id = data["job_id"]

        def is_running(frame: dict) -> bool:
            return any(j.get("id") == job_id and j.get("status") == "running"
                       for j in frame.get("jobs") or [])

        pushed = wait_event_frame(event, is_running)
        assert pushed is not None, f"кадр running не пришёл: {event['errors']}"
        assert len(build_calls) == mark, "кадр прогресса запустил движок"
        release.set()

        def is_done(frame: dict) -> bool:
            return any(j.get("id") == job_id and j.get("status") == "done"
                       for j in frame.get("jobs") or [])

        finished = wait_event_frame(event, is_done)
        assert finished is not None, f"кадр done не пришёл: {event['errors']}"
    finally:
        release.set()
        close_events(event)
