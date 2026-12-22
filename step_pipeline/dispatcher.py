# -*- coding: utf-8 -*-
"""Диспетчер задач панели: профили, роли, процессы и проблемы конвейеров.

Экран собирается здесь, а не в `snapshot.py`: снимок отвечает за один план и уже
стоит секунд, а диспетчеру нужны все проекты реестра, их борды и профили ролей.
Источники только на чтение:

* `pipeline.json` проекта — кто есть (`profiles`, `routing`, `runtimes`);
* `kanban.db` борды — что происходит (карточки, статусы, попытки, heartbeat);
* `.pipeline/state/plan_<N>_stop.json` — где стоят планы и почему (код и причина);
* `profiles/<профиль>/state.db` — сколько токенов потратила роль на этот проект.

Движок не импортируется: панель живёт отдельно от проекта и обязана работать, когда
`.pipeline/` ещё не поставлен (инвариант `project.py`). Ни одного действия модуль не
выполняет — действия делает `ui_server` теми же командами, что CLI.

Токены — из таблицы `sessions` профиля: `input_tokens`, `output_tokens`,
`cache_read_tokens`, `cache_write_tokens`. «Кэшируемые» на экране — сумма чтения и
записи кэша: провайдер показывает их отдельной строкой, и смешивать её с входом
значило бы завышать «входные» в разы (у живой установки кэш-чтение в 20–30 раз
больше входа).
"""
from __future__ import annotations

import copy
import json
import os
import re
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from . import project as proj

#: Роли, которые диспетчер обязан показать даже без ключей в `pipeline.json`: это
#: умолчания движка (`config.DEFAULTS.profiles`), а не выдумка панели.
ROLE_DEFAULTS = {
    "driver": "шаг и правки шага",
    "prompter": "постановка шага",
    "reviewer": "ревью шага и постановки",
    "scout": "разведка",
    "plan_reviewer": "ревью плана",
    "plan_fixer": "правка плана",
}
#: Предметки маршрута: роль одна (водитель), профиль — свой на предметку.
AREAS = ("frontend", "backend", "devops", "designer", "security")
#: Статусы, которые в «процессах» не показываются: работа завершена.
TERMINAL = ("done", "archived", "cancelled")
#: Окно сводки токенов: сутки. Полная история — отдельным ключом `all`.
TOKEN_WINDOW = 24 * 3600
#: Кэш сборки: экран открывают вкладкой, а не каждым кадром снимка. 15 секунд — чтобы
#: кнопка «обновить» видела свежий статус, но перерисовка вкладки не читала борды заново.
CACHE_TTL = 15.0
_CACHE: dict[str, tuple[float, dict]] = {}
# Кэши по `mtime` баз (план 25 S4, Д7–Д8): карточки борды и токены профиля. Ключ включает
# время и размер файла: запись в базу меняет их, и кэш снимается сам.
_CARDS_CACHE: dict[tuple, list[dict]] = {}
_TOKENS_CACHE: dict[tuple, dict] = {}
# Счётчики витрины `/api/metrics` (план 27 S1): попадания и промахи кэша диспетчера.
# Живут с начала процесса: `clear_cache` их не обнуляет; свой замок — `_CACHE` без него.
_HITS = 0
_MISSES = 0
_STATS_LOCK = threading.Lock()
#: Ключ карточки: `planloop:<план>:<шаг>:<вид>[:<круг>]`.
CARD_KEY_RE = re.compile(r"^planloop:(?P<plan>[^:]+):(?P<step>[^:]+):(?P<kind>[^:]+)")


def clear_cache() -> None:
    """Сбросить собранный ответ: действие панели могло изменить борду."""
    _CACHE.clear()
    with _STATS_LOCK:
        _CARDS_CACHE.clear()
        _TOKENS_CACHE.clear()


def cache_stats() -> dict:
    """Счётчики кэша диспетчера для витрины `/api/metrics` (копия под замком)."""
    with _STATS_LOCK:
        return {"hits": _HITS, "misses": _MISSES}


def _bump(hit: bool) -> None:
    """Записать попадание или промах кэша в счётчики витрины."""
    global _HITS, _MISSES
    with _STATS_LOCK:
        if hit:
            _HITS += 1
        else:
            _MISSES += 1


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def _ro(db: Path) -> sqlite3.Connection | None:
    """Read-only соединение; нет базы или она занята — `None`, а не исключение."""
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
        con.row_factory = sqlite3.Row
        return con
    except sqlite3.Error:
        return None


def roles_of(cfg: dict) -> list[dict]:
    """Профили ролей проекта: имя, роль, скиллы и лимит из конфигурации.

    Порядок фиксирован (`ROLE_DEFAULTS`), потому что экран читают глазами: шаг,
    постановка, ревью, разведка, план. Предметки маршрута идут отдельной строкой у
    водителя, а не плодят шесть «шаговых» ролей без карточек.
    """
    profiles = cfg.get("profiles") or {}
    skills = cfg.get("skills") or {}
    runtimes = cfg.get("runtimes") or {}
    routing = cfg.get("routing") or {}
    out: list[dict] = []
    for role, what in ROLE_DEFAULTS.items():
        name = str(profiles.get(role) or "").strip()
        if not name:
            name = {"driver": "driver", "prompter": "prompter", "reviewer": "reviewer",
                    "scout": "scout",
                    "plan_reviewer": str(profiles.get("reviewer") or "reviewer"),
                    "plan_fixer": str(profiles.get("driver") or "driver")}[role]
        skill_key = {"driver": "step", "prompter": "prompt", "reviewer": "review",
                     "scout": "scout"}.get(role, "")
        item = {
            "role": role,
            "what": what,
            "profile": name,
            "declared": role in profiles,
            "skills": list(skills.get(skill_key) or []),
            "runtime": str(runtimes.get(skill_key) or ""),
        }
        if role == "driver" and routing:
            item["routing"] = {area: str(routing.get(area) or "")
                               for area in AREAS if routing.get(area)}
        out.append(item)
    return out


def _file_stamp(db: Path) -> tuple[int, int] | None:
    """`(mtime_ns, size)` файла базы или `None` — нет файла или stat не удался."""
    try:
        st = db.stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def _cards(db: Path) -> list[dict]:
    """Нетерминальные карточки борды с последней попыткой и разбором ключа.

    `task_runs` читается одним запросом и только по активным карточкам (Д7): у
    терминальных прогоны экрану не нужны, а их в базе со временем большинство.
    Результат кэшируется по `(путь, mtime_ns, size)` базы; наружу — копии записей.
    """
    stamp = _file_stamp(db)
    key = (str(db), stamp[0], stamp[1]) if stamp is not None else None
    if key is not None:
        with _STATS_LOCK:
            cached = _CARDS_CACHE.get(key)
        if cached is not None:
            return copy.deepcopy(cached)
    con = _ro(db)
    if con is None:
        return []
    try:
        try:
            rows = con.execute(
                "SELECT id, title, status, assignee, idempotency_key, created_at, started_at,"
                " last_heartbeat_at, max_runtime_seconds, last_failure_error, block_kind,"
                " consecutive_failures, result FROM tasks"
                " WHERE status NOT IN ('done','archived','cancelled')"
                " ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'blocked' THEN 1"
                " WHEN 'ready' THEN 2 ELSE 3 END, created_at DESC").fetchall()
        except sqlite3.Error:
            # Старая или урезанная схема борды (стенды, чужая версия): показываем то,
            # что есть, вместо пустого экрана. Набор колонок — минимум, без которого
            # карточка не читается вовсе.
            rows = con.execute(
                "SELECT id, title, status, assignee, idempotency_key, created_at, result"
                " FROM tasks WHERE status NOT IN ('done','archived','cancelled')"
                " ORDER BY created_at DESC").fetchall()
        runs: dict[str, dict] = {}
        active_ids = [str(row["id"]) for row in rows if row["id"] is not None]
        if active_ids:
            try:
                # Последняя попытка на активную карточку: строки терминальных карточек
                # не читаются вовсе. Список параметров режется на пачки по 500 — лимит
                # параметров SQLite не должен ломать экран на большой борде.
                for start in range(0, len(active_ids), 500):
                    chunk = active_ids[start:start + 500]
                    marks = ",".join("?" for _ in chunk)
                    sql = ("SELECT task_id, status, outcome, error, summary, started_at,"
                           " ended_at FROM task_runs WHERE task_id IN (" + marks + ")"
                           " AND id IN (SELECT MAX(id) FROM task_runs GROUP BY task_id)")
                    for run in con.execute(sql, chunk).fetchall():
                        runs.setdefault(str(run["task_id"]), dict(run))
            except sqlite3.Error:
                runs = {}
    finally:
        con.close()
    out: list[dict] = []
    for row in rows:
        card = dict(row)
        run = runs.get(str(card.get("id") or "")) or {}
        problem = (card.get("last_failure_error") or run.get("error") or "").strip()
        if not problem and str(card.get("status")) == "blocked":
            problem = _blocked_hint(card)
        card["problem"] = " ".join(problem.split())[:400]
        card["run_status"] = str(run.get("status") or "")
        card["run_outcome"] = str(run.get("outcome") or "")
        card["plan"], card["step"], card["kind"] = _card_ref(card)
        card["actions"] = _card_actions(str(card.get("status") or ""))
        out.append(card)
    if key is not None:
        with _STATS_LOCK:
            # Одна запись на файл базы: старые mtime той же борды не копятся.
            for stale in [item for item in _CARDS_CACHE if item[0] == key[0] and item != key]:
                _CARDS_CACHE.pop(stale, None)
            _CARDS_CACHE[key] = copy.deepcopy(out)
    return out


def _blocked_hint(card: dict) -> str:
    """Причина блокировки без текста борды — по её типу, а не пустота."""
    kind = str(card.get("block_kind") or "").strip()
    if kind:
        return f"карточка заблокирована бордой (вид блокировки: {kind}); причина в логе карточки"
    return (f"карточка заблокирована; причина не записана — "
            f"разбор: hermes kanban show {card.get('id')}")


def _card_ref(card: dict) -> tuple[str, str, str]:
    """План, шаг и вид работы из ключа идемпотентности (пустые — не карточка конвейера)."""
    key = str(card.get("idempotency_key") or "")
    found = CARD_KEY_RE.match(key)
    if not found:
        return "", "", ""
    return found.group("plan"), found.group("step"), found.group("kind")


def _card_actions(status: str) -> list[str]:
    """Что панель вправе сделать с карточкой в этом статусе.

    `reclaim` — пауза попытки (воркер отпускает claim, карточка возвращается в очередь),
    `unblock` — «продолжать, несмотря на предупреждение», `archive` — завершить и убрать
    из работы. Набор считается здесь, чтобы страница не выдумывала права.
    """
    status = status.lower()
    if status == "running":
        return ["reclaim", "archive"]
    if status in ("blocked", "scheduled"):
        return ["unblock", "archive"]
    if status in ("ready", "todo"):
        return ["archive"]
    return ["reclaim", "unblock", "archive"]


def _stop_flags(state_dir: Path) -> list[dict]:
    """Стоп-флаги планов: код, причина, вид и когда поставлен."""
    out: list[dict] = []
    try:
        files = sorted(Path(state_dir).glob("plan_*_stop.json"))
    except OSError:
        return out
    for path in files:
        found = re.match(r"plan_(?P<id>\d+)_stop\.json$", path.name)
        if not found:
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        out.append({
            "plan": found.group("id"),
            "kind": str(payload.get("kind") or "incident"),
            "code": str(payload.get("code") or "gate_stop"),
            "reason": str(payload.get("reason") or "причина не названа"),
            "at": str(payload.get("at") or ""),
        })
    return out


def _token_stats(profile: str, root: Path, now: float) -> dict:
    """Токены профиля по этому проекту: сутки и всё время.

    Сессии воркера живут в `state.db` профиля роли, а не проекта: без чтения чужой
    базы «кто сколько сжёг» не видно вовсе. Чтение только read-only и только по
    каталогу проекта — чужие проекты того же профиля сюда не попадают.
    """
    db = proj.profile_dir(profile) / "state.db"
    base = {"input": 0, "output": 0, "cached": 0, "cache_write": 0,
            "sessions": 0, "all_input": 0, "all_output": 0, "all_cached": 0,
            "all_sessions": 0, "model": "", "window_hours": TOKEN_WINDOW // 3600}
    if not db.is_file():
        return base
    root_text = str(Path(root).resolve())
    stamp = _file_stamp(db)
    # Минутная корзина в ключе (Д8): SQL-окно `started_at >= now - TOKEN_WINDOW` скользит
    # со временем, и без неё «сутки» замёрзли бы до следующей записи в базу.
    key = ((profile, root_text, stamp[0], stamp[1], int(now // 60))
           if stamp is not None else None)
    if key is not None:
        with _STATS_LOCK:
            cached = _TOKENS_CACHE.get(key)
        if cached is not None:
            return dict(cached)
    con = _ro(db)
    if con is None:
        return base
    patterns = (root_text, root_text.replace("\\", "/"), root_text + os.sep,
                root_text.replace("\\", "/") + "/")
    where = "(cwd IN (?,?,?,?) OR cwd LIKE ? OR git_repo_root IN (?,?))"
    args = (*patterns, root_text.rstrip("/\\") + os.sep + "%", root_text,
            root_text.replace("\\", "/"))
    try:
        row = con.execute(
            f"SELECT count(*), coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),"
            f" coalesce(sum(cache_read_tokens),0), coalesce(sum(cache_write_tokens),0),"
            f" max(model) FROM sessions WHERE {where} AND started_at >= ?",
            (*args, now - TOKEN_WINDOW)).fetchone()
        old = con.execute(
            f"SELECT count(*), coalesce(sum(input_tokens),0), coalesce(sum(output_tokens),0),"
            f" coalesce(sum(cache_read_tokens),0) FROM sessions WHERE {where}",
            args).fetchone()
    except sqlite3.Error:
        return base
    finally:
        con.close()
    result = {
        "input": _int(row[1]), "output": _int(row[2]),
        "cached": _int(row[3]) + _int(row[4]), "cache_write": _int(row[4]),
        "sessions": _int(row[0]), "model": str(row[5] or ""),
        "all_input": _int(old[1]), "all_output": _int(old[2]),
        "all_cached": _int(old[3]), "all_sessions": _int(old[0]),
        "window_hours": TOKEN_WINDOW // 3600,
    }
    if key is not None:
        with _STATS_LOCK:
            # Старые корзины того же профиля и проекта не копятся: одна запись на пару.
            for stale in [item for item in _TOKENS_CACHE
                          if item[0] == key[0] and item[1] == key[1] and item != key]:
                _TOKENS_CACHE.pop(stale, None)
            _TOKENS_CACHE[key] = dict(result)
    return result


def _hours(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)} мин"
    return f"{seconds / 3600:.1f} ч"


def _age(row: dict, now: float, field: str = "created_at") -> float:
    stamp = row.get(field) or row.get("started_at") or row.get("created_at")
    try:
        stamp = float(stamp or 0)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, now - stamp) if stamp > 0 else 0.0


def build(projects: list[dict], now: float | None = None) -> dict:
    """Собрать экран диспетчера по всем проектам реестра.

    `projects` — строки реестра панели (`id`, `name`, `root`). Неустановленный проект
    попадает в ответ строкой с `installed: false`: владелец должен видеть, что проект
    подключён, но конвейера в нём нет.
    """
    now = float(now if now is not None else time.time())
    key = "|".join(f"{row.get('id')}:{row.get('root')}" for row in projects)
    cached = _CACHE.get(key)
    if cached and time.monotonic() - cached[0] <= CACHE_TTL:
        _bump(hit=True)
        return cached[1]
    profiles_out: list[dict] = []
    processes: list[dict] = []
    problems: list[dict] = []
    totals = {"input": 0, "output": 0, "cached": 0, "sessions": 0}
    # Один профиль может занимать две роли (`plan_fixer` по умолчанию — водитель):
    # строки ролей не склеиваем, но в итог токены считаем один раз на профиль проекта.
    counted: set[tuple[str, str]] = set()
    # Один профиль часто занимает несколько ролей: `state.db` читаем один раз на
    # (проект, профиль), иначе шесть ролей — шесть одинаковых сканов истории сессий.
    token_memo: dict[tuple[str, str], dict] = {}
    for row in projects:
        root = Path(str(row.get("root") or "."))
        cfg = proj.read_config(root) if (root / "pipeline.json").is_file() else {}
        project_id = str(row.get("id") or root.name)
        name = str(row.get("name") or project_id)
        installed = (root / ".pipeline" / "gate.py").is_file()
        board = str(cfg.get("board") or "")
        db = proj.board_db(root, board) if board else None
        cards = _cards(db) if db else []
        stops = _stop_flags(proj.state_dir(root)) if installed else []
        stop_by_plan = {item["plan"]: item for item in stops}
        for stop in stops:
            problems.append({
                "project": project_id, "project_name": name, "kind": "stop",
                "severity": "high" if stop["kind"] == "incident" else "normal",
                "code": stop["code"],
                "text": f"план {stop['plan']}: {stop['reason']}",
                "address": stop["plan"], "at": stop["at"],
                "actions": ["resume"],
            })
        for card in cards:
            processes.append({
                "project": project_id, "project_name": name,
                "id": str(card.get("id") or ""),
                "title": str(card.get("title") or ""),
                "status": str(card.get("status") or ""),
                "assignee": str(card.get("assignee") or ""),
                "plan": card.get("plan") or "", "step": card.get("step") or "",
                "kind": card.get("kind") or "",
                "problem": card.get("problem") or "",
                # Итог последней попытки карточки (план 25 S4, T3): те же поля, что у
                # `_cards`; добавлены строкой процесса, существующие ключи не менялись.
                "run_status": str(card.get("run_status") or ""),
                "run_outcome": str(card.get("run_outcome") or ""),
                "actions": card.get("actions") or [],
                "age": _hours(_age(card, now)),
                "heartbeat_age": (_hours(now - float(card["last_heartbeat_at"]))
                                  if card.get("last_heartbeat_at") else ""),
                "runtime": _hours(_int(card.get("max_runtime_seconds"))),
                "board": board,
                "stop": stop_by_plan.get(str(card.get("plan") or "")),
            })
            if str(card.get("status") or "") == "blocked":
                problems.append({
                    "project": project_id, "project_name": name, "kind": "card",
                    "severity": "high", "code": "card_blocked",
                    "text": f"{card.get('id')}: {card.get('title') or ''} — "
                            f"{card.get('problem') or 'причина не записана'}",
                    "address": str(card.get("id") or ""),
                    "at": "", "actions": ["unblock", "archive"],
                })
        for role in roles_of(cfg):
            memo_key = (project_id, role["profile"])
            if memo_key not in token_memo:
                token_memo[memo_key] = _token_stats(role["profile"], root, now)
            stats = token_memo[memo_key]
            mine = [c for c in cards if c.get("assignee") == role["profile"]]
            running = [c for c in mine if str(c.get("status")) == "running"]
            waiting = [c for c in mine if str(c.get("status")) in ("ready", "todo", "scheduled")]
            item = {
                "project": project_id, "project_name": name,
                "role": role["role"], "what": role["what"],
                "profile": role["profile"], "declared": role["declared"],
                "skills": role["skills"], "runtime": role["runtime"],
                "routing": role.get("routing") or {},
                "cards": {"running": len(running), "waiting": len(waiting),
                          "blocked": len([c for c in mine if str(c.get("status")) == "blocked"]),
                          "total": len(mine)},
                "current": [{"id": c.get("id"), "title": str(c.get("title") or "")[:120],
                             "step": c.get("step") or "", "status": c.get("status")}
                            for c in mine[:3]],
                "tokens": stats,
            }
            profiles_out.append(item)
            if (project_id, role["profile"]) not in counted:
                counted.add((project_id, role["profile"]))
                for key_name in ("input", "output", "cached", "sessions"):
                    totals[key_name] += _int(stats.get(key_name))
        if not installed:
            problems.append({
                "project": project_id, "project_name": name, "kind": "install",
                "severity": "normal", "code": "not_installed",
                "text": "конвейер не установлен: нет .pipeline/gate.py",
                "address": str(root), "at": "", "actions": [],
            })
    payload = {
        "ok": True,
        "generated_at": time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(now)),
        "window_hours": TOKEN_WINDOW // 3600,
        "profiles": profiles_out,
        "processes": processes,
        "problems": problems,
        "totals": totals,
    }
    _CACHE[key] = (time.monotonic(), payload)
    _bump(hit=False)
    return payload
