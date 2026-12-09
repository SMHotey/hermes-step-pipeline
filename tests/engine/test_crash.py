# -*- coding: utf-8 -*-
"""Сбой тика не умирает молча: инцидентный стоп с причиной вместо трейсбека.

Неисправная база борды и битый файл состояния превращаются в `GateError`:
тик (`--run`) пишет стоп kind=incident и уведомляет владельцу, панель
(`--status --json`) получает `ok: false` с причиной, в stderr нет трейсбека.

Второй слой файла — инфраструктурный сбой карточки (план 19, S4): текст вида
`Gateway starting` / `managed worker lost` — это перезапуск шлюза, а не провал работы.
Тик возвращает ту же карточку в очередь, уведомляет владельца и не пишет стоп-флаг;
содержательный провал и второй такой сбой по той же карточке стопят конвейер, как раньше.
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import stub_hermes

KIT = Path(__file__).resolve().parents[2]


def run_gate(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Запустить `gate.py` проекта-приёмника как отдельный процесс."""
    return subprocess.run([sys.executable, str(root / ".pipeline" / "gate.py"), *args],
                          cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env={**os.environ, **(env or {})}, timeout=120)


def break_board() -> Path:
    """Положить в путь борды мусорные байты: sqlite на таком файле не читается."""
    db = Path(os.environ["PIPELINE_KANBAN_DB"])
    db.parent.mkdir(parents=True, exist_ok=True)
    db.write_bytes(b"\x00\x01 not a sqlite database \xff" * 64)
    return db


def stop_payload(root: Path) -> dict | None:
    """Стоп-флаг плана 1 или None, если его нет."""
    path = root / ".pipeline" / "state" / "plan_1_stop.json"
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def state_file(root: Path) -> Path:
    return root / ".pipeline" / "state" / "plan_1_state.json"


def board_cards(db: Path) -> list[dict]:
    """Карточки борды-заглушки; базы или таблицы нет — карточек нет."""
    if not db.is_file():
        return []
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT id, title, status FROM tasks ORDER BY created_at").fetchall()
    except sqlite3.OperationalError:      # файл есть, таблицы ещё нет
        return []
    finally:
        con.close()
    return [{"id": r[0], "title": r[1], "status": r[2]} for r in rows]


def test_broken_board_leaves_incident_stop_and_notifies(project: Path, hermes_stub: Path) -> None:
    break_board()
    res = run_gate(project, "--run")
    assert res.returncode == 1, res.stderr
    assert res.stdout.strip() == ""
    payload = stop_payload(project)
    assert payload is not None, res.stderr
    assert payload["kind"] == "incident"
    assert payload["source"] == "gate"
    assert "борда недоступна" in payload["reason"]
    notices = [line for line in res.stderr.splitlines() if "[notify]" in line]
    assert len(notices) == 1, res.stderr
    # Тревога многострочная (заголовок, «что случилось», «что делать»): причина — в теле.
    assert notices[0].startswith("[notify] ВНИМАНИЕ!!!"), notices[0]
    assert "борда недоступна" in res.stderr

    again = run_gate(project, "--run")
    assert again.returncode == 1
    kept = stop_payload(project)
    assert kept is not None and kept["reason"] == payload["reason"]
    assert "[notify]" not in again.stderr

    # Стоп владельца инцидент не затирает: его снимает только владелец, а причина
    # сбоя остаётся видимой (stderr для панели и уведомление).
    stop_file = project / ".pipeline" / "state" / "plan_1_stop.json"
    stop_file.parent.mkdir(parents=True, exist_ok=True)
    stop_file.write_text(json.dumps({"reason": "остановка владельца", "source": "owner",
                                     "kind": "owner"}, ensure_ascii=False), encoding="utf-8")
    res = run_gate(project, "--run")
    assert res.returncode == 1
    owner = stop_payload(project)
    assert owner is not None and owner["kind"] == "owner", res.stderr
    assert owner["reason"] == "остановка владельца"
    notices = [line for line in res.stderr.splitlines() if "[notify]" in line]
    assert len(notices) == 1, res.stderr
    assert "борда недоступна" in res.stderr
    assert "ошибка: борда недоступна" in res.stderr

    # Сбой чтения/записи стоп-флага не отменяет уведомление.
    stop_file.unlink()
    stop_file.mkdir()
    broken = run_gate(project, "--run")
    assert broken.returncode == 1
    assert "Traceback (most recent call last)" not in broken.stderr
    broken_notices = [line for line in broken.stderr.splitlines() if "[notify]" in line]
    assert len(broken_notices) == 1, broken.stderr
    assert "файл стоп-флага не читается" in broken.stderr
    assert "ошибка: файл стоп-флага не читается" in broken.stderr
    assert "стоп-флаг не записывается" in broken.stderr


def test_broken_board_prints_no_traceback(project: Path, hermes_stub: Path) -> None:
    break_board()
    res = run_gate(project, "--run")
    assert res.returncode == 1
    assert "Traceback (most recent call last)" not in res.stderr
    assert "ошибка: борда недоступна" in res.stderr
    assert "file is not a database" in res.stderr      # причина не потеряна
    frames = [line for line in res.stderr.splitlines() if line.startswith('  File "')]
    assert frames == [], res.stderr
    assert res.stdout.strip() == ""


def test_run_json_reports_ok_false(project: Path, hermes_stub: Path) -> None:
    break_board()
    res = run_gate(project, "--run", "--json")
    assert res.returncode == 1
    data = json.loads(res.stdout)
    assert data["ok"] is False
    assert "борда недоступна" in data["error"]
    assert data["applied"] is False
    assert data["decision"]["action"] == "incident"
    payload = stop_payload(project)
    assert payload is not None and payload["kind"] == "incident"


def test_status_json_and_panel_show_reason(project: Path, hermes_stub: Path) -> None:
    break_board()
    res = run_gate(project, "--status", "--json", "--plan", "1")
    assert res.returncode == 1
    data = json.loads(res.stdout)
    assert data["ok"] is False
    assert "борда недоступна" in data["error"]
    # чтение не меняет состояние: ни стопа, ни уведомления
    assert stop_payload(project) is None
    assert "[notify]" not in res.stderr

    sys.path.insert(0, str(KIT))
    from step_pipeline import snapshot as snap

    data_out = snap.snapshot(project)
    errors = data_out.get("errors") or []
    assert any("борда недоступна" in str(e) for e in errors), errors
    assert "Traceback" not in " ".join(str(e) for e in errors)
    assert len(str(errors[0])) < 300


def test_broken_state_file_is_incident_not_traceback(project: Path, hermes_stub: Path) -> None:
    # Борда читается, но пуста: колонки те же, что в запросе `read_cards`, карточек нет.
    con = sqlite3.connect(hermes_stub)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, title TEXT,"
                    " status TEXT, assignee TEXT, idempotency_key TEXT, completed_at INTEGER,"
                    " result TEXT, last_failure_error TEXT, created_at INTEGER)")
        con.commit()
    finally:
        con.close()
    assert board_cards(hermes_stub) == []          # до прогона карточек нет
    state_file(project).parent.mkdir(parents=True, exist_ok=True)
    state_file(project).write_text('{"hold_steps": ["S1"]', encoding="utf-8")
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 1, res.stderr
    assert "Traceback (most recent call last)" not in res.stderr
    payload = stop_payload(project)
    assert payload is not None, res.stderr
    assert payload["kind"] == "incident"
    assert "файл состояния не читается" in payload["reason"]
    # ручной допуск владельца не обойдён: действие не состоялось
    assert board_cards(hermes_stub) == []


# ─────────────── инфраструктурный сбой карточки (план 19, S4) ───────────────
#: Сбой доставки: шлюз перезапускался, воркер потерял владельца. Текст — образец
#: `tests/engine/test_infra_retry.py` до переноса (Д1): тиковые сценарии живут здесь.
INFRA_ERROR = ("pid 42 exited with code 1 [managed worker lost: managed_worker_failed] "
               "Worker's last output: 'Kanban owner refused: Kanban execution unknown; "
               "retained by owner'")
#: Содержательный провал: работа провалена, повтор её не лечит.
CONTENT_ERROR = "прогон красный: 3 failed, 5 passed — тесты не зелёные"


def put_card(db: Path, card_id: str, key: str, status: str, error: str) -> None:
    """Положить карточку прямо в базу-заглушку: так борда отдаёт упавший прогон."""
    con = sqlite3.connect(db, timeout=15)
    try:
        con.executescript(stub_hermes.SCHEMA)
        con.execute(
            "INSERT INTO tasks (id, title, status, assignee, idempotency_key, completed_at,"
            " result, last_failure_error, created_at, tenant, workspace, max_runtime)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (card_id, "[план 1 S1] Таблица счетов", status, "demo", key, None, "",
             error, int(time.time()), "plan", "dir:x", "30m"))
        con.commit()
    finally:
        con.close()


def status_of(db: Path, card_id: str) -> str:
    """Статус карточки борды-заглушки; нет такой — пустая строка."""
    con = sqlite3.connect(db, timeout=15)
    try:
        row = con.execute("SELECT status FROM tasks WHERE id = ?", (card_id,)).fetchone()
    finally:
        con.close()
    return str(row[0]) if row else ""


def keys_of(db: Path) -> set[str]:
    """Ключи идемпотентности всех карточек борды-заглушки."""
    con = sqlite3.connect(db, timeout=15)
    try:
        rows = con.execute("SELECT idempotency_key FROM tasks").fetchall()
    except sqlite3.OperationalError:      # файл есть, таблицы ещё нет
        return set()
    finally:
        con.close()
    return {str(row[0]) for row in rows if row and row[0]}


def plan_state(root: Path) -> dict:
    """Состояние плана 1 (`plan_1_state.json`); файла нет — пустой словарь."""
    path = root / ".pipeline" / "state" / "plan_1_state.json"
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def test_tick_returns_infra_card_to_queue(project: Path, hermes_stub: Path) -> None:
    """Т1: `Gateway starting` — карточка шага возвращена в очередь, стопа нет."""
    put_card(hermes_stub, "t_infra1", "planloop:1:S1:step", "blocked", INFRA_ERROR)
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert status_of(hermes_stub, "t_infra1") == "ready", res.stderr
    assert plan_state(project)["infra_retries"]["step:t_infra1"] == 1
    assert stop_payload(project) is None
    assert "возвращена в очередь" in res.stderr


def test_tick_retry_notifies_owner_once(project: Path, hermes_stub: Path) -> None:
    """Т7: повтор уведомляет владельца одной строкой и не пишет стоп-флаг."""
    put_card(hermes_stub, "t_notify1", "planloop:1:S1:step", "blocked", INFRA_ERROR)
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    notices = [line for line in res.stderr.splitlines() if "[notify]" in line]
    assert len(notices) == 1, res.stderr
    assert "t_notify1" in notices[0], notices[0]
    assert "шлюз перезапускался" in notices[0], notices[0]
    assert "круг правок не трат" in notices[0], notices[0]
    assert stop_payload(project) is None

    # Повторный тик без новых сбоев: карточка в работе — новых уведомлений нет.
    again = run_gate(project, "--run", "--plan", "1")
    assert again.returncode == 0, again.stderr
    assert "[notify]" not in again.stderr, again.stderr
    assert stop_payload(project) is None


def test_tick_fix_retry_keeps_fix_round(project: Path, hermes_stub: Path) -> None:
    """Т8: упавшая карточка правок повторяется, круг правок не растёт."""
    put_card(hermes_stub, "t_step1", "planloop:1:S1:step", "done", "")
    put_card(hermes_stub, "t_fix1", "planloop:1:S1:fix:1", "blocked", INFRA_ERROR)
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert status_of(hermes_stub, "t_fix1") == "ready", res.stderr
    assert plan_state(project)["infra_retries"] == {"fix:t_fix1": 1}
    assert stop_payload(project) is None
    # Новый круг правок не заказан и маркер ручных кругов не появился.
    assert "planloop:1:S1:fix:2" not in keys_of(hermes_stub), keys_of(hermes_stub)
    assert not (project / ".pipeline" / "state" / "plan_1_rounds.json").exists()


def test_tick_content_crash_keeps_incident_stop(project: Path, hermes_stub: Path) -> None:
    """Т10: содержательный провал («тесты упали») идёт прежним путём — стоп."""
    put_card(hermes_stub, "t_content1", "planloop:1:S1:step", "blocked", CONTENT_ERROR)
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    payload = stop_payload(project)
    assert payload is not None, res.stderr
    assert payload["kind"] == "incident"
    assert "в статусе blocked" in payload["reason"], payload["reason"]
    assert status_of(hermes_stub, "t_content1") == "blocked"
    assert not plan_state(project).get("infra_retries")


def test_tick_stops_on_second_infra_failure(project: Path, hermes_stub: Path) -> None:
    """Т11: второй инфраструктурный сбой по той же карточке — стоп с причиной."""
    put_card(hermes_stub, "t_infra2", "planloop:1:S1:step", "blocked", INFRA_ERROR)
    state_file(project).parent.mkdir(parents=True, exist_ok=True)
    state_file(project).write_text(json.dumps({"infra_retries": {"step:t_infra2": 1}},
                                              ensure_ascii=False), encoding="utf-8")
    res = run_gate(project, "--run", "--plan", "1")
    assert res.returncode == 0, res.stderr
    assert status_of(hermes_stub, "t_infra2") == "blocked"
    payload = stop_payload(project)
    assert payload is not None, res.stderr
    assert payload["kind"] == "incident"
    assert "в статусе blocked" in payload["reason"], payload["reason"]
