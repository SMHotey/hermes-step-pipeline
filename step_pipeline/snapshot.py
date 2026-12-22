# -*- coding: utf-8 -*-
"""Снимок состояния конвейера для UI и инструментов агента.

Всё читается из проекта и борды, ничего не меняется. Источники:
    gate.py --snapshot --json  планы, статус, следующий шаг, пауза, plan_mode — одним процессом
    gate.py --plans/--status, next_step.py --json  откат для старой копии движка в проекте
    kanban db (sqlite, ro)     карточки ролей
    файл плана                 хвост журнала

Снимок кэшируется в памяти процесса на CACHE_TTL секунд и инвалидируется отпечатком —
только `stat` (mtime_ns + size) файлов плана, каталога состояния и базы борды, плюс сам
`pipeline.json`. Содержимое файлов отпечаток не читает: это дешёвая проверка «менялось ли
что-то», а не второй проход по данным.

Ключ `overview` — вычисленное следствие кнопки «Тик» до нажатия: подпись действия, причина,
доступность (стоп-флаг выбранного плана и предпросмотр), простой из состояния плана и
прогресс закрыто/всего по файлам планов. Ради этого движок НЕ запускается: число шагов
разбирается по заголовкам файла плана, иначе сборка снимка подорожала бы на запуск на план
(критерий шага 3-S1 — не больше 20 запусков движка в минуту).

Ключ `rollout` — статус раскатки движка по реестру профиля (`rollout.status`): панель
рисует его готовыми строками и сама правила статуса не повторяет.
"""
from __future__ import annotations

import copy
import dataclasses
import datetime
import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

try:  # обычный путь — пакет плагина; __main__ — ручная проверка файлом
    from . import plan_accept
    from . import findings_view
    from . import plan_review_progress
    from . import plan_rounds
    from . import progress
    from . import project as proj
    from . import stats
except ImportError:  # pragma: no cover
    import plan_accept  # type: ignore[no-redef]
    import findings_view  # type: ignore[no-redef]
    import plan_review_progress  # type: ignore[no-redef]
    import plan_rounds  # type: ignore[no-redef]
    import progress  # type: ignore[no-redef]
    import project as proj  # type: ignore[no-redef]
    import stats  # type: ignore[no-redef]

CARD_COLUMNS = ("id", "title", "status", "assignee", "idempotency_key", "created_at",
                "started_at", "completed_at", "last_heartbeat_at", "current_run_id",
                "result", "last_failure_error", "tenant", "max_runtime", "max_runtime_seconds")
STAGE_LABELS = {"create_step": "заказ постановки", "create_review": "ревью",
                "create_fix": "правки после ревью", "close_step": "журнал и коммит",
                "create_rereview": "повторное ревью", "idle": "ждёт",
                "stop": "остановлен", "create_rereview_after_fix": "повторное ревью"}
ACTION_LABELS = {"create_step": "шаг", "create_prompt": "постановка", "create_review": "ревью",
                 "create_fix": "правки", "create_rereview": "ревью", "close_step": "журнал",
                 "idle": "ждёт", "stop": "стоп", "retry_pending": "довыкладка",
                 "hold_risk": "ручной допуск", "create_prompt_review": "ревью постановки",
                 "create_prompt_fix": "переписывание постановки", "tg_dialog": "диалог в Telegram",
                 # Вопросы шага (8-S5): ожидание и автовыбор рекомендации по таймауту.
                 "question": "ждёт ответа", "question_auto": "автоответ по таймауту",
                 # Разбор конвейеров режимом наблюдения (17-S9): строка без плана и шага
                 # несёт путь файла в поле `file` — панель открывает его через `/api/file`.
                 "observer_report": "разбор"}

# ─── лента действий (план 3 S9): история тиков из `state/history.jsonl` ───
HISTORY_FILE = "history.jsonl"      # файл истории пишет страж, панель только читает
METRICS_FILE = "metrics.jsonl"      # журнал попыток шага пишет страж (17-S1), панель читает
HEALTH_FILE = "health.json"         # витрину здоровья пишет тик стража (24-S1), панель читает
EVENTS_LIMIT = 200                  # строк ленты в снимке: свежие сверху
CARD_ID_RE = re.compile(r"t_[0-9a-f]{6,}")     # карточка в тексте действия
EVENT_FLAGS = {"stop": "bad", "create_fix": "warn"}   # подсветка строки ленты (D4)

CACHE_TTL = 2.5          # секунд: снимок не старше этого отдаётся из памяти
CACHE_LIMIT = 8          # ключей: проект × план × предпросмотр × борда

# Причины действий, у которых страж причину не пишет: `create_step` разбирается отдельно —
# там причина зависит от наличия постановки.
ACTION_REASONS = {
    "create_review": "шаг закрыт исполнителем — страж закажет ревью",
    "create_fix": "ревью вернуло правки — страж закажет круг правок",
    "create_rereview": "вердикт REQUEST_CHANGES при закрытии — страж закажет повторное ревью",
    "close_step": "вердикт APPROVE — страж запишет строку журнала и закоммитит шаг",
    "retry_pending": "есть отложенный коммит — страж повторит выкладку",
    "hold_risk": "шаг помечен риском — страж поставит ручной допуск владельца",
}

# Эффект действия для подписи кнопки «Тик»: подпись читает владелец, поэтому у каждого
# действия стража русское существительное, а не ключ решения.
EFFECT_LABELS = {"create_step": "шаг", "create_prompt": "постановка", "create_review": "ревью",
                 "create_rereview": "повторное ревью", "create_fix": "правки после ревью",
                 "create_rereview_after_fix": "повторное ревью", "close_step": "журнал и коммит",
                 "hold_risk": "допуск по риску", "retry_pending": "довыкладка",
                 "idle": "ждёт", "stop": "стоп"}
PROMPT_EFFECT = "заказ постановки"
NO_STEP_ACTIONS = ("idle", "stop")      # шаг в подпись не попадает

_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>\S.*?)\s*$")
_DEFAULT_STEP_ID = r"(?P<id>[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?)"

# Кэш процесса: ключ → (время сборки по monotonic, отпечаток источников, снимок).
_CACHE: dict[tuple, tuple[float, tuple, dict]] = {}
_CACHE_LOCK = threading.RLock()
# Сборки «в пути»: ключ → событие, которое выставят, когда сборка закончится. Даёт «одна
# сборка на ключ» без общего замка на время сборки: замок держится только на словарях,
# иначе одна заклинившая сборка (движок ждёт борду или чужой процесс) останавливала бы
# всю панель — 24.11.2026 `gate.py --plans` соседнего проекта провисел двадцать минут, и
# `/api/snapshot` перестал отвечать вовсе.
_INFLIGHT: dict[tuple, threading.Event] = {}
# Номер поколения: `clear_cache` его поднимает, чтобы сборка, начатая до сброса, не легла
# в кэш с устаревшими данными.
_GENERATION = 0
# Секунд: сколько ждать чужую сборку прежде чем перепроверить кэш.
BUILD_WAIT_SECONDS = 30.0

# Счётчики витрины `/api/metrics` (план 27 S1): попадания и промахи кэша снимка и число
# запусков движка сборками. Живут с начала процесса: `clear_cache` их не обнуляет.
_CACHE_HITS = 0
_CACHE_MISSES = 0
_ENGINE_RUNS = 0

# Батч-снимок (план 27, S2): признак «старый движок» и кэш дешёвой проверки текста
# установленной копии `gate.py` (`(mtime_ns, size)` → есть ли литерал `--snapshot`).
_OLD_ENGINE: set[tuple] = set()
_SNAPSHOT_CHECK: dict[str, tuple[tuple[int, int], bool]] = {}

# Кэш `git show` (план 25 S4, Д3): ключ `(root, sha, limit)` → результат. Только успешные
# ответы; наружу отдаётся глубокая копия, иначе вызывающий мутировал бы запись кэша.
_GIT_SHOW_CACHE: dict[tuple, dict] = {}
GIT_SHOW_CACHE_LIMIT = 32
# Кэш метрик цикла (план 25 S4, Д9): ключ `str(root)` → (отпечаток источников, метрики).
_CYCLE_CACHE: dict[str, tuple[tuple, dict]] = {}
# Кэш конфига проекта (план 25 S4, Д2): ключ `(root, mtime_ns, size)` → `pipeline.json`.
# `step_fingerprint` зовётся на каждый `/api/step`: пути `paths.*` нужны до `stat`, а
# читать и разбирать конфиг при неизменном файле — лишняя работа на запрос.
_CONFIG_CACHE: dict[tuple, dict] = {}


def cache_stats() -> dict:
    """Счётчики кэша снимка и запусков движка для витрины `/api/metrics` (копия под замком)."""
    with _CACHE_LOCK:
        return {"hits": _CACHE_HITS, "misses": _CACHE_MISSES, "engine_runs": _ENGINE_RUNS}


def _ro(path: Path) -> sqlite3.Connection | None:
    if not path.is_file():
        return None
    try:
        return sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    except sqlite3.Error:
        return None


def cards(db: Path, limit: int = 30, key_prefix: str | None = None) -> list[dict]:
    """Последние карточки борды или карточки по префиксу ключа идемпотентности.

    Схема читается по факту: колонки менялись между версиями. `key_prefix` — фильтр в
    SQL, а не окно «последние N задач»: иначе карточки старого шага выпадали из выборки
    (находка ревью 3-S3).

    Кроме колонок борды в словаре две готовые метки времени — `start` и `end`
    (`_card_times`): их рисует блок «Карточки ролей», страница метки не считает.
    """
    con = _ro(db)
    if con is None:
        return []
    try:
        present = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
        cols = [c for c in CARD_COLUMNS if c in present]
        if not cols:
            return []
        order = "created_at" if "created_at" in present else cols[0]
        where, args = "", ()
        if key_prefix:
            if "idempotency_key" not in present:
                return []
            escaped = (key_prefix.replace("\\", "\\\\").replace("%", "\\%")
                       .replace("_", "\\_"))
            where, args = " WHERE idempotency_key LIKE ? ESCAPE '\\'", (escaped + "%",)
        rows = con.execute(f"SELECT {', '.join(cols)} FROM tasks{where} ORDER BY {order} DESC"
                           f" LIMIT {int(limit)}", args).fetchall()
    except sqlite3.Error:
        return []
    finally:
        con.close()
    out = []
    for row in rows:
        card = dict(zip(cols, row))
        # Метки для блока «Карточки ролей» — готовыми строками: страница их только рисует.
        card["start"], card["end"] = _card_times(card)
        out.append(card)
    return out


def journal_tail(project: Path, plan_file: str | None, limit: int = 8) -> list[list[str]]:
    """Последние строки таблицы журнала (без шапки и разделителя)."""
    if not plan_file:
        return []
    path = Path(project) / plan_file
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    marker = (proj.read_config(project).get("markers") or {}).get("journal") or "журнал"
    start = None
    for index, line in enumerate(lines):
        if line.strip().startswith("#") and marker.lower() in line.strip().lower():
            start = index
            break
    if start is None:
        return []
    rows: list[list[str]] = []
    for line in lines[start + 1:]:
        stripped = line.strip()
        if stripped.startswith("#"):
            break
        if not stripped.startswith("|"):
            continue
        cells = [c.strip() for c in stripped.strip("|").split("|")]
        if not cells or set("".join(cells)) <= set("-: "):
            continue
        if cells and cells[0].lower() in ("дата", "date"):
            continue
        rows.append(cells)
    return rows[-int(limit):]


# ──────────────────────── лента действий (план 3 S9, D2-D4) ────────────────────────

def _ts(value) -> float | None:
    """Числовая метка времени или None: `bool`, строки и мусор меткой не считаются."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _card_times(card: dict) -> tuple[str, str]:
    """Начало и окончание работы карточки для блока «Карточки ролей».

    Начало — `started_at`, а у карточки, которая ещё не начиналась, — `created_at`:
    строка блока не остаётся без времени. Окончание — только `completed_at`; у карточки
    в работе его нет по определению, значит вторая метка пустая (D10 — пусто, не нули).
    `0` в колонке — тоже «метки нет»: иначе страница показала бы 1970 год.
    """
    start = _ts(card.get("started_at")) or _ts(card.get("created_at"))
    end = _ts(card.get("completed_at"))
    return _fmt_ts(start or None), _fmt_ts(end or None)


def _fmt_ts(ts, with_seconds: bool = False) -> str:
    """Метка времени по-русски: «05.11.2026 12:47»; нет метки — пусто, а не нули (D10)."""
    value = _ts(ts)
    if value is None:
        return ""
    try:
        return time.strftime("%d.%m.%Y %H:%M:%S" if with_seconds else "%d.%m.%Y %H:%M",
                             time.localtime(value))
    except (ValueError, OSError, OverflowError):
        return ""


def _history_file(root: Path, cfg: dict) -> Path:
    """Файл истории тиков: `<state_dir>/history.jsonl` (пишет страж, панель читает)."""
    return proj.state_dir(Path(root)) / HISTORY_FILE


def events(root: Path, cfg: dict) -> dict:
    """Лента действий стража: окно строк, счётчики и объяснение пустоты (D2).

    Движок не запускается и не импортируется (он вендорится в проект отдельно), поэтому
    правила валидности строки повторены здесь, как в `gate.history_lines`: объект JSON,
    числовой `ts`, непустой `action`. `total` — число ВАЛИДНЫХ записей всего файла,
    `bad` — битых, всего непустых строк в файле `total + bad`; окно `rows` — последние
    `EVENTS_LIMIT` валидных в обратном порядке (свежие сверху).
    """
    path = _history_file(root, cfg)
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"rows": [], "total": 0, "bad": 0, "limit": EVENTS_LIMIT,
                "note": ("истории ещё нет — страж запишет первую строку на первом "
                         "действии, лента появится сама")}
    valid: list[dict] = []
    bad = 0
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            bad += 1
            continue
        if not isinstance(record, dict) or _ts(record.get("ts")) is None \
                or not str(record.get("action") or ""):
            bad += 1
            continue
        valid.append(record)
    rows = [_event_row(record, root, cfg) for record in reversed(valid[-EVENTS_LIMIT:])]
    note = ""
    if not rows:
        note = (f"истории нет: файл есть, но валидных строк в нём нет (битых: {bad}) — "
                "страж перезапишет его на следующем действии"
                if text.strip() else
                "истории ещё нет — страж запишет первую строку на первом действии")
    return {"rows": rows, "total": len(valid), "bad": bad, "limit": EVENTS_LIMIT,
            "note": note}


def _event_row(record: dict, root: Path, cfg: dict) -> dict:
    """Строка ленты по D3: план, шаг, вид, подпись, текст, коммит, карточка, отчёт, флаг."""
    kind = str(record.get("action") or "")
    plan = str(record.get("plan") or "")
    step = str(record.get("step") or "")
    detail = str(record.get("detail") or "")
    card = CARD_ID_RE.search(detail)
    review = ""
    if plan and step:
        rel = (f"{((cfg.get('paths') or {}).get('reviews') or 'docs/reviews').rstrip('/')}"
               f"/{plan}-{step}.md")
        if (Path(root) / rel).is_file():
            review = rel
    # Разбор наблюдения (17-S9) живёт вне планов и шагов: его файл приходит полем
    # `report` записи истории. Берём только относительный путь внутри корня и только
    # существующий файл — панель открывает его через `/api/file`.
    file = ""
    report = str(record.get("report") or "").strip().replace("\\", "/")
    if report and not Path(report).is_absolute() and ".." not in Path(report).parts \
            and (Path(root) / report).is_file():
        file = report
    return {"ts": _ts(record.get("ts")),
            "at": str(record.get("at") or _fmt_ts(record.get("ts"), with_seconds=True)),
            "plan": plan, "step": step, "kind": kind,
            "label": ACTION_LABELS.get(kind, kind or "—"),
            "detail": detail,
            "commit": str(record.get("commit") or ""),
            "card": card.group(0) if card else "",
            "review": review,
            "file": file,
            "flag": EVENT_FLAGS.get(kind, "")}


#: Умолчание ожидания ответа на вопрос шага, секунды — то же число, что у движка
#: (`gate.ANSWER_TIMEOUT_DEFAULT`): панель показывает его, пока ключа нет в файле.
ANSWER_TIMEOUT_DEFAULT = 3600


def _answer_timeout(cfg: dict) -> int:
    """Секунды до автовыбора рекомендации по вопросу шага (`notify.answer_timeout`).

    Разбор тот же, что у движка: ноль — автовыбора нет, нечисло — умолчание, отрицательное
    приводится к нулю. Второго смысла у ключа нет, поэтому и правила те же.
    """
    raw_notify = cfg.get("notify")
    notify = raw_notify if isinstance(raw_notify, dict) else {}
    raw = notify.get("answer_timeout", ANSWER_TIMEOUT_DEFAULT)
    if isinstance(raw, bool):
        return ANSWER_TIMEOUT_DEFAULT
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return ANSWER_TIMEOUT_DEFAULT
    return value if value > 0 else 0


def telegram_state(project: Path) -> dict:
    """Настроены ли уведомления (значения секретов наружу не отдаются).

    Смотрим то же окружение, что получит движок: `.env` профиля драйвера проекта сильнее
    окружения процесса панели (`proj.profile_env`). Иначе панель показывала «токена нет»
    при живом токене в файле — тик при этом уже отправлял (0.20.1).
    """
    cfg = proj.read_config(project)
    notify = cfg.get("notify") or {}
    token_env = notify.get("token_env") or "STEP_PIPELINE_TELEGRAM_BOT_TOKEN"
    chat_env = notify.get("chat_env") or "STEP_PIPELINE_TELEGRAM_CHAT_ID"
    env = proj.engine_env(project)
    return {
        "enabled": bool(notify.get("enabled")),
        "token_set": bool(env.get(token_env)),
        "chat": env.get(chat_env) or "",
        "token_env": token_env,
        "chat_env": chat_env,
        "prefix": str(notify.get("prefix") or ""),
    }


def _stat_entry(label: str, path: Path) -> tuple:
    """Тройка отпечатка для пути: (метка, mtime_ns, size); нет пути — нули."""
    try:
        st = path.stat()
        return (label, st.st_mtime_ns, st.st_size)
    except OSError:
        return (label, 0, 0)


def _cached_config(root: Path) -> dict:
    """`pipeline.json` проекта из кэша по `(root, mtime_ns, size)` (план 25 S4, Д2).

    Перечитывается только когда `stat` конфига изменился: при неизменном файле
    `step_fingerprint` не читает и не разбирает его содержимое.
    """
    root = Path(root)
    path = root / "pipeline.json"
    try:
        st = path.stat()
    except OSError:
        return proj.read_config(root)
    key = (str(root), st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        cached = _CONFIG_CACHE.get(key)
    if cached is not None:
        return cached
    cfg = proj.read_config(root)
    with _CACHE_LOCK:
        for old in [item for item in _CONFIG_CACHE if item[0] == key[0]]:
            _CONFIG_CACHE.pop(old, None)
        _CONFIG_CACHE[key] = cfg
    return cfg


def fingerprint(root: Path, plan: str | None = None, preview: bool = False,
                board: str | None = None) -> tuple:
    """Отпечаток источников снимка: только `stat`, без чтения содержимого.

    Входят `pipeline.json`, `*.md` планов, отчёты ревью, файлы каталога состояния, файл
    борды, файл реестра профиля (в нём живёт статус раскатки) и сам ключ кэша (проект,
    план, предпросмотр, борда) — чтобы отпечатки разных планов одного проекта не совпали.
    Результат отсортирован: порядок обхода не влияет.
    """
    root = Path(root)
    cfg = proj.read_config(root)
    entries: list[tuple] = [_stat_entry("config", root / "pipeline.json")]
    plans_dir = root / ((cfg.get("paths") or {}).get("plans") or "docs/plans")
    try:
        plan_files = sorted(plans_dir.glob("*.md"))
    except OSError:
        plan_files = []
    entries.extend(_stat_entry("plan:" + path.name, path) for path in plan_files)
    try:
        draft_files = sorted((plans_dir / "drafts").glob("*.md"))
    except OSError:
        draft_files = []
    entries.extend(_stat_entry("draft:" + path.name, path) for path in draft_files)
    try:
        state_files = sorted(path for path in proj.state_dir(root).glob("*") if path.is_file())
    except OSError:
        state_files = []
    entries.extend(_stat_entry("state:" + path.name, path) for path in state_files)
    # Отчёты ревью: по ним считаются вердикт и счётчик находок в прогрессе, поэтому их
    # появление обязано поднимать отпечаток — иначе панель показала бы прошлый круг.
    reviews_dir = root / ((cfg.get("paths") or {}).get("reviews") or "docs/reviews")
    try:
        review_files = sorted(reviews_dir.glob("*.md"))
    except OSError:
        review_files = []
    entries.extend(_stat_entry("review:" + path.name, path) for path in review_files)
    entries.append(_stat_entry("board", proj.board_db(root, board)))
    # Статус раскатки движка (S8B) читается из реестра профиля, поэтому его `stat` входит
    # в отпечаток: иначе панель отдала бы статус прошлого жеста до истечения CACHE_TTL.
    entries.append(_stat_entry("registry", proj.projects_file()))
    # Конфиги ролей (19-S6): доверие и ключ провайдера читаются из `profiles/ИМЯ/config.yaml`,
    # поэтому `hermes -p reviewer skills trust` обязан поднимать отпечаток — иначе панель
    # показывала бы прошлое доверие до истечения SNAPSHOT_MAX_AGE. Берутся профили, которые
    # называет `pipeline.json` (значения `profiles` и `routing`), а не все на машине: `stat`
    # без чтения содержимого, как остальные источники.
    names: set[str] = set()
    raw_profiles = cfg.get("profiles")
    if isinstance(raw_profiles, dict):
        names.update(str(value).strip() for value in raw_profiles.values() if str(value).strip())
    raw_routing = cfg.get("routing")
    if isinstance(raw_routing, dict):
        names.update(str(value).strip() for value in raw_routing.values()
                     if isinstance(value, str) and value.strip())
    for name in sorted(names):
        entries.append(_stat_entry("profile:" + name, proj.profile_dir(name) / "config.yaml"))
    entries.extend([
        ("key:root", str(root), 0),
        ("key:plan", str(plan or ""), 0),
        ("key:preview", str(bool(preview)), 0),
        ("key:board", str(board or ""), 0),
    ])
    return tuple(sorted(entries))


def _git_head(root: Path) -> str:
    """HEAD репозитория из файлов `.git`, без запуска git (план 25 S4, Д2).

    `ref: refs/...` → содержимое `.git/refs/...`; ссылки нет — строка из `packed-refs`;
    отсоединённый HEAD — его sha; git нет или файл не читается — пустая строка.
    """
    try:
        git_dir = Path(root) / ".git"
        if git_dir.is_file():
            # Рабочее дерево `git worktree`: `.git` — файл `gitdir: путь`.
            text = git_dir.read_text(encoding="utf-8", errors="replace").strip()
            if not text.startswith("gitdir:"):
                return ""
            git_dir = (Path(root) / text.split(":", 1)[1].strip()).resolve()
        head = (git_dir / "HEAD").read_text(encoding="utf-8", errors="replace").strip()
        if not head:
            return ""
        if not head.startswith("ref:"):
            return head
        ref = head.split(":", 1)[1].strip()
        try:
            return (git_dir / ref).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            pass
        packed = (git_dir / "packed-refs").read_text(encoding="utf-8", errors="replace")
        for line in packed.splitlines():
            line = line.strip()
            if not line or line.startswith("#") or line.startswith("^"):
                continue
            parts = line.split()
            if len(parts) >= 2 and parts[1] == ref:
                return parts[0]
        return ""
    except OSError:
        return ""


def step_fingerprint(root: Path, plan_id, step_id, board: str | None = None) -> tuple:
    """Отпечаток источников экрана шага: только `stat` и HEAD, без чтения и git (Д2).

    Входят всё, что читает `step_detail` и ответ `/api/step`: конфиг, файл плана,
    постановка, отчёты ревью шага и плана, реестр находок плана и реестр находок шага
    (`step-{план}-{ШАГ}-findings.md`), файлы состояния и прогоны шага, борда, строка HEAD
    и сам ключ (проект, план, шаг, борда). Список отсортирован. Содержимое конфига
    берётся из кэша по `(mtime_ns, size)`: пути `paths.*` нужны до `stat`, а сам
    `pipeline.json` входит в отпечаток отдельной записью `config`.
    """
    root = Path(root)
    cfg = _cached_config(root)
    paths = cfg.get("paths") or {}
    plan = str(plan_id or "").strip()
    if plan.isdecimal():
        plan = str(int(plan))
    step = str(step_id or "").strip().upper()
    reviews_dir = root / str(paths.get("reviews") or "docs/reviews")
    entries: list[tuple] = [_stat_entry("config", root / "pipeline.json")]
    plan_file = _plan_file_of(root, cfg, plan)
    entries.append(_stat_entry("plan", plan_file) if plan_file is not None
                   else ("plan", 0, 0))
    prompt = _prompt_file(root, cfg, plan, step)
    entries.append(_stat_entry("prompt", prompt) if prompt is not None else ("prompt", 0, 0))
    entries.append(_stat_entry("review-step", reviews_dir / f"{plan}-{step}.md"))
    entries.append(_stat_entry("review-plan", reviews_dir / f"plan-{plan}.md"))
    entries.append(_stat_entry("plan-findings", reviews_dir / f"plan-{plan}-findings.md"))
    # Реестр находок шага читает `_step_findings_view` по исходному номеру плана.
    raw_plan = str(plan_id or "").strip()
    entries.append(_stat_entry("step-findings",
                               reviews_dir / f"step-{raw_plan}-{step}-findings.md"))
    state = proj.state_dir(root)
    try:
        state_files = sorted(path for path in state.glob("*") if path.is_file())
    except OSError:
        state_files = []
    entries.extend(_stat_entry("state:" + path.name, path) for path in state_files)
    try:
        run_files = sorted((state / "runs").glob(f"plan-{plan}-{step}-*"))
    except OSError:
        run_files = []
    entries.extend(_stat_entry("run:" + path.name, path) for path in run_files)
    entries.append(_stat_entry("board", proj.board_db(root, board)))
    entries.append(("git-head", _git_head(root), 0))
    entries.extend([
        ("key:root", str(root), 0),
        ("key:plan", plan, 0),
        ("key:step", step, 0),
        ("key:board", str(board or ""), 0),
    ])
    return tuple(sorted(entries))


def _cycle_fingerprint(root: Path, cfg: dict, plan: str | None, preview: bool,
                       board: str | None) -> tuple:
    """Отпечаток источников метрик цикла: отпечаток снимка плюс артефакты разведки (Д9)."""
    entries = list(fingerprint(root, plan, preview, board))
    research = root / str((cfg.get("paths") or {}).get("research") or "docs/research")
    try:
        files = sorted(research.glob("*.md"))
    except OSError:
        files = []
    entries.extend(_stat_entry("research:" + path.name, path) for path in files)
    return tuple(sorted(entries))


def clear_cache() -> None:
    """Очистить кэш снимков: тестам для изоляции, действиям — как страховка после записи.

    Заодно снимается кэш строк планов (`panel_pause.plans`): снимок берёт их оттуда, и
    после жеста панели (или правки `cron.json`, которого нет в отпечатке) старая строка
    иначе пережила бы сброс и панель показала бы прошлое действие. Импорт ленивый —
    `panel_pause` импортирует этот модуль.
    """
    global _GENERATION
    with _CACHE_LOCK:
        _CACHE.clear()
        _GENERATION += 1
        # Признак старого движка и кэш проверки его текста тоже сбрасываются: следующий
        # снимок снова пробует `--snapshot` (счётчики S1 не трогаем — они с начала процесса).
        _OLD_ENGINE.clear()
        _SNAPSHOT_CHECK.clear()
        _GIT_SHOW_CACHE.clear()
        _CYCLE_CACHE.clear()
        _CONFIG_CACHE.clear()
    try:
        from . import panel_pause
    except ImportError:          # pragma: no cover - ручной запуск файлом
        import panel_pause  # type: ignore[no-redef]
    panel_pause.clear_cache()


def _prompt_file(root: Path, cfg: dict, plan_id, step_id) -> Path | None:
    """Постановка шага: `<prompts_dir>/<дата>_<план>-<шаг>_prompt.md` (дата в имени любая).

    Тот же поиск, что у стража (`gate.py:prompt_rel`): панель показывает состояние
    постановки, но своего представления о её имени не заводит.
    """
    plan_id, step_id = str(plan_id or ""), str(step_id or "")
    if not plan_id or not step_id:
        return None
    folder = Path(root) / str((cfg.get("paths") or {}).get("prompts") or "docs/prompts")
    if not folder.is_dir():
        return None
    matches = sorted(folder.glob(f"*_{plan_id}-{step_id}_prompt.md"))
    return matches[-1] if matches else None


def _relative(root: Path, path: Path | None) -> str:
    """Путь для показа: относительно проекта, если он внутри проекта."""
    if path is None:
        return ""
    try:
        return Path(path).relative_to(Path(root)).as_posix()
    except ValueError:
        return str(path)


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(индекс строки, уровень, заголовок) по всем заголовкам файла плана."""
    found: list[tuple[int, int, str]] = []
    for index, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match:
            found.append((index, len(match.group("hashes")), match.group("title")))
    return found


def _section_end(found: list[tuple[int, int, str]], pos: int, limit: int) -> int:
    """Первый заголовок того же или более высокого уровня — граница раздела."""
    level = found[pos][1]
    for index in range(pos + 1, len(found)):
        if found[index][1] <= level:
            return found[index][0]
    return limit


def _is_step_title(step_re: re.Pattern, title: str) -> bool:
    """Заголовок шага: идентификатор по `step_id_regex`, затем точка и название."""
    match = step_re.match(title)
    if not match:
        return False
    rest = title[match.end():].strip()
    return rest.startswith(".") and bool(rest[1:].strip())


def _steps_total(root: Path, cfg: dict, plan_rel: str) -> int:
    """Число шагов плана по файлу: раздел с маркером шагов и заголовки `### <ШАГ>. название`.

    Повторяет разбор движка (`next_step.plan_steps`), но без запуска движка: сборка снимка
    не имеет права добавлять запуски (критерий шага 3-S1). Нет файла, раздела или
    совпадений — 0.
    """
    if not plan_rel:
        return 0
    try:
        lines = (Path(root) / plan_rel).read_text(encoding="utf-8",
                                                 errors="replace").splitlines()
    except OSError:
        return 0
    marker = str((cfg.get("markers") or {}).get("steps") or "шаг").lower()
    try:
        step_re = re.compile(str(cfg.get("step_id_regex") or _DEFAULT_STEP_ID))
    except re.error:
        return 0
    found = _headings(lines)
    span = None
    for pos, (index, level, title) in enumerate(found):
        if level >= 2 and marker in title.lower():
            span = (index, _section_end(found, pos, len(lines)))
            break
    if span is None:
        return 0
    return sum(1 for index, _level, title in found
               if span[0] < index < span[1] and _is_step_title(step_re, title))


def drafts(root: Path, cfg: dict) -> list[dict]:
    """Черновики планов для панели: номер, файл, заголовок и число шагов.

    Список — только чтение; утверждение идёт отдельным действием
    (`POST /api/plan/accept`), потому что оно переносит файл и пишет запись состояния.
    """
    try:
        rows = plan_accept.list_drafts(root)
    except Exception:                                        # noqa: BLE001 - снимок не падает
        return []
    out: list[dict] = []
    for row in rows:
        item = dict(row)
        item["steps_total"] = _steps_total(root, cfg, item.get("file") or "")
        out.append(item)
    return out


def _duration(seconds) -> str:
    """Длительность по-русски: «4 ч 10 мин», «4 ч», «45 мин», «меньше минуты».

    Формат — как у стража (`gate.py:_ago`); копия нужна потому, что движок вендорится в
    проект и импортировать его из плагина нельзя (D5).
    """
    try:
        total = max(0, int(seconds))
    except (TypeError, ValueError):
        return "меньше минуты"
    hours, minutes = total // 3600, total % 3600 // 60
    if hours and minutes:
        return f"{hours} ч {minutes} мин"
    if hours:
        return f"{hours} ч"
    if minutes:
        return f"{minutes} мин"
    return "меньше минуты"


def _fmt_ms(ms) -> str:
    """Время метрики по-русски: «12,5 с» до минуты, «5,2 мин» до часа, дальше «1 ч 4 мин».

    Формат — требование шага 17-S1 к строке карточки; панель его только печатает, поэтому
    правило живёт здесь, а не в разметке.
    """
    try:
        seconds = max(0.0, float(ms) / 1000.0)
    except (TypeError, ValueError):
        seconds = 0.0
    if seconds < 60:
        return f"{seconds:.1f}".replace(".", ",") + " с"
    if seconds < 3600:
        return f"{seconds / 60:.1f}".replace(".", ",") + " мин"
    total = int(round(seconds / 60))
    return f"{total // 60} ч {total % 60} мин"


def _metric_int(value) -> int:
    """Целое из поля строки метрики; мусор и `None` — ноль, а не исключение."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def _metrics_by_card(root: Path) -> dict[str, list[dict]]:
    """Строки `state/metrics.jsonl` по номеру карточки (17-S1).

    Движок в панель не импортируется (D5 стража), поэтому файл читается здесь своим
    разбором: JSONL, битые и чужие строки пропускаются. Нет файла, каталога или строки
    без карточки — пустой словарь: экран отвечает на вопрос «что было», а не падает.
    """
    path = proj.state_dir(Path(root)) / METRICS_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {}
    result: dict[str, list[dict]] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if not isinstance(row, dict):
            continue
        card_id = str(row.get("card") or "")
        if card_id:
            result.setdefault(card_id, []).append(row)
    return result


def _metrics_summary(rows: list[dict]) -> dict:
    """Свод метрики по карточке шага: попытки, фазы, имена инструментов, чем кончилась.

    Суммы — по всем попыткам карточки: вопрос экрана «сколько шаг стоил», а не «сколько
    стоила последняя попытка». `killed_by` — из последней строки: это исход последней
    попытки, и он один на карточку.
    """
    if not rows:
        return {}
    tools: dict[str, int] = {}
    for row in rows:
        pairs = row.get("tools_ms") if isinstance(row.get("tools_ms"), dict) else {}
        for name, value in pairs.items():
            tools[str(name)] = tools.get(str(name), 0) + _metric_int(value)
    last = rows[-1]
    return {
        "attempts": len(rows),
        "model_ms": sum(_metric_int(row.get("model_ms")) for row in rows),
        "tools_ms": tools,
        "tools_total_ms": sum(tools.values()),
        "tool_timeouts": sum(_metric_int(row.get("tool_timeouts")) for row in rows),
        "wall_ms": sum(_metric_int(row.get("wall_ms")) for row in rows),
        "killed_by": str(last.get("killed_by") or "none"),
    }


def _metrics_text(summary: dict) -> str:
    """Одна строка метрики для карточки шага; свода нет — пустая строка.

    Состав — контракт шага 17-S1: `попыток N` (когда попыток больше одной), время модели,
    время инструментов с тремя самыми дорогими именами, число таймаутов (когда не ноль) и
    чем кончилась последняя попытка.
    """
    if not summary:
        return ""
    parts: list[str] = []
    attempts = _metric_int(summary.get("attempts"))
    if attempts > 1:
        parts.append(f"попыток {attempts}")
    parts.append(f"модель {_fmt_ms(summary.get('model_ms'))}")
    tools = summary.get("tools_ms") if isinstance(summary.get("tools_ms"), dict) else {}
    top = sorted(((str(name), _metric_int(value)) for name, value in tools.items()),
                 key=lambda item: -item[1])[:3]
    named = ", ".join(f"{name} {_fmt_ms(ms)}" for name, ms in top if ms > 0)
    total = f"инструменты {_fmt_ms(summary.get('tools_total_ms'))}"
    parts.append(f"{total} ({named})" if named else total)
    timeouts = _metric_int(summary.get("tool_timeouts"))
    if timeouts:
        parts.append(f"таймаутов {timeouts}")
    killed = str(summary.get("killed_by") or "")
    if killed == "runtime":
        parts.append("убита по лимиту")
    elif killed == "review":
        parts.append("остановлена ревью")
    return ", ".join(parts)


def _plan_state(root: Path, plan_id) -> dict:
    """Состояние плана из `state_dir/plan_N_state.json`; нет файла или битый — пустой словарь."""
    if str(plan_id or "") == "":
        return {}
    path = proj.state_dir(Path(root)) / f"plan_{plan_id}_state.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _plan_stop(root: Path, plan_id) -> dict:
    """Стоп-флаг плана из `state_dir/plan_N_stop.json`; его наличие — не повод гасить допуск."""
    if str(plan_id or "") == "":
        return {}
    path = proj.state_dir(Path(root)) / f"plan_{plan_id}_stop.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _fix_rounds(card_list: list[dict], plan_id, step_id) -> int:
    """Кругов правок по шагу: карточки с ключом `planloop:<план>:<шаг>:fix:` (D7)."""
    if not plan_id or not step_id:
        return 0
    prefix = f"planloop:{plan_id}:{str(step_id).upper()}:fix:"
    return sum(1 for card in card_list or []
               if str(card.get("idempotency_key") or "").startswith(prefix))


def _plan_stopped(row: dict) -> bool:
    """Остановлен ли план: по решению стража (`state`), а не по остаточному стоп-файлу (S2A).

    Движок копии проекта может быть старее и поля `state` не знать — тогда работает
    прежнее правило «есть стоп-файл».
    """
    state = row.get("state")
    return state == "stopped" if state else bool(row.get("stop"))


def _engine_parts() -> tuple[Any, Any, Any] | None:
    """Конфигурация, страж и реестр движка для сборщика отказа — импорт ленивый.

    `engine/gate.py` тянет за собой весь движок (≈1 с), а нужен он только когда у
    выбранного плана есть признак «вне ведения»: панель платит за импорт один раз в
    процессе (модули кэшируются), CLI и предпросмотр — не платят вовсе.
    """
    try:
        from .engine import config as engine_config
        from .engine import gate as engine_gate
        from .engine import registry as engine_registry
    except ImportError:  # pragma: no cover - движка рядом нет: отказ не собирается
        return None
    return engine_config, engine_gate, engine_registry


#: Строки раздела «Роли» (план 19, S6): метка шага и подпись по-русски. Порядок —
#: контракт шага, страница и тест сверяют его как есть. Метка шага не является ключом
#: вида карточки движка (`gate.PLAN_REVIEW_KEY` = `planreview`): это слово для таблицы.
ROLE_KINDS = (
    ("step", "Исполнение шага и правки"),
    ("prompt", "Постановка шага и переписывание"),
    ("review", "Ревью шага и постановки"),
    ("scout", "Разведка"),
    ("plan_review", "Ревью плана"),
    ("plan_fix", "Правка плана"),
)
ROLE_PREVIEW_NOTE = "предпросмотр — только чтение: доверие и ключ профиля не проверяются"

#: Замок подмены окружения на время чтения конфигурации в предпросмотре: `os.environ`
#: общий на процесс, а панель обслуживает запросы в потоках.
_ASSUME_DEFAULTS_LOCK = threading.Lock()


def _engine_config_load(engine_config: Any, root: Path, preview: bool) -> Any:
    """Конфигурация проекта для строк ролей; в предпросмотре — с умолчаниями движка.

    Обычный путь — `config.load(root)`. Предпросмотр показывает проект, которого может
    не быть на диске: файла `pipeline.json` там нет, и движок читает умолчания только
    по переменной окружения `PIPELINE_ASSUME_DEFAULTS` — так же поступает панель,
    запуская движок подпроцессом. Переменная возвращается в прежнее значение сразу,
    иначе соседний запрос увидел бы умолчания вместо конфигурации проекта.
    """
    if not preview or (Path(root) / proj.MARKER).is_file():
        return engine_config.load(root)
    with _ASSUME_DEFAULTS_LOCK:
        previous = os.environ.get("PIPELINE_ASSUME_DEFAULTS")
        os.environ["PIPELINE_ASSUME_DEFAULTS"] = "1"
        try:
            return engine_config.load(root)
        finally:
            if previous is None:
                os.environ.pop("PIPELINE_ASSUME_DEFAULTS", None)
            else:
                os.environ["PIPELINE_ASSUME_DEFAULTS"] = previous


def _role_access(profile: str, root: Path, preview: bool) -> dict:
    """Доверие проекту и ключ провайдера для строки роли — тремя различимыми формами.

    `True`/`False` — проверено; `None` — не проверялось (предпросмотр или профиля нет
    на машине), причина в `note`. Выдуманного `False` нет: «не доверен» и «не
    проверяли» — разные вещи, и страница показывает их по-разному.
    """
    if not profile:
        return {"trusted": None, "trust_command": "", "has_key": None, "provider": "",
                "note": "профиль не определён — доверие и ключ не проверялись"}
    command = f'hermes -p {profile} skills trust "{Path(root)}"'
    if preview:
        return {"trusted": None, "trust_command": command, "has_key": None,
                "provider": "", "note": ROLE_PREVIEW_NOTE}
    try:  # ленивый импорт: мастер тянет за собой движок, панели он нужен только здесь
        from . import setup_flow
    except ImportError:  # pragma: no cover - ручной запуск файлом
        import setup_flow  # type: ignore[no-redef]
    try:
        config_path = proj.profile_dir(profile) / "config.yaml"
    except Exception as exc:                                    # noqa: BLE001 - показываем в UI
        return {"trusted": None, "trust_command": command, "has_key": None, "provider": "",
                "note": f"каталог профилей не читается: {exc}"}
    if not config_path.is_file():
        return {"trusted": None, "trust_command": command, "has_key": None, "provider": "",
                "note": f"профиля {profile} нет на машине — доверие и ключ не проверялись"}
    has_key, provider = setup_flow.has_saved_credential(profile)
    return {"trusted": setup_flow.is_project_trusted(profile, root), "trust_command": command,
            "has_key": has_key, "provider": provider, "note": ""}


def roles(root: Path, cfg: dict | None = None, preview: bool = False) -> tuple[list[dict], str]:
    """Строки раздела «Роли»: шесть видов карточек — профиль, скиллы, лимит, доступ.

    Правила роль→профиль, скиллы и лимиты берутся у движка плагина (`config` и `gate`),
    а не переписываются здесь: второй экземпляр карты молча разошёлся бы со стражем.
    Доверие и ключ провайдера читает `setup_flow` — панель только показывает.

    Возвращает `(строки, причина)`: причина непустая — строк нет, и снимок кладёт её
    в `errors`, а не падает. Поле `kind` — метка шага для таблицы; `routes` заполнено
    только у шага (пары «предметка → профиль» из `routing`).
    """
    parts = _engine_parts()
    if parts is None:
        return [], "роли: движок плагина недоступен — строки ролей не собраны"
    engine_config, engine_gate, _registry = parts
    try:
        engine_cfg = _engine_config_load(engine_config, root, preview)
        routes = engine_config.routing_map(engine_cfg)
    except engine_config.ConfigError as exc:
        return [], f"роли: {exc}"
    raw_cfg = cfg if isinstance(cfg, dict) else proj.read_config(root)
    raw_profiles = raw_cfg.get("profiles") if isinstance(raw_cfg.get("profiles"), dict) else {}
    declared = {str(value).strip() for value in raw_profiles.values() if str(value).strip()}
    source = {
        "step": (engine_cfg.driver, engine_cfg.step_skills, engine_cfg.step_runtime),
        "prompt": (engine_cfg.prompter, engine_cfg.prompt_skills, engine_cfg.prompt_runtime),
        "review": (engine_cfg.reviewer, engine_cfg.review_skills, engine_cfg.review_runtime),
        "scout": (engine_gate.scout_profile(engine_cfg), engine_gate.scout_skills(engine_cfg),
                  engine_gate.scout_runtime(engine_cfg)),
        "plan_review": (engine_gate.plan_review_profile(engine_cfg),
                        engine_gate.plan_review_skills(engine_cfg),
                        engine_gate.plan_review_runtime(engine_cfg)),
        "plan_fix": (engine_gate.plan_fix_profile(engine_cfg),
                     engine_gate.plan_fix_skills(engine_cfg),
                     engine_gate.plan_fix_runtime(engine_cfg)),
    }
    rows: list[dict] = []
    for kind, title in ROLE_KINDS:
        profile, skills, limit = source[kind]
        profile = str(profile or "")
        skill_list = [str(item) for item in skills or ()]
        rows.append({
            "kind": kind,
            "title": title,
            "profile": profile,
            "declared": profile in declared,
            "routes": ([{"area": str(area), "profile": str(target)}
                        for area, target in routes.items()] if kind == "step" else []),
            "skills": skill_list,
            "limit": str(limit or ""),
            "budget": dict(engine_cfg.budgets.get(kind) or {}),
            **_role_access(profile, Path(root), preview),
        })
    return rows, ""


def tick_refusal(root: Path, plan_id: str) -> str | None:
    """Строка отказа тику по адресу плана вне ведения — или `None`, когда отказывать не за что.

    Порядок проверок повторяет ветку `--run --plan` движка: номер плана (`normalize`),
    наличие плана с журналом (`registry.get`), ведение (`registry.driven_ids`) и только
    потом готовый текст (`gate.not_driven_refusal`). Поэтому панель отказывает ровно тем
    планам, которым откажет `--run --plan`: опечатка в номере остаётся «план не найден»
    от движка, а не советом «включить в driven_plans». Движок подпроцессом не зовётся —
    конфигурация и каталог планов читаются в процессе панели (критерий «не больше 20
    запусков движка в минуту» про подпроцесс).

    `None` — ведение вопроса не поднимает: план ведётся, номера нет среди планов с
    распознанным журналом, `pipeline.json` не читается или движка рядом нет. Тогда
    действует прежний путь: `--run` ответит сам.
    """
    parts = _engine_parts()
    if parts is None:
        return None
    engine_config, engine_gate, engine_registry = parts
    try:
        cfg = engine_config.load(root)
    except engine_config.ConfigError:
        return None
    # `PIPELINE_PLANS` движок получает из окружения подпроцесса (`proj.engine_env`: окружение
    # панели плюс `.env` профиля драйвера), а `config.load` читает только `os.environ`.
    # Значение берём там же, где движок; пустое — «как в файле» (правило `config._env_list`).
    raw = str(proj.engine_env(root).get("PIPELINE_PLANS") or "")
    from_env = tuple(part.strip() for part in raw.split(",") if part.strip())
    if from_env:
        cfg = dataclasses.replace(cfg, driven=from_env)
    try:
        want = engine_registry.normalize(plan_id)
        engine_registry.get(cfg, want)
        if want in engine_registry.driven_ids(cfg):
            return None
    except engine_registry.PlanNotFound:
        return None
    return engine_gate.not_driven_refusal(cfg, want)


def _overview(root: Path, cfg: dict, out: dict) -> dict:
    """Экран «Обзор»: что произойдёт при Тик — подпись, причина, доступность, простой, прогресс.

    Всё считается здесь, чтобы подпись и запрет нажатия проверялись питоном, а страница
    оставалась рисовальщиком (D1). Имена полей — ровно те, что читает страница (D4); движок
    ради обзора не запускается: число шагов берётся из файлов планов.
    """
    decision = out.get("decision") or {}
    package = out.get("package") or {}
    plan_row = out.get("plan") or {}
    plan_id = str(plan_row.get("id") or "")
    action = str(decision.get("action") or "")
    raw_data = decision.get("data")
    data: dict = raw_data if isinstance(raw_data, dict) else {}
    raw_next = package.get("next")
    next_step: dict = raw_next if isinstance(raw_next, dict) else {}
    step = str(decision.get("step") or data.get("id") or next_step.get("id") or "").upper()

    prompt = _prompt_file(root, cfg, plan_id, step)
    prompt_rows = {"exists": prompt is not None, "path": _relative(root, prompt)}

    # «Заказ постановки» и «шаг» приходят одним действием `create_step` — различает их
    # только факт наличия постановки (D2).
    effect = EFFECT_LABELS.get(action, action)
    if action == "create_step" and out.get("require_prompt", True) and not prompt_rows["exists"]:
        effect = PROMPT_EFFECT
    if not action:
        tick_label = "Тик: —"
    elif step and action not in NO_STEP_ACTIONS:
        tick_label = f"Тик: {effect} {step}"
    else:
        tick_label = f"Тик: {effect}"

    reason = str(decision.get("reason") or "")
    if not reason:
        if action == "create_step" and step:
            reason = (f"постановка шага {step} на месте — страж закажет карточку шага"
                      if prompt_rows["exists"] else
                      f"нет постановки шага {step} — страж закажет её у роли промптера "
                      f"и остановится до появления файла")
        elif action == "create_prompt" and step:
            reason = f"нет постановки шага {step} — страж закажет её у роли промптера"
        else:
            reason = ACTION_REASONS.get(action, "")

    # Стоп — только у ВЫБРАННОГО плана: действия панели адресованы ему, чужой стоп не
    # должен глушить кнопку (D3).
    chosen = next((row for row in out.get("plans") or []
                   if str(row.get("id")) == plan_id), None)
    # Остаточный стоп-файл не делает план остановленным: статус берётся из строки плана
    # (`state`), иначе кнопка «Тик» гасла бы там, где страж уже идёт (S2A, R7).
    stop_row = (chosen or {}).get("stop") or None
    if not _plan_stopped(chosen or {}):
        stop_row = None
    stop = None
    if stop_row:
        stop = {"kind": str(stop_row.get("kind") or "owner"),
                "reason": str(stop_row.get("reason") or ""),
                "at": str(stop_row.get("at") or "")}

    tick_available, disabled_reason = True, ""
    if out.get("preview"):
        tick_available = False
        disabled_reason = ("предпросмотр — только чтение: поставь конвейер в проект "
                           "(`hermes pipeline setup`)")
    else:
        # План вне ведения важнее стопа: снятый стоп адресный тик всё равно не пустит
        # (движок отказывает, S1), поэтому кнопка объясняет ведение. Признак берётся из
        # строки плана (его считает страж), текст — из сборщика движка: у закрытого плана
        # причина строки говорит о закрытости, и пересказывать её как причину отказа нельзя.
        refusal = (tick_refusal(root, plan_id)
                   if (chosen or {}).get("driven") is False else "")
        if refusal:
            tick_available = False
            disabled_reason = refusal
        elif stop:
            tick_available = False
            where = f" (с {stop['at']})" if stop["at"] else ""
            disabled_reason = (f"стоп-флаг ({stop['kind']}): "
                               f"{stop['reason'] or 'причина не записана'}{where}; снять: "
                               f"кнопка «Продолжить» или `python .pipeline/gate.py --resume`")

    # Простой читается из состояния плана (`waiting_since` пишет сторож), а не из карточки:
    # карточка живёт минуты, простой — часы.
    state = _plan_state(root, plan_id)
    since = state.get("waiting_since")
    waiting = None
    if isinstance(since, (int, float)) and not isinstance(since, bool):
        seconds = max(0, int(time.time() - float(since)))
        waiting = {"seconds": seconds, "text": _duration(seconds),
                   "reason": str(state.get("waiting_reason") or "")}

    risk = str(next_step.get("risk") or data.get("risk") or "")

    progress: list[dict] = []
    for row in out.get("plans") or []:
        # `driven` уже посчитан стражем (`engine/gate.py`): снимок ничего не выводит заново,
        # и снятый с ведения план полосы в «Обзоре» не получает.
        if not row.get("driven"):
            continue
        progress.append({
            "id": str(row.get("id")),
            "closed": int(row.get("closed") or 0),
            "total": _steps_total(root, cfg, str(row.get("file") or "")),
            "driven": bool(row.get("driven")),
            "next": str(row.get("next") or ""),
            "stop": _plan_stopped(row),
        })

    return {"action": action, "step": step, "prompt": prompt_rows, "tick_label": tick_label,
            "reason": reason, "stop": stop, "tick_available": tick_available,
            "tick_disabled_reason": disabled_reason, "waiting": waiting,
            "fix_rounds": _fix_rounds(out.get("cards") or [], plan_id, step), "risk": risk,
            # Круги текущего шага по причинам (13-S5, §4.5): числа считает `stats` тем же
            # правилом, что и метрика цикла, — вторая копия разбора истории недопустима.
            # `fix_rounds` остаётся: он по карточкам доски, история его не заменяет.
            "rounds_cause": stats.step_round_causes(root, cfg, plan_id, step),
            "progress": progress,
            # Задел под бейдж критичных проблем шага S5 (D8): проверки здесь не запускаются.
            "checks": None}


# ───────────────────────────── экран «Шаг» (план 3 S3) ─────────────────────────────

STEP_LINES = 200                        # строк на блок экрана «Шаг»
CARD_TEXT_LIMIT = 2000                  # символов результата карточки: с пометкой обрезки
FINDING_TEXT_LIMIT = 1200               # символов текста одной находки: с пометкой обрезки
TEXT_SUFFIXES = (".md", ".txt", ".json", ".py", ".html", ".css", ".js", ".yaml", ".yml",
                 ".toml", ".ini", ".cfg")
# Вердикт и коммит разбираются теми же выражениями, что у стража (`gate.py`): копия нужна
# потому, что движок вендорится в проект и импортировать его из плагина нельзя (D5).
_VERDICT_RE = re.compile(r"^#{0,4}\s*ВЕРДИКТ\s*:\s*(APPROVE|REQUEST_CHANGES)\s*$",
                         re.IGNORECASE | re.MULTILINE)
_COMMIT_RE = re.compile(r"коммит\S*\s*`([0-9a-f]{7,40})`", re.IGNORECASE)
_SHA_RE = re.compile(r"^[0-9a-f]{7,40}$")
_WIN_ABS_RE = re.compile(r"^[A-Za-z]:")
_BULLET_RE = re.compile(r"^\s*[-*]\s+(?P<text>.+?)\s*$")
_LABEL_RE = re.compile(r"^(?P<label>[^:=]{1,24}?)\s*[:=]\s*(?P<value>.*)$")
_TICK_RE = re.compile(r"`([^`]+)`")


class UnsafePath(ValueError):
    """Путь за пределы проекта или не показываемый файл: панель такое не читает."""


def _observer_report(parts: list[str]) -> bool:
    """Файл разбора наблюдения: единственное, что панель читает из `.pipeline/`.

    Отчёт режима наблюдения лежит рядом с состоянием (Д8 постановки 17-S9), а `safe_path`
    иначе отказывает любому служебному пути. Исключение узкое: ровно каталог
    `.pipeline/state/observer/` и ровно файлы `report-*.md` — состояние планов, `.env`
    и `.git` по-прежнему не показываются.
    """
    return (len(parts) == 4 and parts[0] == ".pipeline" and parts[1] == "state"
            and parts[2] == "observer" and parts[3].startswith("report-")
            and parts[3].endswith(".md"))


def safe_path(root: Path | str, rel: str | None) -> Path:
    """Файл строго внутри корня проекта.

    Отклоняются абсолютные пути, `..`, точки (`.env`, `.git/…`) и симлинки, ведущие
    наружу: экран «Шаг» показывает только файлы проекта — это контракт шага 3-S3.
    """
    base = Path(root).resolve()
    raw = str(rel or "").strip().replace("\\", "/")
    if not raw:
        raise UnsafePath("пустой путь")
    if raw.startswith(("/", "~")) or _WIN_ABS_RE.match(raw):
        raise UnsafePath(f"путь вне корня проекта: {raw}")
    parts = [part for part in raw.split("/") if part not in ("", ".")]
    if ".." in parts:
        raise UnsafePath(f"путь вне корня проекта: {raw}")
    # Схема (`file:///C:/…`, `file:/…`) — не путь проекта: без этой проверки она
    # разрешалась в несуществующее имя внутри корня и давала 404 вместо отказа.
    if parts and ":" in parts[0]:
        raise UnsafePath(f"путь вне корня проекта: {raw}")
    if any(part.startswith(".") for part in parts) and not _observer_report(parts):
        raise UnsafePath(f"служебный файл не показывается: {raw}")
    try:
        real = base.joinpath(*parts).resolve()
    except OSError as exc:
        raise UnsafePath(f"путь не разрешается: {raw} ({exc})") from exc
    if real != base and base not in real.parents:
        raise UnsafePath(f"путь вне корня проекта: {raw}")
    return real


def _lines_word(count: int) -> str:
    """Форма слова «строка»: 1 строка, 3 строки, 5 строк — пометка читается человеком."""
    if count % 10 == 1 and count % 100 != 11:
        return "строка"
    if count % 10 in (2, 3, 4) and count % 100 not in (12, 13, 14):
        return "строки"
    return "строк"


def _clip(text: str, limit: int = STEP_LINES) -> dict:
    """Обрезать текст по строкам с явной пометкой: тихого усечения быть не должно."""
    lines = str(text or "").splitlines()
    total = len(lines)
    cap = max(1, int(limit or STEP_LINES))
    shown = lines[:cap]
    cut = total > len(shown)
    return {"text": "\n".join(shown), "shown": len(shown), "total": total, "truncated": cut,
            "note": (f"показаны первые {len(shown)} {_lines_word(len(shown))}, всего {total}"
                     if cut else "")}


def read_text_safe(root: Path | str, rel: str | None,
                   limit: int = STEP_LINES) -> dict:
    """Текст файла проекта с обрезкой. Бросает `UnsafePath` на всё, что вне корня."""
    target = safe_path(root, rel)
    # Порядок проверок важен для сообщения: каталог — не «не текстовый файл».
    if not target.exists():
        raise UnsafePath(f"файла нет: {rel}")
    if target.is_dir():
        raise UnsafePath(f"это каталог, а не файл: {rel}")
    if target.suffix.lower() not in TEXT_SUFFIXES:
        raise UnsafePath(f"показываем только текстовые файлы: {rel}")
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise UnsafePath(f"не прочитать {rel}: {exc}") from exc
    return {"path": str(rel or ""), "exists": True, **_clip(text, limit)}


def _clip_chars(text: str, limit: int) -> dict:
    """Обрезка по символам для текста без строк: та же явная пометка, что у `_clip`."""
    raw = str(text or "")
    cap = max(1, int(limit))
    cut = len(raw) > cap
    return {"text": raw[:cap], "shown": min(len(raw), cap), "total": len(raw),
            "truncated": cut,
            "note": f"показаны первые {cap} символов, всего {len(raw)}" if cut else ""}


def comments(db: Path, task_id: str, limit: int = 20) -> list[dict]:
    """Комментарии карточки: на них ведёт ссылка «комментарии» с экрана шага."""
    if not task_id:
        return []
    con = _ro(db)
    if con is None:
        return []
    try:
        rows = con.execute("SELECT author, body, created_at FROM task_comments"
                           " WHERE task_id = ? ORDER BY created_at LIMIT ?",
                           (str(task_id), int(limit))).fetchall()
    except sqlite3.Error:                    # борда старой версии: таблицы может не быть
        return []
    finally:
        con.close()
    return [{"author": str(row[0] or ""), "body": str(row[1] or "")[:2000],
             "created_at": row[2]} for row in rows]


def comments_total(db: Path, task_id: str) -> int:
    """Сколько комментариев у карточки всего: нужно для пометки обрезки."""
    if not task_id:
        return 0
    con = _ro(db)
    if con is None:
        return 0
    try:
        row = con.execute("SELECT COUNT(*) FROM task_comments WHERE task_id = ?",
                          (str(task_id),)).fetchone()
    except sqlite3.Error:
        return 0
    finally:
        con.close()
    return int(row[0] or 0) if row else 0


def _plan_file_of(root: Path, cfg: dict, plan_id: str) -> Path | None:
    """Файл плана `<номер>-*.md` — то же имя, что распознаёт реестр движка."""
    folder = Path(root) / str((cfg.get("paths") or {}).get("plans") or "docs/plans")
    if not folder.is_dir():
        return None
    prefix = f"{plan_id}-"
    matches = sorted(path for path in folder.glob("*.md")
                     if re.match(rf"^{re.escape(prefix)}\d*", path.name))
    return matches[0] if matches else None


# ───────────── прогресс шага и плана (проценты этапов, находки, остаток) ─────────────
PLAN_CARDS_LIMIT = 1000     # карточек плана в прогресс: окно борды для одного плана


def _closed_steps(root: Path, cfg: dict, plan_id: str) -> set[str]:
    """Номера шагов, закрытых журналом, — по файлу плана, без запуска движка.

    Экран «Шаг» открывается сам по себе (пара план + шаг), поэтому брать список закрытых
    из `next_step.py` значило бы запускать движок на каждый показ шага.
    """
    path = _plan_file_of(root, cfg, plan_id)
    if path is None:
        return set()
    closed: set[str] = set()
    for row in journal_tail(root, _relative(root, path), limit=200):
        if len(row) >= 2 and "закрыт" in str(row[-1]).lower():
            # В журнале номер шага идёт с заголовком: «T1 (Закрытый контур…)» — берём токен.
            key = str(row[1]).strip()
            match = re.match(r"[^\s(]+", key)
            closed.add((match.group(0) if match else key).upper())
    return closed


def _progress_settings(cfg: dict) -> dict | None:
    """Секция `ui.progress` из `pipeline.json`: веса, порог замеров, обучение (P2)."""
    ui = cfg.get("ui")
    section = ui.get("progress") if isinstance(ui, dict) else None
    return section if isinstance(section, dict) else None


def _plan_progress(root: Path, cfg: dict, plan_row: dict, board: str | None,
                   now: float | None = None) -> dict:
    """Прогресс шагов плана: проценты, плитки этапов, находки ревью и остаток времени.

    Карточки читаются одним запросом по префиксу ключа плана, отчёты ревью — по шагам:
    это файлы проекта, движок для прогресса не нужен (тот же критерий, что у обзора).
    """
    plan_id = str(plan_row.get("id") or "").strip()
    steps = plan_row.get("steps") or []
    if not plan_id or not steps:
        return {}
    db = proj.board_db(root, board)
    plan_cards = cards(db, limit=PLAN_CARDS_LIMIT, key_prefix=f"planloop:{plan_id}:")
    runs = _card_runs(db, [str(card.get("id") or "") for card in plan_cards])
    reviews: dict[str, dict] = {}
    for row in steps:
        step_id = str(row.get("id") or "").strip().upper()
        if step_id:
            # Текст отчёта здесь не нужен: считаются вердикт и раздел находок.
            reviews[step_id] = _review(root, cfg, plan_id, step_id, limit=1)
    data = progress.plan(steps, plan_cards, runs, plan_row.get("closed") or [], now=now,
                         ui=_progress_settings(cfg), reviews=reviews)
    # Блок «Ревью плана» (S7 плана 6): бюджет и эпоха — из тех же правил, что у стража,
    # карточки — уже прочитанные выше, отчёт — `docs/reviews/plan-<N>.md`. Второго чтения
    # борды и второго запуска движка не появляется: это запрет плана (6-plany-panel:265-266).
    extra = plan_rounds.extra_fix_rounds(root, plan_id)
    data["plan_review"] = plan_review_progress.build(
        plan_id, plan_cards, runs, plan_rounds.budget(cfg, extra), extra,
        plan_rounds.reset_at(root, plan_id),
        # Имя отчёта ревью плана — `<план>-<шаг>.md` в каталоге отчётов: `plan-6.md`.
        _review(root, cfg, "plan", plan_id, limit=1),
        now if now is not None else time.time())
    # Находки реестра — строками, а не счётчиком: по нему страж держит вердикт, и без текста
    # владелец видит «есть замечания» и не видит, какие (замечание владельца, 0.34.0).
    data["plan_findings"] = _plan_findings(root, cfg, plan_id)
    return data


def _bullets(lines: list[str]) -> list[str]:
    """Пункты `- …` с приклеенными строками переноса (в плане они переносятся по ширине)."""
    out: list[str] = []
    current: str | None = None
    for line in lines:
        match = _BULLET_RE.match(line)
        if match:
            if current:
                out.append(current)
            current = match.group("text")
        elif current is not None and line.strip() and not line.lstrip().startswith(("#", "|")):
            current += " " + line.strip()
        elif current is not None and not line.strip():
            out.append(current)
            current = None
    if current:
        out.append(current)
    return out


def _contract(root: Path, cfg: dict, plan_id: str, step_id: str) -> dict:
    """Контракт шага из плана: цель, файлы, гейты, «что сделать» и «Готово =»."""
    empty = {"found": False, "title": "", "goal": "", "files": [], "gates": [], "what": "",
             "done": ""}
    path = _plan_file_of(root, cfg, plan_id)
    if path is None:
        return {**empty, "error": f"файл плана {plan_id} не найден"}
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return {**empty, "error": f"план не прочитан: {exc}"}
    try:
        step_re = re.compile(str(cfg.get("step_id_regex") or _DEFAULT_STEP_ID))
    except re.error:
        step_re = re.compile(_DEFAULT_STEP_ID)
    found = _headings(lines)
    for pos, (index, _level, title) in enumerate(found):
        match = step_re.match(title)
        if not match or match.group("id").upper() != step_id:
            continue
        title_text = title[match.end():].strip().lstrip(".").strip()
        body = lines[index + 1:_section_end(found, pos, len(lines))]
        rows = {"found": True, "title": title_text, "goal": "", "files": [], "gates": [],
                "what": "", "done": ""}
        for bullet in _bullets(body):
            label = _LABEL_RE.match(bullet)
            if label is None:
                continue
            key = label.group("label").strip().lower()
            value = label.group("value").strip()
            if key.startswith("цель"):
                rows["goal"] = value
            elif key.startswith("файл"):
                rows["files"] = [item.strip() for item in _TICK_RE.findall(value)] or [value]
            elif key.startswith(("тест", "гейт")):
                rows["gates"] = [item.strip() for item in _TICK_RE.findall(value)] or [value]
            elif key.startswith("что сделать"):
                rows["what"] = value
            elif key.startswith("готово"):
                rows["done"] = value
        return {**rows, "path": _relative(root, path)}
    return {**empty, "error": f"шаг {step_id} в плане {plan_id} не найден",
            "path": _relative(root, path)}


_FINDING_NUMBER_RE = re.compile(r"^\s{0,8}(?P<num>\d{1,3})[.)]\s+(?P<text>\S.*)$")
_FINDING_ROLE_RE = re.compile(r"^\s{0,8}(?:\*\*)?\[(?P<cls>[^\]]{1,60})\](?:\*\*)?\s*"
                              r"(?P<text>\S.*)$")
_FINDING_BOLD_RE = re.compile(r"^\s{0,8}\*\*(?P<head>[^*]{1,160})\*\*\s*(?P<text>.*)$")
_FINDING_CLASS_RE = re.compile(r"блокирующ\w*|значим\w*|стилистическ\w*|критичн\w*|"
                               r"незначительн\w*", re.IGNORECASE)
# Строки, которые означают «находок нет», а не находку: их разбор не считает пунктами.
# Формы — как пишут отчёты: «Находок нет.», «Блокирующих и значимых находок нет.»,
# «Замечаний нет.»; проверяются только на самостоятельной строке (абзац или свой пункт).
_NO_FINDINGS_RE = re.compile(r"^(?:—|-|\*)?\s*(?:нет\b|не\s+найден\w*|отсутству\w*|"
                             r"(?:(?:блокирующих|значимых|стилистических|критичных)"
                             r"(?:\s+и\s+(?:блокирующих|значимых|стилистических|критичных))*\s+)?"
                             r"(?:находок|замечаний|проблем)\s+нет\b)",
                             re.IGNORECASE)
# Раздел находок шага: точный заголовок «Находки» (допускается нумерация «6. Находки»).
_STEP_FINDINGS_TITLE = re.compile(r"^\s*(?:\d{1,3}[.)]\s*)?находки\s*$", re.IGNORECASE)
# Итоги прошлых кругов и наблюдения — не раздел находок шага.
_CLOSED_FINDINGS_RE = re.compile(r"закрыт|не\s+наход", re.IGNORECASE)


def _finding_class(text: str) -> str:
    """Явный класс находки из строки (`[блокирующая]`, `**[значимая]**`, `З1 (значимая…)`)."""
    match = _FINDING_CLASS_RE.search(str(text or ""))
    return match.group(0).lower() if match else ""


def _findings_section(text: str, limit: int = 40) -> tuple[list[dict], str]:
    """Находки ревью и пометка, если раздел непустой, но не разобран.

    Раздел ищется по точному заголовку «Находки» (допускается нумерация «6. Находки»), иначе
    берётся последний раздел про находки, кроме итогов прошлых кругов («Находки круга 1 —
    закрыты», «Закрытие находок круга 1») и «не находок»: первый подходящий заголовок как раз
    и оказывался закрытым.
    Разбираются все форматы, которыми пишут отчёты: пункты `- …`/`* …`, нумерованные
    `1. …`, строки роли `[класс] file:line — …` и жирные `**[класс] …**`/`**З1 (класс).**`.
    Пустой блок находок читается как «их нет», поэтому неразобранный раздел помечается.
    """
    lines = text.splitlines()
    found = _headings(lines)
    sections = [pos for pos, (_i, level, _title) in enumerate(found) if level in (2, 3)]
    start = next((pos for pos in sections
                  if _STEP_FINDINGS_TITLE.match(found[pos][2])), None)
    if start is None:
        tail = [pos for pos in sections
                if "наход" in found[pos][2].lower()
                and not _CLOSED_FINDINGS_RE.search(found[pos][2])]
        start = tail[-1] if tail else None
    if start is None:
        return [], ""
    end = _section_end(found, start, len(lines))
    body = lines[found[start][0] + 1:end]
    rows: list[dict] = []
    group = ""
    substantive = False
    fresh = True                    # строка начинает абзац, а не продолжает пункт
    for line in body:
        head = _HEADING_RE.match(line)
        if head:
            group = head.group("title").strip()
            fresh = True
            continue
        stripped = line.strip()
        if not stripped:
            fresh = True
            continue
        # «Находок нет.» — самостоятельное утверждение: целый абзац или свой пункт.
        # Продолжение пункта («Нет адресов …») им не считается и приклеивается ниже.
        match = _BULLET_RE.match(line)
        numbered = _FINDING_NUMBER_RE.match(line)
        role = _FINDING_ROLE_RE.match(line)
        bold = _FINDING_BOLD_RE.match(line)
        if (fresh or match or numbered or role or bold) and _NO_FINDINGS_RE.match(stripped):
            continue
        # Строка без метки сразу после пункта (без пустой строки) — перенос внутри пункта:
        # в отчётах он бывает и с отступом, и без него.
        continues = bool(rows) and (not fresh or line.startswith((" ", "\t")))
        fresh = False
        if match:
            rows.append(_finding_item(match.group("text"), group))
        else:
            if numbered:
                rows.append(_finding_item(numbered.group("text"), group))
            elif role:
                rows.append(_finding_item(role.group("text"), group, role.group("cls")))
            elif bold and bold.group("text").strip():
                rows.append(_finding_item((bold.group("head") + " " +
                                           bold.group("text")).strip(), group))
            elif bold:
                rows.append(_finding_item(bold.group("head"), group))
            elif continues:
                rows[-1]["text"] = rows[-1]["text"] + " " + stripped
            else:
                substantive = True
                continue
        if len(rows) >= limit:
            break
    # Обрезка текста находки — с явной пометкой, как у остальных блоков экрана.
    for row in rows:
        clipped = _clip_chars(row["text"], FINDING_TEXT_LIMIT)
        row["text"] = clipped["text"]
        row["truncated"] = clipped["truncated"]
        row["total"] = clipped["total"]
        if clipped["truncated"]:
            row["note"] = clipped["note"]
    note = ""
    if not rows and substantive:
        note = ("раздел «Находки» есть, но разобрать пункты не удалось — "
                "смотри текст отчёта")
    return rows, note


def _finding_item(text: str, group: str, explicit: str = "") -> dict:
    """Один пункт находки: класс из явной метки, иначе — из подзаголовка раздела."""
    # `**` в тексте — разметка отчёта, а не содержимое: панель показывает пункт одной строкой.
    body = str(text or "").replace("**", "").strip()
    cls = _finding_class(explicit) or _finding_class(body)
    return {"level": cls or group or "находка", "text": body, "class": cls}


def _review(root: Path, cfg: dict, plan_id: str, step_id: str,
            limit: int = STEP_LINES) -> dict:
    """Отчёт ревью: путь, текст, вердикт (ровно как у стража), коммит шага, находки."""
    rel = (f"{((cfg.get('paths') or {}).get('reviews') or 'docs/reviews').rstrip('/')}"
           f"/{plan_id}-{step_id}.md")
    path = Path(root) / rel
    rows = {"exists": False, "path": rel, "verdict": "NONE", "occurrences": 0,
            "commit": "", "findings": [], "findings_note": "", "text": "", "shown": 0,
            "total": 0, "truncated": False, "note": ""}
    if not path.is_file():
        rows["note"] = "отчёта ревью нет"
        return rows
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        rows["note"] = f"отчёт не прочитан: {exc}"
        return rows
    found = [match.group(1).upper() for match in _VERDICT_RE.finditer(text)]
    unique = sorted(set(found))
    verdict = "NONE" if not found else (unique[0] if len(unique) == 1 else "AMBIGUOUS")
    commit = _COMMIT_RE.search(text)
    findings, findings_note = _findings_section(text)
    return {"exists": True, "path": rel, "verdict": verdict, "occurrences": len(found),
            "commit": commit.group(1) if commit else "",
            "findings": findings, "findings_note": findings_note, **_clip(text, limit)}


def _plan_findings(root: Path, cfg: dict, plan_id: str) -> dict:
    """Реестр находок плана для показа: путь берётся из того же каталога, что у отчёта.

    `docs/reviews/plan-<N>-findings.md` — файл, по которому страж считает вердикт. Панель
    только показывает строки (`findings_view`): своего счёта вердикта она не заводит.
    """
    rel = f"{((cfg.get('paths') or {}).get('reviews') or 'docs/reviews').rstrip('/')}"
    return findings_view.load(Path(root) / rel / f"plan-{plan_id}-findings.md")


def _git_show(root: Path, sha: str, limit: int = STEP_LINES, timeout: int = 30) -> dict:
    """`git show` коммита шага: сводка целиком, дифф — с обрезкой и явной пометкой.

    Успешный результат кэшируется по `(root, sha, limit)` (Д3): `limit` в ключе, потому
    что дифф обрезан по нему; ошибки не кэшируются, наружу — глубокая копия записи.
    """
    sha = str(sha or "").strip().lower()
    rows = {"sha": sha, "short": sha[:7], "available": False, "error": "",
            "stat": "", "diff": {"text": "", "shown": 0, "total": 0, "truncated": False,
                                 "note": ""}}
    if not _SHA_RE.match(sha):
        rows["error"] = "в отчёте ревью нет коммита шага"
        return rows
    key = (str(root), sha, int(limit))
    with _CACHE_LOCK:
        cached = _GIT_SHOW_CACHE.get(key)
    if cached is not None:
        return copy.deepcopy(cached)
    base = ["git", "-C", str(root)]
    try:
        stat = proj.run([*base, "show", "--stat", "--no-color", "--format=%h %s", sha],
                        timeout=timeout)
        patch = proj.run([*base, "show", "--patch", "--no-color", "--format=", sha],
                         timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        rows["error"] = f"git недоступен: {exc}"
        return rows
    if stat.returncode != 0:
        rows["error"] = ((stat.stderr or stat.stdout or "").strip() or
                         f"git show {sha}: код {stat.returncode}")[:400]
        return rows
    rows["available"] = True
    rows["stat"] = (stat.stdout or "").strip()
    if patch.returncode != 0:
        rows["error"] = ((patch.stderr or patch.stdout or "").strip() or
                         f"git show --patch {sha}: код {patch.returncode}")[:400]
        return rows
    rows["diff"] = _clip((patch.stdout or "").strip(), limit)
    if rows["available"] and not rows["error"]:
        with _CACHE_LOCK:
            _GIT_SHOW_CACHE[key] = copy.deepcopy(rows)
            extra = len(_GIT_SHOW_CACHE) - GIT_SHOW_CACHE_LIMIT
            if extra > 0:
                for stale in list(_GIT_SHOW_CACHE)[:extra]:
                    _GIT_SHOW_CACHE.pop(stale, None)
    return rows


# ──────────────── время шага, этапы ролей и история попыток (план 3 S9, D6-D9) ────────────────

HEARTBEAT_STALE = 300        # секунд без heartbeat: карточка «молчит», а не «идёт» (D6)
ROLE_LABELS = {"prompter": "постановщик", "reviewer": "ревьюер",
               "executor": "исполнитель", "unknown": "—"}
ROLE_ORDER = ("prompter", "executor", "reviewer", "unknown")
# Подписи этапов: точное совпадение суффикса ключа, у остальных — номер через двоеточие (D7).
STAGE_TITLES = {"prompt": "Постановка", "promptreview": "Ревью постановки",
                "step": "Исполнение"}
STAGE_TITLES_NUMBERED = {"review": "Ревью", "rereview": "Повторное ревью",
                         "fix": "Правки", "promptfix": "Переписывание постановки"}
RUN_LABELS = {"completed": "завершена", "blocked": "заблокирована", "crashed": "упала",
              "timed_out": "лимит времени", "gave_up": "сдалась",
              "spawn_failed": "не запустилась", "reclaimed": "перехвачена",
              "rate_limited": "квота провайдера"}
RUN_BAD = {"crashed", "timed_out", "gave_up", "spawn_failed", "rate_limited"}


def _stage_title(stage: str) -> tuple[str, str]:
    """(этап, подпись) по суффиксу ключа `planloop:<план>:<шаг>:<этап>` (D7)."""
    base, _, number = str(stage or "").partition(":")
    if base in STAGE_TITLES:
        return stage, STAGE_TITLES[base]
    if base in STAGE_TITLES_NUMBERED:
        title = STAGE_TITLES_NUMBERED[base]
        return stage, f"{title} {number}" if number else title
    return stage, stage or "—"


def _stage_of(card: dict) -> tuple[str, str]:
    """Этап карточки по ключу идемпотентности: `planloop:<план>:<шаг>:<этап>`."""
    parts = str(card.get("idempotency_key") or "").split(":")
    return _stage_title(":".join(parts[3:]) if len(parts) > 3 else "")


def _role_of(assignee, cfg: dict) -> tuple[str, str]:
    """(роль, подпись) по `assignee` карточки, а не по тексту её заголовка (D7).

    Карточки правок создаёт движок с исполнителем шага (`create_fix`), поэтому их роль —
    «исполнитель», хотя план и называл правки ревьюером (Р2).
    """
    name = str(assignee or "")
    if not name:
        return "unknown", ROLE_LABELS["unknown"]
    profiles = cfg.get("profiles") or {}
    if name == str(profiles.get("prompter") or ""):
        return "prompter", ROLE_LABELS["prompter"]
    if name == str(profiles.get("reviewer") or ""):
        return "reviewer", ROLE_LABELS["reviewer"]
    return "executor", ROLE_LABELS["executor"]


def _card_start(card: dict, runs: list[dict]) -> float | None:
    """Начало карточки: `started_at`, иначе первая попытка, иначе `created_at` (D6)."""
    started = _ts(card.get("started_at"))
    if started is not None:
        return started
    starts = [_ts(run.get("started_at")) for run in runs or []]
    starts = [value for value in starts if value is not None]
    return min(starts) if starts else _ts(card.get("created_at"))


def _current_run(runs: list[dict]) -> dict:
    """Текущая попытка карточки: последняя без `ended_at` (D6)."""
    for run in reversed(runs or []):
        if _ts(run.get("ended_at")) is None:
            return run
    return {}


def _step_times(cards: list[dict], runs: dict, now: float) -> dict:
    """Начало, окончание и длительность шага по карточкам и попыткам (D6, D10).

    Закрытый шаг — от первой карточки до последнего `completed_at`; открытый — от первой
    карточки до «сейчас» плюс длительность текущей попытки. Дата журнала в расчёте не
    участвует: она знает только день (тест 8).
    """
    ordered = sorted((card for card in cards or [] if _ts(card.get("created_at")) is not None),
                     key=lambda card: _ts(card.get("created_at")) or 0.0)
    if not ordered:
        return {"live": False, "start_ts": None, "end_ts": None, "start": "", "end": "",
                "seconds": None, "duration": "", "attempt_ts": None, "attempt_seconds": None,
                "attempt": "", "note": "карточек шага нет — время считать не из чего"}
    start_ts = _ts(ordered[0].get("created_at"))
    last = ordered[-1]
    finishes = [_ts(card.get("completed_at")) for card in ordered]
    finishes = [value for value in finishes if value is not None]
    live = _ts(last.get("completed_at")) is None
    attempt_ts, attempt_seconds = None, None
    note = ""
    if live:
        end_ts = None
        seconds = max(0, int(now - start_ts)) if start_ts is not None else None
        attempt_ts = _ts(_current_run(runs.get(str(last.get("id") or "")) or []).get("started_at"))
        if attempt_ts is not None:
            attempt_seconds = max(0, int(now - attempt_ts))
        else:
            note = "текущей попытки нет — длительность попытки неизвестна"
    else:
        end_ts = max(finishes) if finishes else start_ts
        seconds = (max(0, int(end_ts - start_ts))
                   if start_ts is not None and end_ts is not None else None)
    return {"live": live, "start_ts": start_ts, "end_ts": end_ts,
            "start": _fmt_ts(start_ts), "end": _fmt_ts(end_ts),
            "seconds": seconds, "duration": "" if seconds is None else _duration(seconds),
            "attempt_ts": attempt_ts, "attempt_seconds": attempt_seconds,
            "attempt": _fmt_ts(attempt_ts), "note": note}


def _stages(cards: list[dict], runs: dict, cfg: dict, times: dict, now: float) -> list[dict]:
    """Этапы шага по карточкам (D7): роль, начало, конец, длительность и живость.

    Этапы идут по началу и схлопываются: начало — не раньше конца предыдущего, конец — не
    позже границы шага. Поэтому сумма этапов не превышает длительность шага по построению.
    «Идёт» — только последняя карточка открытого шага (D6): карточка без `completed_at`
    внутри закрытого шага или перед следующей карточкой — давно отработавший этап, её конец
    берётся из следующей карточки, иначе она съедала бы весь шаг как «идущая».
    """
    boundary = _ts(times.get("end_ts"))
    if boundary is None:
        boundary = now
    floor = _ts(times.get("start_ts"))
    step_live = bool(times.get("live"))
    prepared: list[tuple[float, float | None, dict, list[dict]]] = []
    for card in cards or []:
        card_runs = runs.get(str(card.get("id") or "")) or []
        start_ts = _card_start(card, card_runs)
        prepared.append((start_ts if start_ts is not None else now,
                         _ts(card.get("completed_at")), card, card_runs))
    prepared.sort(key=lambda item: item[0])
    stages: list[dict] = []
    previous_end: float | None = None
    for index, (start_ts, end_ts, card, card_runs) in enumerate(prepared):
        stage, title = _stage_of(card)
        role, role_label = _role_of(card.get("assignee"), cfg)
        last = index == len(prepared) - 1
        live = end_ts is None and step_live and last
        if end_ts is not None:
            eff_end = min(end_ts, boundary)
        elif live:
            eff_end = boundary
        elif not last:
            eff_end = min(prepared[index + 1][0], boundary)
        else:
            eff_end = boundary
        eff_start = start_ts if floor is None else max(start_ts, floor)
        if previous_end is not None:
            eff_start = max(eff_start, previous_end)
        eff_end = max(eff_end, eff_start)
        seconds = max(0, int(eff_end - eff_start))
        heartbeat_ts = _ts(card.get("last_heartbeat_at"))
        heartbeat_age = max(0, int(now - heartbeat_ts)) if heartbeat_ts is not None else None
        stale = bool(heartbeat_age is not None and heartbeat_age > HEARTBEAT_STALE)
        note = ""
        if live:
            note = (f"идёт (молчит {_duration(heartbeat_age)})" if stale
                    else "идёт")
        stages.append({
            "stage": stage, "title": title, "role": role, "role_label": role_label,
            "card": str(card.get("id") or ""), "key": str(card.get("idempotency_key") or ""),
            "status": str(card.get("status") or ""),
            "start_ts": eff_start, "end_ts": None if live else eff_end,
            "start": _fmt_ts(eff_start), "end": "" if live else _fmt_ts(eff_end),
            "seconds": seconds, "duration": _duration(seconds),
            "live": live, "heartbeat_ts": heartbeat_ts, "heartbeat_age": heartbeat_age,
            "stale": stale, "note": note})
        previous_end = eff_end
    return stages


def _role_rows(stages: list[dict]) -> list[dict]:
    """Строки «роль / этапов / сумма времени» из списка этапов; порядок ролей постоянный."""
    totals: dict[str, dict] = {}
    for stage in stages or []:
        role = str(stage.get("role") or "unknown")
        row = totals.setdefault(role, {"role": role, "label": str(stage.get("role_label") or ""),
                                       "stages": 0, "seconds": 0})
        row["stages"] += 1
        row["seconds"] += int(stage.get("seconds") or 0)
    rows = [totals[role] for role in ROLE_ORDER if role in totals]
    for role, row in totals.items():
        if role not in ROLE_ORDER:
            rows.append(row)
    for row in rows:
        row["duration"] = _duration(row["seconds"])
    return rows


def _step_roles(stages: list[dict]) -> list[dict]:
    """Свод по самому шагу: только его этапы (ключ `step_roles`, D8)."""
    return _role_rows(stages)


def _plan_roles(cards: list[dict], cfg: dict, runs: dict, now: float) -> list[dict]:
    """Свод по плану: все шаги, каждый со своим временем и схлопыванием (ключ `roles`, D8).

    `runs` нужен, чтобы плановый свод применял D6 так же, как шаговый: иначе длительности
    идущей карточки в двух таблицах разошлись бы.
    """
    groups: dict[str, list[dict]] = {}
    for card in cards or []:
        parts = str(card.get("idempotency_key") or "").split(":")
        if len(parts) < 4:
            continue
        groups.setdefault(parts[2].upper(), []).append(card)
    merged: list[dict] = []
    for step_cards in groups.values():
        times = _step_times(step_cards, runs, now)
        merged.extend(_stages(step_cards, runs, cfg, times, now))
    return _role_rows(merged)


def _card_runs(db: Path, card_ids: list[str]) -> dict[str, list[dict]]:
    """Попытки карточек из `task_runs`; таблицы нет — пустой список на каждую (D9).

    Схема читается по факту (`PRAGMA table_info`), как у `_capacity` из S8: в борде старой
    версии колонок и таблиц может не быть, и это не ошибка экрана.
    """
    wanted = [str(card_id) for card_id in card_ids or [] if card_id]
    result: dict[str, list[dict]] = {card_id: [] for card_id in wanted}
    con = _ro(db)
    if con is None or not wanted:
        return result
    try:
        present = {row[1] for row in con.execute("PRAGMA table_info(task_runs)")}
        if not present:
            return result
        cols = [name for name in ("id", "task_id", "profile", "status", "started_at", "ended_at",
                                  "outcome", "summary", "metadata", "error",
                                  "last_heartbeat_at", "max_runtime_seconds")
                if name in present]
        order = "started_at" if "started_at" in present else "rowid"
        # IN-список режется на куски: у SQLite исторический предел числа параметров — 999.
        for start in range(0, len(wanted), 400):
            chunk = wanted[start:start + 400]
            marks = ", ".join("?" * len(chunk))
            rows = con.execute(f"SELECT {', '.join(cols)} FROM task_runs"
                               f" WHERE task_id IN ({marks}) ORDER BY {order}", chunk).fetchall()
            for row in rows:
                item = dict(zip(cols, row))
                result.setdefault(str(item.get("task_id") or ""), []).append(item)
    except sqlite3.Error:
        return result
    finally:
        con.close()
    return result


def _attempts(card: dict, runs: list[dict], now: float) -> list[dict]:
    """История исполнения карточки: попытка, начало, длительность, исход, ожидание (D9).

    `waited` — сколько карточка ждала слота: от создания до старта попытки. `rate_limited`
    ставится по значению исхода или по тексту вывода (`rate`, `429`): в комментарии схемы
    борды такого исхода нет, а живая борда его пишет (Р3).
    """
    created = _ts(card.get("created_at"))
    rows: list[dict] = []
    for index, run in enumerate(runs or [], start=1):
        started = _ts(run.get("started_at"))
        ended = _ts(run.get("ended_at"))
        outcome = str(run.get("outcome") or "")
        text = "\n".join(part for part in (str(run.get("summary") or ""),
                                           str(run.get("error") or "")) if part.strip())
        clipped = _clip_chars(text, CARD_TEXT_LIMIT) if text else {"text": "", "shown": 0,
                                                                   "total": 0, "truncated": False,
                                                                   "note": ""}
        rate_limited = (outcome == "rate_limited" or "rate" in text.lower()
                        or "429" in text)
        waited = (max(0, int(started - created))
                  if started is not None and created is not None else None)
        rows.append({
            "index": index, "id": str(run.get("id") or ""),
            "started_at": started, "ended_at": ended,
            "start": _fmt_ts(started, with_seconds=True),
            "end": _fmt_ts(ended, with_seconds=True),
            "seconds": (max(0, int((ended if ended is not None else now) - started))
                        if started is not None else None),
            "duration": ("" if started is None else
                         _duration(max(0, (ended if ended is not None else now) - started))),
            "outcome": outcome,
            "label": RUN_LABELS.get(outcome) or ("идёт" if ended is None else outcome or "—"),
            "bad": outcome in RUN_BAD,
            "rate_limited": rate_limited,
            "waited": waited,
            "waited_text": "" if waited is None else _duration(waited),
            "current": ended is None and index == len(runs),
            "output": clipped["text"], "output_note": clipped["note"],
        })
    return rows


def step_detail(project: Path | str | None = None, plan_id: str | int = "",
                step_id: str = "", limit: int = STEP_LINES,
                board: str | None = None) -> dict:
    """Экран «Шаг»: контракт из плана, постановка, отчёт ревью, коммит и карточки шага.

    Ничего не пишет и движок не запускает: только файлы проекта, `git show` и борда.
    Контракт ищется по файлу плана `<номер>-*.md` — того же вида, что ведёт страж.
    """
    root = Path(project).resolve() if project else proj.find_project()
    cfg = proj.read_config(root)
    plan = str(plan_id).strip()
    if plan.isdecimal():
        plan = str(int(plan))
    step = str(step_id or "").strip().upper()
    if not plan or not step:
        raise ValueError("нужны параметр plan и id шага")
    cap = max(1, int(limit or STEP_LINES))
    contract = _contract(root, cfg, plan, step)
    prompt_path = _prompt_file(root, cfg, plan, step)
    prompt: dict = {"exists": prompt_path is not None,
                    "path": _relative(root, prompt_path),
                    "text": "", "shown": 0, "total": 0, "truncated": False,
                    "note": "" if prompt_path else "постановки нет"}
    if prompt_path is not None:
        try:
            prompt.update(_clip(prompt_path.read_text(encoding="utf-8", errors="replace"), cap))
        except OSError as exc:
            prompt["note"] = f"постановка не прочитана: {exc}"
            prompt["exists"] = False
    review = _review(root, cfg, plan, step, cap)
    held = [str(item) for item in (_plan_state(root, plan).get("hold_steps") or [])]
    stop = _plan_stop(root, plan)
    db = proj.board_db(root, board)
    prefix = f"planloop:{plan}:{step}:"
    now = time.time()
    # Карточки — запросом по префиксу ключа: окно «последние N задач» теряло старый шаг.
    raw_cards = cards(db, limit=100, key_prefix=prefix)
    runs = _card_runs(db, [str(card.get("id") or "") for card in raw_cards])
    # Метрика попыток шага (17-S1): файл журнала читается один раз на экран, строки
    # раскладываются по карточкам. Нет файла — пустой словарь, ключи карточек на месте.
    metric_rows = _metrics_by_card(root)
    times = _step_times(raw_cards, runs, now)
    stages = _stages(raw_cards, runs, cfg, times, now)
    step_cards: list[dict] = []
    for card in raw_cards:
        card_id = str(card.get("id") or "")
        result = _clip_chars(str(card.get("result") or ""), CARD_TEXT_LIMIT)
        shown_comments = comments(db, card_id)
        total_comments = comments_total(db, card_id)
        card_metrics = _metrics_summary(metric_rows.get(card_id) or [])
        step_cards.append({"id": card_id, "title": str(card.get("title") or ""),
                           "status": str(card.get("status") or ""),
                           "assignee": str(card.get("assignee") or ""),
                           "key": str(card.get("idempotency_key") or ""),
                           "result": result["text"], "result_note": result["note"],
                           "result_truncated": result["truncated"],
                           "completed_at": card.get("completed_at"),
                           "attempts": _attempts(card, runs.get(card_id) or [], now),
                           # Метрика попыток (17-S1): числа фаз и одна строка для карточки.
                           "metrics": card_metrics,
                           "metrics_text": _metrics_text(card_metrics),
                           "comments": shown_comments,
                           "comments_note": (f"показаны первые {len(shown_comments)} "
                                             f"комментариев, всего {total_comments}"
                                             if total_comments > len(shown_comments) else "")})
    # Свод по плану — по всем его карточкам: свод по шагу (`step_roles`) и по плану (`roles`)
    # отвечают на разные вопросы, поэтому это два ключа, а не один (D8).
    plan_cards = cards(db, limit=1000, key_prefix=f"planloop:{plan}:")
    plan_runs = _card_runs(db, [str(card.get("id") or "") for card in plan_cards])
    # Прогресс шага: процент по каноническому пути, находки ревью и остаток времени.
    # Веса учатся по замерам всего плана, а не этого шага: у одного шага замеров мало (P2).
    weight_rows = progress.weights(progress.samples(plan_cards, plan_runs),
                                   _progress_settings(cfg))
    step_progress = progress.step(raw_cards, runs, weight_rows,
                                  closed=step in _closed_steps(root, cfg, plan),
                                  review=review, now=now)
    # Блок «Ревью плана» для вкладки «Шаг»: карточки и прогоны плана уже прочитаны выше,
    # поэтому второго запроса к борде нет — только сборка формы.
    extra = plan_rounds.extra_fix_rounds(root, plan)
    plan_review = plan_review_progress.build(
        plan, plan_cards, plan_runs, plan_rounds.budget(cfg, extra), extra,
        plan_rounds.reset_at(root, plan), _review(root, cfg, "plan", plan, cap), now)
    return {"ok": True, "plan": plan, "step": step, "title": contract.get("title") or "",
            "contract": contract, "prompt": prompt, "review": review,
            # Прогоны шага (9-S2): блок доказательства для панели — sha, счётчик и
            # пошаговый исход. Снимок прогоны не исполняет, читает файл стража.
            "runs": _step_runs(root, plan, step),
            "commit": _git_show(root, review.get("commit") or "", cap),
            "cards": step_cards, "progress": step_progress, "plan_review": plan_review,
            "plan_findings": _plan_findings(root, cfg, plan),
            "times": times, "stages": stages,
            "roles": _plan_roles(plan_cards, cfg, plan_runs, now),
            "step_roles": _step_roles(stages),
            # `allowed` — правило «стоп-флаг допуск не гасит» в снимке, а не в разметке:
            # так его проверяет тест, а страница только рисует.
            "hold": {"steps": held, "held": step in held, "allowed": step not in held,
                     "stop": str(stop.get("kind") or ""),
                     "stop_reason": str(stop.get("reason") or "")},
            "limit": cap}


def _step_runs(root: Path, plan_id, step_id) -> dict:
    """Прогоны шага из доказательства стража (план 9, S2, §4 п.9).

    Снимок прогоны НЕ исполняет и не пересчитывает: он читает свежайший файл
    `state/runs/plan-{план}-{шаг}-{sha}.json` (по mtime) и отдаёт те же числа, что страж
    пишет в карточку ревью, уведомление и журнал. Свежий по mtime, а не «последний в
    сортировке»: sha меняется с каждым коммитом шага, и панели нужен файл текущего sha.
    Файлов нет или файл не читается — пустая форма (`sha: ""`, `items: []`), а не ошибка:
    панель отвечает на вопрос «что гонялось», а не падает на битом файле.
    """
    empty = {"sha": "", "total": 0, "green": 0, "seconds": 0.0, "items": []}
    if not plan_id or not step_id:
        return empty
    folder = proj.state_dir(root) / "runs"
    prefix = f"plan-{plan_id}-{str(step_id).upper()}-"
    try:
        files = sorted((path for path in folder.glob(f"{prefix}*.json")),
                       key=lambda path: path.stat().st_mtime, reverse=True)
    except OSError:
        return empty
    if not files:
        return empty
    try:
        data = json.loads(files[0].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty
    items = [{"command": str(row.get("command") or ""),
              "outcome": str(row.get("outcome") or ""),
              "seconds": float(row.get("seconds") or 0)}
             for row in data.get("runs") or [] if isinstance(row, dict)]
    return {"sha": str(data.get("sha") or ""),
            "total": int(data.get("total") or len(items)),
            "green": int(data.get("green") or 0),
            "seconds": float(data.get("seconds") or 0),
            "items": items[:20]}


def _rollout_status() -> dict:
    """Статус раскатки движка из реестра профиля — ключ `rollout` снимка.

    Импорт внутри функции: `rollout` тянет `panel_pause`, а тот — `snapshot`
    (в `panel_pause.py` строка `from . import snapshot as snap`); модульный импорт дал бы
    цикл. Приём в пакете уже есть: `cmd_ui` в `cli.py` импортирует `ui_server` внутри тела.
    """
    try:
        from . import rollout as rollout_mod
    except ImportError:  # pragma: no cover - ручная проверка файлом
        import rollout as rollout_mod  # type: ignore[no-redef]
    return rollout_mod.status()


COMMANDS_SCRIPT = "pipeline_commands.py"   # джоба с длинным окном (S9), а не минутным расписанием
COMMANDS_WINDOW_ENV = "PIPELINE_COMMANDS_WINDOW"
COMMANDS_WINDOW_DEFAULT = 1500             # секунд окна: 86400 / 1500 → 58 процессов в сутки


def _norm_path(value: object) -> str:
    """Путь к виду для сравнения с корнем проекта: разрешённый и без регистра."""
    if not value:
        return ""
    try:
        return os.path.normcase(str(Path(str(value)).resolve()))
    except (OSError, ValueError, RuntimeError):
        return ""


def _driver_profile(cfg: dict) -> str:
    """Профиль драйвера проекта (`profiles.driver`); нет ключа — пустая строка."""
    profiles = cfg.get("profiles")
    if not isinstance(profiles, dict):
        return ""
    return str(profiles.get("driver") or "").strip()


def _metric_float(value: object) -> float:
    """Дробное из поля метрики; мусор и `None` — ноль, а не исключение."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _cron_numbers(spec: str, low: int, high: int) -> tuple[set[int], bool]:
    """Значения поля cron: множество чисел и признак «поле без ограничений».

    Разбор понимает `*`, `*/n`, `a-b`, `a-b/n`, одиночное число и списки через запятую;
    непонятная запись — `ValueError`, а не «ноль совпадений молча» (правило 5.3 п.6).
    """
    text = str(spec or "").strip()
    if not text:
        raise ValueError("пустое поле расписания")
    values: set[int] = set()
    star = text == "*"
    for part in text.split(","):
        part = part.strip()
        if not part:
            raise ValueError(f"битое поле расписания: {text!r}")
        step = 1
        if "/" in part:
            part, _, raw_step = part.partition("/")
            step = int(raw_step)
            if step <= 0:
                raise ValueError(f"шаг расписания не положителен: {text!r}")
        if part == "*":
            start, end = low, high
        elif "-" in part:
            raw_start, _, raw_end = part.partition("-")
            start, end = int(raw_start), int(raw_end)
        else:
            start = int(part)
            end = high if step > 1 else start
        if start < low or end > high or start > end:
            raise ValueError(f"поле расписания вне диапазона: {text!r}")
        values.update(range(start, end + 1, step))
    if not values:
        raise ValueError(f"поле расписания пусто: {text!r}")
    return values, star


def _cron_per_day(display: str, now: float | None = None) -> int:
    """Запусков в сутки по расписанию cron: совпадения за неделю, делённые на семь.

    Перебор идёт по семи дням от текущего момента и учитывает все пять полей — день
    месяца и день недели тоже, а не отбрасываются: `*` разворачивается в полный диапазон.
    Если ограничены и день месяца, и день недели, cron складывает их по «или»; `*` в любом
    из двух делает решающим второй. День недели в cron — 0 (или 7) = воскресенье.
    """
    fields = str(display or "").split()
    if len(fields) != 5:
        raise ValueError(f"расписание не из пяти полей: {display!r}")
    minutes, _ = _cron_numbers(fields[0], 0, 59)
    hours, _ = _cron_numbers(fields[1], 0, 23)
    doms, dom_star = _cron_numbers(fields[2], 1, 31)
    months, _ = _cron_numbers(fields[3], 1, 12)
    dows, dow_star = _cron_numbers(fields[4], 0, 7)
    dows = {0 if value == 7 else value for value in dows}
    start = datetime.datetime.fromtimestamp(now if now is not None else time.time())
    start = start.replace(second=0, microsecond=0)
    per_minute = len(minutes) * len(hours)
    matches = 0
    for offset in range(7):
        day = (start + datetime.timedelta(days=offset)).date()
        if day.month not in months:
            continue
        dom_ok = day.day in doms
        dow_ok = (day.weekday() + 1) % 7 in dows
        day_ok = (dom_ok and dow_ok) if (dom_star or dow_star) else (dom_ok or dow_ok)
        if day_ok:
            matches += per_minute
    return int(round(matches / 7))


def _commands_window(profile: str) -> int:
    """Окно джобы команд (S9) из `.env` профиля, секунды; нет переменной — 1500."""
    raw = proj.read_env_file(proj.profile_dir(profile) / ".env").get(COMMANDS_WINDOW_ENV)
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return COMMANDS_WINDOW_DEFAULT
    return value if value > 0 else COMMANDS_WINDOW_DEFAULT


def _job_per_day(job: dict, window: int) -> int:
    """Сколько процессов в сутки даёт одна джоба: окно (S9) или расписание cron."""
    if Path(str(job.get("script") or "")).name == COMMANDS_SCRIPT:
        return -(-86400 // max(1, window))
    schedule = job.get("schedule")
    kind = str((schedule or {}).get("kind") or "") if isinstance(schedule, dict) else ""
    if kind and kind != "cron":
        raise ValueError(f"вид расписания {kind!r}")
    return _cron_per_day(str(job.get("schedule_display") or ""))


def _cron_estimate(root: Path, cfg: dict) -> tuple[int, int, str]:
    """Оценка запусков cron своего проекта в сутки: (в сутки, джоб в счёте, объяснение).

    Читается `cron/jobs.json` профиля драйвера только чтением, `hermes` не зовётся (Д3).
    Свои джобы — по `workdir` (сравнение `resolve` + `normcase`), выключенные не считаются.
    Джоба с длинным окном (`pipeline_commands.py`, S9) считается окном, а не расписанием
    (Д2): буквальный счёт минутной джобы дал бы 1440 в сутки — нагрузку, которую S9 убрал.
    """
    profile = _driver_profile(cfg)
    if not profile:
        return 0, 0, "профиль драйвера не назван — cron не оценить"
    unreadable = "cron/jobs.json нет или не читается — процессов cron не оценить"
    try:
        data = json.loads((proj.profile_dir(profile) / "cron" / "jobs.json")
                          .read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return 0, 0, unreadable
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        return 0, 0, unreadable
    root_norm = _norm_path(root)
    window = _commands_window(profile)
    total = counted = disabled = 0
    broken: list[str] = []
    for raw in jobs:
        if not isinstance(raw, dict):
            continue
        workdir = _norm_path(raw.get("workdir"))
        if not workdir or not root_norm or not (workdir == root_norm
                                                or workdir.startswith(root_norm + os.sep)):
            continue
        if not raw.get("enabled", True):
            disabled += 1
            continue
        try:
            per_day = _job_per_day(raw, window)
        except ValueError:
            broken.append(str(raw.get("name") or raw.get("id") or "?"))
            continue
        total += per_day
        counted += 1
    notes: list[str] = []
    if not counted:
        if disabled:
            notes.append("выключены все свои джобы профиля — процессов cron нет")
        elif not broken:
            notes.append("в профиле нет джоб своего проекта — чужие не считаются")
    if broken:
        notes.append("расписание не разобрано: " + ", ".join(broken))
    return total, counted, "; ".join(notes)


def _last_tick(root: Path, cfg: dict) -> tuple[int, str]:
    """Длительность (мс) и метка последнего тика из `history.jsonl`.

    Правила валидности строки те же, что у `events` и `gate.history_lines`: объект JSON,
    числовой `ts`, непустой `action`. Длительность берётся у последней валидной строки;
    мусор в поле — ноль, а не пропуск ключа (Д1).
    """
    try:
        text = _history_file(root, cfg).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return 0, ""
    last: dict | None = None
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except (ValueError, TypeError):
            continue
        if not isinstance(record, dict) or _ts(record.get("ts")) is None \
                or not str(record.get("action") or ""):
            continue
        last = record
    if last is None:
        return 0, ""
    tick_ms = int(round(max(0.0, _metric_float(last.get("duration_s"))) * 1000))
    return tick_ms, str(last.get("at") or _fmt_ts(last.get("ts"), with_seconds=True))


def _load_block(root: Path, cfg: dict, build_ms: int, engine_calls: int) -> dict:
    """Нагрузка конвейера для панели (19-S11): тик, эта сборка, вызовы движка, cron.

    Четыре измерения плана: `tick_ms` (последний тик из `history.jsonl`), `build_ms` (эта
    сборка снимка, монотонные часы), `engine_calls` (сколько процессов движка запустила
    сборка — счётчик `project.calls`), `cron_per_day` (оценка по расписаниям профиля).
    Плитки — готовыми строками, как у `stats.cycle_tiles`: страница их только рисует (Д6).
    Ничего не запускает: движок вендорится и из плагина не импортируется, а `doctor`
    импортирует снимок — обратный импорт дал бы цикл (Д3, Д5).
    """
    notes: list[str] = []
    tick_ms, tick_at = _last_tick(root, cfg)
    if not tick_at:
        notes.append("истории тиков нет — время тика появится после первого действия стража")
    cron_per_day, cron_jobs, cron_note = _cron_estimate(root, cfg)
    if cron_note:
        notes.append(cron_note)
    profile = _driver_profile(cfg)
    tick_hint = f"сборка снимка — {_fmt_ms(build_ms)}"
    if tick_at:
        tick_hint = f"последний тик {tick_at}; " + tick_hint
    return {
        "tick_ms": tick_ms,
        "tick_at": tick_at,
        "build_ms": build_ms,
        "engine_calls": engine_calls,
        "cron_per_day": cron_per_day,
        "cron_jobs": cron_jobs,
        "tiles": [
            {"label": "Тик (последний)", "value": _fmt_ms(tick_ms) if tick_at else "нет истории",
             "hint": tick_hint},
            {"label": "Вызовы движка", "value": str(engine_calls),
             "hint": "за эту сборку снимка, процессов python движка"},
            {"label": "Cron в сутки", "value": str(cron_per_day),
             "hint": f"оценка по расписаниям профиля {profile or '—'}, джоб: {cron_jobs}"},
        ],
        "note": "; ".join(notes),
    }


def _health_block(root: Path, cfg: dict) -> dict:
    """Блок «Здоровье» панели из витрины `health.json` (план 24, S5).

    Витрину собирает тик стража (`gate.write_health`), панель её только читает: сборка в
    запросе панели стоила бы секунды, а панель обязана отвечать быстро. Файла нет — блок
    честно говорит «нет данных»: догадку вместо состояния никто не увидит как догадку.

    Четыре плитки — тик, самый старый стоп, доставка, смотритель. Возраст данных витрины
    подписан в `note`: блок «Нагрузка» уже показывает время тика из `history.jsonl`, и
    второе значение без подписи возраста читалось бы как «сейчас» (F-10 плана 24).
    """
    empty = {"available": False, "collected_at": "", "age_minutes": None,
             "tiles": [], "note": "нет данных: health.json не собран"}
    try:
        data = json.loads((proj.state_dir(root) / HEALTH_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(empty)
    if not isinstance(data, dict):
        return dict(empty)
    collected_at = str(data.get("collected_at") or "")
    age: int | None = None
    try:
        age = int(max(0.0, time.time() - float(str(data.get("collected_ts")))))
    except (TypeError, ValueError):
        age = None

    def section(name: str) -> dict:
        value = data.get(name)
        return value if isinstance(value, dict) else {}

    def minutes(value: object) -> int | None:
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        return None

    tick = section("tick")
    tick_age = minutes(tick.get("age_minutes"))
    stops_raw = data.get("stops")
    stops: list = stops_raw if isinstance(stops_raw, list) else []
    oldest: dict = {}
    for row in stops:
        if not isinstance(row, dict):
            continue
        row_age = minutes(row.get("age_minutes"))
        prev = minutes(oldest.get("age_minutes"))
        if row_age is not None and (prev is None or row_age >= prev):
            oldest = row
    notify = section("notify")
    if not notify.get("journal"):
        delivery, delivery_hint = "нет данных", "журнала доставки нет"
    elif notify.get("code") or notify.get("unreachable_since"):
        delivery = "нет"
        delivery_hint = str(notify.get("note") or "доставка недоступна")
    else:
        delivery, delivery_hint = "жива", str(notify.get("note") or "")
    keeper = section("keeper")
    keeper_age = minutes(keeper.get("silent_minutes"))

    clock = collected_at.split(" ")[-1] if collected_at else "—"
    note = f"данные витрины на {clock}" + (f", {age} мин назад" if age is not None else "")
    return {
        "available": True,
        "collected_at": collected_at,
        "age_minutes": age,
        "tiles": [
            {"label": "Тик", "value": f"{tick_age} мин назад" if tick_age is not None else "нет данных",
             "hint": (f"шаг {tick.get('step') or '—'} плана {tick.get('plan') or '—'}; "
                      f"действие {tick.get('action') or '—'}")},
            {"label": "Самый старый стоп", "value": f"{minutes(oldest.get('age_minutes'))} мин"
             if oldest else "нет",
             "hint": (f"план {oldest.get('plan') or '—'}, код {oldest.get('code') or '—'}"
                      if oldest else "стопов нет")},
            {"label": "Доставка", "value": delivery, "hint": delivery_hint},
            {"label": "Смотритель",
             "value": f"{keeper_age} мин назад" if keeper_age is not None else "нет данных",
             "hint": str(keeper.get("note") or "")},
        ],
        "note": note,
    }


def _snapshot_disabled_key(root: Path, preview: bool, engine_dir: Path | None) -> tuple:
    """Ключ признака «старый движок»: проект, режим предпросмотра и каталог движка."""
    return (str(Path(root).resolve()), bool(preview), str(engine_dir or ""))


def _snapshot_capable(root: Path, engine_dir: Path | None) -> bool:
    """Дешёвая проверка: в установленной копии `gate.py` есть литерал `--snapshot`.

    Кэш по пути файла и `(mtime_ns, size)`: чтение текста движка (сотни КБ) идёт один раз
    на версию файла. Файла нет или он не читается — движок старый, прежние три вызова.
    """
    try:
        path = proj.engine(root, "gate.py", engine_dir)
    except Exception:                                           # noqa: BLE001
        return False
    key = str(path)
    try:
        st = path.stat()
    except OSError:
        return False
    sig = (st.st_mtime_ns, st.st_size)
    with _CACHE_LOCK:
        hit = _SNAPSHOT_CHECK.get(key)
        if hit is not None and hit[0] == sig:
            return hit[1]
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        supported = False
    else:
        supported = "--snapshot" in text
    with _CACHE_LOCK:
        _SNAPSHOT_CHECK[key] = (sig, supported)
    return supported


def _batch_snapshot(root: Path, plan: str | None, preview: bool,
                    engine_dir: Path | None, extra_env: dict[str, str]) -> dict | None:
    """Один запуск движка `gate.py --snapshot --json`; `None` — старый движок или сбой.

    Сначала дешёвая проверка текста установленной копии `gate.py`: литерала `--snapshot`
    нет — старая копия, проба не поднимается вовсе. Литерал есть — запускается проба;
    сбой (код возврата не 0, stdout не JSON, не объект, нет ключа `plans`, исключение
    запуска) ставит признак «старый движок» на процесс до `clear_cache()`.
    """
    key = _snapshot_disabled_key(root, preview, engine_dir)
    with _CACHE_LOCK:
        if key in _OLD_ENGINE:
            return None
    if not _snapshot_capable(root, engine_dir):
        return None
    args = ["--snapshot", "--json"]
    if plan:
        args += ["--plan", str(plan)]
    try:
        res = proj.run_engine(root, "gate.py", *args, engine_dir=engine_dir,
                              extra_env=extra_env)
    except Exception as exc:                                    # noqa: BLE001 - откатываемся
        proj.debug_note("snapshot.batch", exc)
        with _CACHE_LOCK:
            _OLD_ENGINE.add(key)
        return None
    data: Any = None
    if res.returncode == 0:
        text = (res.stdout or "").strip()
        try:
            data = json.loads(text)
        except (json.JSONDecodeError, ValueError):
            data = None
    if not isinstance(data, dict) or "plans" not in data:
        with _CACHE_LOCK:
            _OLD_ENGINE.add(key)
        return None
    return data


def _apply_batch(root: Path, out: dict, batch: dict) -> None:
    """Разложить ответ `gate.py --snapshot --json` по ключам снимка.

    `status`/`next` могут быть `None` (проект без планов): пустые значения, не падение.
    """
    out["plans"] = [row for row in batch.get("plans") or [] if isinstance(row, dict)]
    st = batch.get("status")
    if isinstance(st, dict):
        out["decision"] = st.get("decision") or {}
        out["status"] = st.get("status") or ""
        out["metrics"] = st.get("metrics") or {}
        out["questions"] = st.get("questions") or []
    else:
        out["decision"] = {}
    quiet = (st.get("pause") or {}) if isinstance(st, dict) else {}
    if not quiet:
        quiet = batch.get("pause") or {}
    out["quiet_hours"] = quiet if isinstance(quiet, dict) else {}
    pkg = batch.get("next")
    if isinstance(pkg, dict) and pkg:
        out["package"] = pkg
        out["plan"] = {
            "id": pkg.get("plan_id"),
            "file": pkg.get("plan_file"),
            "steps_total": pkg.get("steps_total", 0),
            "closed": pkg.get("closed") or [],
            "steps": pkg.get("steps") or [],
            "next": pkg.get("next"),
            "note": pkg.get("note") or "",
        }
        out["journal"] = journal_tail(root, pkg.get("plan_file"))
        out["git"] = pkg.get("git") or {}


def _build_snapshot(root: Path, plan: str | None, preview: bool, board: str | None) -> dict:
    """Собрать снимок с нуля: один запуск движка `--snapshot` (откат — прежние вызовы),
    борда и хвост журнала."""
    global _ENGINE_RUNS
    started = time.monotonic()
    # Счётчик запусков движка обнуляется началом сборки: на выходе в нём ровно число
    # процессов этой сборки, остаток прошлых сборок в этом потоке не влияет (19-S11).
    proj.calls_start()
    cfg = proj.read_config(root)
    engine_dir = proj.ENGINE_SRC if preview else None
    extra_env = {"PIPELINE_ASSUME_DEFAULTS": "1"} if preview else {}
    if preview and board:
        extra_env["PIPELINE_BOARD"] = board
    out: dict[str, Any] = {
        "project": cfg.get("project") or root.name,
        "root": str(root),
        "board": board or cfg.get("board") or "default",
        "profiles": cfg.get("profiles") or {},
        "runtimes": cfg.get("runtimes") or {},
        "driven": cfg.get("driven_plans") or [],
        "require_prompt": cfg.get("require_prompt", True),
        "telegram": telegram_state(root),
        # Ожидание ответа на вопрос шага (секунды): форму настроек панель показывает минутами,
        # а считает его движок — страница только записывает `notify.answer_timeout`.
        "answer_timeout": _answer_timeout(cfg),
        "preview": preview,
        "quiet_hours": {},
        "plans": [],
        "drafts": [],
        "plan": None,
        "package": None,
        "decision": None,
        "status": "",
        "metrics": {},
        "questions": [],
        "cycle": {},
        "events": {"rows": [], "total": 0, "bad": 0, "limit": EVENTS_LIMIT, "note": ""},
        "progress": {},
        "cards": cards(proj.board_db(root, board)),
        "journal": [],
        "errors": [],
        "roles": [],
        "health": {},
    }
    # Строки ролей (19-S6): шесть видов карточек с профилем, скиллами, лимитом и доступом.
    # Правила берёт движок плагина; недоступный движок или битый конфиг роняют не снимок,
    # а только этот раздел — причина строкой в `errors`.
    try:
        out["roles"], roles_error = roles(root, cfg, preview)
        if roles_error:
            out["errors"].append(roles_error)
    except Exception as exc:                                    # noqa: BLE001 - показываем в UI
        out["errors"].append(f"роли: {exc}")
    batch = _batch_snapshot(root, plan, preview, engine_dir, extra_env)
    if batch is not None:
        # Новый путь: один процесс `gate.py --snapshot --json` уже отдал планы, статус,
        # паузу и следующий шаг. Отдельные `--plans`, `--status`, `--pause`, `next_step.py`
        # здесь не зовутся; при пустых `status`/`next` снимок не падает.
        _apply_batch(root, out, batch)
        out["drafts"] = drafts(root, cfg)
    else:
        # Откат (старая копия движка в проекте или сбойная проба): прежние три вызова.
        try:
            out["plans"] = _plans_rows(root, preview, engine_dir, extra_env)
        except Exception as exc:                                # noqa: BLE001 - показываем в UI
            out["errors"].append(f"планы: {exc}")
        out["drafts"] = drafts(root, cfg)
        chosen = plan
        if chosen is None and out["plans"]:
            # по умолчанию — план, у которого есть открытые шаги (иначе первый по номеру)
            pending = [p["id"] for p in out["plans"]
                       if str(p.get("next") or "") not in ("", "—", "None")]
            chosen = str(pending[0]) if pending else str(out["plans"][0]["id"])
        args = ["--plan", str(chosen)] if chosen else []
        try:
            decision = proj.engine_json(root, "gate.py", "--status", *args,
                                        engine_dir=engine_dir, extra_env=extra_env) or {}
            out["decision"] = decision.get("decision") or {}
            out["status"] = decision.get("status") or ""
            out["metrics"] = decision.get("metrics") or {}
            # Открытые вопросы шага (8-S5) приходят тем же ответом `--status`: окно с кнопками
            # в панели и дедлайн автовыбора считает движок, а не страница.
            out["questions"] = decision.get("questions") or []
            # Пауза по расписанию (0.28.2) приходит тем же ответом `--status`: своего запуска
            # движка у неё нет. Ключ называется `quiet_hours`, а не `pause`: `pause` в снимке —
            # глобальная пауза панели (projects.json), это другая вещь.
            out["quiet_hours"] = decision.get("pause") or {}
        except Exception as exc:                                # noqa: BLE001
            out["errors"].append(f"решение: {exc}")
        if not out.get("quiet_hours"):
            # Запасной путь: `--status` не отдал паузу (нет ни одного плана с журналом или в
            # копии движка паузы ещё нет). Лишний процесс здесь стоит только в этом случае —
            # без него панель проекта без планов не сказала бы, почему тики спят.
            try:
                out["quiet_hours"] = proj.engine_json(root, "gate.py", "--pause",
                                                      engine_dir=engine_dir,
                                                      extra_env=extra_env) or {}
            except Exception as exc:                            # noqa: BLE001 - панель не падает
                proj.debug_note("snapshot.pause", exc)
        try:
            pkg = proj.engine_json(root, "next_step.py", *args,
                                   engine_dir=engine_dir, extra_env=extra_env) or {}
            out["package"] = pkg
            out["plan"] = {
                "id": pkg.get("plan_id"),
                "file": pkg.get("plan_file"),
                "steps_total": pkg.get("steps_total", 0),
                "closed": pkg.get("closed") or [],
                "steps": pkg.get("steps") or [],
                "next": pkg.get("next"),
                "note": pkg.get("note") or "",
            }
            out["journal"] = journal_tail(root, pkg.get("plan_file"))
            out["git"] = pkg.get("git") or {}
        except Exception as exc:                                # noqa: BLE001
            out["errors"].append(f"шаги: {exc}")
    # Прогресс шагов (проценты этапов, находки ревью, остаток времени) — по карточкам
    # плана и файлам отчётов. Ошибка прогресса снимок не валит: он вспомогательный.
    out["progress"] = {}
    if out.get("plan"):
        try:
            data = _plan_progress(root, cfg, out["plan"], board)
        except Exception as exc:                                # noqa: BLE001
            out["errors"].append(f"прогресс: {exc}")
            data = {}
        if data:
            out["progress"] = data
            out["plan"]["steps"] = [
                {**row, "progress": data["steps"].get(str(row.get("id") or "").upper(), {})}
                for row in out["plan"].get("steps") or []]
            out["plan"]["progress"] = {"percent": data["percent"],
                                       "closed": data["closed"], "total": data["total"],
                                       "eta": data["eta"],
                                       "weights": str((data["weights"] or {}).get("basis") or "")}
            flow_step = str((out["plan"].get("next") or {}).get("id") or "").upper()
            flow = data["steps"].get(flow_step) or {}
            out["plan"]["flow"] = {"step": flow_step,
                                   "title": str((out["plan"].get("next") or {}).get("title") or ""),
                                   "tiles": flow.get("tiles") or [],
                                   "percent": flow.get("percent"),
                                   "eta": flow.get("eta") or {},
                                   "findings": flow.get("findings") or {},
                                   "rounds": flow.get("rounds") or []}
    decision = out.get("decision") or {}
    out["stage"] = ACTION_LABELS.get(decision.get("action") or "", decision.get("action") or "")
    out["stop"] = any(_plan_stopped(p) for p in out["plans"])
    out["overview"] = _overview(root, cfg, out)
    cycle_stamp = _cycle_fingerprint(root, cfg, plan, preview, board)
    with _CACHE_LOCK:
        cycle_cached = _CYCLE_CACHE.get(str(root))
    if cycle_cached is not None and cycle_cached[0] == cycle_stamp:
        cycle = dict(cycle_cached[1])
    else:
        cycle = stats.cycle_metrics(root, cfg)
        with _CACHE_LOCK:
            _CYCLE_CACHE[str(root)] = (cycle_stamp, dict(cycle))
    cycle["tiles"] = stats.cycle_tiles(cycle)
    # Метрики автономии (план 9, S6, D5): шесть плиток для вкладки «Обзор» и готовая
    # строка для `hermes pipeline status` — страница и статус своих чисел не считают.
    cycle["autonomy_tiles"] = stats.autonomy_tiles(cycle)
    cycle["autonomy_base"] = stats.autonomy_base_text()
    cycle["autonomy_line"] = stats.render_autonomy(cycle)
    out["cycle"] = cycle
    # Статус раскатки движка (S8B): реестр профиля, а не проект. Без этого ключа панель
    # не показала бы ни строки статуса, ни блокировки кнопки во время раскатки.
    out["rollout"] = _rollout_status()
    # Лента действий — отдельным чтением history.jsonl: движок ради неё не запускается (D2).
    out["events"] = events(root, cfg)
    # Нагрузка (19-S11): время последнего тика, длительность этой сборки, число запусков
    # движка за неё и оценка cron профиля в сутки. Счётчик читается последним — после него
    # движок в этой сборке уже не зовётся.
    # Число запусков движка этой сборки читается один раз: оно же ложится в накопитель
    # витрины `/api/metrics` (план 27 S1), а не считается вторым вызовом.
    calls = proj.calls()
    with _CACHE_LOCK:
        _ENGINE_RUNS += calls
    out["load"] = _load_block(root, cfg,
                              build_ms=int(round((time.monotonic() - started) * 1000)),
                              engine_calls=calls)
    # Блок «Здоровье» (24-S5): данные витрины `health.json`, которую пишет тик. Сбой чтения
    # роняет не снимок, а только этот блок — причина строкой в `errors`, как у ролей.
    try:
        out["health"] = _health_block(root, cfg)
    except Exception as exc:                                    # noqa: BLE001 - показываем в UI
        out["errors"].append(f"здоровье: {exc}")
    # Время сборки снимка (план 26 S2): целые секунды Unix, едут в кэше вместе со снимком —
    # возраст данных на странице растёт, пока снимок не пересобран, и переживает переподключение.
    out["last_build_at"] = int(time.time())
    return out


def _plans_rows(root: Path, preview: bool, engine_dir: Path | None,
                extra_env: dict[str, str]) -> list[dict]:
    """Строки `gate.py --plans` для снимка: в обычном режиме — из кэша паузы панели.

    Один и тот же дорогой запуск движка нужен и сводке реестра (`panel_pause.plans`), и
    снимку: без общей записи панель поднимала движок дважды на одну загрузку страницы, а
    каждая сборка снимка стоила секунды и повторялась на каждый кадр потока. Кэш паузы
    снимается отпечатком источников (`PLANS_TTL` — только страховка), поэтому свежесть
    строк не хуже прежней.

    Предпросмотр идёт своим путём: там движок плагина и свои переменные окружения, чужой
    проект в кэше панели не удерживается. Импорт ленивый — `panel_pause` импортирует этот
    модуль, и на верхнем уровне получился бы цикл.
    """
    if preview:
        data = proj.engine_json(root, "gate.py", "--plans", engine_dir=engine_dir,
                                extra_env=extra_env) or []
        return [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []
    from . import panel_pause
    return panel_pause.plans(root)


def snapshot(project: Path | str | None = None, plan: str | None = None,
             preview: bool = False, board: str | None = None,
             max_age: float | None = None) -> dict:
    """Полный снимок: конфиг, планы, шаги, карточки, журнал, решение стража.

    *preview* — читать проект, в котором конвейер не установлен: движок берётся из
    плагина, конфиг — умолчания (борду можно задать явно). Ничего не пишется.

    Ответ кэшируется по ключу (проект, план, предпросмотр, борда) и сбрасывается, как
    только изменился отпечаток источников. Сборка идёт в одиночку на ключ (`_INFLIGHT`):
    два одновременных запроса не запускают движок дважды, но и не стоят в очереди за
    сборкой — панель на время чужой сборки получает прошлый снимок. Наружу отдаётся
    мелкая копия — вызывающий дописывает `log`/`plan_mode`/`ok`, кэш не мутирует.

    *max_age* — сколько секунд живёт запись с тем же отпечатком источников. По умолчанию
    `CACHE_TTL` (2.5 с): этого хватает агенту и тестам. Панель передаёт свой срок (см.
    `ui_server.SNAPSHOT_MAX_AGE`): иначе каждый её кадр и каждый опрос страницы пересобирали
    снимок с нуля, хотя источники не менялись.
    """
    root = Path(project).resolve() if project else proj.find_project()
    global _CACHE_HITS, _CACHE_MISSES
    key = (str(root), str(plan or ""), bool(preview), str(board or ""))
    limit = CACHE_TTL if max_age is None else max(0.0, float(max_age))
    stamp = fingerprint(root, plan, preview, board)
    while True:
        with _CACHE_LOCK:
            cached = _CACHE.get(key)
            if cached is not None:
                built, cached_stamp, value = cached
                if cached_stamp == stamp and time.monotonic() - built <= limit:
                    _CACHE_HITS += 1
                    return dict(value)
            else:
                value = None
            flight = _INFLIGHT.get(key)
            if flight is None:
                flight = _INFLIGHT[key] = threading.Event()
                generation = _GENERATION
                _CACHE_MISSES += 1
                break                       # эту сборку делаем сами
            stale = dict(value) if value is not None else None
        # Сборку делает кто-то другой. Панель прошлым снимком отвечает сразу: иначе одна
        # заклинившая сборка (движок ждёт борду или чужой процесс) держала бы замок и
        # страница не отвечала бы вовсе — так и случилось 24.11.2026, когда `gate.py
        # --plans` соседнего проекта провисел двадцать минут. Агент и тесты ждут: им нужен
        # свежий ответ, а не прошлый.
        if stale is not None and max_age is not None:
            with _CACHE_LOCK:
                _CACHE_HITS += 1
            return stale
        flight.wait(timeout=BUILD_WAIT_SECONDS)
    try:
        result = _build_snapshot(root, plan, preview, board)
        with _CACHE_LOCK:
            # Сброс кэша во время сборки (`clear_cache`) — результат уже не про те файлы,
            # что на диске: в кэш его не кладём, но вызывающему отдаём.
            if generation == _GENERATION:
                _CACHE[key] = (time.monotonic(), stamp, result)
                if len(_CACHE) > CACHE_LIMIT:
                    extra = len(_CACHE) - CACHE_LIMIT
                    for stale in sorted(_CACHE, key=lambda item: _CACHE[item][0])[:extra]:
                        _CACHE.pop(stale, None)
        return dict(result)
    finally:
        with _CACHE_LOCK:
            _INFLIGHT.pop(key, None)
        flight.set()


if __name__ == "__main__":  # ручная проверка: python -m plugin.snapshot <проект>
    import sys
    print(json.dumps(snapshot(sys.argv[1] if len(sys.argv) > 1 else None),
                     ensure_ascii=False, indent=2, default=str))
