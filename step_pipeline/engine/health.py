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
import time
from pathlib import Path

import config as config_mod
import next_step
import registry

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
    """Доставка: в S1 файла ещё нет — тогда `null`-поля и строка «нет журнала» (Д5).

    Файл есть — читаем терпимо (поля `ts`/`at`, `ok`), но полноценный разбор (`sent`,
    «недоступен с», порог повтора) — работа шага S3; здесь только честные числа.
    """
    out: dict = {"journal": False, "last_ok_at": None, "last_error_at": None,
                 "unreachable_since": None, "sent_24h": 0, "failed_24h": 0,
                 "note": "доставка: нет журнала"}
    path = Path(cfg.state_dir) / NOTIFY_FILE
    if not path.is_file():
        return out
    now = time.time()
    sent = 0
    failed = 0
    last_ok: float | None = None
    last_err: float | None = None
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
            if ts is not None:
                last_ok = ts if last_ok is None else max(last_ok, ts)
                sent += 1 if now - ts <= 86400 else 0
        else:
            if ts is not None:
                last_err = ts if last_err is None else max(last_err, ts)
                failed += 1 if now - ts <= 86400 else 0
    out.update({
        "journal": True,
        "last_ok_at": stamp(last_ok) if last_ok is not None else None,
        "last_error_at": stamp(last_err) if last_err is not None else None,
        "unreachable_since": (stamp(last_err)
                              if last_err is not None
                              and (last_ok is None or last_err > last_ok) else None),
        "sent_24h": sent,
        "failed_24h": failed,
        "note": "журнал доставки есть, разбор — шаг S3",
    })
    return out


def _keeper(cfg: config_mod.Config, now: float) -> dict:
    """Смотритель: отметка обхода — единственное доказательство живости (Д5, F14).

    `keeper.jsonl` пишется только при починке, поэтому его тишина неотличима от
    «симптомов не было» — сюда он не читается вовсе.
    """
    out: dict = {"last_scan_at": None, "silent_minutes": None,
                 "note": "нет отметки обхода"}
    path = Path(cfg.state_dir) / KEEPER_SCAN_FILE
    if not path.is_file():
        return out
    payload = _read_json(path) or {}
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


# ─────────────────────────── сборка и вывод ───────────────────────────


def collect(project: Path | str | None, cfg: config_mod.Config,
            now: float | None = None) -> dict:
    """Собрать витрину: планы, стопы, карточки, доставка, смотритель, тик.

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
        # Правило срока доклада — шаг S2; в S1 ключ есть и честно пуст (Д6).
        "due": [],
    }


def due_line(dry_run: bool = True) -> str:
    """Строка разбора докладов: в S1 пусто и с причиной, а не тишиной (Д6)."""
    line = f"к докладу: {0} (правило срока — шаг S2 плана 24)"
    if not dry_run:
        line += " — нужен --dry-run: без него доклады не отправляются"
    return line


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
    return (f"планы: {len(plans)} (ведётся {len(driven)}); "
            f"стопов старше {limit} мин: {len(stale)}{oldest_text}; "
            f"в работе: {running_text}; "
            f"смотритель: {keeper.get('note') or 'нет данных'}; "
            f"{notify.get('note') or 'доставка: нет данных'}")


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
    # Строка «к докладу» здесь не печатается: её заказывает флаг `--escalate` (§5 п. 7),
    # иначе в тексте она стоит дважды — из витрины и из ветви `main`.
    return "\n".join(lines)
