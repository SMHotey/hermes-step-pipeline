# -*- coding: utf-8 -*-
"""Витрина здоровья конвейера: одна читающая сборка `collect` (план 24, шаг S1).

Что читает витрина и где: планы — журнал и файл плана (дешёвый разбор, без решения
стража), стопы — `.pipeline/state/plan_*_stop.json` (возраст по полю `at`), карточки —
борда только на чтение (`mode=ro`, выборка по ключу `planloop:`), доставка —
`.pipeline/state/notify.jsonl` (разбор — шаг S3), смотритель —
`.pipeline/state/keeper_last_scan.json` (разбор — шаг S4), последний тик —
`.pipeline/state/history.jsonl`.

Чего витрина НЕ делает: не зовёт решение стража (`gate.decide`/`plan_view`/`build_ctx`)
и не импортирует `gate` — иначе цикл модулей и второе мнение вместо факта; не ходит в
сеть; ничего не пишет на диск. Единственный писатель `.pipeline/state/health.json` —
общий тик стража (`gate.tick`), запись атомарная.

Грабля, ради которой заведён отдельный счёт возраста: у смотрителя
(`keeper_scan._src_stop_flags`) возраст стопа считается по `mtime` файла, и файл,
переписанный сейчас, всегда даёт ноль минут. Здесь — по полю `at`, иначе витрина
показывала бы «только что поставлен» у стопа, который стоит час.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import config as config_mod
import next_step
import registry
import state_io

#: Имя файла витрины в каталоге состояния (единственный писатель — `gate.tick`).
HEALTH_FILE = "health.json"
#: Журнал доставки уведомлений: появится в шаге S3, здесь только ветка «файла нет».
NOTIFY_FILE = "notify.jsonl"
#: Отметка обхода смотрителя: появится в шаге S4.
KEEPER_SCAN_FILE = "keeper_last_scan.json"
#: История тиков: последняя запись — последний тик.
HISTORY_FILE = "history.jsonl"
#: Формат поля `at` в стоп-файле (его пишет `gate.write_stop_at`, единственный писатель).
STAMP = "%d.%m.%Y %H:%M:%S"
#: Свежесть последнего тика: старше — витрина говорит «тик молчит» (Д7).
TICK_STALE_MINUTES = 60

#: Имя правила срока: им начинается первая строка разбора `--escalate` (Д8).
REPORT_RULE = "stop_owner_action"
#: Коды стопа, о которых доклада нет никогда: владельческое решение — не инцидент (Д1).
REPORT_SILENT_CODES: tuple[str, ...] = ("owner",)
#: Метки отправки: один адрес — не чаще `notify.repeat_minutes` (Д3).
MARK_NAME = "notify_marks.json"
#: Сколько живут метки: старые выкидываются при записи, файл не растёт (Д5).
MARK_KEEP_HOURS = 24
#: Лимит текста доклада при отсутствии ключа `notify.text_limit` (Д6).
TEXT_LIMIT = 300

#: Таблица предложений: подстрока кода или причины → что делать (план §5, п. 4).
#: Подстановки: `{code}` — код находки из причины, `{plan}`/`{step}` — адрес шага,
#: `{board}`/`{id}` — борда и карточка. Порядок строк — порядок проверки.
PROPOSALS: tuple[tuple[str, str], ...] = (
    ("находка с кодом", "строку {code} закрыть фактом или `--status принято`"),
    ("предел автоматических кругов", "поднять `max_fix_rounds` или закрыть шаг по факту"),
    ("правка вне объявленных файлов",
     "план {plan} шаг {step}: сверить объявленные файлы с правкой и поправить пункт «Файл»"),
    ("пункт «Файл»",
     "план {plan} шаг {step}: сверить объявленные файлы с правкой и поправить пункт «Файл»"),
    ("needs_input", "ответить в payload и снять блок: "
                    "`hermes kanban --board {board} unblock {id}`"),
)

#: Незнакомый код: выдумывать рецепт нельзя, зовём человека.
NO_PROPOSAL = "предложение не задано, нужен человек"
#: Стоп владельца: предложения не строятся, докладывать не о чем.
OWNER_PROPOSAL = "решение владельца: докладывать не о чем"

#: Код находки в тексте причины — `F08`, `F8`, `F12`: буква `F` и номер (план 24, S1,
#: круг правок 1, F3). Номер шага (`S4`) и номер плана (`24`) кодом находки не считаются:
#: прежний шаблон `[A-ZА-Я]{1,3}\d{1,3}` брал первый такой токен и подставлял в рецепт шаг.
#: Номер приводится к двузначной форме словаря `registry.FINDING_CODES` (`F8` → `F08`).
_FINDING_CODE_RE = re.compile(r"\bF(\d{1,3})\b", re.IGNORECASE)
#: Оборот, после которого код находки назван явно: «находка с кодом шага S4 (F08)».
FINDING_TURN = "находка с кодом"

#: Номер плана в заголовке файла: «1. Демо-план» → «Демо-план».
_PLAN_NUM_RE = re.compile(r"^\d+[.)]\s*")


# ─────────────────────────── время и мелочи чтения ───────────────────────────


def stamp(ts: float) -> str:
    """Метка времени в формате стоп-файла и ответа витрины."""
    return time.strftime(STAMP, time.localtime(ts))


def _parse_stamp(text: object) -> float | None:
    """Epoch из строки `%d.%m.%Y %H:%M:%S`; неразбираемое — `None`, не исключение."""
    try:
        parsed = time.strptime(str(text or "").strip(), STAMP)
    except (ValueError, OverflowError):
        return None
    try:
        return time.mktime(parsed)
    except (OverflowError, ValueError):
        return None


def _age_minutes(ts: object, now: float) -> int | None:
    """Возраст в минутах от epoch; нечисло — `None`."""
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return None
    return int(round((now - float(ts)) / 60.0))


def _read_json(path: Path) -> dict | None:
    """Прочитать JSON-объект терпимо: нет файла, битый файл — `None`."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _tail_lines(path: Path, limit: int) -> list[str]:
    """Последние `limit` строк файла: чтение блоками от конца, а не целиком.

    Образец — `keeper_scan._tail_lines`: `history.jsonl` растёт сотнями килобайт, а
    витрине нужна одна последняя запись. Кодировка декодируется с `replace`: битая
    строка в середине не роняет сборку.
    """
    block = 64 * 1024
    with Path(path).open("rb") as fh:
        fh.seek(0, os.SEEK_END)
        position = fh.tell()
        data = b""
        while position > 0 and data.count(b"\n") <= limit:
            step = min(block, position)
            position -= step
            fh.seek(position)
            data = fh.read(step) + data
    return data.decode("utf-8", errors="replace").splitlines()[-limit:]


# ─────────────────────────── предложения ───────────────────────────


def _finding_code(reason_text: str) -> str:
    """Код находки из причины: сначала после оборота «находка с кодом», потом по всему тексту.

    Живая форма причины — «4 тика подряд … находка с кодом шага S4 (F08) …»: код стоит
    после оборота, а шаг назван раньше него, поэтому поиск начинается с оборота. Номер
    приводится к двузначной форме словаря кодов (`F8` → `F08`).
    """
    turn = reason_text.lower().find(FINDING_TURN)
    match = _FINDING_CODE_RE.search(reason_text, turn if turn >= 0 else 0)
    if match is None and turn >= 0:
        match = _FINDING_CODE_RE.search(reason_text)
    if match is None:
        return ""
    return f"F{int(match.group(1)):02d}"


def propose(code: object, reason: object, *, plan: str = "", step: str = "",
            board: str = "", card_id: str = "") -> str:
    """Предложение правки по коду стопа или подстроке причины (§5, п. 4).

    Подстроки проверяются по склейке «код + причина»: страж пишет и код (`STOP_CODES`),
    и текст причины, а причину формулирует человек. Незнакомое — «нужен человек»,
    а не придуманный совет.
    """
    reason_text = str(reason or "")
    code_text = str(code or "")
    haystack = f"{code_text} {reason_text}"
    values = {
        "code": _finding_code(reason_text) or code_text,
        "plan": plan or "N",
        "step": step or "S",
        "board": board or "<борда>",
        "id": card_id or "<id>",
    }
    for needle, template in PROPOSALS:
        if needle in haystack:
            return template.format(**values)
    return NO_PROPOSAL


# ─────────────────────────── секции ───────────────────────────


def _plan_title(path: Path) -> str:
    """Первый заголовок файла плана без ведущих `#` и номера плана."""
    try:
        lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    for line in lines:
        text = line.strip()
        if not text.startswith("#"):
            continue
        text = text.lstrip("#").strip()
        if text:
            return _PLAN_NUM_RE.sub("", text).strip()
    return ""


def _plans(cfg: config_mod.Config, stops_by_plan: dict[str, dict]) -> list[dict]:
    """Строка на план — дешёвый разбор: шаги из файла, закрытые из журнала (Д1).

    Ни `gate.decide`, ни `plan_view`, ни `build_ctx`: строка несёт факты (номер,
    заголовок, следующий открытый шаг, сколько закрыто, флаг стопа), а вердикт стража
    остаётся у `--plans` и панели. Цена выбора измерена: 0,33 с против 6,5 с.
    """
    driven = set(registry.driven_ids(cfg))
    rows: list[dict] = []
    for spec in registry.specs(cfg):
        file = Path(spec.file)
        steps = next_step.plan_steps(cfg, file)
        closed = registry.closed_steps(spec, cfg)
        closed_set = set(closed)
        next_step_id = ""
        for item in steps:
            if item.id not in closed_set:
                next_step_id = item.id
                break
        rows.append({
            "id": spec.id,
            "title": _plan_title(file),
            "file": cfg.rel(file),
            "driven": spec.id in driven,
            "next": next_step_id,
            "closed": len(closed),
            "steps_total": len(steps),
            "stop": stops_by_plan.get(spec.id),
        })
    rows.sort(key=lambda row: int(row["id"]) if row["id"].isdigit() else 0)
    return rows


def _stops(cfg: config_mod.Config, now: float) -> list[dict]:
    """Стопы с возрастом по полю `at`, видом и предложением (Д11, F8).

    Заявки `plan_*_stop_request.json` шаблон `plan_*_stop.json` не ловит: заявка —
    жест, а не стоп, и в витрину не попадает. Поля `step` в живых файлах нет — строка
    берёт его, если он когда-нибудь появится, и не выдумывает разбором причины.
    """
    state = Path(cfg.state_dir)
    out: list[dict] = []
    for path in sorted(state.glob("plan_*_stop.json")):
        payload = _read_json(path) or {}
        plan = path.name[len("plan_"):-len("_stop.json")]
        step = str(payload.get("step") or "")
        code = str(payload.get("code") or "")
        kind = str(payload.get("kind") or "")
        reason = str(payload.get("reason") or "")
        at = str(payload.get("at") or "")
        at_ts = _parse_stamp(at)
        owner = kind == "owner"
        out.append({
            "plan": plan,
            "step": step,
            "code": code,
            "kind": kind,
            "owner": owner,
            "at": at,
            "age_minutes": _age_minutes(at_ts, now) if at_ts is not None else None,
            "age_note": "" if at_ts is not None else f"поле at не разбирается: {at!r}",
            "file": cfg.rel(path),
            "reason": reason,
            "proposal": OWNER_PROPOSAL if owner else propose(
                code, reason, plan=plan, step=step, board=cfg.board),
        })
    out.sort(key=lambda row: int(row["plan"]) if row["plan"].isdigit() else 0)
    return out


def _reason_text(*sources: object) -> str:
    """Первый непустой текст причины из колонок борды (образец — `gate.card_failure_detail`).

    Порядок источников задаёт вызывающий: `last_failure_error`, затем `result`. Пусто во
    всех — пустая строка: витрина не выдумывает причину, а пишет, что борда её не записала.
    """
    for source in sources:
        text = " ".join(str(source or "").split())
        if text:
            return text[:300]
    return ""


def _cards(cfg: config_mod.Config, now: float) -> dict:
    """Карточки конвейера: счётчики по статусам, `blocked` и `running` с возрастом (Д4).

    Одно открытие борды, только на чтение (`mode=ro`): запись в борду — работа тика,
    а не витрины. Колонки читаются по фактическому `PRAGMA table_info(tasks)`: схема
    борды от версии к версии разная. Нет файла, нет таблицы, нет колонки — пустые
    счётчики, а не исключение.
    """
    empty: dict = {"by_status": {}, "total": 0, "blocked": [], "running": []}
    db = Path(cfg.kanban_db)
    if not db.is_file():
        return empty
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
            if not have:
                return empty
            created = ("COALESCE(created_at, 0) AS created_at"
                       if "created_at" in have else "0 AS created_at")
            block = ("COALESCE(block_kind, '') AS block_kind"
                     if "block_kind" in have else "'' AS block_kind")
            failure = ("COALESCE(last_failure_error, '') AS last_failure_error"
                       if "last_failure_error" in have else "'' AS last_failure_error")
            result = ("COALESCE(result, '') AS result"
                      if "result" in have else "'' AS result")
            rows = con.execute(
                "SELECT id, COALESCE(title, '') AS title, COALESCE(status, '') AS status,"
                f" COALESCE(assignee, '') AS assignee, {created}, {block},"
                f" {failure}, {result}"
                " FROM tasks WHERE idempotency_key LIKE 'planloop:%'"
                " AND status <> 'archived'").fetchall()
        finally:
            con.close()
    except (sqlite3.Error, OSError) as exc:
        out = dict(empty)
        out["note"] = f"борда не читается: {exc}"
        return out

    by_status: dict[str, int] = {}
    blocked: list[dict] = []
    running: list[dict] = []
    for card_id, title, status, assignee, created_ts, block_kind, failure, result in rows:
        by_status[status] = by_status.get(status, 0) + 1
        age = _age_minutes(created_ts, now) if created_ts else None
        if status == "blocked":
            blocked.append({
                "id": card_id,
                "title": title,
                "block_kind": block_kind,
                "age_minutes": age,
                "stuck": block_kind,
                # Причина блока — то, ради чего заведена витрина (§5, п. 5): первый
                # непустой из `last_failure_error` и `result`, как `gate.card_failure_detail`.
                "reason": _reason_text(failure, result),
                "proposal": propose(block_kind, block_kind, board=cfg.board,
                                    card_id=card_id),
            })
        elif status == "running":
            running.append({"id": card_id, "assignee": assignee, "age_minutes": age})
    return {"by_status": by_status, "total": len(rows), "blocked": blocked,
            "running": running}


def _notify(cfg: config_mod.Config) -> dict:
    """Доставка: код последней отправки, непрерывная серия отказов, числа за сутки.

    Файла нет — `journal: false` и строка «доставка: нет журнала». `unreachable_since` —
    начало **непрерывной** серии отказов: успех её обнуляет, отказ без серии начинает
    (Д9). Ключ `check` заполняет только флаг `--notify` в `gate.main` (Д8): сборка
    витрины в сеть не ходит и на диск не пишет.
    """
    out: dict = {"journal": False, "last_ok_at": None, "last_error_at": None,
                 "unreachable_since": None, "sent_24h": 0, "failed_24h": 0,
                 "code": "", "check": None, "note": "доставка: нет журнала"}
    path = Path(cfg.state_dir) / NOTIFY_FILE
    if not path.is_file():
        return out
    now = time.time()
    sent = 0
    failed = 0
    last_ok: float | None = None
    last_err: float | None = None
    series_start: float | None = None
    last_code = ""
    last_ok_row: bool | None = None
    for line in _tail_lines(path, 2000):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict) or not isinstance(row.get("ok"), bool):
            continue
        ts = row.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            ts = _parse_stamp(row.get("at"))
        ok = row["ok"]
        if ok:
            series_start = None
            if ts is not None:
                last_ok = ts if last_ok is None else max(last_ok, ts)
                sent += 1 if now - ts <= 86400 else 0
        else:
            # Серия начинается первой строкой отказа и не сдвигается следующими (Д9).
            if series_start is None:
                series_start = ts
            if ts is not None:
                last_err = ts if last_err is None else max(last_err, ts)
                failed += 1 if now - ts <= 86400 else 0
        last_code = "" if ok else str(row.get("code") or "")
        last_ok_row = ok
    out.update({
        "journal": True,
        "last_ok_at": stamp(last_ok) if last_ok is not None else None,
        "last_error_at": stamp(last_err) if last_err is not None else None,
        "unreachable_since": stamp(series_start) if series_start is not None else None,
        "sent_24h": sent,
        "failed_24h": failed,
        "code": last_code,
    })
    code_text = f" ({last_code})" if last_code else ""
    if series_start is not None:
        out["note"] = f"доставка: недоступна с {stamp(series_start)}{code_text}"
    elif last_ok_row and last_ok is not None:
        out["note"] = f"доставка: жива, последняя успешная {stamp(last_ok)}"
    else:
        at = f" {stamp(last_err)}" if last_err is not None else ""
        out["note"] = f"доставка: отказ{code_text}{at}"
    return out


def _keeper(cfg: config_mod.Config, now: float) -> dict:
    """Смотритель: отметка обхода — единственное доказательство живости (Д5, F14).

    `keeper.jsonl` пишется только при починке, поэтому его тишина неотличима от
    «симптомов не было» — сюда он не читается вовсе.
    """
    out: dict = {"last_scan_at": None, "silent_minutes": None, "symptoms_last_run": None,
                 "note": "нет отметки обхода"}
    path = Path(cfg.state_dir) / KEEPER_SCAN_FILE
    if not path.is_file():
        return out
    payload = _read_json(path) or {}
    symptoms = payload.get("symptoms")
    # План 24, S4 (C6): сколько симптомов было у прогона, оставившего отметку.
    # Не целое число — `None`: врать нулём вместо «неизвестно» витрина не должна.
    if isinstance(symptoms, int) and not isinstance(symptoms, bool):
        out["symptoms_last_run"] = symptoms
    ts = payload.get("ts")
    at = str(payload.get("at") or "")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        parsed = _parse_stamp(at)
        out["last_scan_at"] = at or None
        if parsed is not None:
            out["silent_minutes"] = _age_minutes(parsed, now)
    else:
        out["last_scan_at"] = stamp(float(ts))
        out["silent_minutes"] = _age_minutes(ts, now)
    out["note"] = "отметка обхода есть" if out["last_scan_at"] else "отметка обхода не разбирается"
    return out


def _tick(cfg: config_mod.Config, now: float) -> dict:
    """Последний тик: запись истории, её возраст и «ok» как свежесть (Д7)."""
    out: dict = {"at": None, "age_minutes": None, "plan": "", "step": "", "action": "",
                 "ok": False, "note": "истории тиков нет"}
    path = Path(cfg.state_dir) / HISTORY_FILE
    if not path.is_file():
        return out
    record: dict | None = None
    for line in reversed(_tail_lines(path, 5)):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            record = row
            break
    if record is None:
        out["note"] = "истории тиков нет"
        return out
    ts = record.get("ts")
    at = str(record.get("at") or "")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        ts = _parse_stamp(at)
        at_ts = ts
    else:
        at_ts = float(ts)
        at = at or stamp(at_ts)
    age = _age_minutes(ts, now) if ts is not None else None
    ok = age is not None and age <= TICK_STALE_MINUTES
    out.update({
        "at": at or None,
        "age_minutes": age,
        "plan": str(record.get("plan") or ""),
        "step": str(record.get("step") or ""),
        "action": str(record.get("action") or ""),
        "ok": ok,
        "note": "" if ok else f"тик молчит дольше {TICK_STALE_MINUTES} мин",
    })
    return out


# ─────────────────────────── правило срока доклада ───────────────────────────


def reportable(stop: dict, cfg: config_mod.Config) -> bool:
    """Доклад о стопе положен, если он не владельческий (Д1).

    Владельческий — и по виду (`kind`), и по коду: стоп, снятый человеком, ждёт не
    доклада, а его команды. Закрытый список кодов не берётся: `gate_stop` — код по
    умолчанию у любого инцидентного стопа, и список из двух кодов молча выкинул бы
    `findings_limit`, `runs_red`, `card_deadline`, `prompt_missing`.
    """
    if stop.get("owner"):
        return False
    return str(stop.get("code") or "") not in REPORT_SILENT_CODES


def mark_address(stop: dict) -> str:
    """Адрес доклада `plan:step:code`; пустой шаг пишется знаком `-` (Д3)."""
    plan = str(stop.get("plan") or "")
    step = str(stop.get("step") or "") or "-"
    code = str(stop.get("code") or "") or "-"
    return f"{plan}:{step}:{code}"


def marks_path(cfg: config_mod.Config) -> Path:
    """Путь файла меток отправки в каталоге состояния проекта."""
    return Path(cfg.state_dir) / MARK_NAME


def load_marks(cfg: config_mod.Config) -> dict:
    """Прочитать метки отправки терпимо: нет файла, битый файл — пустая карта (Д3).

    Исключения здесь не летят: правило срока читается на каждом тике, и испорченный
    файл меток не повод его прерывать — в худшем случае доклад уйдёт повторно.
    """
    data = _read_json(marks_path(cfg))
    return data if isinstance(data, dict) else {}


def save_marks(cfg: config_mod.Config, marks: dict, *, now: float | None = None) -> None:
    """Записать метки атомарно, выкинув записи старше `MARK_KEEP_HOURS` (Д5, F14).

    `now` — те же часы, что считали возраст метки: при явных часах (тесты, реплей)
    ужимание обязано жить в том же времени, что и сама метка, иначе запись «свежей»
    на вид метки выпадает по часам системы (F10).
    """
    moment = time.time() if now is None else float(now)
    keep: dict = {}
    for address, mark in dict(marks or {}).items():
        ts = mark.get("ts") if isinstance(mark, dict) else None
        if isinstance(ts, bool) or not isinstance(ts, (int, float)):
            continue
        if moment - float(ts) > MARK_KEEP_HOURS * 3600:
            continue
        keep[str(address)] = mark
    state_io.save_json(marks_path(cfg), keep)


def mark_holds(mark: object, stop: dict, *, now: float,
               repeat_minutes: int) -> bool:
    """Держит ли метка повтор этого стопа (Д3).

    Метка другого кода или шага — это метка другого адреса: при смене кода доклад идёт
    сразу («нет метки»), а не через час.
    """
    if not isinstance(mark, dict):
        return False
    ts = mark.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return False
    if str(mark.get("code") or "") != str(stop.get("code") or ""):
        return False
    if str(mark.get("step") or "") != str(stop.get("step") or ""):
        return False
    return float(now) - float(ts) < float(repeat_minutes) * 60.0


def report_text(stop: dict, cfg: config_mod.Config, *, plan_file: str = "") -> str:
    """Текст доклада: три строки — стоп с возрастом, предложение, где смотреть (Д6).

    Предложение берётся из `propose` (S1) и не сочиняется здесь; лимит — ключ
    `notify.text_limit` или `TEXT_LIMIT`. Обрезка снимает ПОСЛЕДНЮЮ строку целиком и
    только если не влезает и первая — режет её по символам.
    """
    plan = str(stop.get("plan") or "")
    step = str(stop.get("step") or "")
    code = str(stop.get("code") or "без кода")
    age = stop.get("age_minutes")
    age_text = f"{age} мин" if isinstance(age, int) else "возраст неизвестен"
    address = f"стоп {plan}-{step}" if step else f"стоп {plan}"
    lines = [
        f"конвейер {cfg.project}: {address} {code}, {age_text}",
        f"предложение: {stop.get('proposal') or NO_PROPOSAL}",
        "файл: " + str(stop.get("file") or "—")
        + (f"; план: {plan_file}" if plan_file else ""),
    ]
    limit = cfg.notify.get("text_limit") or TEXT_LIMIT
    try:
        limit = int(limit)
    except (TypeError, ValueError):
        limit = TEXT_LIMIT
    text = "\n".join(lines)
    while len(text) > limit and len(lines) > 1:
        lines.pop()
        text = "\n".join(lines)
    if len(text) > limit:
        text = text[:limit]
    return text


def _plan_files(cfg: config_mod.Config) -> dict[str, str]:
    """Карта `номер плана → путь файла плана` для третьей строки текста (Д6)."""
    files: dict[str, str] = {}
    try:
        for spec in registry.specs(cfg):
            files[str(spec.id)] = cfg.rel(Path(spec.file))
    except Exception as exc:  # noqa: BLE001 - конфиг уже читается витриной
        print(f"[health] карта планов не собрана: {exc}", file=sys.stderr)
    return files


def due_reports(stops: list[dict], cfg: config_mod.Config, *, now: float,
                marks: dict | None = None,
                plan_files: dict | None = None) -> list[dict]:
    """Кто попадает в доклад: живая причина, возраст не меньше порога, метка не держит.

    Чистая функция: не шлёт, не пишет и не читает диск, если `marks` переданы. Порог и
    частота повтора — из `cfg.notify`, а не из константы; порядок — по номеру плана,
    затем по коду, чтобы вывод был детерминирован.
    """
    moment = float(now)
    if marks is None:
        marks = load_marks(cfg)
    files = dict(plan_files or {})
    threshold = int(cfg.notify.get("stop_age_minutes") or 30)
    repeat = int(cfg.notify.get("repeat_minutes") or 60)
    out: list[dict] = []
    for stop in stops or []:
        if not reportable(stop, cfg):
            continue
        age = stop.get("age_minutes")
        if not isinstance(age, int) or age < threshold:
            continue
        address = mark_address(stop)
        mark = marks.get(address) if isinstance(marks, dict) else None
        if mark_holds(mark, stop, now=moment, repeat_minutes=repeat):
            continue
        why = "нет метки" if not isinstance(mark, dict) else f"повтор: метка старше {repeat} мин"
        plan_file = files.get(str(stop.get("plan") or ""), "")
        out.append({
            "address": address,
            "plan": str(stop.get("plan") or ""),
            "step": str(stop.get("step") or ""),
            "code": str(stop.get("code") or ""),
            "kind": str(stop.get("kind") or ""),
            "age_minutes": age,
            "file": str(stop.get("file") or ""),
            "reason": str(stop.get("reason") or ""),
            "proposal": str(stop.get("proposal") or ""),
            "text": report_text(stop, cfg, plan_file=plan_file),
            "why": why,
        })
    out.sort(key=lambda row: (int(row["plan"]) if row["plan"].isdigit() else 0,
                              row["code"]))
    return out


def report(cfg: config_mod.Config, project: Path | str | None = None, *,
           now: float | None = None, dry_run: bool = False, paused: bool = False,
           send=None) -> dict:
    """Отправить доклады и поставить метки — единственное место отправки (Д4, Д7).

    `dry_run` — только расчёт: ни отправки, ни меток. Пауза («не будить») — то же, но
    с причиной `quiet`. `send is None` — канала нет, доклады не уходят. Метка пишется
    только за настоящую доставку: `send` вернул истину И доставка включена в конфиге,
    иначе выключенный канал съел бы доклад навсегда.
    """
    moment = time.time() if now is None else float(now)
    _ = project  # проект нужен только адресации текста: `cfg` его уже несёт
    stops = _stops(cfg, moment)
    # Метки читаются один раз за вызов: `due_reports` получает уже прочитанную карту,
    # `report` дописывает в неё же — второе чтение с диска ничего не уточняло (F10).
    marks = load_marks(cfg)
    due = due_reports(stops, cfg, now=moment, marks=marks,
                      plan_files=_plan_files(cfg))
    result: dict = {"rule": REPORT_RULE, "due": due, "sent": [], "failed": [],
                    "skipped": "", "ok": True, "dry_run": bool(dry_run)}
    if dry_run:
        result["skipped"] = "dry_run"
        return result
    if paused:
        result["skipped"] = "quiet"
        return result
    if send is None:
        result["skipped"] = "нет канала"
        return result
    if not due:
        return result

    delivered = bool(cfg.notify.get("enabled"))
    recorded = False
    for item in due:
        try:
            ok = bool(send(item["text"]))
        except Exception as exc:  # noqa: BLE001 - канал не повод ронять тик
            ok = False
            print(f"[health] доклад не отправлен: {type(exc).__name__}: {exc}",
                  file=sys.stderr)
        if not ok:
            result["failed"].append(item["address"])
            continue
        result["sent"].append(item["address"])
        if delivered:
            marks[item["address"]] = {
                "at": stamp(moment), "ts": int(moment), "code": item["code"],
                "step": item["step"], "age_minutes": item["age_minutes"],
            }
            recorded = True
    if recorded:
        save_marks(cfg, marks, now=moment)
    result["ok"] = not result["failed"]
    return result


# ─────────────────────────── сборка и вывод ───────────────────────────


def collect(project: Path | str | None, cfg: config_mod.Config,
            now: float | None = None) -> dict:
    """Собрать витрину: планы, стопы, карточки, доставка, смотритель, тик, тихие часы.

    `now` — epoch; `None` означает `time.time()`. Часы приходят параметром (Д3): тик
    передаёт `gate._now()`, тесты — своё число, и внутри модуля одна точка чтения часов.
    Сборка ничего не меняет на диске и в сеть не ходит.
    """
    root = Path(project) if project else Path(cfg.repo)
    moment = time.time() if now is None else float(now)
    stops = _stops(cfg, moment)
    by_plan = {stop["plan"]: stop for stop in stops}
    return {
        "project": str(root),
        "board": cfg.board,
        "collected_at": stamp(moment),
        "collected_ts": int(moment),
        "plans": _plans(cfg, by_plan),
        "stops": stops,
        "cards": _cards(cfg, moment),
        "notify": _notify(cfg),
        "keeper": _keeper(cfg, moment),
        "tick": _tick(cfg, moment),
        # Тихие часы: тот же словарь, что у `--pause` (`scope`, `scope_line`, `paused`,
        # `in_window`, окно, причина); панель показывает режим окон этими данными.
        "quiet_hours": config_mod.pause_state(cfg, moment),
        # Остаток докладов: кого правило срока ещё не доложило (Д3). Витрина только
        # считает; отправка — `health.report` из тика и обхода (граница 1).
        "due": due_reports(stops, cfg, now=moment, marks=load_marks(cfg),
                           plan_files=_plan_files(cfg)),
    }


def due_line(data: dict, cfg: config_mod.Config, *, dry_run: bool = True,
             sent: dict | None = None) -> str:
    """Строки разбора флага `--escalate`: правило, остаток докладов, итог отправки (Д8).

    Слово «к докладу» стоит ровно в одной строке — этого требует S1-тест четырёх форм.
    """
    due = (data or {}).get("due") or []
    threshold = cfg.notify.get("stop_age_minutes") or 30
    repeat = cfg.notify.get("repeat_minutes") or 60
    head = (f"{REPORT_RULE}: правило срока доклада (порог {threshold} мин,"
            f" повтор {repeat} мин")
    head += ", только расчёт --dry-run)" if dry_run else ", отправка включена)"
    lines = [head, f"к докладу: {len(due)}"]
    for item in due:
        step = item.get("step") or "-"
        lines.append(f"  план {item.get('plan')} шаг {step} {item.get('code')}:"
                     f" {item.get('age_minutes')} мин ({item.get('why')}) —"
                     f" {item.get('proposal')}")
    if sent is not None:
        lines.append(f"отправлено: {len(sent.get('sent') or [])}")
        lines.append(f"сбоев: {len(sent.get('failed') or [])}")
    return "\n".join(lines)


def render_brief(data: dict, stop_age_minutes: int = 30) -> str:
    """Одна строка для владельца: сколько планов, сколько стопов старше порога, кто в работе.

    Порог приходит аргументом из настроек (`notify.stop_age_minutes`), а не зашит
    константой: это единственный потребитель ключа в S1.
    """
    plans = data.get("plans") or []
    stops = data.get("stops") or []
    cards = data.get("cards") or {}
    notify = data.get("notify") or {}
    keeper = data.get("keeper") or {}
    limit = int(stop_age_minutes or 30)
    driven = [row for row in plans if row.get("driven")]
    stale = [stop for stop in stops if (stop.get("age_minutes") or 0) >= limit]
    oldest = max(stops, key=lambda stop: stop.get("age_minutes") or -1, default=None)
    oldest_text = ""
    if oldest is not None:
        oldest_text = (f", самый старый: {oldest.get('age_minutes')} мин"
                       f" (план {oldest.get('plan')}, {oldest.get('code') or 'без кода'})")
    running = cards.get("running") or []
    running_text = ", ".join(str(card.get("id")) for card in running) or "никого"
    scope_line = str((data.get("quiet_hours") or {}).get("scope_line") or "окна: пауза")
    return (f"планы: {len(plans)} (ведётся {len(driven)}); "
            f"стопов старше {limit} мин: {len(stale)}{oldest_text}; "
            f"в работе: {running_text}; "
            f"смотритель: {keeper.get('note') or 'нет данных'}; "
            f"{notify.get('note') or 'доставка: нет данных'}; "
            f"{scope_line}")


def render_text(data: dict) -> str:
    """Текстовая витрина: каждая строка — факт (минуты, код, файл), без оценок."""
    lines: list[str] = [
        f"витрина: {data.get('project')} (борда {data.get('board')}), "
        f"собрано {data.get('collected_at')}",
    ]
    plans = data.get("plans") or []
    driven_count = sum(1 for row in plans if row.get("driven"))
    lines.append(f"планы: {len(plans)} (ведётся {driven_count})")
    for row in plans:
        marker = "ведётся" if row.get("driven") else "не ведётся"
        nxt = row.get("next") or "все закрыты"
        lines.append(f"  {row.get('id')}. {row.get('title')} [{marker}] — "
                     f"следующий шаг: {nxt}; закрыто {row.get('closed')}"
                     f"/{row.get('steps_total')}")

    stops = data.get("stops") or []
    lines.append(f"стопы: {len(stops)}")
    for stop in stops:
        age = stop.get("age_minutes")
        age_text = f"{age} мин" if age is not None else (stop.get("age_note") or "возраст неизвестен")
        step = stop.get("step") or "—"
        lines.append(f"  план {stop.get('plan')} шаг {step}: {stop.get('code') or 'без кода'}"
                     f" ({stop.get('kind') or 'вид не назван'}), {age_text} — "
                     f"{stop.get('file')}")
        lines.append(f"    причина: {stop.get('reason') or '—'}")
        lines.append(f"    предложение: {stop.get('proposal')}")

    cards = data.get("cards") or {}
    by_status = ", ".join(f"{name}: {count}"
                          for name, count in sorted((cards.get("by_status") or {}).items()))
    lines.append(f"карточки: всего {cards.get('total') or 0}"
                 + (f" ({by_status})" if by_status else ""))
    for card in cards.get("blocked") or []:
        stuck = card.get("block_kind") or "вид не назван"
        lines.append(f"  blocked: {card.get('id')} {card.get('age_minutes')} мин"
                     f" ({stuck}) — {card.get('title')}")
        # Причина — рядом с карточкой: без неё «блок виден, а почему — нет» (§5, п. 5).
        lines.append(f"    причина: {card.get('reason') or 'борда причину не записала'}")
        if card.get("proposal"):
            lines.append(f"    предложение: {card['proposal']}")
    for card in cards.get("running") or []:
        lines.append(f"  в работе: {card.get('id')} ({card.get('assignee') or 'исполнитель не назван'})"
                     f" {card.get('age_minutes')} мин")
    if cards.get("note"):
        lines.append(f"  {cards['note']}")

    notify = data.get("notify") or {}
    lines.append(f"{notify.get('note') or 'доставка: нет данных'}")
    if notify.get("journal"):
        lines.append(f"  последняя успешная: {notify.get('last_ok_at') or '—'}; "
                     f"последняя ошибка: {notify.get('last_error_at') or '—'}; "
                     f"за сутки: {notify.get('sent_24h')} / ошибок {notify.get('failed_24h')}")
        if notify.get("code"):
            lines.append(f"  код последней отправки: {notify['code']}")
    check = notify.get("check")
    if check is not None:
        # Слово `check` в выводе обязательно: прогон плана ищет его подстрокой (Д11).
        state_text = "канал отвечает" if check.get("ok") else "канал не отвечает"
        tail = f", код {check.get('code')}" if check.get("code") else ""
        if check.get("cached"):
            tail += ", из кэша"
        lines.append(f"  проверка канала (check): getMe, {state_text},"
                     f" {check.get('at') or '—'}{tail}")
    keeper = data.get("keeper") or {}
    silent = keeper.get("silent_minutes")
    silent_text = f", молчание {silent} мин" if silent is not None else ""
    lines.append(f"смотритель: {keeper.get('note') or 'нет данных'}"
                 f"; последний обход: {keeper.get('last_scan_at') or '—'}{silent_text}")
    tick = data.get("tick") or {}
    tick_age = tick.get("age_minutes")
    lines.append(f"тик: {tick.get('at') or '—'}"
                 + (f" ({tick_age} мин)" if tick_age is not None else "")
                 + f" план {tick.get('plan') or '—'} шаг {tick.get('step') or '—'}"
                 f" — {tick.get('action') or '—'}"
                 + (f"; {tick['note']}" if tick.get("note") else ""))
    # Режим тихих часов — отдельной строкой рядом с тиком: пауза окон или только уведомления.
    lines.append(str((data.get("quiet_hours") or {}).get("scope_line") or "окна: пауза"))
    # Строка «к докладу» здесь не печатается: её заказывает флаг `--escalate` (§5 п. 7),
    # иначе в тексте она стоит дважды — из витрины и из ветви `main`.
    return "\n".join(lines)
