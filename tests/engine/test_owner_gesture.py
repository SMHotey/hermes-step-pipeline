# -*- coding: utf-8 -*-
"""Жест владельца не ждёт идущий тик: протокол заявки (план 19, шаг S2).

Проверяется наблюдаемое следствие на настоящих подпроцессах: `--stop` под живым локом
тикa пишет заявку `plan_N_stop_request.json` и отвечает «принято» кодом 0, а следующий
тик — уже под своим локом — превращает заявку в обычный owner-стоп-флаг и убирает её.
`--resume` лок не берёт вовсе: снимает и флаг, и заявку, даже когда тик идёт.

Почему так, а не «ждать лок»: тик с прогонами держит блокировку минутами, и `--stop`
отказывал ровно в тот момент, когда он нужен (код `EXIT_BUSY = 4`, «команда не
применена»). Заявка живёт до применения, поэтому потеряться не может: окно гонки
«тик стартовал между записью заявки и её чтением» даёт задержку, а не потерю — это
доказывает тест `test_request_survives_tick_started_before_it`.

Держатель лока, `run_gate` и стенд — по образцу `tests/engine/test_lock.py`: там та же
гонка воспроизводится отдельным процессом, потому что внутри одного процесса
блокировка не «чужая».
"""
from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from engine_kit import make_project

KIT = Path(__file__).resolve().parents[2]
STATE = Path(".pipeline") / "state"
FLAG = STATE / "plan_1_stop.json"
REQUEST = STATE / "plan_1_stop_request.json"

HOLD_SCRIPT = '''# -*- coding: utf-8 -*-
"""Держатель блокировки: берёт state_io.acquire и спит, пока его не убьют."""
import sys
import time
from pathlib import Path

root = Path(sys.argv[1])
sys.path.insert(0, str(root / ".pipeline"))
import state_io  # noqa: E402 - модуль проекта-приёмника

lock = state_io.acquire(root / ".pipeline" / "state", what="test")
print("LOCKED" if lock is not None else "BUSY", flush=True)
time.sleep(60)
'''


def run_gate(root: Path, *args: str, env: dict | None = None) -> subprocess.CompletedProcess:
    """Запустить `gate.py` проекта-приёмника как отдельный процесс."""
    return subprocess.run([sys.executable, str(root / ".pipeline" / "gate.py"), *args],
                          cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          env={**os.environ, **(env or {})}, timeout=120)


def hold_lock(root: Path, tmp_path: Path) -> subprocess.Popen:
    """Дочерний процесс, который держит настоящую блокировку каталога состояния."""
    script = tmp_path / "hold_lock.py"
    script.write_text(HOLD_SCRIPT, encoding="utf-8")
    proc = subprocess.Popen([sys.executable, str(script), str(root)],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            env=dict(os.environ))
    assert proc.stdout is not None
    line = (proc.stdout.readline() or "").strip()
    # Без этой проверки тест завис бы вместо падения.
    assert line == "LOCKED", f"дочерний процесс не взял блокировку: {line!r}"
    return proc


def stop_proc(proc: subprocess.Popen) -> None:
    try:
        proc.kill()
        proc.wait(timeout=30)
    finally:
        for stream in (proc.stdout, proc.stderr):
            if stream is not None:
                stream.close()


def read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def step_cards(db: Path) -> list[dict]:
    """Карточки поддельной борды; базы или таблицы ещё нет — карточек нет."""
    if not db.is_file():
        return []
    con = sqlite3.connect(db)
    try:
        rows = con.execute("SELECT id, title, status, assignee, idempotency_key"
                           " FROM tasks ORDER BY created_at").fetchall()
    except sqlite3.OperationalError:      # файл есть, таблицы ещё нет
        return []
    finally:
        con.close()
    return [{"id": r[0], "title": r[1], "status": r[2], "assignee": r[3], "key": r[4]}
            for r in rows]


def put_flag(root: Path, reason: str = "ручная остановка") -> Path:
    path = root / FLAG
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"reason": reason, "code": "owner", "source": "owner",
                                "kind": "owner", "at": "01.12.2026 10:00:00"},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def put_request(root: Path, reason: str = "проверка", at: str = "01.12.2026 10:00:00") -> Path:
    path = root / REQUEST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"reason": reason, "source": "owner", "kind": "owner",
                                "at": at, "requested_at": at},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def test_stop_under_taken_lock_is_accepted(tmp_path: Path) -> None:
    """Под взятым локом `--stop` не отказывает: заявка на диске, флага нет, код 0."""
    root = make_project(tmp_path / "proj")
    proc = hold_lock(root, tmp_path)
    try:
        res = run_gate(root, "--stop", "проверка", env={"PIPELINE_LOCK_WAIT": "0"})
    finally:
        stop_proc(proc)

    assert res.returncode == 0, f"stdout={res.stdout!r} stderr={res.stderr!r}"
    assert "принято" in res.stdout, res.stdout
    # Текст принятия обязан быть без подстроки отказа: по ней панель (`ui_server`) судит,
    # что команда не применена.
    assert "не применена" not in f"{res.stdout}\n{res.stderr}"
    assert read(root / REQUEST)["reason"] == "проверка"
    assert not (root / FLAG).exists()


def test_tick_applies_request_after_lock_released(tmp_path: Path,
                                                  hermes_stub: Path) -> None:
    """Следующий тик ставит owner-флаг с шестью ключами и убирает заявку; повтор идемпотентен."""
    root = make_project(tmp_path / "proj")
    proc = hold_lock(root, tmp_path)
    try:
        res = run_gate(root, "--stop", "проверка", env={"PIPELINE_LOCK_WAIT": "0"})
        assert res.returncode == 0, res.stderr
    finally:
        stop_proc(proc)

    res = run_gate(root, "--run")
    assert res.returncode == 0, f"stdout={res.stdout!r} stderr={res.stderr!r}"
    flag = read(root / FLAG)
    assert flag["reason"] == "проверка"
    assert flag["kind"] == "owner"
    # Набор ключей целиком: ядро без `code` пропускало бы флаг из четырёх полей, а
    # `requested_at` — след заявки, по нему владелец видит задержку применения.
    assert set(flag) == {"reason", "code", "source", "kind", "at", "requested_at"}, flag
    assert flag["code"] == "owner"
    assert flag["source"] == "owner"
    assert not (root / REQUEST).exists()
    # Стоп применён и прочитан в этом же тике: карточек шага тик не завёл.
    assert step_cards(hermes_stub) == []

    res = run_gate(root, "--run")
    assert res.returncode == 0, res.stderr
    assert read(root / FLAG) == flag, "повторный тик переписал флаг"
    assert not (root / REQUEST).exists()


def test_resume_clears_flag_and_request(tmp_path: Path) -> None:
    """`--resume` снимает и флаг, и заявку; повтор честно говорит «стоп-флага не было»."""
    root = make_project(tmp_path / "proj")
    put_flag(root)
    put_request(root)

    res = run_gate(root, "--resume")
    assert res.returncode == 0, res.stderr
    assert "стоп-флаг снят" in res.stdout, res.stdout
    assert "заявка снята" in res.stdout, res.stdout
    assert not (root / FLAG).exists()
    assert not (root / REQUEST).exists()

    res = run_gate(root, "--resume")
    assert res.returncode == 0, res.stderr
    assert "стоп-флага не было" in res.stdout, res.stdout


def test_resume_under_taken_lock_is_accepted(tmp_path: Path) -> None:
    """`--resume` лок не берёт: под идущим тиком код 0 и флаг снят (Д2)."""
    root = make_project(tmp_path / "proj")
    put_flag(root)
    proc = hold_lock(root, tmp_path)
    try:
        res = run_gate(root, "--resume", env={"PIPELINE_LOCK_WAIT": "0"})
    finally:
        stop_proc(proc)

    assert res.returncode == 0, f"stdout={res.stdout!r} stderr={res.stderr!r}"
    assert "тик уже идёт" not in res.stderr, res.stderr
    assert not (root / FLAG).exists()


def test_panel_act_stop_answers_ok_without_waiting(tmp_path: Path, monkeypatch) -> None:
    """Панель на жест остановки под локом отвечает `ok` сразу, а не через 30 с отказа."""
    sys.path.insert(0, str(KIT))
    from step_pipeline import ui_server

    root = make_project(tmp_path / "proj")
    proc = hold_lock(root, tmp_path)
    # Ожидание лока в дочернем движке — 30 с: старый код «подождал бы и отказал»,
    # новый обязан ответить не дожидаясь вовсе.
    monkeypatch.setenv("PIPELINE_LOCK_WAIT", "30")
    try:
        started = time.monotonic()
        result = ui_server.act_stop(
            SimpleNamespace(project=root, note=lambda text: None,
                            metrics=SimpleNamespace(engine_run=lambda: None)),
            {"reason": "из панели"})
        elapsed = time.monotonic() - started
    finally:
        stop_proc(proc)

    assert result["ok"] is True, result
    assert elapsed < 10, f"жест ждал лок {elapsed:.1f} с"
    assert read(root / REQUEST)["reason"] == "из панели"
    assert not (root / FLAG).exists()


def test_stop_with_free_lock_writes_flag_at_once(tmp_path: Path) -> None:
    """Свободный лок: тот же путь «заявка → применение», но флаг появляется сразу."""
    root = make_project(tmp_path / "proj")

    res = run_gate(root, "--stop", "проверка")
    assert res.returncode == 0, res.stderr
    assert "стоп-флаг поставлен" in res.stdout, res.stdout
    assert not (root / REQUEST).exists(), "заявка осталась после применения"

    flag = read(root / FLAG)
    assert set(flag) == {"reason", "code", "source", "kind", "at", "requested_at"}, flag
    assert flag["code"] == "owner"
    assert flag["reason"] == "проверка"


def test_request_survives_tick_started_before_it(tmp_path: Path,
                                                 hermes_stub: Path) -> None:
    """Заявка переживает целый тик, который её не прочитал: теряться ей негде."""
    root = make_project(tmp_path / "proj")
    proc = hold_lock(root, tmp_path)
    try:
        res = run_gate(root, "--stop", "проверка", env={"PIPELINE_LOCK_WAIT": "0"})
        assert res.returncode == 0, res.stderr
        res = run_gate(root, "--run", env={"PIPELINE_LOCK_WAIT": "0"})
        assert res.returncode == 0, res.stderr
        assert "тик уже идёт" in res.stdout, res.stdout
        assert (root / REQUEST).exists(), "заявка пропала на чужом тике"
        assert not (root / FLAG).exists()
    finally:
        stop_proc(proc)

    res = run_gate(root, "--run")
    assert res.returncode == 0, res.stderr
    assert read(root / FLAG)["reason"] == "проверка"
    assert not (root / REQUEST).exists()


def test_broken_request_does_not_break_tick(tmp_path: Path, hermes_stub: Path) -> None:
    """Битая заявка в состоянии не валит тик: снимается, флага не ставит."""
    root = make_project(tmp_path / "proj")
    # Постановка на месте: тик идёт обычным путём (заводит карточку шага), а не встаёт
    # инцидентом «нет постановки» — иначе проверка «флага нет» ловила бы чужой стоп.
    (root / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text(
        "# Промт S1\n", encoding="utf-8")
    path = root / REQUEST
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ битый", encoding="utf-8")

    res = run_gate(root, "--run")
    assert res.returncode == 0, f"stdout={res.stdout!r} stderr={res.stderr!r}"
    assert not path.exists(), "битая заявка осталась в состоянии"
    assert not (root / FLAG).exists()
    # Тик жив: шаг заведён карточкой, значит решение стража случилось.
    assert [c["key"] for c in step_cards(hermes_stub)] == ["planloop:1:S1:step"]
