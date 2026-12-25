# -*- coding: utf-8 -*-
"""Локальный UI конвейера: stdlib-сервер, без сборки и зависимостей.

Маршруты:
    GET  /                 одностраничный интерфейс (ui/index.html)
    GET  /api/snapshot     JSON состояния: планы, шаги, карточки, журнал, решение
                           (отдаёт ETag и 304 при неизменённом снимке)
    GET  /api/metrics      витрина работы панели: латентность маршрутов, кэши, запуски
                           движка, SSE-клиенты, задания, медленные запросы; только localhost
    GET  /api/events       поток событий (Server-Sent Events): снимок сразу и на изменение
    GET  /api/step         экран шага: контракт из плана, постановка, отчёт ревью,
                           `git show` коммита шага, карточки шага (?plan=<N>&id=<S>)
    GET  /api/file         текст файла проекта, только внутри корня (?path=<...>)
    GET  /api/checks       проверки: doctor и линтер планов (?refresh=1 — перепроверить,
                           ?plan=<N> — только один план); действий не выполняют
    GET  /api/projects     сводка реестра: проект, план, следующий шаг, закрыто, стоп, простой,
                           занятость слотов (capacity: лимиты, running, очередь) и планы
                           в работе списком `running`
    GET  /api/notify       уведомления панели: глобальный выключатель, строки проектов реестра
                           с видами событий и каналом Telegram, история доставок; только чтение
    GET  /api/setup        мастер установки: шаги, следующий шаг, значения формы (без токена)
    GET  /api/config       конфигурация проекта: pipeline.json, ошибки его разбора и
                           резервная копия (?project=<id> — проект реестра); только чтение
    GET  /api/novice       наставник: текущий шаг простым языком (четыре строки), последний
                           прогон сборки, журнал авто-приёмов и доступность отмены
                           (?plan=<N>&project=<id>); при отсутствии брифа или шага —
                           пустое состояние с причиной и код 200, а не ошибка
    POST /api/setup        один шаг мастера: {"step": ..., "values": {...}},
                           заголовок X-Pipeline-Panel; токен уходит в .env профиля
                           и обратно в браузер не возвращается
    POST /api/action       действия: tick, stop, resume, hold, unhold, answer,
                           close_finding, pause_all, resume_all, autostart,
                           preview_config, save_config, revert_config,
                           save_telegram, test_telegram, novice_undo
    POST /api/plan-mode    режим планировщика: {"on": true|false}, заголовок X-Pipeline-Panel
    POST /api/plan/accept  утвердить план: {"plan": "<номер>"}, заголовок X-Pipeline-Panel;
                           проверки → перенос черновика → запись утверждения с sha256
    POST /api/plan/start   запустить план в работу: {"plan": "2", "project": "<id>"} —
                           адресный `gate.py --plan N --resume` и номер в driven_plans;
                           заголовок X-Pipeline-Panel обязателен
    POST /api/plan/stop    остановить план после текущего шага: {"plan": "2",
                           "reason": "...", "project": "<id>"} — адресный
                           `gate.py --plan N --stop "причина"`; заголовок X-Pipeline-Panel
                           обязателен
    POST /api/plan/delete  удалить план: {"plan": "2", "project": "<id>"} — файл плана,
                           запись утверждения, стоп-флаг, состояние, круги и номер в
                           driven_plans; 409, пока у плана есть карточки в работе;
                           заголовок X-Pipeline-Panel обязателен
    POST /api/plan/add     добавить план файлом: {"project": "demo",
                           "path": "C:/tmp/plan.md"} — без path открывается системный
                           диалог; проверка линтером, копия в каталог планов под именем
                           N-слаг.md; заголовок X-Pipeline-Panel обязателен
    POST /api/notify       настройки уведомлений: {"global": true, "enabled": ...} или
                           {"project": id, "enabled": ..., "events": [...]}; запись в projects.json
                           (ровно одна из двух форм, иначе 400)
    POST /api/notify/test  тестовое уведомление: {"project": id}; только ответ браузеру,
                           в историю доставок и в Telegram ничего не пишет
    POST /api/rollout/plugin
                           обновить плагин до последнего GitHub-релиза:
                           {"tag": "v0.26.0"} — поле необязательное, пусто значит
                           «последний релиз»; заголовок X-Pipeline-Panel обязателен;
                           в предпросмотре 403, второй жест во время работы 409;
                           итог (версия до/после, ошибка) — в ответ и в projects.json
                           профиля (rollout.plugin)
    POST /api/rollout/engine
                           раздать движок по всем проектам реестра, дожидаясь окна
                           между шагами: ответ 200 — раскатка пошла, итог по каждому
                           проекту в projects.json профиля (rollout.engine); проект,
                           где идёт тик или шаг, ждёт до 30 минут; проект без
                           .pipeline/gate.py — skipped; заголовок X-Pipeline-Panel
                           обязателен, в предпросмотре 403, второй жест 409
    POST /api/projects     подключить проект: {"path": ..., "name": ...}, заголовок
                           X-Pipeline-Panel; запись в projects.json профиля
    DELETE /api/projects?id=<id>
                           отключить проект: запись убирается, каталог остаётся
Слушает только localhost: это операторский инструмент владельца, без авторизации.
"""
from __future__ import annotations

import contextlib
import difflib
import gzip
import hashlib
import io
import json
import os
import re
import sqlite3
import threading
import time
import uuid
import webbrowser
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from time import perf_counter
from typing import Any
from urllib.parse import unquote
import urllib.request

try:
    from . import autostart
    from . import brief
    from . import dispatcher as disp
    from . import doctor
    from . import findings_view
    from . import novice
    from . import panel_pause
    from . import plan_accept
    from .engine import plan_lint
    from . import plan_mode
    from . import plan_rounds
    from . import plans_add
    from . import plans_api
    from . import project as proj
    from . import rollout
    from . import setup_flow, snapshot as snap, telegram
    from . import update
except ImportError:  # pragma: no cover
    import autostart  # type: ignore
    import brief  # type: ignore
    import dispatcher as disp  # type: ignore
    import doctor  # type: ignore
    import findings_view  # type: ignore
    import novice  # type: ignore
    import panel_pause  # type: ignore
    import plan_accept  # type: ignore
    from engine import plan_lint  # type: ignore
    import plan_mode  # type: ignore
    import plan_rounds  # type: ignore
    import plans_add  # type: ignore
    import plans_api  # type: ignore
    import project as proj  # type: ignore
    import rollout  # type: ignore
    import setup_flow  # type: ignore
    import snapshot as snap  # type: ignore
    import telegram  # type: ignore
    import update  # type: ignore

UI_FILE = Path(__file__).resolve().parent / "ui" / "index.html"
# Кэши `plugin_version` и `ui_sha` (план 25 S4, Д5): ключ — (путь, mtime_ns, size).
# Пока файл не менялся, он не перечитывается; путь в ключе — тест подменяет `UI_FILE`.
_PLUGIN_VERSION_CACHE: dict[tuple, str] = {}
_UI_SHA_CACHE: dict[tuple, str] = {}
_UI_CACHE_LOCK = threading.Lock()


def plugin_version() -> str:
    """Версия плагина из plugin.yaml — панель показывает, что именно отдаёт сервер."""
    path = Path(__file__).resolve().parent / "plugin.yaml"
    try:
        st = path.stat()
    except OSError:
        return "0"
    key = (str(path), st.st_mtime_ns, st.st_size)
    with _UI_CACHE_LOCK:
        cached = _PLUGIN_VERSION_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "0"
    match = re.search(r"(?m)^version:\s*['\"]?([^'\"\s]+)", text)
    value = match.group(1) if match else "0"
    with _UI_CACHE_LOCK:
        _PLUGIN_VERSION_CACHE[key] = value
    return value


def ui_sha() -> str:
    """Отпечаток отдаваемой страницы: отличает свежий UI от старой копии плагина."""
    try:
        st = UI_FILE.stat()
    except OSError:
        return ""
    key = (str(UI_FILE), st.st_mtime_ns, st.st_size)
    with _UI_CACHE_LOCK:
        cached = _UI_SHA_CACHE.get(key)
    if cached is not None:
        return cached
    try:
        value = hashlib.sha256(UI_FILE.read_bytes()).hexdigest()[:12]
    except OSError:
        return ""
    with _UI_CACHE_LOCK:
        _UI_SHA_CACHE[key] = value
    return value


def busy_version(host: str, port: int, timeout: float = 0.5) -> str | None:
    """Кто уже отвечает на порту: версия UI или None, если порт свободен."""
    url = f"http://{host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=timeout) as res:
            data = json.loads(res.read().decode("utf-8", "replace"))
    except Exception:                                        # noqa: BLE001
        return None
    return str(data.get("version") or "?")

# Машинный контракт плагин↔движок (план 27 S6): один файл `contract.json` рядом с
# `plugin.yaml` несёт словари и версию протокола. Панель берёт значения оттуда, а не
# держит собственные литералы; движок читает свою копию `.pipeline/contract.json`.
CONTRACT_PATH = Path(__file__).resolve().parent / "contract.json"


def load_contract(path: Path | None = None) -> dict:
    """Прочитать контракт плагина (`contract.json` рядом с модулем).

    Битый или нечитаемый файл — `RuntimeError`: контракт в пакете есть всегда, молча
    подменять значения нельзя.
    """
    target = Path(path) if path is not None else CONTRACT_PATH
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"contract.json не читается: {target}: {exc}") from exc
    if not isinstance(data, dict):
        raise RuntimeError(f"contract.json должен быть объектом JSON: {target}")
    return data


CONTRACT = load_contract()
# Ключи конфигурации, которыми форма настроек управляет на верхнем уровне (6.6, S8).
CONFIG_KEYS = tuple(CONTRACT["config_keys"])
# Значения таймаутов движка: только `45m`/`3h` (D2). Единица обязательна, дробных
# и нулевых нет: `0m` — тот же вечный ожидатель, что и `-5m` (только под видом времени).
RUNTIME_RE = re.compile(r"^\d+[mh]$")
RUNTIME_KEYS = tuple(CONTRACT["runtimes_defaults"])
# Режимы допуска шага и ревью постановок — из контракта (план 27 S6), прежде держались
# двумя кортежами-литералами.
RISK_GATE_MODES = tuple(CONTRACT["risk_gate_modes"])
PROMPT_REVIEW_MODES = tuple(CONTRACT["prompt_review_modes"])
# Остальные ключи конфига (план 26 S4): шаблон ключа маршрута и режим доверия — зеркала
# движка (`engine/config.py::ROUTING_KEY_RE`, `::TRUST_CHECK_MODES`), стерегутся паритетом.
ROUTING_KEY_RE = re.compile(r"[a-z][a-z0-9_-]{1,30}")
TRUST_CHECK_MODES = ("warn", "enforce")
# Ключи владельца: их правка из панели — жест владельца, сохранение только с `confirm: true`
# (AGENTS.md, границы; допущение 2 плана 26).
OWNER_KEYS = ("driven_plans", "profiles")
# Белые списки потолков попытки — из контракта (`engine/config.py::BUDGET_ROLES`,
# `::BUDGET_FIELDS` те же значения и порядок).
BUDGET_ROLES = tuple(CONTRACT["budget_roles"])
BUDGET_FIELDS = tuple(CONTRACT["budget_fields"])
# Числовые ключи поведения: имя → минимальное законное значение. Границы те же, что у
# движка (`::_fix_rounds` и `::_fix_rounds_high` — ≥ 1, `::_stale_rebuilds` — ≥ 0), а у
# `max_actions` ноль — законное «починки смотрителя выключены»
# (`engine/keeper_heal.py::MAX_ACTIONS_KEY`). Принимается целое и строка из цифр.
NUMBER_KEYS = {"max_fix_rounds": 1, "max_fix_rounds_high": 1,
               "max_stale_rebuilds": 0, "max_actions": 0}
# Окна паузы по расписанию: правила те же, что у движка (`engine/config.py`). Плагин
# движок не импортирует (инвариант `project.py`), поэтому шаблон и предел продублированы
# и стерегутся тестом: разойтись с движком панель не имеет права — она пишет файл.
PAUSE_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
PAUSE_WINDOWS_MAX = 2
# Каталоги, которые панель ведёт (D3): только эти подключи `paths` проверяются на
# выход за корень; остальные сохраняются как есть.
CONFIG_PATH_KEYS = ("plans", "reviews", "prompts", "state")
# Резервная копия: один файл на проект, внутри `.pipeline/state` рядом со стоп-флагами.
BACKUP_NAME = "pipeline.json.bak"
# Потолок строк диффа в ответе: длинный файл не должен загромождать ответ и панель.
CONFIG_DIFF_LINES = 300
CSP = ("default-src 'none'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
       "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'")
# Метка панели вместо токена: кастомный заголовок требует preflight, которого этот
# stdlib-сервер не отвечает, поэтому кросс-доменный POST его не пришлёт (чужой локальный
# процесс метку подделает — от него защищает шаг 1-S7, здесь такой цели нет).
PANEL_HEADER = "X-Pipeline-Panel"
PANEL_HEADER_VALUE = "1"
# Поток событий: шаг ожидания сигнала watcher-а, пинг и потолок жизни соединения.
# Пять минут — потолок (план 25 S2): дольше держать соединение незачем, переподключение —
# забота EventSource, а первый кадр после него берётся из кэша снимка (SNAPSHOT_MAX_AGE),
# так что reconnect не пересобирает снимок и не запускает движок.
EVENTS_POLL = 0.5
EVENTS_PING_SECONDS = 10
EVENTS_MAX_SECONDS = 300
# Секунд между тиками одного фонового watcher-а отпечатка на сервер (план 25 S2): он
# считает отпечаток по каждому активному ключу раз в тик и будит подписчиков Condition-ом.
# Соединение в простое отпечаток само не считает.
FINGERPRINT_WATCH_SECONDS = 1.0
# Секунд: не чаще одной пересборки снимка на поток событий. Цикл проверяет отпечаток раз в
# `EVENTS_POLL` (0.5 с), а сборка стоит три запуска движка: на работающем конвейере источник
# меняется чаще, чем успевает собраться снимок, и поток превращался в непрерывную очередь
# сборок — панель переставала отвечать (24.11.2026: `/api/projects` 80 с, `/api/snapshot`
# больше пяти минут). Изменение при этом не теряется: отпечаток не «съедается», кадр уходит
# на ближайшем витке после паузы.
EVENTS_MIN_BUILD = 3.0
# Секунд: сколько живёт собранный снимок, если отпечаток источников не сходится. Страница
# опрашивает сервер раз в 30 с, поток событий переподключается раз в 300 с (`EVENTS_MAX_SECONDS`)
# — сборка (три запуска движка, секунды) дороже, чем перерыв между вопросами, поэтому при
# прежних 2.5 с каждый кадр и каждый опрос строили снимок заново, и панель стояла в очереди на
# замке сборки. Изменение источников по-прежнему видно сразу: кэш снимает отпечаток, а не
# только срок. Первый кадр потока событий тоже берётся с этим сроком (план 25 S2), иначе
# reconnect раз в 25 с пересобирал снимок и запускал движок трижды. Сроки в тексте («простой»,
# время попытки) могут отставать на минуту — страница тикает ими сама (`tickTimes`).
SNAPSHOT_MAX_AGE = 60.0
# Сжатие ответов (план 25 S4, Д10): JSON и HTML меньше этого размера не сжимаются — на
# коротких ответах заголовок gzip дороже выигрыша.
GZIP_MIN_BYTES = 1024
# Витрина `/api/metrics` (план 27 S1): порог «медленного запроса», миллисекунды. Константа
# модуля, а не ключ `pipeline.json`: значение отдаётся в ответе вместе со счётчиками.
METRICS_SLOW_MS = 500
# Фоновые задания панели (план 25 S3): реестр живёт в памяти процесса, окончившаяся запись
# видна в снимке ещё 10 минут, потом удаляется лениво (при старте задания и чтении снимка).
JOB_TTL_SECONDS = 600
JOB_LOG_LINES = 50
JOB_ACTIONS = ("tick", "dispatcher", "update")

# Уведомления панели (план 3 S10). Это не канал Telegram из `pipeline.json`: здесь только
# то, что всплывает в браузере и зеркалится в уже настроенный канал.
NOTIFY_GAP = 30            # секунд: не чаще одного уведомления на проект
NOTIFY_LIMIT = 50          # потолок событий в ответе и строк истории доставок
PAUSE_WATCH = 10           # секунд: сверка глобальной паузы (стоп-флаги и карточки)
PAUSE_NOTICE = "⏸ Все проекты на паузе"
DELIVERY_FILE = "notify_deliveries.jsonl"   # файл истории доставок в state_dir проекта
NOTIFY_DEFAULT_HOURS = 3   # порог простоя, как WATCHDOG_DEFAULT_HOURS движка
NOTIFY_LABELS = {"step_started": "шаг в работе", "step_closed": "шаг закрыт (APPROVE)",
                 "changes_requested": "ревью вернуло правки", "plan_stopped": "стоп или инцидент плана",
                 "card_crashed": "карточка упала", "card_timed_out": "лимит времени",
                 "card_rate_limited": "упёрся в квоту", "tick_action": "тик сделал действие",
                 "plan_idle": "простой плана"}
NOTIFY_BAD = ("plan_stopped", "card_crashed")
NOTIFY_WARN = ("changes_requested", "card_timed_out", "card_rate_limited")
# Действия стража, которые считаются «тик сделал действие»: `idle` — это «ничего не делал».
NOTIFY_TICK_ACTIONS = ("create_step", "create_prompt", "create_prompt_review", "create_prompt_fix",
                       "create_review", "retry_pending", "hold_risk", "tg_dialog")
# Ключ карточки: `planloop:{план}:{шаг}:...`; шаг приводится к верхнему регистру.
CARD_KEY_RE = re.compile(r"planloop:([^:]+):([^:]+):")
# Строка плана в ответе `/api/projects` (план 6 S2): ровно эти поля и в этом порядке.
# Набор фиксируют тесты: по нему собирают вкладку «Планы» (S5) и «Обзор» (S6), поэтому
# поле нельзя ни добавить, ни убрать, не назвав это изменением контракта.
PLAN_ROW_FIELDS = ("id", "name", "state", "state_label", "action", "approval", "closed",
                   "total", "next", "stop", "hold", "driven", "idle")
# Название плана — `# `-заголовок файла без префикса номера («6. Панель…» → «Панель…»):
# то же правило, что у движка (`engine/analyze.py::_plan_title`), но импорт движка из
# плагина запрещён (D5), поэтому префикс снимается здесь.
PLAN_NAME_PREFIX_RE = re.compile(r"^\d+\.\s*")


def _allowed_origins(port: int) -> set[str]:
    """Источники, с которых панель вправе звать действия: только петля и свой порт."""
    return {f"http://127.0.0.1:{port}", f"http://localhost:{port}", f"http://[::1]:{port}"}


def _host_allowed(host: str, port: int) -> bool:
    """Разрешённые формы `Host` панели: петля и её порт (правило плана 25 S5)."""
    return host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}")


LOOPBACK_HOSTS = ("127.0.0.1", "localhost", "::1")


def _is_loopback_host(host: str) -> bool:
    """Адрес прослушивания панели — только петля (план 25 S5): те же три имени, что в `Host`."""
    return (host or "").strip().lower() in LOOPBACK_HOSTS


def _json_bytes(payload: dict) -> bytes:
    """Байтовое тело JSON: по нему же считается ETag, поэтому сериализация одна."""
    return json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")


def _etag(body: bytes) -> str:
    """ETag тела: sha256, первые 32 hex в кавычках (браузеру нужны кавычки)."""
    return '"' + hashlib.sha256(body).hexdigest()[:32] + '"'


def _if_none_match(header: str | None) -> str:
    """Нормализовать `If-None-Match`: без пробелов, `W/` и кавычек."""
    value = (header or "").strip()
    if value.startswith("W/"):
        value = value[2:].strip()
    return value.strip('"').strip()


def _accepts_gzip(header: str | None) -> bool:
    """Есть ли в `Accept-Encoding` токен `gzip` (параметры после `;` отбрасываются)."""
    for part in str(header or "").split(","):
        if part.split(";", 1)[0].strip().lower() == "gzip":
            return True
    return False


def _redact(text: str, secret: str) -> str:
    """Убрать секрет из текста: токен не попадает ни в ответ API, ни в лог панели (D6).

    Заменяется полное вхождение; в логе мастера нет ни токена, ни его частей — поэтому
    маски в нём нет вовсе, только путь к `.env`.
    """
    if not secret:
        return text
    return text.replace(secret, "***")


class Metrics:
    """Потокобезопасные счётчики работы панели для витрины `/api/metrics` (план 27 S1).

    Один объект на сервер (`make_server`), общий для состояний реестра; `State(...)`,
    созданный напрямую в тестах, получает свой. Счётчики кэшей `snapshot` и `dispatcher`
    здесь не хранятся — они читаются у самих модулей в момент сборки ответа, а суммы по
    четырём видам считаются там же (`payload`).
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._routes: dict[str, dict[str, int]] = {}
        self._caches: dict[str, dict[str, int]] = {
            "step": {"hits": 0, "misses": 0},
            "projects": {"hits": 0, "misses": 0},
        }
        self.engine_runs = 0
        self.sse_clients = 0
        self.sse_clients_peak = 0
        self.slow_requests = 0

    def record(self, key: str, ms: int) -> bool:
        """Записать длительность маршрута; True — запрос дольше `METRICS_SLOW_MS`."""
        with self._lock:
            row = self._routes.get(key)
            if row is None:
                row = self._routes[key] = {"count": 0, "total_ms": 0, "max_ms": 0, "last_ms": 0}
            row["count"] += 1
            row["total_ms"] += ms
            if ms > row["max_ms"]:
                row["max_ms"] = ms
            row["last_ms"] = ms
            if ms > METRICS_SLOW_MS:
                self.slow_requests += 1
                return True
            return False

    def cache(self, kind: str, hit: bool) -> None:
        """Записать попадание или промах кэша панели (`projects`, `step`)."""
        with self._lock:
            row = self._caches.setdefault(kind, {"hits": 0, "misses": 0})
            row["hits" if hit else "misses"] += 1

    def engine_run(self, count: int = 1) -> None:
        """Записать запуск движка панелью (вызовы `_run_engine`)."""
        if count <= 0:
            return
        with self._lock:
            self.engine_runs += count

    def sse_open(self) -> None:
        """Открыт поток `/api/events`: текущее число растёт, пик обновляется."""
        with self._lock:
            self.sse_clients += 1
            if self.sse_clients > self.sse_clients_peak:
                self.sse_clients_peak = self.sse_clients

    def sse_close(self) -> None:
        """Поток `/api/events` закрыт (срок, разрыв соединения или `close_server`)."""
        with self._lock:
            if self.sse_clients > 0:
                self.sse_clients -= 1

    def payload(self, jobs_active: int = 0, jobs_total: int = 0) -> dict:
        """Снимок витрины: ровно ключи схемы ответа `GET /api/metrics` (план 27 S1)."""
        snap_stats = snap.cache_stats()
        disp_stats = disp.cache_stats()
        with self._lock:
            caches = {
                "snapshot": {"hits": int(snap_stats.get("hits", 0)),
                             "misses": int(snap_stats.get("misses", 0))},
                "step": dict(self._caches["step"]),
                "projects": dict(self._caches["projects"]),
                "dispatcher": {"hits": int(disp_stats.get("hits", 0)),
                               "misses": int(disp_stats.get("misses", 0))},
            }
            cache_hits = sum(row["hits"] for row in caches.values())
            cache_misses = sum(row["misses"] for row in caches.values())
            routes = {key: dict(row) for key, row in self._routes.items()}
            engine_runs = self.engine_runs + int(snap_stats.get("engine_runs", 0))
            sse_clients = self.sse_clients
            sse_clients_peak = self.sse_clients_peak
            slow_requests = self.slow_requests
        return {
            "ok": True,
            "slow_threshold_ms": METRICS_SLOW_MS,
            "routes": routes,
            "cache_hits": cache_hits,
            "cache_misses": cache_misses,
            "caches": caches,
            "engine_runs": engine_runs,
            "sse_clients": sse_clients,
            "sse_clients_peak": sse_clients_peak,
            "jobs_active": int(jobs_active),
            "jobs_total": int(jobs_total),
            "slow_requests": slow_requests,
        }


def state_contract(project: Path) -> dict:
    """Сверить протокол контракта плагина и проекта (`.pipeline/contract.json`).

    Словарь: `plugin_protocol`, `project_protocol`, `status` (`ok`/`mismatch`/`absent`/
    `invalid`), `read_only`, `message`. Файла в проекте нет — `absent`: прежнее поведение,
    панель пишет как раньше. Чужой протокол или нечитаемый файл — только чтение.
    """
    plugin = int(CONTRACT["protocol"])
    path = Path(project) / ".pipeline" / "contract.json"
    if not path.is_file():
        return {"plugin_protocol": plugin, "project_protocol": None,
                "status": "absent", "read_only": False, "message": ""}
    invalid = "контракт: .pipeline/contract.json не читается — панель только читает"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"plugin_protocol": plugin, "project_protocol": None,
                "status": "invalid", "read_only": True, "message": invalid}
    got = data.get("protocol") if isinstance(data, dict) else None
    if isinstance(got, bool) or not isinstance(got, int):
        return {"plugin_protocol": plugin, "project_protocol": None,
                "status": "invalid", "read_only": True, "message": invalid}
    if got != plugin:
        return {"plugin_protocol": plugin, "project_protocol": got,
                "status": "mismatch", "read_only": True,
                "message": f"контракт: протокол {got}, ожидался {plugin} — панель только читает"}
    return {"plugin_protocol": plugin, "project_protocol": got,
            "status": "ok", "read_only": False, "message": ""}


class State:
    """Разделяемое состояние сервера: проект, журнал действий, режим чтения.

    Один `State` на проект реестра (D6): журнал действий, кэш проверок и настройки
    панели не смешиваются у соседних проектов. `id` и `name` — из реестра (D5).
    """

    def __init__(self, project: Path, preview: bool = False, board: str | None = None,
                 project_id: str = "", name: str = "") -> None:
        self.project = project
        self.preview = preview
        self.board = board
        self.id = project_id or project.name
        self.name = name or project.name
        self.log: deque[str] = deque(maxlen=200)
        self.cache: dict[str, Any] = {}
        self.lock = threading.Lock()
        # Контракт плагин↔движок (план 27 S6): чужой протокол проекта держит панель
        # только на чтение; причина остаётся строкой в журнале панели.
        self.contract = state_contract(project)
        if self.contract["read_only"]:
            self.note(self.contract["message"])
        # Проверки (план 3 S5): последний результат и признак «проверка идёт».
        self.checks: dict[str, Any] | None = None
        self.checks_lock = threading.Lock()
        # Сводка реестра (план 3 S6): кэш на CACHE_TTL, чтобы переключение вкладок
        # не запускало `gate.py --plans` по каждому проекту (D8).
        # Значение: (monotonic, payload) или (monotonic, payload, отпечаток доски) — план 25 S4.
        self.projects_cache: tuple | None = None
        # Обновление сводки в фоне (план 25 S4, Д6): stale-while-revalidate — старый ответ
        # отдаётся сразу, свежий собирает один поток на состояние.
        self.projects_lock = threading.Lock()
        self.projects_refreshing = False
        # Уведомления (план 3 S10): отметки доставки живут в памяти сервера — после
        # перезапуска событие может напомнить о себе ещё раз, зато не нужен второй файл
        # состояния и нет риска «потерять» отправку при падении.
        self.notified: dict[str, float] = {}
        self.notified_project: dict[str, float] = {}
        # Первый кадр потока ничего не доставляет: иначе каждое открытие панели заново
        # всплывало бы старые события (D7).
        self.notify_primed = False
        # Обновление плагина: последний ответ GitHub (проверка идёт в фоне, снимок её
        # не ждёт — сеть не должна тормозить панель).
        self.update_info: dict[str, Any] = {}
        self.update_lock = threading.Lock()
        # Глобальная пауза панели: состояние кнопки считает фоновый сторож, снимок его
        # только читает — иначе каждый кадр запускал бы `gate.py --plans` по всем проектам.
        self.pause: dict[str, Any] = {}
        self.pause_lock = threading.Lock()
        # Жест паузы идёт в фоне: движок может ждать блокировку тика, пока идёт шаг.
        self.pause_task: threading.Thread | None = None
        self.pause_pending = False
        # Автозагрузка: статус спрашивается у системы один раз и после переключения.
        self.autostart: dict[str, Any] = {}
        # Порт, который слушает панель: автозагрузке нужно записать именно его.
        self.port: int = 0
        # Витрина работы панели (план 27 S1): свой объект метрик, пока состояние не
        # привязано к серверу (`make_server` подменяет его общим на сервер).
        self.metrics = Metrics()
        # Кэш экрана шага `/api/step` по отпечатку источников (план 27 S1; ключ и значение
        # уточнены планом 25 S4, Д1): ключ → (тело ответа, ETag).
        self.step_cache: dict[tuple, tuple[bytes, str]] = {}
        # Реестр фоновых заданий панели (план 25 S3): id задания → запись. Живёт в памяти
        # процесса; после перезапуска панели заданий нет.
        self.jobs: dict[str, dict] = {}
        self.jobs_lock = threading.Lock()

    def note(self, text: str) -> None:
        with self.lock:
            self.log.append(text.strip()[:2000])

    def tail(self, limit: int = 40) -> list[str]:
        with self.lock:
            return list(self.log)[-limit:]


# ── фоновые задания панели (план 25 S3) ──
def _job_clip(text: str, limit: int = 2000) -> str:
    return str(text or "")[:limit]


def _job_append_log(job: dict, line: str) -> None:
    """Дописать строку хвоста; старые вытесняются (вызывать под `state.jobs_lock`)."""
    log = job.setdefault("log", [])
    log.append(_job_clip(line))
    if len(log) > JOB_LOG_LINES:
        del log[:-JOB_LOG_LINES]


def _job_progress(state: State, job: dict, text: str) -> None:
    """Выставить «какой шаг идёт» у задания (под замком реестра)."""
    with state.jobs_lock:
        job["progress"] = str(text or "")


def _jobs_prune(state: State) -> None:
    """Удалить окончившиеся задания старше TTL (под `state.jobs_lock`, Д1/Д7)."""
    now = time.monotonic()
    for job_id in list(state.jobs):
        job = state.jobs.get(job_id) or {}
        if job.get("status") == "running":
            continue
        ended = job.get("_ended")
        if ended is not None and now - float(ended) > JOB_TTL_SECONDS:
            state.jobs.pop(job_id, None)


def jobs_signature(state: State) -> tuple:
    """Дешёвая подпись реестра заданий: по ней поток событий шлёт кадр (C7, Д10)."""
    with state.jobs_lock:
        return tuple(
            (job.get("id"), job.get("status"), job.get("progress"),
             len(job.get("log") or []),
             (job.get("log") or [""])[-1] if job.get("log") else "",
             job.get("result"), job.get("error"))
            for job in state.jobs.values()
        )


def jobs_view(state: State) -> list[dict]:
    """Записи заданий для снимка: копии, новые сверху, просроченные убраны (C5, Д7)."""
    with state.jobs_lock:
        _jobs_prune(state)
        rows = sorted(state.jobs.values(),
                      key=lambda job: float(job.get("_started") or 0.0), reverse=True)
        copies = []
        for job in rows:
            row = {key: value for key, value in job.items() if not key.startswith("_")}
            if isinstance(row.get("log"), list):
                row["log"] = list(row["log"])
            copies.append(row)
        return copies


def _reset_caches_after_job(state: State) -> None:
    """Сбросить кэши после фонового действия — те же, что после синхронного (C6, Д8)."""
    snap.clear_cache()
    state.projects_cache = None
    panel_pause.clear_cache()
    state.step_cache.clear()
    lock = getattr(Handler, "states_lock", None)
    states = getattr(Handler, "states", None)
    if lock is not None and isinstance(states, dict):
        with lock:
            others = list(states.values())
        for other in others:
            other.step_cache.clear()


def _job_label(action: str, payload: dict) -> str:
    """Человеческая подпись задания для реестра и блока «Задания» (C1)."""
    if action == "tick":
        plan = str(payload.get("plan") or "").strip()
        return "Тик" + (f" · план {plan}" if plan else "")
    if action == "dispatcher":
        op = str(payload.get("op") or "").strip().lower()
        return "Диспетчер" + (f": {op}" if op else "")
    if action == "update":
        return "Обновление плагина"
    return action


def _job_progress_text(action: str, payload: dict) -> str:
    """Стартовый прогресс задания по Д9: какой шаг идёт."""
    if action == "dispatcher":
        op = str(payload.get("op") or "").strip().lower()
        return "диспетчер:" + (f" {op}" if op else " операция")
    if action == "update":
        return "обновление плагина"
    if action == "tick":
        plan = str(payload.get("plan") or "").strip()
        return "движок: gate.py --run" + (f" --plan {plan}" if plan else "")
    return action


def start_job(state: State, action: str, label: str, fn) -> dict:
    """Запустить фоновое задание или отказать 409-ом, если такое уже идёт (C1, Д3).

    `fn(job)` получает запись задания и возвращает словарь той же формы, что синхронное
    действие. Рабочий поток ловит `Exception`, чтобы необработанное исключение не роняло
    прогон (`PytestUnhandledThreadExceptionWarning`), и в `finally` сбрасывает кэши.
    """
    with state.jobs_lock:
        _jobs_prune(state)
        for existing in state.jobs.values():
            if existing.get("action") == action and existing.get("status") == "running":
                return {"ok": False, "busy": True, "job_id": existing.get("id"),
                        "error": f"задание уже выполняется: {existing.get('label') or action}"}
        job_id = uuid.uuid4().hex[:12]
        now = time.monotonic()
        job: dict = {
            "id": job_id,
            "action": action,
            "label": label or action,
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "status": "running",
            "progress": label or f"выполняется: {action}",
            "log": [_job_clip(f"начато: {label or action}")],
            "result": "",
            "error": "",
            "_started": now,
            "_ended": None,
        }
        state.jobs[job_id] = job

    def worker() -> None:
        try:
            result = fn(job)
        except Exception as exc:                            # noqa: BLE001
            with state.jobs_lock:
                job["status"] = "failed"
                job["progress"] = "ошибка"
                job["error"] = _job_clip(f"{type(exc).__name__}: {exc}")
                _job_append_log(job, job["error"])
                job["_ended"] = time.monotonic()
        else:
            with state.jobs_lock:
                if not isinstance(result, dict):
                    result = {}
                for line in result.get("log") or []:
                    if str(line).strip():
                        _job_append_log(job, str(line))
                for key in ("stdout", "stderr"):
                    text = str(result.get(key) or "").strip()
                    for line in text.splitlines():
                        if line.strip():
                            _job_append_log(job, line)
                ok = result.get("ok") is True
                if ok:
                    message = str(result.get("message") or "").strip()
                    if not message:
                        out_lines = [ln.strip() for ln in
                                     str(result.get("stdout") or "").splitlines()
                                     if ln.strip()]
                        message = out_lines[-1] if out_lines else ""
                    job["status"] = "done"
                    job["progress"] = "готово"
                    job["result"] = _job_clip(message or "готово", 300)
                    job["error"] = ""
                else:
                    error = str(result.get("error") or "").strip()
                    job["status"] = "failed"
                    job["progress"] = "ошибка"
                    job["error"] = _job_clip(error or "задание завершилось с ошибкой")
                    _job_append_log(job, job["error"])
                job["_ended"] = time.monotonic()
        finally:
            try:
                _reset_caches_after_job(state)
            except Exception as exc:                        # noqa: BLE001
                state.note(f"задание {action}: сброс кэшей — {type(exc).__name__}: {exc}")

    thread = threading.Thread(target=worker, daemon=True, name=f"pipeline-job-{action}")
    thread.start()
    return job


def _run_engine(state: State, *args: str, timeout: int = 900) -> dict:
    state.metrics.engine_run()
    res = proj.run_engine(state.project, "gate.py", *args, timeout=timeout)
    out = (res.stdout or "").strip()
    err = (res.stderr or "").strip()
    state.note(f"$ gate.py {' '.join(args)}\n{out or err}".strip())
    ok = res.returncode == 0
    # Движок до 0.33 отвечал на «команда не применена» кодом 0: панель показывала «готово»
    # на непринятый ответ. Текст проверяется всегда — старый движок в проекте не повод врать.
    if ok and "не применена" in f"{out}\n{err}":
        ok = False
    return {"ok": ok, "stdout": out, "stderr": err}


def act_tick(state: State, payload: dict, progress=None) -> dict:
    """Тик выбранного плана; план вне ведения отказывается до запуска движка.

    Условие проверяет сборщик `snapshot.tick_refusal` — тот же порядок (`normalize` →
    `registry.get` → `driven_ids`) и тот же текст, что у ветки `--run --plan` в движке:
    иначе панель обещала бы работу, которую движок отказывается делать, и заводила бы
    карточки неведо́мому плану. `None` — прежний путь: движок отвечает сам. Код 400 панель
    ставит по `ok: false`; префикс «ошибка: » движка в тексте не повторяем — страница
    показывает поле `error` тостом.
    """
    plan = str(payload.get("plan") or "").strip()
    refusal = snap.tick_refusal(state.project, plan) if plan else None
    if refusal:
        return {"ok": False, "error": refusal}
    extra = ["--plan", plan] if plan else []
    # Фоновое задание (план 25 S3) видит, какой шаг идёт: движок, затем сборка снимка.
    if progress is not None:
        progress("движок: gate.py --run" + (f" --plan {plan}" if plan else ""))
    result = _run_engine(state, "--run", *extra)
    if progress is not None:
        progress("снимок состояния")
    result["snapshot"] = snap.snapshot(state.project, plan or None)
    return result


def _last_line(text: str) -> str:
    """Последняя непустая строка вывода движка: её и читает владелец тостом."""
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    return lines[-1] if lines else ""


def act_stop(state: State, payload: dict) -> dict:
    reason = str(payload.get("reason") or "остановка владельца").strip()
    result = _run_engine(state, "--stop", reason)
    # Заявка на остановку применяется ближайшим тиком: тост обязан сказать «принято»,
    # а не общее «готово» — иначе владелец не знает, встал ли конвейер (план 19, S2).
    line = _last_line(result["stdout"])
    if result["ok"] and line:
        result["message"] = line
    return result


def act_resume(state: State, payload: dict) -> dict:
    result = _run_engine(state, "--resume")
    line = _last_line(result["stdout"])
    if result["ok"] and line:
        result["message"] = line
    return result


def act_plan_fix(state: State, payload: dict) -> dict:
    """Ещё один ручной круг правок плана: маркер `plan_N_rounds.json` и снятие owner-стопа.

    Жест состоит из двух шагов, и порядок обязателен: сначала маркер на диске (его читает
    следующий тик), потом адресное снятие стопа — `python .pipeline/gate.py --plan N
    --resume`. Без `--plan` команда сняла бы стоп плану по умолчанию, что и случилось бы
    на вкладке с соседним планом (та же ошибка, что у `act_hold`). Первый круг из панели
    разрешён только при исчерпанном бюджете, но сервер это правило не перепроверяет:
    решение о лимите — у стража, а жест «+1 круг» идемпотентным не является.
    """
    raw = str(payload.get("plan") or "").strip()
    if not raw.isdecimal():
        return {"ok": False, "error": "нужно поле plan: номер плана"}
    plan = str(int(raw))
    marker = plan_rounds.grant(state.project, plan, "ручной круг правок из панели")
    result = _run_engine(state, "--plan", plan, "--resume")
    extra = int(marker.get("extra_fix_rounds") or 0)
    budget = plan_rounds.budget(proj.read_config(Path(state.project)), extra)
    result.update({
        "marker": os.path.relpath(plan_rounds.marker_path(state.project, plan),
                                  state.project),
        "extra_fix_rounds": extra,
        # Номер круга берётся из борды, а жест борду не читает: называем бюджет и жест,
        # иначе сообщение обещало бы число, которого обработчик не знает.
        "message": f"ручной круг правок: +1, бюджет {budget} (ручных: {extra})",
    })
    return result


def act_hold(state: State, payload: dict) -> dict:
    step = str(payload.get("step") or "").strip()
    if not step:
        return {"ok": False, "error": "нужен шаг"}
    plan = str(payload.get("plan") or "").strip()
    # Без `--plan` ручной допуск записался бы плану по умолчанию: на вкладке «Шаг» выбран
    # может быть соседний план, поэтому его номер идёт в команду.
    extra = ["--plan", plan] if plan else []
    return _run_engine(state, "--hold", step, *extra)


def act_unhold(state: State, payload: dict) -> dict:
    step = str(payload.get("step") or "").strip()
    if not step:
        return {"ok": False, "error": "нужен шаг"}
    plan = str(payload.get("plan") or "").strip()
    extra = ["--plan", plan] if plan else []
    return _run_engine(state, "--unhold", step, *extra)


def act_novice_undo(state: State, payload: dict) -> dict:
    """Отменить авто-приём плана — тем же `novice.undo`, что у CLI (Д8).

    Панель не переписывает отказ и статусы (`undone/not-accepted/expired/started/conflict`):
    это контракт CLI и панели, второй его расчёт разошёлся бы с командой. Нет номера плана —
    ошибка ввода, общая ветка `POST /api/action` превратит её в код 400.
    """
    plan = str(payload.get("plan") or "").strip()
    if not plan.isdecimal():
        return {"ok": False, "error": "нужно поле plan: номер плана"}
    return novice.undo(state.project, plan)


def act_dispatcher(state: State, payload: dict) -> dict:
    """Действия вкладки «Диспетчер»: пауза/продолжение плана и карточки борды.

    Набор операций закрыт: `pause` и `resume` идут движком (`--plan … --stop/--resume`,
    те же команды, что у кнопок плана), `reclaim`/`unblock`/`archive` — CLI борды.
    Панель не переписывает план и не ставит вердикты: диспетчер управляет процессами,
    а не содержанием шагов.
    """
    op = str(payload.get("op") or "").strip().lower()
    plan = str(payload.get("plan") or "").strip()
    card = str(payload.get("card") or "").strip()
    reason = str(payload.get("reason") or "действие владельца из диспетчера").strip()
    result: dict
    try:
        if op in ("pause", "resume"):
            if not plan:
                return {"ok": False, "error": "нужен номер плана"}
            if op == "pause":
                result = _run_engine(state, "--plan", plan, "--stop", reason)
            else:
                result = _run_engine(state, "--plan", plan, "--resume")
        elif op in ("reclaim", "unblock", "archive"):
            if not card:
                return {"ok": False, "error": "нужна карточка"}
            cfg = proj.read_config(state.project)
            board = str(payload.get("board") or (cfg.get("board") if cfg else "") or "")
            if not board:
                return {"ok": False, "error": "у проекта нет борды"}
            argv = [proj.hermes_bin(), "kanban", "--board", board, op, card]
            if op == "unblock":
                argv += ["--reason", reason]
            res = proj.run(argv, cwd=state.project, timeout=180)
            ok = res.returncode == 0
            result = {"ok": ok, "stdout": (res.stdout or "").strip(),
                      "stderr": (res.stderr or "").strip()}
            if not ok and not result.get("error"):
                result["error"] = (result["stderr"] or result["stdout"]
                                   or "команда борды не удалась")
            state.note(f"$ hermes kanban {' '.join(argv[3:])}\n"
                       f"{result['stdout'] or result['stderr']}".strip())
        else:
            return {"ok": False, "error": f"неизвестная операция диспетчера: {op}"}
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
    disp.clear_cache()
    return result


def act_answer(state: State, payload: dict) -> dict:
    """Ответ на вопрос шага из окна панели (8-S5): тот же путь, что `/answer` и CLI.

    Движок зовётся адресно (`--plan`): окно может быть открыто по соседнему плану, а
    ответ без номера записался бы плану по умолчанию — второй путь к тому же состоянию.
    """
    question = str(payload.get("question") or "").strip()
    value = str(payload.get("value") or "").strip()
    if not question or not value:
        return {"ok": False, "error": "нужен вопрос и вариант"}
    plan = str(payload.get("plan") or "").strip()
    extra = ["--plan", plan] if plan else []
    result = _run_engine(state, "--answer", question, value, *extra)
    text = (result.get("stdout") or "").strip()
    if result.get("ok"):
        result["message"] = text.splitlines()[-1] if text else f"ответ на {question} записан"
    else:
        # Отказ читается владельцем, а не разработчиком: «ошибка:» из stderr снимается,
        # причина остаётся дословной (вопрос закрыт, шаг чужой, идёт тик).
        reason = (result.get("stderr") or text or "движок ответ не принял").strip()
        result["error"] = reason.removeprefix("ошибка:").strip()
    return result


# ── глобальная пауза и автозагрузка: жесты на всю панель, а не на проект ──
# Эти действия не адресуются одному проекту: пауза обходит реестр, автозагрузка — про
# саму панель. Поэтому `do_POST` кладёт им реестр в тело и не требует `.pipeline`
# в проекте сервера.

PANEL_WIDE_ACTIONS = ("pause_all", "resume_all", "autostart")


def _panel_rows(state: State, payload: dict) -> list[dict]:
    """Строки реестра для жеста на всю панель.

    Реестр кладёт `do_POST`; без него (прямой вызов обработчика) жест применяется к
    одному проекту состояния — это единственный проект, о котором обработчик знает.
    """
    rows = payload.get("_registry")
    if isinstance(rows, list) and rows:
        return [row for row in rows if isinstance(row, dict)]
    return [{"id": state.id, "name": state.name, "root": str(state.project)}]


def _pause_note(state: State, result: dict) -> None:
    """Журнал панели: что остановлено и что не получилось — построчно."""
    if result.get("text"):
        state.note(str(result["text"]))
    for item in result.get("failed") or []:
        if isinstance(item, dict):
            state.note(f"пауза: {item.get('name') or item.get('project')} "
                       f"план {item.get('plan') or '—'}: {item.get('error')}")


def _start_gesture(state: State, payload: dict, action: str) -> dict:
    """Запустить жест паузы в фоне: движок может ждать блокировку тика до получаса.

    `gate.py --stop` берёт блокировку тика, а её держит идущий шаг, поэтому синхронный
    HTTP-ответ висел бы ровно тогда, когда стоп нужен сильнее всего. Кнопка получает
    ответ сразу, состояние и журнал обновляет воркер, подпись берёт из снимка
    (`pause.working`). Второй жест во время работы отклоняется: два потока дрались бы
    за ту же блокировку движка.
    """
    with state.pause_lock:
        if state.pause_pending:
            return {"ok": False, "busy": True,
                    "text": "жест паузы уже выполняется — дождись его конца"}
        state.pause_pending = True
    rows = _panel_rows(state, payload)
    worker_fn = panel_pause.pause_all if action == "pause_all" else panel_pause.resume_all

    def worker() -> None:
        try:
            result = worker_fn(rows, state.board)
            _pause_note(state, result)
            fresh = result.get("state")
            if fresh:
                with state.pause_lock:
                    state.pause = fresh
        except Exception as exc:                        # noqa: BLE001
            proj.debug_note("pause", exc)
            state.note(f"пауза: {type(exc).__name__}: {exc}")
        finally:
            with state.pause_lock:
                state.pause_pending = False

    thread = threading.Thread(target=worker, daemon=True, name=f"pipeline-{action}")
    with state.pause_lock:
        state.pause_task = thread
    thread.start()
    text = ("остановка после шага запрошена: ждём движок" if action == "pause_all"
            else "снятие паузы запрошено: ждём движок")
    return {"ok": True, "started": True, "text": text}


def act_pause_all(state: State, payload: dict) -> dict:
    """«Остановить после шага»: owner-стоп-флаг всем открытым планам реестра."""
    return _start_gesture(state, payload, "pause_all")


def act_resume_all(state: State, payload: dict) -> dict:
    """«Запустить всё»: снять стоп-флаги, которые поставила пауза."""
    return _start_gesture(state, payload, "resume_all")


def act_autostart(state: State, payload: dict) -> dict:
    """Автозагрузка панели: включить или выключить по чекбоксу в настройках."""
    raw = payload.get("on")
    if not isinstance(raw, bool):
        return {"ok": False, "error": "нужно поле on: true|false"}
    project = state.project
    if raw:
        result = autostart.enable(project, state.port)
    else:
        result = autostart.disable()
    fresh = result.get("status") or autostart.status(project)
    state.autostart = fresh
    state.note(("автозагрузка включена: " if raw else "автозагрузка выключена: ")
               + str(fresh.get("mechanism") or fresh.get("path") or ""))
    result["autostart"] = fresh
    # Плагин ставится один на профиль: панели других проектов тоже надо перечитать статус.
    return result


def _backup_path(root: Path) -> Path:
    """Резервная копия конфигурации: байты файла до последнего сохранения (D5)."""
    return Path(root) / ".pipeline" / "state" / BACKUP_NAME


def _backup_info(root: Path) -> dict:
    """Структура копии для ответа: одна и та же у сохранения и у `GET /api/config` (§6.5)."""
    path = _backup_path(root)
    info = {"exists": path.is_file(), "path": f".pipeline/state/{BACKUP_NAME}",
            "bytes": 0, "saved_at": ""}
    if info["exists"]:
        stat = path.stat()
        info["bytes"] = stat.st_size
        info["saved_at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime))
    return info


def _config_sha(raw: bytes) -> str:
    """sha256 байтов `pipeline.json` — по нему форма сверяет, что читала тот же файл.

    Пустые байты (файла нет) дают пустую строку, а не sha256 пустоты: у отсутствующего
    файла нет версии, и сверять форму не с чем.
    """
    return hashlib.sha256(raw).hexdigest() if raw else ""


def _read_config_file(path: Path) -> tuple[dict | None, bytes, tuple[str, str] | None]:
    """Прочитать `pipeline.json` байтами: (словарь, байты, беда или None).

    Байты нужны предпросмотру и откату: кириллица и отсутствующий в конце перевод
    строки обязаны пережить круговой рейс без пересборки (D4, D5). Читает файл сам,
    а не `proj.read_config`: тот глотает ошибку разбора и отдаёт `{}` — сохранение
    затёрло бы битый файл молча.

    Беды: `("missing", "")` — файла нет, `("encoding", "")` — не UTF-8,
    `("json", текст ошибки)` — не разбирается, `("shape", "")` — не объект.
    """
    try:
        raw = path.read_bytes()
    except OSError:
        return None, b"", ("missing", "")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None, raw, ("encoding", "")
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, raw, ("json", str(exc))
    if not isinstance(data, dict):
        return None, raw, ("shape", "")
    return data, raw, None


def _refusal(problem: tuple[str, str]) -> str:
    """Почему правку отклонили (D7): файл не тронут, объяснение — пользователю."""
    kind, detail = problem
    if kind == "json":
        return f"pipeline.json не разбирается как JSON: {detail} — правка отклонена, файл не тронут"
    if kind == "missing":
        return "pipeline.json не найден — правка отклонена, файл не тронут"
    if kind == "encoding":
        return "pipeline.json не в кодировке UTF-8 — правка отклонена, файл не тронут"
    return "pipeline.json должен содержать объект — правка отклонена, файл не тронут"


def _view_errors(problem: tuple[str, str] | None) -> list[str]:
    """Ошибки для `GET /api/config` (§6.5): панель показывает их рядом с формой.

    Файла, которого нет, это ещё не беда: форма отдаётся пустой, а откажет
    сохранение — так «нет файла» и «файл битый» остаются разными состояниями.
    """
    if problem is None:
        return []
    kind, detail = problem
    if kind == "json":
        return [f"pipeline.json не разбирается: {detail}"]
    if kind == "encoding":
        return ["pipeline.json не в кодировке UTF-8"]
    if kind == "shape":
        return ["pipeline.json должен содержать объект"]
    return []


def _path_error(root: Path, raw: object) -> str:
    """Пустая строка, если путь годен, иначе объяснение (D3, §6.1).

    Скрытые каталоги разрешены: `.pipeline/state` — умолчание движка, а отбор части,
    начинающейся с точки, записал бы в файл путь не тот. Помощник свой, а не
    `snapshot.safe_path`: тот зарезал бы законное умолчание (факт 12).
    """
    text = str(raw if raw is not None else "").strip().replace("\\", "/")
    if not text:
        return "путь не может быть пустым"
    if text.startswith(("/", "~")) or re.match(r"^[A-Za-z]:", text) or Path(text).is_absolute():
        return "нужен путь относительно корня проекта"
    parts = text.split("/")
    if ".." in parts:
        return "путь вне корня проекта"
    base = Path(root).resolve()
    target = (base / Path(*parts)).resolve()
    if target != base and base not in target.parents:
        return "путь вне корня проекта"
    return ""


def _int_value(raw: object, minimum: int) -> int | None:
    """Целое из значения поля: int или строка из цифр; None — не число или меньше предела.

    `bool` отвергается: для Python `True` — это `1`, а для владельца это не число.
    Движок принимает те же формы (`engine/config.py::_fix_rounds`), и панель обязана
    судить так же — она пишет файл, который движок потом читает.
    """
    if isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        number = raw
    elif isinstance(raw, str) and raw.strip().isdigit():
        number = int(raw.strip())
    else:
        return None
    return number if number >= minimum else None


def _mode_value(raw: object, allowed: tuple[str, ...]) -> str | None:
    """Режим из значения поля: `strip` + нижний регистр; None — вне белого списка.

    Так же нормализует движок (`engine/config.py::Config`), поэтому `" HOLD "` даёт
    `hold` и в файле, а не «почти похожее» значение.
    """
    text = str(raw if raw is not None else "").strip().lower()
    return text if text in allowed else None


def _merged_block(cfg: dict, key: str) -> dict:
    """Копия блока-объекта из кандидата под точечную правку; не-объект — пустой блок.

    Слияние, а не замена: правка одного подключа не стирает соседние (D1), а копия
    не даёт менять вложенные словари исходного конфига.
    """
    old = cfg.get(key)
    return dict(old) if isinstance(old, dict) else {}


def _unknown_error(prefix: str, value: dict, allowed: tuple[str, ...]) -> str:
    """Отказ про неизвестные поля блока: имя ключа и список допустимых (план 26 S4)."""
    unknown = sorted(str(name) for name in value if name not in allowed)
    if not unknown:
        return ""
    return f"{prefix}: неизвестные поля {unknown}, допустимы {sorted(allowed)}"


def _factor_value(raw: object) -> float | None:
    """Множитель `runtime_guard.factor`: число строго больше 1.0, не `bool`."""
    if isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    elif isinstance(raw, str):
        try:
            value = float(raw.strip().replace(",", "."))
        except ValueError:
            return None
    else:
        return None
    if not (1.0 < value < float("inf")):
        return None
    return value


# Допустимые поля блоков конфига (план 26 S4): те же наборы, что разбирает движок
# (`engine/config.py::DEFAULTS` и их разборы `::_plan_growth`, `::_step_runs`, `::_tools`,
# `::_runtime_guard`). Дублируются рядом с правилами, чтобы отказ называл поля.
GROWTH_FIELDS = ("chars_per_finding", "enforce", "percent")
TOOLS_FIELDS = ("stall_repeats", "stall_seconds")
GUARD_FIELDS = ("enabled", "escalations", "factor")
RUNS_FIELDS = ("budget", "path", "timeout")
SKILLS_LIST_FIELDS = ("step", "review", "prompt")
NOTIFY_FIELDS = ("enabled", "token_env", "chat_env", "prefix", "watchdog_hours", "digest_at",
                 "answer_timeout", "commands", "dialog", "stop_age_minutes", "repeat_minutes",
                 "blocked_age_minutes")
NOTIFY_COMMANDS_FIELDS = ("enabled", "wait")
NOTIFY_DIALOG_FIELDS = ("enabled", "max_turns", "run_budget", "timeout",
                        "session_max_messages", "session_max_tokens", "tokens_per_char",
                        "toolsets")
NOTIFY_DIALOG_INTS = ("max_turns", "run_budget", "timeout", "session_max_messages",
                      "session_max_tokens")
NOTIFY_MINUTE_FIELDS = ("stop_age_minutes", "repeat_minutes", "blocked_age_minutes")


def _validate_patch(cfg: dict, patch: dict, root: Path) -> tuple[dict, list[str], list[str]]:
    """Кандидат конфигурации под патч формы: (словарь, ошибки, заметки) (D1, §6.1).

    Судятся только ключи патча: файловые чужие ключи проходят без изменений, а
    неизвестный панели ключ, если её прислали, пишется как есть — ни валидации, ни
    потери (D1). Лишние подключи `runtimes`/`paths` сохраняются. Любая ошибка
    отклоняет весь патч, но панель получает их все сразу и показывает списком.
    """
    errors: list[str] = []
    notes: list[str] = []
    candidate = dict(cfg)
    for key in patch:
        value = patch[key]
        if key in ("project", "board"):
            text = str(value if value is not None else "").strip()
            if not text:
                errors.append(f"{key}: значение не может быть пустым")
                continue
            candidate[key] = text
        elif key == "require_prompt":
            candidate[key] = bool(value)
        elif key == "driven_plans":
            items = value
            if isinstance(items, str):
                items = [v.strip() for v in items.split(",") if v.strip()]
            if not isinstance(items, list):
                errors.append("driven_plans: список или строка через запятую")
                continue
            plans: list[str] = []
            for item in items:
                text = str(item).strip()
                if text != "*" and not text.isdecimal():
                    errors.append("driven_plans: элемент должен быть * или номером плана")
                    break
                plans.append(text)
            else:
                candidate["driven_plans"] = plans
                if not plans:
                    notes.append("driven_plans пуст — страж не поведёт ни одного плана")
        elif key == "runtimes":
            if not isinstance(value, dict):
                errors.append("runtimes: нужен объект вида {\"step\": \"3h\"}")
                continue
            old = candidate.get("runtimes")
            merged = dict(old) if isinstance(old, dict) else {}
            bad = False
            for name, raw in value.items():
                if name not in RUNTIME_KEYS:
                    merged[name] = raw
                    continue
                text = str(raw if raw is not None else "").strip()
                if not RUNTIME_RE.match(text):
                    errors.append(f"runtimes.{name}: ожидается формат Nm или Nh (например, 45m, 3h)")
                    bad = True
                elif int(text[:-1]) <= 0:
                    errors.append(f"runtimes.{name}: время должно быть больше нуля")
                    bad = True
                else:
                    merged[name] = text
            if not bad:
                candidate["runtimes"] = merged
        elif key == "quiet_hours":
            # Пауза по расписанию (0.28.2): панель обязана судить окна теми же правилами,
            # что движок, — иначе форма запишет файл, который движок потом не прочитает.
            if not isinstance(value, dict):
                errors.append('quiet_hours: нужен объект вида {"enabled": true, '
                              '"windows": [{"from": "23:00", "to": "07:00"}]}')
                continue
            enabled = value.get("enabled", False)
            if not isinstance(enabled, bool):
                errors.append("quiet_hours.enabled: true или false")
                continue
            raw_windows = value.get("windows")
            if raw_windows is None:
                raw_windows = []
            if not isinstance(raw_windows, list):
                errors.append("quiet_hours.windows: список интервалов")
                continue
            if len(raw_windows) > PAUSE_WINDOWS_MAX:
                errors.append(f"quiet_hours.windows: интервалов не больше {PAUSE_WINDOWS_MAX}")
                continue
            parsed: list[dict] = []
            bad = False
            for index, item in enumerate(raw_windows, start=1):
                if not isinstance(item, dict):
                    errors.append(f"quiet_hours.windows[{index}]: нужен объект "
                                  '{"from": "23:00", "to": "07:00"}')
                    bad = True
                    continue
                start = str(item.get("from") if item.get("from") is not None else "").strip()
                end = str(item.get("to") if item.get("to") is not None else "").strip()
                item_bad = False
                for name, text in (("from", start), ("to", end)):
                    if not PAUSE_TIME_RE.match(text):
                        errors.append(f"quiet_hours.windows[{index}].{name}: "
                                      "ожидается время ЧЧ:ММ (например, 23:00)")
                        item_bad = True
                if item_bad:
                    bad = True
                    continue
                if start == end:
                    errors.append(f"quiet_hours.windows[{index}]: начало и конец совпадают")
                    bad = True
                    continue
                if {"from": start, "to": end} in parsed:
                    errors.append(f"quiet_hours.windows[{index}]: интервал {start}–{end} "
                                  "уже задан")
                    bad = True
                    continue
                parsed.append({"from": start, "to": end})
            if bad:
                continue
            candidate["quiet_hours"] = {"enabled": enabled, "windows": parsed}
            if enabled and not parsed:
                notes.append("пауза включена, но интервалы не заданы — тики идут круглосуточно")
            if parsed and not enabled:
                notes.append("интервалы заданы, но пауза выключена — тики идут круглосуточно")
        elif key == "notify":
            # Уведомления и ответ на вопрос шага (план 26 S4): судятся все поля движка,
            # вложенные блоки `commands`/`dialog` сливаются по полям со старыми, чужие
            # поля верхнего уровня — отказ с именем ключа.
            if not isinstance(value, dict):
                errors.append('notify: нужен объект вида {"answer_timeout": 3600}')
                continue
            unknown = _unknown_error("notify", value, NOTIFY_FIELDS)
            if unknown:
                errors.append(unknown)
                continue
            merged = _merged_block(candidate, "notify")
            bad = False
            for name, raw in value.items():
                if name == "answer_timeout":
                    try:
                        seconds = int(float(raw if raw is not None else ""))
                    except (TypeError, ValueError):
                        errors.append("notify.answer_timeout: секунды числом (0 — автовыбора нет)")
                        bad = True
                        continue
                    if seconds < 0:
                        errors.append("notify.answer_timeout: ноль или больше")
                        bad = True
                        continue
                    merged[name] = seconds
                    if seconds == 0:
                        notes.append("автовыбор рекомендации выключен — вопрос ждёт ответа человека")
                elif name == "enabled":
                    if not isinstance(raw, bool):
                        errors.append("notify.enabled: true или false (JSON)")
                        bad = True
                        continue
                    merged[name] = raw
                elif name in ("token_env", "chat_env"):
                    if not isinstance(raw, str) or not raw.strip():
                        errors.append(f"notify.{name}: непустая строка")
                        bad = True
                        continue
                    merged[name] = raw.strip()
                elif name == "prefix":
                    if not isinstance(raw, str):
                        errors.append("notify.prefix: строка")
                        bad = True
                        continue
                    merged[name] = raw
                elif name == "watchdog_hours":
                    number = _int_value(raw, 1)
                    if number is None:
                        errors.append("notify.watchdog_hours: целое ≥ 1")
                        bad = True
                        continue
                    merged[name] = number
                elif name == "digest_at":
                    text = str(raw if raw is not None else "").strip()
                    if not PAUSE_TIME_RE.match(text):
                        errors.append("notify.digest_at: ожидается время ЧЧ:ММ (например, 09:00)")
                        bad = True
                        continue
                    merged[name] = text
                elif name in NOTIFY_MINUTE_FIELDS:
                    number = _int_value(raw, 1)
                    if number is None:
                        errors.append(f"notify.{name}: целое ≥ 1")
                        bad = True
                        continue
                    merged[name] = number
                elif name == "commands":
                    if not isinstance(raw, dict):
                        errors.append('notify.commands: нужен объект вида {"enabled": true, "wait": 0}')
                        bad = True
                        continue
                    unknown = _unknown_error("notify.commands", raw, NOTIFY_COMMANDS_FIELDS)
                    if unknown:
                        errors.append(unknown)
                        bad = True
                        continue
                    old = merged.get("commands")
                    block = dict(old) if isinstance(old, dict) else {}
                    for field, item in raw.items():
                        if field == "enabled":
                            if not isinstance(item, bool):
                                errors.append("notify.commands.enabled: true или false (JSON)")
                                bad = True
                                continue
                            block[field] = item
                        else:
                            number = _int_value(item, 0)
                            if number is None:
                                errors.append("notify.commands.wait: целое ≥ 0")
                                bad = True
                                continue
                            block[field] = number
                    if not bad:
                        merged["commands"] = block
                elif name == "dialog":
                    if not isinstance(raw, dict):
                        errors.append('notify.dialog: нужен объект вида {"enabled": true}')
                        bad = True
                        continue
                    unknown = _unknown_error("notify.dialog", raw, NOTIFY_DIALOG_FIELDS)
                    if unknown:
                        errors.append(unknown)
                        bad = True
                        continue
                    old = merged.get("dialog")
                    block = dict(old) if isinstance(old, dict) else {}
                    for field, item in raw.items():
                        if field == "enabled":
                            if not isinstance(item, bool):
                                errors.append("notify.dialog.enabled: true или false (JSON)")
                                bad = True
                                continue
                            block[field] = item
                        elif field in NOTIFY_DIALOG_INTS:
                            number = _int_value(item, 1)
                            if number is None:
                                errors.append(f"notify.dialog.{field}: целое ≥ 1")
                                bad = True
                                continue
                            block[field] = number
                        elif field == "tokens_per_char":
                            factor = None
                            if not isinstance(item, bool) and isinstance(item, (int, float, str)):
                                try:
                                    factor = (float(item) if isinstance(item, (int, float))
                                              else float(item.strip().replace(",", ".")))
                                except ValueError:
                                    factor = None
                            if factor is None or not (0 < factor < float("inf")):
                                errors.append("notify.dialog.tokens_per_char: число больше 0")
                                bad = True
                                continue
                            block[field] = factor
                        else:  # toolsets
                            if not isinstance(item, str) or not item.strip():
                                errors.append("notify.dialog.toolsets: непустая строка")
                                bad = True
                                continue
                            block[field] = item.strip()
                    if not bad:
                        merged["dialog"] = block
            if not bad:
                candidate["notify"] = merged
        elif key == "routing":
            # Маршрут «предметка → профиль» (план 26 S4): замена целиком, чтобы правило
            # можно было снять, только прислав карту без него. Правила — как у движка
            # (`engine/config.py::routing_map`).
            if not isinstance(value, dict):
                errors.append('routing: нужен объект вида {"ключ": "профиль"}')
                continue
            routes: dict[str, str] = {}
            bad = False
            for name, raw in value.items():
                item = str(name).strip()
                if not ROUTING_KEY_RE.fullmatch(item):
                    errors.append(f"routing: ключ {item!r} не подходит под шаблон "
                                  "[a-z][a-z0-9_-]{1,30}")
                    bad = True
                    continue
                if not isinstance(raw, str) or not raw.strip():
                    errors.append(f"routing.{item}: значение — непустая строка")
                    bad = True
                    continue
                routes[item] = raw.strip()
            if not bad:
                candidate["routing"] = routes
        elif key == "skills":
            # Навыки ролей и режим доверия: блок сливается по полям, списки — строго
            # списки непустых строк (`engine/config.py::load`, `::TRUST_CHECK_MODES`).
            if not isinstance(value, dict):
                errors.append('skills: нужен объект вида {"step": ["pipeline-next-step"]}')
                continue
            merged = _merged_block(candidate, "skills")
            bad = False
            for name, raw in value.items():
                if name in SKILLS_LIST_FIELDS:
                    if not isinstance(raw, list) or not all(
                            isinstance(item, str) and item.strip() for item in raw):
                        errors.append(f"skills.{name}: список непустых строк")
                        bad = True
                        continue
                    merged[name] = [item.strip() for item in raw]
                elif name == "trust_check":
                    mode = _mode_value(raw, TRUST_CHECK_MODES)
                    if mode is None:
                        errors.append("skills.trust_check: неизвестный режим "
                                      f"{str(raw)!r} — допустимо warn | enforce")
                        bad = True
                        continue
                    merged[name] = mode
                else:
                    merged[name] = raw
            if not bad:
                candidate["skills"] = merged
        elif key == "profiles":
            # Профили ролей — owner-ключ (подтверждение в `act_save_config`), блок
            # сливается по полям: правка одной роли не стирает соседние.
            if not isinstance(value, dict):
                errors.append('profiles: нужен объект вида {"driver": "default"}')
                continue
            merged = _merged_block(candidate, "profiles")
            bad = False
            for name, raw in value.items():
                if not isinstance(raw, str) or not raw.strip():
                    errors.append(f"profiles.{name}: непустая строка")
                    bad = True
                    continue
                merged[str(name)] = raw.strip()
            if not bad:
                candidate["profiles"] = merged
        elif key == "max_plan_growth":
            if not isinstance(value, dict):
                errors.append('max_plan_growth: нужен объект вида {"percent": 10}')
                continue
            unknown = _unknown_error("max_plan_growth", value, GROWTH_FIELDS)
            if unknown:
                errors.append(unknown)
                continue
            merged = _merged_block(candidate, "max_plan_growth")
            bad = False
            for name, raw in value.items():
                if name == "enforce":
                    if not isinstance(raw, bool):
                        errors.append("max_plan_growth.enforce: true или false (JSON)")
                        bad = True
                        continue
                    merged[name] = raw
                else:
                    number = _int_value(raw, 0)
                    if number is None:
                        errors.append(f"max_plan_growth.{name}: целое ≥ 0")
                        bad = True
                        continue
                    merged[name] = number
            if not bad:
                candidate["max_plan_growth"] = merged
        elif key == "tools":
            if not isinstance(value, dict):
                errors.append('tools: нужен объект вида {"stall_seconds": 300}')
                continue
            unknown = _unknown_error("tools", value, TOOLS_FIELDS)
            if unknown:
                errors.append(unknown)
                continue
            merged = _merged_block(candidate, "tools")
            bad = False
            for name, raw in value.items():
                number = _int_value(raw, 1)
                if number is None:
                    errors.append(f"tools.{name}: целое ≥ 1")
                    bad = True
                    continue
                merged[name] = number
            if not bad:
                candidate["tools"] = merged
        elif key == "runtime_guard":
            if not isinstance(value, dict):
                errors.append('runtime_guard: нужен объект вида {"enabled": true}')
                continue
            unknown = _unknown_error("runtime_guard", value, GUARD_FIELDS)
            if unknown:
                errors.append(unknown)
                continue
            merged = _merged_block(candidate, "runtime_guard")
            bad = False
            for name, raw in value.items():
                if name == "enabled":
                    if not isinstance(raw, bool):
                        errors.append("runtime_guard.enabled: true или false (JSON)")
                        bad = True
                        continue
                    merged[name] = raw
                elif name == "escalations":
                    number = _int_value(raw, 0)
                    if number is None:
                        errors.append("runtime_guard.escalations: целое ≥ 0")
                        bad = True
                        continue
                    merged[name] = number
                else:
                    factor = _factor_value(raw)
                    if factor is None:
                        errors.append("runtime_guard.factor: число больше 1.0")
                        bad = True
                        continue
                    merged[name] = factor
            if not bad:
                candidate["runtime_guard"] = merged
        elif key == "step_runs":
            if not isinstance(value, dict):
                errors.append('step_runs: нужен объект вида {"timeout": 120}')
                continue
            unknown = _unknown_error("step_runs", value, RUNS_FIELDS)
            if unknown:
                errors.append(unknown)
                continue
            merged = _merged_block(candidate, "step_runs")
            bad = False
            for name, raw in value.items():
                if name == "path":
                    mode = str(raw if raw is not None else "").strip().lower()
                    if mode not in ("venv", "off"):
                        errors.append(f"step_runs.path: допустимо venv | off (получено: {raw!r})")
                        bad = True
                        continue
                    merged[name] = mode
                elif name == "budget" and raw is None:
                    merged[name] = None
                else:
                    number = _int_value(raw, 1)
                    if number is None:
                        errors.append(f"step_runs.{name}: целое ≥ 1")
                        bad = True
                        continue
                    merged[name] = number
            if not bad:
                candidate["step_runs"] = merged
        elif key == "plans":
            # `plans.legacy`: движок это правило не валидирует вовсе
            # (`engine/plan_lint.py::_legacy_plans` молча выключает его при мусоре), панель
            # строже — осознанное исключение из «теми же правилами, что у движка» (Д3).
            if not isinstance(value, dict):
                errors.append('plans: нужен объект вида {"legacy": ["1", "2"]}')
                continue
            merged = _merged_block(candidate, "plans")
            bad = False
            if "legacy" in value:
                raw = value["legacy"]
                legacy: list[str] = []
                if not isinstance(raw, list):
                    errors.append('plans.legacy: список номеров планов (например, ["1", "2"])')
                    bad = True
                else:
                    for item in raw:
                        if isinstance(item, bool):
                            bad = True
                            break
                        if isinstance(item, int) and item >= 0:
                            legacy.append(str(item))
                        elif isinstance(item, str) and item.strip().isdigit():
                            legacy.append(item.strip())
                        else:
                            bad = True
                            break
                    if bad:
                        errors.append('plans.legacy: список номеров планов (например, ["1", "2"])')
                if not bad:
                    merged["legacy"] = legacy
            if not bad:
                candidate["plans"] = merged
        elif key == "paths":
            if not isinstance(value, dict):
                errors.append("paths: нужен объект вида {\"plans\": \"docs/plans\"}")
                continue
            old = candidate.get("paths")
            merged = dict(old) if isinstance(old, dict) else {}
            bad = False
            for name, raw in value.items():
                if name not in CONFIG_PATH_KEYS:
                    merged[name] = raw
                    continue
                problem = _path_error(root, raw)
                if problem:
                    errors.append(f"paths.{name}: {problem}")
                    bad = True
                    continue
                text = str(raw).strip().replace("\\", "/")
                merged[name] = text
                if not (Path(root) / text).exists():
                    notes.append(f"каталог {text} не существует — файлов в нём не найдётся")
            if not bad:
                candidate["paths"] = merged
        elif key in NUMBER_KEYS:
            # Числа поведения (C1): правило — как у движка, иначе владелец думает, что
            # ступень действует, а страж работает по умолчанию.
            minimum = NUMBER_KEYS[key]
            number = _int_value(value, minimum)
            if number is None:
                errors.append(f"{key}: целое число ≥ {minimum}, получено: {value!r}")
                continue
            candidate[key] = number
            if key == "max_actions" and number == 0:
                notes.append("max_actions: 0 — починки смотрителя выключены")
            if key == "max_stale_rebuilds" and number == 0:
                notes.append("max_stale_rebuilds: 0 — автоматических пересборок постановки нет")
        elif key in ("risk_gate", "prompt_review"):
            # Режимы (C2): белый список движка, нормализация регистра и пробелов.
            allowed = RISK_GATE_MODES if key == "risk_gate" else PROMPT_REVIEW_MODES
            mode = _mode_value(value, allowed)
            if mode is None:
                errors.append(f"{key}: одно из {', '.join(allowed)} (получено: {value!r})")
                continue
            candidate[key] = mode
            if key == "prompt_review" and mode == "never":
                notes.append("prompt_review: never — ревью постановки не выполняется")
        elif key == "git":
            # `git.push` (C3): только настоящий JSON-bool — строка `"false"` включила бы
            # push, потому что движок читает `bool(...get("push", True))`. Правка
            # подключа сливается с блоком: `commit` и незнакомые подключи целы.
            if not isinstance(value, dict):
                errors.append('git: нужен объект вида {"push": false}')
                continue
            merged = _merged_block(candidate, "git")
            bad = False
            for name, raw in value.items():
                if name != "push":
                    merged[name] = raw
                    continue
                if not isinstance(raw, bool):
                    errors.append(f"git.push: true или false (JSON), получено: {raw!r}")
                    bad = True
                    continue
                merged[name] = raw
                if raw is False:
                    notes.append("git.push: false — коммиты шага не пушатся")
            if not bad:
                candidate["git"] = merged
        elif key == "watchdog":
            # `watchdog.enabled` (C4): три состояния, ровно как у сторожа. `false` —
            # проект выведен из-под сторожа (`watchdog.py::projects` проверяет
            # `is False`); `null` — ключ снимается (это и есть «сторож работает»);
            # явный `true` не пишется — движок ключа не знает и печатает WARNING.
            if not isinstance(value, dict):
                errors.append('watchdog: нужен объект вида {"enabled": false}')
                continue
            merged = _merged_block(candidate, "watchdog")
            bad = False
            for name, raw in value.items():
                if name != "enabled":
                    merged[name] = raw
                    continue
                if raw is None:
                    merged.pop("enabled", None)
                    continue
                if raw is False:
                    merged["enabled"] = False
                    notes.append("watchdog: enabled false — сторож пропускает проект")
                    continue
                errors.append(f"watchdog.enabled: false (или null — снять ключ), "
                              f"получено: {raw!r}")
                bad = True
            if not bad:
                if merged:
                    candidate["watchdog"] = merged
                else:
                    # Пустой блок не оставляем: «сторож работает» — это отсутствие ключа.
                    candidate.pop("watchdog", None)
        elif key == "budgets":
            # Потолки попытки (C5): форма `{роль: {поле: целое ≥ 1}}`, роли и поля — из
            # белых списков движка (`::_budgets`), строки и `bool` там отвергаются.
            # Слияние обязательно: правка `step` не стирает `review` и не тронутые поля.
            if not isinstance(value, dict):
                errors.append('budgets: нужен объект вида {"step": {"max_calls": 40}}')
                continue
            merged = {}
            for role, limits in _merged_block(candidate, "budgets").items():
                merged[role] = dict(limits) if isinstance(limits, dict) else limits
            bad = False
            for role, limits in value.items():
                name = str(role).strip()
                if name not in BUDGET_ROLES:
                    errors.append(f"budgets.{name}: неизвестная роль, допустимы "
                                  f"{list(BUDGET_ROLES)}")
                    bad = True
                    continue
                if limits is None:
                    merged.pop(name, None)
                    continue
                if not isinstance(limits, dict):
                    errors.append(f"budgets.{name}: нужен объект вида "
                                  '{"max_calls": 40}')
                    bad = True
                    continue
                if not limits:
                    # В патче у роли не осталось ни одного поля — роль убирается:
                    # движок пустую роль отбрасывает (`::_budgets`).
                    merged.pop(name, None)
                    continue
                block = dict(merged[name]) if isinstance(merged.get(name), dict) else {}
                for field, raw in limits.items():
                    if field not in BUDGET_FIELDS:
                        errors.append(f"budgets.{name}.{field}: неизвестное поле, "
                                      f"допустимы {list(BUDGET_FIELDS)}")
                        bad = True
                        continue
                    if isinstance(raw, bool) or not isinstance(raw, int):
                        errors.append(f"budgets.{name}.{field}: целое число ≥ 1, "
                                      f"получено: {raw!r}")
                        bad = True
                        continue
                    if raw < 1:
                        errors.append(f"budgets.{name}.{field}: целое число ≥ 1, "
                                      f"получено: {raw!r}")
                        bad = True
                        continue
                    block[field] = raw
                if block:
                    merged[name] = block
                else:
                    # Роль без единого поля движок отбрасывает (`::_budgets`).
                    merged.pop(name, None)
            if not bad:
                if merged:
                    candidate["budgets"] = merged
                else:
                    candidate.pop("budgets", None)
        else:
            # Судятся только перечисленные выше ключи: остальное (one_step_per_repo,
            # queue_wait_limit, rollout, pause, novice и прочее, чего форма не шлёт) панель
            # не судит и не теряет (D1).
            candidate[key] = value
    if "project" not in patch and not str(cfg.get("project") or "").strip():
        notes.append("project не задан ни в файле, ни в патче")
    return candidate, errors, notes


def _as_written(content: str) -> str:
    """Текст, который реально ляжет на диск (D4, D6).

    `proj.write_config` пишет через `write_text`, а тот переводит перевод строки ОС:
    на Windows файл получается CRLF, хотя сериализация даёт LF. Без этой
    приводки предпросмотр судил бы о файле по всем строкам сразу, а «изменений нет»
    не срабатывало бы вовсе.
    """
    return content.replace("\n", os.linesep)


def _config_diff(current_text: str, content: str) -> str:
    """Дифф «сейчас → после сохранения»; длинный обрезается с пометкой (D4, §6.2).

    Перевод строк — не предмет диффа: сравниваются тексты, а не соглашения ОС.
    """
    left = current_text.replace("\r\n", "\n")
    right = content.replace("\r\n", "\n")
    lines = list(difflib.unified_diff(left.splitlines(True), right.splitlines(True),
                                      fromfile="pipeline.json (сейчас)",
                                      tofile="pipeline.json (после сохранения)", n=3))
    if len(lines) <= CONFIG_DIFF_LINES:
        return "".join(lines)
    return "".join(lines[:CONFIG_DIFF_LINES]) + f"\nдифф обрезан: всего {len(lines)} строк\n"


def _owner_changed(cfg: dict, candidate: dict) -> list[str]:
    """Изменённые owner-ключи (план 26 S4): сравнение значений, а не наличия в патче.

    Неизменённый `profiles`, присланный формой вместе с бейджем борды, подтверждения не
    требует, а изменённый — требует при любом виде патча (Д1).
    """
    return [key for key in OWNER_KEYS if candidate.get(key) != cfg.get(key)]


def act_preview_config(state: State, payload: dict) -> dict:
    """Предпросмотр правки: дифф и точный текст файла после сохранения, без записи.

    Панель обязана увидеть, что именно уйдёт в файл, до того как уйдёт; поэтому
    ответ несёт `content` — ровно те байты, которые запишет `act_save_config`.
    """
    patch = payload.get("config")
    if not isinstance(patch, dict):
        return {"ok": False, "error": "config должен быть объектом"}
    cfg, raw, problem = _read_config_file(Path(state.project) / proj.MARKER)
    if cfg is None:
        return {"ok": False, "error": _refusal(problem or ("missing", ""))}
    candidate, errors, notes = _validate_patch(cfg, patch, Path(state.project))
    if errors:
        return {"ok": False, "error": "\n".join(errors)}
    content = json.dumps(candidate, ensure_ascii=False, indent=2) + "\n"
    diff = _config_diff(raw.decode("utf-8"), content)
    # Owner-ключи (план 26 S4, Д1): предпросмотр называет их в ответе и заметкой, а
    # сохранение без явного `confirm: true` откажет (409).
    owner = _owner_changed(cfg, candidate)
    if owner:
        notes.append("решение владельца: изменённые owner-ключи — сохранение только с "
                     "confirm: true")
    # Версия файла на момент проверки: сохранение сверит её с файлом и откажет, если
    # между проверкой и записью файл правили (чужое сохранение, `config --set`, владелец
    # руками). Иначе форма молча затирала бы правку, которой не видела (§3.5 анализа).
    return {"ok": True, "changed": list(patch), "diff": diff, "content": content,
            "notes": notes, "owner": owner, "base_sha256": _config_sha(raw)}


def act_save_config(state: State, payload: dict) -> dict:
    """Правка `pipeline.json` из формы: та же валидация, что в предпросмотре, плюс запись.

    Копия (D5) делается до записи: кнопка «вернуть как была» обязана возвращать
    прежний файл побайтово, вместе с отсутствующим переводом строки и кириллицей.
    Чтение, проверка и запись — под `state.lock`; журнал пополняется уже после.
    `base_sha256` — версия файла из предпросмотра: не совпала с текущей, сохранение
    отказывает (`stale`), иначе форма затирает правку, которой не видела.
    """
    patch = payload.get("config")
    if not isinstance(patch, dict):
        return {"ok": False, "error": "config должен быть объектом"}
    base_sha = str(payload.get("base_sha256") or "").strip()
    root = Path(state.project)
    path = root / proj.MARKER
    error = ""
    with state.lock:
        # Чтение, проверка и запись — одной критической секцией (§6.3): иначе копия (D5)
        # получит байты, прочитанные до чужой записи, и откат уйдёт дальше, чем просили.
        cfg, current_bytes, problem = _read_config_file(path)
        if cfg is None:
            return {"ok": False, "error": _refusal(problem or ("missing", ""))}
        # Сверка версии: форма проверяла одно содержимое, а записала бы поверх другого.
        # Отказ, а не «сохраню как вижу»: чужая правка (владелец, `config --set`, вторая
        # вкладка) не должна исчезнуть молча, а пользователь обязан перечитать файл.
        if base_sha and base_sha != _config_sha(current_bytes):
            return {"ok": False, "stale": True,
                    "error": "файл изменился после проверки — нажмите «Проверить» "
                             "ещё раз и подтвердите новое содержимое"}
        candidate, errors, _notes = _validate_patch(cfg, patch, root)
        if errors:
            return {"ok": False, "error": "\n".join(errors)}
        content = json.dumps(candidate, ensure_ascii=False, indent=2) + "\n"
        # Owner-ключи (план 26 S4, Д1): проверка после валидации и расчёта диффа, но строго
        # до записи — без `confirm: true` файл остаётся нетронутым, а ответ несёт 409,
        # список ключей и дифф. `confirm` — только настоящий JSON-bool.
        owner = _owner_changed(cfg, candidate)
        if owner and payload.get("confirm") is not True:
            return {"ok": False, "confirm_required": True, "owner_keys": owner,
                    "error": f"решение владельца: подтвердите изменение {', '.join(owner)} — "
                             "дифф ниже, пришлите confirm: true",
                    "diff": _config_diff(current_bytes.decode("utf-8"), content)}
        new_bytes = _as_written(content).encode("utf-8")
        backup = _backup_path(root)
        if new_bytes == current_bytes:
            # Текст не изменился — ни записи, ни копии: повторное сохранение не должно
            # трогать файл (D6).
            return {"ok": True, "changed": [], "noop": True, "note": "изменений нет",
                    "config": candidate, "backup": _backup_info(root)}
        backup.parent.mkdir(parents=True, exist_ok=True)
        backup.write_bytes(current_bytes)
        proj.write_config(root, candidate)
        try:
            json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            path.write_bytes(current_bytes)
            error = "записал и не смог прочитать — вернул прежний файл"
        info = _backup_info(root)
    if error:
        return {"ok": False, "error": error}
    state.note("pipeline.json обновлён: " + ", ".join(patch))
    return {"ok": True, "changed": list(patch), "config": candidate, "backup": info}


def act_revert_config(state: State, payload: dict) -> dict:
    """Откат: прежние байты из резервной копии, минуя разбор (D5, §6.4).

    Копия кладётся до каждой записи, поэтому она всегда — состояние до последнего
    сохранения; откат её не удаляет, чтобы его можно было повторить.
    """
    root = Path(state.project)
    backup = _backup_path(root)
    with state.lock:
        # Копию читаем под тем же замком, что и пишем файл: иначе между проверкой и
        # записью чужое сохранение успело бы подменить копию (§6.4, D5).
        if not backup.is_file():
            return {"ok": False, "error": "резервной копии нет — откатывать нечего"}
        try:
            raw = backup.read_bytes()
            data = json.loads(raw.decode("utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError):
            return {"ok": False, "error": "резервная копия повреждена — откат не выполнен, файл не тронут"}
        if not isinstance(data, dict):
            return {"ok": False, "error": "резервная копия не конфигурация — откат не выполнен, файл не тронут"}
        (root / proj.MARKER).write_bytes(raw)
    state.note(f"pipeline.json возвращён из копии ({len(raw)} байт)")
    return {"ok": True, "restored": True, "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest()}


def act_save_telegram(state: State, payload: dict) -> dict:
    token = str(payload.get("token") or "").strip()
    chat = str(payload.get("chat") or "").strip()
    owner = str(payload.get("owner") or "").strip()
    driver = (proj.read_config(state.project).get("profiles") or {}).get("driver") or "default"
    if not token or not chat:
        return {"ok": False, "error": "нужны и токен, и chat id"}
    cfg = proj.read_config(state.project)
    notify = dict(cfg.get("notify") or {})
    owner_env = str(notify.get("owner_env") or setup_flow.OWNER_ENV)
    # Пустое поле не понижает уже записанного владельца до chat id: в группе это разные id.
    owner = owner or setup_flow.env_values(driver).get(owner_env) or chat
    try:
        # Проверка идёт тем же каналом, что запишется: токен из формы, прокси — из профиля.
        env = _project_env(state.project)
        me = telegram.get_me(token, env=env)
        telegram.validate_chat(token, chat, env=env)
    except telegram.TelegramError as exc:
        return {"ok": False, "error": str(exc)}
    setup_flow.write_env(driver, {setup_flow.TOKEN_ENV: token, setup_flow.CHAT_ENV: chat,
                                  owner_env: owner})
    with state.lock:
        # Перечитываем конфиг под тем же замком, что и форма: пока шла проверка канала,
        # владелец мог сохранить настройки — тогда писали бы поверх их чтения, а не их.
        cfg = proj.read_config(state.project)
        notify = dict(cfg.get("notify") or {})
        notify.update({"enabled": True, "skipped": False, "token_env": setup_flow.TOKEN_ENV,
                       "chat_env": setup_flow.CHAT_ENV, "owner_env": owner_env})
        cfg["notify"] = notify
        proj.write_config(state.project, cfg)
    os.environ[setup_flow.TOKEN_ENV] = token
    os.environ[setup_flow.CHAT_ENV] = chat
    # Иначе `gate.owner_ids` в процессе панели не увидит нового владельца.
    os.environ[owner_env] = owner
    state.note(f"Telegram подключён: @{me.get('username', '?')} → {chat}")
    return {"ok": True, "bot": me.get("username")}


def _project_env(project: Path) -> dict[str, str]:
    """Окружение канала уведомлений проекта — то же, что получит движок.

    Панель — обычный процесс Hermes, в его окружении лежит `.env` *своего* профиля, а
    проектов в панели несколько: у каждого свой профиль и свой бот. Поэтому токены и прокси
    берутся из `.env` профиля драйвера проекта, а не из `os.environ` (0.20.1).
    """
    return proj.engine_env(project)


def act_test_telegram(state: State, payload: dict) -> dict:
    cfg = proj.read_config(state.project)
    notify = cfg.get("notify") or {}
    env = _project_env(state.project)
    token = env.get(notify.get("token_env") or setup_flow.TOKEN_ENV, "")
    chat = env.get(notify.get("chat_env") or setup_flow.CHAT_ENV, "")
    if not token or not chat:
        return {"ok": False, "error": "Telegram не настроен"}
    try:
        telegram.send_message(token, chat, "🧪 Тест из UI конвейера.", env=env)
    except telegram.TelegramError as exc:
        return {"ok": False, "error": str(exc)}
    state.note("тестовое сообщение отправлено")
    return {"ok": True}


def set_plan_mode(state: State, on: bool) -> dict:
    """Переключить режим планировщика проекта и вернуть ту же форму, что JSON CLI S2.

    Повтор с тем же значением файл не пишет: иначе `changed_at` переписывался бы на каждом
    клике тумблера, и «когда режим менялся» перестало бы быть правдой.
    """
    path = plan_mode.state_file(state.project)
    label = "on" if on else "off"
    before = plan_mode.read_mode(state.project)
    if before == on:
        return {"ok": True, "mode": label, "file": str(path), "changed": False}
    payload = plan_mode.write_mode(state.project, on)
    state.note(f"режим планировщика: {label} (было {'on' if before else 'off'})")
    return {"ok": True, "mode": label, "file": str(path), "changed": True,
            "changed_at": payload["changed_at"]}


# ───────────────────────────── проверки в панели (план 3 S5) ─────────────────────────────

def _blank_checks() -> dict:
    """Пустая форма проверок: «не проверяли» отличается от «проверено, чисто»."""
    return {"ok": True, "checked_at": "", "busy": False, "critical": None,
            "notes": [], "problems": [],
            "lint": {"files": 0, "problems": [], "active_plan": "", "active": 0,
                     "archive": 0}}


def plan_id_of(file: str) -> str:
    """Номер плана из имени файла находки (`docs/plans/3-panel.md` → `3`).

    Регулярка берётся у линтера, чтобы имя считалось ровно так же, как при поиске плана.
    """
    match = plan_lint._PLAN_NUM_RE.match(Path(str(file)).name)
    return str(int(match.group(1))) if match else ""


def active_plan_id(state: State, plan: str = "") -> str:
    """Номер плана, который панель считает текущим: явный аргумент либо снимок проекта.

    Снимок выбирает план так же, как страница: по открытым шагам и состоянию журнала.
    """
    explicit = str(plan or "").strip()
    if explicit:
        return explicit
    try:
        payload = snap.snapshot(state.project, None, preview=state.preview,
                               board=state.board or "")
    except Exception:  # noqa: BLE001 — без номера плана проверки не падают
        return ""
    current = payload.get("plan") or {}
    return str(current.get("id") or "")


def collect_checks(state: State, plan: str = "") -> dict:
    """Проверки панели: doctor без своего линтера плюс структурный линтер планов.

    Действий конвейера здесь нет и файлов проект не получает. Движок запускается только
    на чтение — снимок для строки «решение стража» (как в `hermes pipeline doctor`).

    Счётчик `critical` считает только находки активного плана: замечания линтера в
    закрытых планах — исторический долг, и падать из-за них бейдж не должен. Полное
    число остаётся в `lint.problems`, разбивка — в `lint.active`/`lint.archive`.
    """
    report = doctor.collect(state.project, plan, with_lint=False,
                            preview=state.preview, board=state.board or "")
    lint = plan_lint.lint_project(state.project, plan)
    findings = [{"plan": plan_id_of(problem.file), "step": problem.step,
                 "file": problem.file, "line": problem.line, "text": problem.text}
                for problem in lint.problems]
    active = active_plan_id(state, plan)
    if active:
        active_findings = [item for item in findings if item["plan"] == active]
    else:
        active_findings = list(findings)
    return {"ok": True, "checked_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "busy": False,
            "critical": len(report.problems) + len(active_findings),
            "notes": list(report.notes), "problems": list(report.problems),
            "lint": {"files": len(lint.files), "problems": findings,
                     "active_plan": active, "active": len(active_findings),
                     "archive": len(findings) - len(active_findings)}}


def checks(state: State, plan: str = "", refresh: bool = False) -> dict:
    """Результат проверок; *refresh* запускает их заново.

    Пока проверка идёт, вторая не начинается: ответ помечается `busy: true` и несёт
    прежние данные — панель не плодит параллельные прогоны на каждый кадр.
    """
    if not refresh:
        payload = dict(state.checks) if state.checks else _blank_checks()
        payload["busy"] = state.checks_lock.locked()
        return payload
    if not state.checks_lock.acquire(blocking=False):
        payload = dict(state.checks) if state.checks else _blank_checks()
        payload["busy"] = True
        return payload
    try:
        try:
            payload = collect_checks(state, plan)
        except Exception as exc:                                # noqa: BLE001
            # Панель показывает отказ, а не пустоту: иначе «проверено, чисто» соврёт.
            previous = dict(state.checks) if state.checks else _blank_checks()
            text = f"проверка не удалась: {type(exc).__name__}: {exc}"
            state.note(text)
            previous["problems"] = [text]
            previous["busy"] = False
            payload = previous
        state.checks = payload
    finally:
        state.checks_lock.release()
    return dict(payload)


def checks_summary(state: State) -> dict | None:
    """Короткая форма проверок для снимка (S5, §3.6): ``None``, пока проверки не было,
    иначе четыре поля — ``checked_at``, ``critical``, ``problems``, ``notes``. Без
    блокировки, напрямую из ``state.checks``: бейдж читает ``critical`` из снимка.
    """
    payload = state.checks
    if not payload:
        return None
    return {"checked_at": payload.get("checked_at") or "",
            "critical": payload.get("critical"),
            "problems": list(payload.get("problems") or []),
            "notes": list(payload.get("notes") or [])}


def _remember_install(state: State, result: dict) -> None:
    """Положить итог установки в состояние сервера вместо сетевой проверки (D8).

    `watch_updates` ходит в GitHub раз в 6 часов (`ui_server.py:2767-2780`): без этой
    записи бейдж после установки до шести часов показывал бы «есть обновление». Ответ
    установки знает обе версии, поэтому сеть в жесте не нужна.
    """
    to = str(result.get("to") or "")
    latest = str(result.get("latest") or to)
    info = {"current": to, "latest": latest,
            "update_available": update.parse_version(latest) > update.parse_version(to),
            "error": ""}
    with state.update_lock:
        state.update_info = info


def act_update(state: State, payload: dict) -> dict:
    """Обновить плагин из GitHub (кнопка в панели).

    Плагин один на профиль, поэтому действие не привязано к проекту и не требует
    `.pipeline/` в нём: отказ «конвейер не установлен» здесь был бы неправдой.
    Установка идёт тем же `rollout.update_plugin`, что и `POST /api/rollout/plugin`:
    один путь установки в панели, одна запись итога в реестре, один 409 на занятость.
    """
    tag = str(payload.get("tag") or "")
    result = rollout.update_plugin(tag=tag)
    if result.get("ok"):
        state.note(result.get("message") or "плагин обновлён")
        _remember_install(state, result)
    return result


def act_close_finding(state: State, payload: dict) -> dict:
    """Закрыть находку шага фактом из панели (план 26 S4, Д5).

    Факт обязателен и проверяется до вызова движка: пустой факт — отказ 400. Движок
    (`plan_accept.close_step_finding`) печатает итог в stdout/stderr, а не возвращает
    словарь, поэтому вывод перехватывается, а код возврата 2 становится отказом 400.
    """
    plan = str(payload.get("plan") or "").strip()
    step = str(payload.get("step") or "").strip().upper()
    finding = str(payload.get("finding") or "").strip().upper()
    fact = " ".join(str(payload.get("fact") or "").split())
    status = str(payload.get("status") or "закрыто").strip().lower()
    if not fact:
        return {"ok": False, "error": "факт обязателен: пустой факт закрытия запрещён"}
    if not plan.isdecimal() or not step or not finding:
        return {"ok": False, "error": "нужны поля plan (номер), step (например, S4) и "
                                      "finding (например, F1)"}
    if status not in ("закрыто", "принято"):
        return {"ok": False, "error": "статус вне словаря: допустимо закрыто | принято"}
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = plan_accept.close_step_finding(state.project, f"{plan}-{step}", finding, fact,
                                            status=status)
    text = err.getvalue().strip() or out.getvalue().strip()
    if rc != 0:
        return {"ok": False, "error": text or "движок отклонил закрытие находки"}
    root = Path(state.project)
    cfg = proj.read_config(root)
    return {"ok": True, "findings": _step_findings_view(root, cfg, plan, step),
            "message": text or f"находка {finding} закрыта ({status})"}


ACTIONS = {
    "tick": act_tick,
    "dispatcher": act_dispatcher,
    "stop": act_stop,
    "resume": act_resume,
    "hold": act_hold,
    "unhold": act_unhold,
    "answer": act_answer,
    "plan_fix": act_plan_fix,
    "pause_all": act_pause_all,
    "resume_all": act_resume_all,
    "autostart": act_autostart,
    "preview_config": act_preview_config,
    "save_config": act_save_config,
    "revert_config": act_revert_config,
    "close_finding": act_close_finding,
    "save_telegram": act_save_telegram,
    "test_telegram": act_test_telegram,
    "novice_undo": act_novice_undo,
    "update": act_update,
}


# ───────────────────────── реестр проектов (план 3 S6) ─────────────────────────

def _installed(project: Path) -> bool:
    """Конвейер установлен: в проекте есть `.pipeline/gate.py` (§4.1)."""
    return (Path(project) / ".pipeline" / "gate.py").is_file()


def _display_name(root: Path) -> str:
    """Имя проекта для панели: `project` из `pipeline.json`, иначе имя каталога."""
    name = str(proj.read_config(root).get("project") or "").strip()
    return name or Path(root).name


# ───────────────────────── наставник (план 21, S6) ─────────────────────────

def _novice_plan_id(root: Path, cfg: dict, raw: Any) -> str:
    """Какой план показывает наставник (Д7): `?plan=N`, первый ведомый, первый файл.

    Порядок такой, что вкладка без номера в адресе открывает не пустоту: сначала явный
    номер, потом первый ведомый план с файлом на диске, потом первый файл каталога планов.
    Своего списка планов здесь нет — каталог и номер берутся из `plan_accept`.
    """
    text = str(raw or "").strip()
    if text.isdecimal():
        return str(int(text))
    for item in cfg.get("driven_plans") or []:
        number = str(item).strip()
        if number.isdecimal() and plan_accept.find_plan(root, number) is not None:
            return str(int(number))
    try:
        files = sorted(plan_accept.plans_dir(root).glob("*.md"))
    except OSError:
        return ""
    for path in files:
        number = plan_accept.plan_number(path.name)
        if number:
            return number
    return ""


def _empty_build() -> dict:
    """Пустая форма прогона (Д13): панель отвечает на вопрос «что гонялось», а не падает."""
    return {"found": False, "step": "", "sha": "", "total": 0, "green": 0,
            "seconds": 0.0, "text": "", "when": ""}


def _seconds_text(seconds: float) -> str:
    """`41 с` / `1 мин 20 с` — тот же текст, что пишет страж в журнал.

    Движок в проект вендорится, импортировать `gate.runs_counter` из плагина нельзя,
    поэтому строка повторяется здесь слово в слово: расхождение читалось бы как разные
    прогоны у панели и журнала.
    """
    total = int(round(float(seconds or 0)))
    if total >= 60:
        return f"{total // 60} мин {total % 60} с"
    return f"{total} с"


def _proof_when(root: Path, plan_id: str, step_id: str, sha: str) -> str:
    """Когда был прогон: mtime того самого файла, из которого взяты числа (F3).

    Второго обхода `.pipeline/state/runs` нет: имя доказательства — `plan-{план}-{шаг}-{sha}`
    (полный sha), и путь строится по sha, уже прочитанному `snap._step_runs`. Два обхода
    давали бы разный файл, если между ними появился новый прогон.
    """
    sha = str(sha or "")
    if not sha:
        return ""
    path = (proj.state_dir(root) / "runs"
            / f"plan-{plan_id}-{str(step_id).upper()}-{sha}.json")
    try:
        return time.strftime("%d.%m.%Y %H:%M", time.localtime(path.stat().st_mtime))
    except OSError:
        return ""


def _build_view(root: Path, plan_id: str, step_id: str) -> dict:
    """Последний прогон шага одной строкой и четырьмя числами (Д13).

    Читатель — `snapshot._step_runs`, уже написанный к снимку: второго разбора
    доказательства панель не заводит. Файла нет — пустая форма, а не ошибка.
    """
    view = _empty_build()
    if not plan_id or not step_id:
        return view
    proof = snap._step_runs(root, plan_id, step_id)
    total = int(proof.get("total") or 0)
    if not proof.get("sha") and not total:
        return view
    green = int(proof.get("green") or 0)
    seconds = float(proof.get("seconds") or 0)
    view.update(found=True, step=str(step_id), sha=str(proof.get("sha") or ""),
                total=total, green=green, seconds=seconds,
                text=f"Прогоны: {green}/{total}, {_seconds_text(seconds)}" if total else "",
                when=_proof_when(root, plan_id, step_id, str(proof.get("sha") or "")))
    return view


def _novice_empty(view: dict, reason: str) -> dict:
    """Пустое состояние — не ошибка (Д6): план, шаг и объяснение отсутствуют честно.

    Отмена здесь не наследует расчёт по принятому плану (§6.3, F1 реестра шага 21-S6):
    при пустом состоянии (нет брифа, нет плана, все шаги закрыты) отменять нечего, и
    `undo.available` обязан быть `False` с причиной, а не `True` с командой.
    """
    view.update(empty=True, reason=str(reason), plan=None, step=None, explain=None)
    view["build"] = _empty_build()
    plan_id = str((view.get("undo") or {}).get("plan") or "")
    view["undo"] = {"plan": plan_id, "available": False, "reason": str(reason),
                    "command": ""}
    return view


def novice_view(state: "State", plan_raw: Any = "") -> dict:
    """Ответ `GET /api/novice`: шаг, четыре строки, прогон, журнал и отмена (Д5–Д7).

    Текущий шаг отдаёт движок (`next_step.py --json`), второго парсера плана в панели нет:
    второй разбор разошёлся бы со стражем. Порядок пустых состояний — первое недостающее
    звено: нет брифа → нет плана → все шаги закрыты. Ответ всегда 200: причина — данные,
    а не сбой.
    """
    root = Path(state.project)
    cfg = proj.read_config(root)
    brief_path = root / brief.BRIEF_REL
    journal = novice.read_decisions(root)
    view = {
        "ok": True, "empty": False, "reason": "",
        "preview": bool(getattr(state, "preview", False)),
        "project": {"id": state.id, "name": state.name},
        "brief": {"path": brief.BRIEF_REL.as_posix(), "present": brief_path.is_file()},
        "plan": None, "step": None, "explain": None, "build": _empty_build(),
        "labels": dict(novice.EXPLAIN_LABELS),
        "journal": journal,
        "undo": {"plan": "", "available": False, "reason": "плана нет", "command": ""},
    }
    plan_id = _novice_plan_id(root, cfg, plan_raw)
    if plan_id:
        view["undo"] = novice.undo_status(root, plan_id)
    if not brief_path.is_file():
        return _novice_empty(view, "нет docs/BRIEF.md — начни с брифа")
    if not plan_id:
        return _novice_empty(view, "плана нет — закажи его")
    try:
        package = proj.engine_json(root, "next_step.py", "--plan", plan_id)
    except Exception as exc:                                # noqa: BLE001
        reason = (f"плана {plan_id} нет — закажи его"
                  if plan_accept.find_plan(root, plan_id) is None
                  else f"план {plan_id} не читается движком: {exc}")
        return _novice_empty(view, reason)
    package = package if isinstance(package, dict) else {}
    step = package.get("next")
    if not isinstance(step, dict) or not step:
        return _novice_empty(view, f"все шаги плана {plan_id} закрыты")
    step_id = str(step.get("id") or "")
    view["plan"] = {"id": plan_id, "file": str(package.get("plan_file") or ""),
                    "steps_total": int(package.get("steps_total") or 0),
                    "closed": [str(item) for item in package.get("closed") or []]}
    view["step"] = {"id": step_id, "title": str(step.get("title") or ""),
                    "risk": str(step.get("risk") or "normal"),
                    "owner": str(step.get("owner") or "")}
    view["explain"] = novice.explain(package, step)
    view["build"] = _build_view(root, plan_id, step_id)
    return view


def _registry_rows(project: Path, extra_projects: list[str | Path] | None) -> list[dict]:
    """Реестр: проект сервера, потом `projects.json`, потом разовые пути (D4, D5).

    Один каталог не попадает в реестр дважды (§4.3): проект по умолчанию, который
    владелец вписал ещё и в файл, не раздваивается в таблице.
    """
    rows: list[dict] = []

    def add(root: Path | str, name: str = "", wanted_id: str = "",
            source: str = "registry") -> None:
        path = Path(root).expanduser().resolve()
        if any(row["root"] == path for row in rows):
            return
        base = wanted_id or proj.slug(name or path.name)
        project_id, number = base, 2
        while any(row["id"] == project_id for row in rows):
            project_id, number = f"{base}-{number}", number + 1
        rows.append({"id": project_id, "name": name or _display_name(path),
                     "root": path, "source": source})

    add(project, source="default")
    for entry in proj.read_projects():
        add(entry["root"], entry["name"], entry["id"])
    for extra in extra_projects or []:
        add(extra, source="command line")
    return rows


KANBAN_DEFAULT_LIMIT = 3   # план пинит «по умолчанию, 3» (D6, расхождение 4)


def _hermes_kanban_limits() -> dict[str, Any]:
    """Лимиты диспетчера из секции `kanban` файла config.yaml home профиля (D6).

    Без PyYAML (его нет в CI): строка `kanban:` в нулевой колонке открывает секцию,
    дальше читаются пары `ключ: значение` с отступом до следующего ключа верхнего
    уровня. Ключа нет, значение не число или файл не читается — лимит по умолчанию
    с пометкой: панель следует плану, а не «без лимита» диспетчера (расхождение 4).
    Читается главный конфиг своего home, чужие профили не подмешиваются.
    """
    values: dict[str, int] = {}
    try:
        text = (proj.hermes_home() / "config.yaml").read_text(encoding="utf-8")
    except OSError:
        text = ""
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            inside = stripped == "kanban:"
            continue
        if not inside:
            continue
        name, _, raw = stripped.partition(":")
        value = re.split(r"\s+#", raw.strip(), maxsplit=1)[0].strip().strip("'\"")
        try:
            values[name.strip()] = int(value)
        except ValueError:
            continue            # не число — ключ считается отсутствующим
    limit = values.get("max_in_progress")
    per_profile = values.get("max_in_progress_per_profile")
    return {"limit": KANBAN_DEFAULT_LIMIT if limit is None else limit,
            "limit_default": limit is None,
            "per_profile": KANBAN_DEFAULT_LIMIT if per_profile is None else per_profile,
            "per_profile_default": per_profile is None}


def _capacity(root: Path, state: State) -> dict[str, Any] | None:
    """Занятость слотов борды проекта: running, очередь и время попытки (D5-D7).

    Одно открытие только-для-чтения того же файла, что читают карточки (`snap._ro`),
    тексты времени — `snap._duration`: `snapshot.py` не правится. Колонки читаются по
    факту (`PRAGMA table_info`): в тестовой борде их нет — тогда поля NULL, как пропуск
    колонок в `snap.cards`. Время работы меряется от начала текущей попытки
    (`task_runs.started_at`, иначе `tasks.started_at`), `created_at` не участвует.
    """
    db = proj.board_db(root, state.board)
    con = snap._ro(db)
    if con is None:
        return None
    try:
        present = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
        if "status" not in present:
            return None
        cols = [name for name in ("id", "title", "status", "assignee", "worker_pid",
                                  "last_heartbeat_at", "started_at", "max_runtime_seconds",
                                  "created_at")
                if name in present]
        order = "created_at" if "created_at" in present else cols[0]
        rows = con.execute(f"SELECT {', '.join(cols)} FROM tasks"
                           " WHERE status IN ('running', 'ready')"
                           f" ORDER BY {order}").fetchall()
        attempt: dict[str, float] = {}
        if "current_run_id" in present:
            try:
                for task_id, started in con.execute(
                        "SELECT t.id, r.started_at FROM tasks t"
                        " JOIN task_runs r ON r.id = t.current_run_id"
                        " WHERE t.status = 'running'"):
                    if isinstance(started, (int, float)) and not isinstance(started, bool):
                        attempt[str(task_id)] = float(started)
            except sqlite3.Error:
                attempt = {}    # таблицы task_runs нет — остаётся tasks.started_at
    except sqlite3.Error:
        return None
    finally:
        con.close()

    now = time.time()
    limits = _hermes_kanban_limits()
    running: list[dict[str, Any]] = []
    ready: list[dict[str, Any]] = []
    for row in rows:
        item = dict(zip(cols, row))
        assignee = str(item.get("assignee") or "")
        if item.get("status") == "ready":
            ready.append({"id": str(item.get("id") or ""),
                          "title": str(item.get("title") or ""), "assignee": assignee})
            continue
        beat = item.get("last_heartbeat_at")
        beat_age = (max(0, int(now - float(beat)))
                    if isinstance(beat, (int, float)) and not isinstance(beat, bool) else None)
        started = attempt.get(str(item.get("id")) or "")
        if started is None:
            started = item.get("started_at")
        elapsed = (max(0, int(now - float(started)))
                   if isinstance(started, (int, float)) and not isinstance(started, bool) else None)
        runtime = item.get("max_runtime_seconds")
        pid = item.get("worker_pid")
        running.append({
            "id": str(item.get("id") or ""), "title": str(item.get("title") or ""),
            "assignee": assignee,
            "pid": pid if isinstance(pid, int) and not isinstance(pid, bool) else None,
            "heartbeat_age": beat_age,
            "heartbeat": "" if beat_age is None else snap._duration(beat_age),
            "elapsed": elapsed,
            "elapsed_text": "" if elapsed is None else snap._duration(elapsed),
            "limit": (int(runtime) if isinstance(runtime, (int, float))
                      and not isinstance(runtime, bool) else None),
        })

    occupied = len(running)
    per_assignee: dict[str, int] = {}
    for item in running:
        per_assignee[item["assignee"]] = per_assignee.get(item["assignee"], 0) + 1
    # `queued` — все `ready`-карточки профиля, а не только попавшие в очередь: карточка со
    # свободным слотом ждёт тика диспетчера, и это тоже ожидание (19-S6). Считается до
    # развилки `continue` ниже, `slot_waiting` — уже после неё.
    queued_by: dict[str, int] = {}
    for item in ready:
        queued_by[item["assignee"]] = queued_by.get(item["assignee"], 0) + 1
    queue: list[dict[str, Any]] = []
    for item in ready:
        if occupied >= limits["limit"]:
            reason = "общий лимит"
        elif per_assignee.get(item["assignee"], 0) >= limits["per_profile"]:
            reason = "профиль занят"
        else:
            continue    # слот есть: карточка ждёт тика диспетчера, а не лимита (D7)
        queue.append({**item, "reason": reason})
    # Сводка по профилям — для строк ролей панели (19-S6). Существующие поля (`running`,
    # `queue`, `occupied`) не меняются: их проверяют тесты ёмкости.
    slot_by: dict[str, int] = {}
    reason_by: dict[str, str] = {}
    for item in queue:
        slot_by[item["assignee"]] = slot_by.get(item["assignee"], 0) + 1
        reason_by.setdefault(item["assignee"], item["reason"])
    by_assignee = {
        name: {"running": per_assignee.get(name, 0), "queued": queued_by.get(name, 0),
               "slot_waiting": slot_by.get(name, 0), "queue_reason": reason_by.get(name, "")}
        for name in sorted(set(per_assignee) | set(queued_by))
    }
    return {**limits, "occupied": occupied, "running": running, "queue": queue,
            "by_assignee": by_assignee}


def _plans_queue(plans: list[dict]) -> dict[str, Any]:
    """Очередь ведомых планов по возрастанию номера (план 15 S4).

    Считается на сервере, потому что порядок — правило данных, как `running` и
    `capacity`: страница ничего не досчитывает и не сортирует (строковая сортировка
    в JS поставила бы `13` перед `6`). Порядок числовой по номеру плана, а не по
    порядку `driven_plans` в конфиге и не по порядку строк `gate.py --plans` —
    движок ставит план по умолчанию первым. «Следующий» — первый ведомый план, у
    которого состояние не «закрыт»; закрытые остаются в очереди (страж их обходит и
    пропускает), план вне ведения не попадает ни при каком состоянии.
    """
    def number(row: dict) -> tuple[int, int]:
        try:
            return (0, int(str(row.get("id") or "")))
        except (TypeError, ValueError):
            return (1, 0)     # нечисловой номер — в конце, порядок ответа сохраняется

    ordered = sorted((row for row in plans if row.get("driven")), key=number)
    ids = [str(row.get("id") or "") for row in ordered]
    next_id = next((str(row.get("id") or "") for row in ordered
                    if str(row.get("state") or "") != "closed"), "")
    return {"ids": ids, "next_id": next_id, "count": len(ids)}


def _missing_snapshot(state: State) -> dict:
    """Снимок проекта без конвейера: 200 и объяснение в `errors`, а не 500.

    Форма — как у обычного снимка: страница не должна знать, что проекта нет,
    кроме `installed: false` и строки ошибки (D9).
    """
    root = Path(state.project)
    return {"project": state.name, "root": str(root),
            "board": state.board or str(proj.read_config(root).get("board") or "default"),
            "profiles": {}, "runtimes": {}, "driven": [], "require_prompt": True,
            "telegram": {"enabled": False, "chat": ""},
            "preview": state.preview, "plans": [], "plan": None, "package": None,
            "decision": None, "status": "", "metrics": {}, "cycle": {}, "cards": [], "journal": [],
            # Строки ролей (19-S6): у проекта без конвейера их нет, но ключ обязан быть —
            # страница получает ту же форму, что и у нормального снимка, и не угадывает.
            "roles": [],
            "errors": [f"конвейер не установлен в проект: нет {root / '.pipeline' / 'gate.py'}"]}


def _roles_with_capacity(data: dict, state: "State") -> None:
    """Влить занятость профилей в строки ролей снимка (19-S6).

    `snapshot()` отдаёт мелкую копию: строки ролей в ней — те же словари, что в кэше
    снимка. Поэтому копируется каждая строка, иначе занятость текущего кадра записалась
    бы в кэш и пережила следующий. Ёмкость не читается — четыре поля `null` и причина:
    ноль означал бы «профиль свободен», а это утверждение, которого нет.
    """
    rows = [dict(row) for row in data.get("roles") or []]
    data["roles"] = rows
    if not rows:
        return
    preview = bool(getattr(state, "preview", False))
    capacity = None if preview else _capacity(Path(state.project), state)
    stats = (capacity or {}).get("by_assignee") or {}
    for row in rows:
        if capacity is None:
            row.update({"running": None, "queued": None, "slot_waiting": None,
                        "queue_reason": None})
            if not preview:
                reason = "ёмкость борды не читается: занятость неизвестна"
                row["note"] = f"{row['note']}; {reason}" if row.get("note") else reason
            continue
        item = stats.get(str(row.get("profile") or "")) or {}
        row["running"] = int(item.get("running") or 0)
        row["queued"] = int(item.get("queued") or 0)
        row["slot_waiting"] = int(item.get("slot_waiting") or 0)
        row["queue_reason"] = str(item.get("queue_reason") or "")


# ───────────────────── уведомления панели (план 3 S10) ─────────────────────


def _notify_event(project: str, plan_id: str, step_id: str, kind: str,
                  ts: float | None, text: str, card: str = "",
                  dedupe: str = "") -> dict[str, Any]:
    """Событие внимания в форме ответа: ключ дедупликации, поля адреса и текст.

    `key` — «проект+план+шаг+вид» (D4): одна запись истории и три одинаковые попытки
    дают одно событие, а не три. `dedupe` заменяет шаг в ключе там, где событие к шагу
    не относится (стоп плана): иначе строки журнала с разными шагами давали разные
    ключи при одном и том же тексте.
    """
    step = str(step_id or "").upper()
    flag = ("bad" if kind in NOTIFY_BAD else
            "warn" if kind in NOTIFY_WARN else "")
    return {"key": f"{project}:{plan_id}:{dedupe or step}:{kind}", "project": project,
            "plan": str(plan_id or ""), "step": step, "kind": kind,
            "label": NOTIFY_LABELS.get(kind, kind), "text": text,
            "ts": ts, "at": snap._fmt_ts(ts, with_seconds=True),
            "card": str(card or ""), "flag": flag}


def _notify_stop_text(plan_id: str, stop: Any) -> str:
    """Текст стопа: «стоп плана» для владельческого флага, «инцидент» для остальных."""
    data = stop if isinstance(stop, dict) else {}
    kind = str(data.get("kind") or "owner")
    reason = str(data.get("reason") or "").strip()
    label = "стоп" if kind == "owner" else "инцидент"
    head = f"{label} плана {plan_id}"
    return f"{head}: {reason}" if reason else head


def _stop_mtime(state: State, plan_id: str) -> float | None:
    """Время файла стоп-флага: стоп без строки истории всё равно имеет дату."""
    path = proj.state_dir(state.project) / f"plan_{plan_id}_stop.json"
    try:
        return float(path.stat().st_mtime)
    except OSError:
        return None


def _stop_dedupe(state: State, plan_id: str, stop: Any, ts: float | None) -> str:
    """Метка эпохи стопа вместо шага в ключе события.

    Один стоп — одно событие: метка берётся из стоп-флага (его `at` пишется при каждой
    записи флага), без неё — время файла или время журнальной строки. Сняли стоп и
    остановились снова — метка новая, событие придёт снова.
    """
    data = stop if isinstance(stop, dict) else {}
    at = str(data.get("at") or "").strip()
    if at:
        return f"stop@{at}"
    mtime = _stop_mtime(state, plan_id)
    return f"stop@{int(mtime or ts or 0)}"


def _watchdog_hours(project: Path) -> float:
    """Порог простоя из `pipeline.json notify.watchdog_hours`; нет числа — умолчание движка."""
    raw = ((proj.read_config(project).get("notify") or {}).get("watchdog_hours"))
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return float(NOTIFY_DEFAULT_HOURS)
    return float(raw) if raw > 0 else float(NOTIFY_DEFAULT_HOURS)


def _notify_candidates(state: State, data: dict, allowed: set[str], now: float) -> list[dict]:
    """События из уже собранного снимка: карточки, попытки, история, стоп и простой.

    Второго источника нет (C2/D6): всё, что нужно, снимок уже прочитал сам — движок
    здесь не запускается ни разу.
    """
    project = state.id
    out: list[dict] = []
    cards = data.get("cards") or []
    # Попытки карточек — одно чтение `task_runs` по карточкам снимка; правило
    # `rate_limited` берём готовым из `snap._attempts`.
    ids = [str(card.get("id")) for card in cards if card.get("id")]
    runs = snap._card_runs(proj.board_db(state.project, state.board), ids) if ids else {}
    for card in cards:
        key = str(card.get("idempotency_key") or "")
        match = CARD_KEY_RE.match(key)
        if not match:
            continue
        card_plan, step_id = match.group(1), match.group(2)
        card_id = str(card.get("id") or "")
        started = snap._ts(card.get("started_at"))
        if key.endswith(":step") and started is not None and "step_started" in allowed:
            out.append(_notify_event(project, card_plan, step_id, "step_started", started,
                                     f"шаг {step_id.upper()} пошёл в работу "
                                     f"(план {card_plan})"))
        if not {"card_crashed", "card_timed_out", "card_rate_limited"} & allowed:
            continue
        for attempt in snap._attempts(card, runs.get(card_id) or [], now):
            at = snap._ts(attempt.get("started_at"))
            outcome = str(attempt.get("outcome") or "")
            if outcome == "crashed" and "card_crashed" in allowed:
                out.append(_notify_event(project, card_plan, step_id, "card_crashed", at,
                                         f"карточка упала: шаг {step_id.upper()} ({card_id})",
                                         card_id))
            if outcome == "timed_out" and "card_timed_out" in allowed:
                out.append(_notify_event(project, card_plan, step_id, "card_timed_out", at,
                                         f"карточка упёрлась в лимит времени: "
                                         f"шаг {step_id.upper()}", card_id))
            if attempt.get("rate_limited") and "card_rate_limited" in allowed:
                out.append(_notify_event(project, card_plan, step_id, "card_rate_limited", at,
                                         f"упёрся в квоту провайдера: шаг {step_id.upper()}",
                                         card_id))

    stops = {str(row.get("id")): row.get("stop") for row in (data.get("plans") or [])
             if isinstance(row, dict)}
    rows = ((data.get("events") or {}).get("rows") or [])
    # Стоп плана — ОДНО событие на текущий стоп-флаг, а не на каждую журнальную строку.
    # В журнале у плана копится по строке `stop` на тик, а текст события берётся из
    # стоп-флага (он один на план). Пока `step` журнальной строки входил в ключ, эти
    # строки давали разные ключи с одинаковым текстом, и панель отправляла одно и то же
    # сообщение по разу в NOTIFY_GAP секунд (26.11.2026, gapaudit план 1: «стоп плана 1:
    # остановка владельца» три раза подряд; 24.11.2026, doorsystem план 34: пять).
    # Дата события — самая свежая строка `stop` плана, иначе время файла флага.
    stop_ts: dict[str, float | None] = {}
    for row in rows:
        stop_plan = str(row.get("plan") or "")
        if stop_plan and str(row.get("kind") or "") == "stop":
            ts = snap._ts(row.get("ts"))
            if stop_plan not in stop_ts or (ts or 0) > (stop_ts.get(stop_plan) or 0):
                stop_ts[stop_plan] = ts
    for row in rows:
        kind = str(row.get("kind") or "")
        plan = str(row.get("plan") or "")
        if not plan:
            continue
        step = str(row.get("step") or "")
        ts = snap._ts(row.get("ts"))
        if kind == "close_step" and "step_closed" in allowed:
            out.append(_notify_event(project, plan, step, "step_closed", ts,
                                     f"шаг {step.upper()} закрыт: APPROVE", row.get("card")))
        if kind in ("create_fix", "create_rereview") and "changes_requested" in allowed:
            out.append(_notify_event(project, plan, step, "changes_requested", ts,
                                     f"ревью вернуло правки: шаг {step.upper()}",
                                     row.get("card")))
        if kind in NOTIFY_TICK_ACTIONS and "tick_action" in allowed:
            label = str(row.get("label") or kind)
            text = f"тик: {label} — план {plan} {step.upper()}".strip()
            out.append(_notify_event(project, plan, step, "tick_action", ts, text,
                                     row.get("card")))

    # Стоп-флаг авторитетен: есть флаг — есть событие, нет флага (сняли) — события нет.
    if "plan_stopped" in allowed:
        for stop_plan, stop in stops.items():
            if not isinstance(stop, dict) or not stop:
                continue
            ts = stop_ts.get(stop_plan) or _stop_mtime(state, stop_plan) or now
            out.append(_notify_event(project, stop_plan, "", "plan_stopped", ts,
                                     _notify_stop_text(stop_plan, stop),
                                     dedupe=_stop_dedupe(state, stop_plan, stop, ts)))

    if "plan_idle" in allowed:
        hours = _watchdog_hours(state.project)
        for row in (data.get("plans") or []):
            if not isinstance(row, dict):
                continue
            idle_plan = str(row.get("id") or "")
            since = snap._ts(snap._plan_state(state.project, idle_plan).get("waiting_since"))
            if since is None or now - since < hours * 3600:
                continue
            out.append(_notify_event(project, idle_plan, "", "plan_idle", since,
                                     f"план {idle_plan} простаивает "
                                     f"{snap._duration(int(now - since))}"))
    return out


def notify_settings(state: State) -> dict[str, Any]:
    """Настройки уведомлений для одного проекта реестра плюс состояние канала Telegram."""
    stored = proj.read_notify()
    project = stored["projects"].get(state.id) or {"enabled": False,
                                                   "events": list(proj.NOTIFY_DEFAULT_EVENTS)}
    channel = snap.telegram_state(state.project)
    telegram_row = {"enabled": bool(channel.get("enabled")),
                    "available": bool(channel.get("enabled") and channel.get("token_set")
                                      and channel.get("chat")),
                    "chat": str(channel.get("chat") or "")}
    return {"global": bool(stored.get("global")),
            "error": stored.get("error", ""),
            "project": {"id": state.id, "name": state.name,
                        "enabled": bool(project.get("enabled")),
                        "events": list(project.get("events") or [])},
            "channel": {"telegram": telegram_row},
            # `on` — вид включён именно у этого проекта: страница рисует галочки по нему,
            # не сверяя список видов с набором событий второй раз.
            "kinds": [{"id": kind, "label": NOTIFY_LABELS.get(kind, kind),
                       "on": kind in set(project.get("events") or [])}
                      for kind in proj.NOTIFY_KINDS]}


def notify_feed(state: State, plan: str | None = None, data: dict | None = None) -> dict[str, Any]:
    """События внимания проекта — ЧИСТАЯ функция: ни записи на диск, ни запуска движка.

    `data` — уже собранный снимок: `_snapshot_body` передаёт его, чтобы не звать сборку
    второй раз (D6). Тело ответа обязано быть детерминированным при неизменных данных —
    поэтому отметки доставки и «N минут назад» сюда не попадают (D5).
    """
    settings = notify_settings(state)
    feed: dict[str, Any] = {"ok": True, "global_enabled": settings["global"],
                            "enabled": bool(settings["project"]["enabled"]),
                            "project": {"id": state.id, "name": state.name},
                            "kinds": settings["kinds"], "events": [],
                            "note": settings["error"]}
    if settings["error"]:
        return feed
    if not (settings["global"] and feed["enabled"]):
        return feed
    try:
        snapshot = data if data is not None else snap.snapshot(
            state.project, plan, preview=state.preview, board=state.board)
    except Exception as exc:                                    # noqa: BLE001
        feed["note"] = f"снимок не собран: {type(exc).__name__}: {exc}"
        return feed
    allowed = set(settings["project"]["events"])
    if not allowed:
        return feed
    now = time.time()
    candidates = _notify_candidates(state, snapshot, allowed, now)
    best: dict[str, dict] = {}
    for event in candidates:
        current = best.get(event["key"])
        if current is None or (event.get("ts") or 0) > (current.get("ts") or 0):
            best[event["key"]] = event
    feed["events"] = sorted(best.values(), key=lambda item: item.get("ts") or 0,
                            reverse=True)[:NOTIFY_LIMIT]
    return feed


def _append_deliveries(root: Path, rows: list[dict]) -> None:
    """Дописать историю доставок: одна строка JSON на доставку (D9)."""
    if not rows:
        return
    path = proj.state_dir(root) / DELIVERY_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        # История — удобство, а не условие доставки: сбой записи не рвёт поток.
        return


def _read_deliveries(root: Path) -> list[dict]:
    """Последние доставки проекта: битые строки пропускаются, свежие сверху."""
    path = proj.state_dir(root) / DELIVERY_FILE
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    rows: list[dict] = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if isinstance(record, dict) and snap._ts(record.get("ts")) is not None:
            rows.append(record)
    return list(reversed(rows[-NOTIFY_LIMIT:]))


def notify_mark(state: State, feed: dict | None) -> int:
    """Пометить события кадра доставленными, ничего не отправляя.

    Нужно первому кадру потока (D7): история проекта к моменту открытия панели уже
    была, и отправлять её в Telegram нечего. Второй поток панели (профиль, вкладка)
    видит свежие события по пустым отметкам — истории там нет.
    """
    if not isinstance(feed, dict):
        return 0
    now = time.time()
    marked = 0
    with state.lock:
        for event in feed.get("events") or []:
            key = str(event.get("key") or "")
            if key and key not in state.notified:
                state.notified[key] = now
                marked += 1
    return marked


def notify_deliver(state: State, feed: dict | None) -> list[dict]:
    """Зеркалить события в Telegram — одна точка доставки, вызывается из `_events` (D8).

    Отправляется только при включённом глобальном и проектном переключателе и готовом
    канале. Отметки — в памяти: ключ, помеченный один раз, повторно не отправляется,
    троттлинг держит не больше одного сообщения на проект в `NOTIFY_GAP` секунд.
    """
    if not isinstance(feed, dict) or not feed.get("global_enabled") or not feed.get("enabled"):
        return []
    channel = snap.telegram_state(state.project)
    env = _project_env(state.project)
    token = env.get(str(channel.get("token_env") or ""), "")
    chat = str(channel.get("chat") or "")
    if not (channel.get("enabled") and token and chat):
        return []
    prefix = str(channel.get("prefix") or "")
    project = str((feed.get("project") or {}).get("id") or state.id)
    delivered: list[dict] = []
    for event in feed.get("events") or []:
        key = str(event.get("key") or "")
        if not key:
            continue
        now = time.time()
        with state.lock:
            if key in state.notified:
                continue
            if now - state.notified_project.get(project, 0.0) < NOTIFY_GAP:
                continue        # событие не помечено — уйдёт следующим кадром
            state.notified[key] = now       # бронь: параллельный поток его не отправит
        text = f"{prefix}{event.get('text') or ''}"
        try:
            telegram.send_message(token, chat, text, env=env)
        except telegram.TelegramError as exc:
            with state.lock:
                state.notified.pop(key, None)
            state.note(f"уведомление не отправлено: {exc}")
            continue
        with state.lock:
            state.notified_project[project] = now
        row = {"ts": now, "at": snap._fmt_ts(now, with_seconds=True), "project": project,
               "plan": str(event.get("plan") or ""), "step": str(event.get("step") or ""),
               "kind": str(event.get("kind") or ""), "text": text, "channel": "telegram"}
        delivered.append(row)
    _append_deliveries(state.project, delivered)
    return delivered


# ── пуш «Все проекты на паузе»: один жест — одно сообщение (0.25.0) ──

def pause_text(info: dict) -> str:
    """Текст пуша: что именно стоит на паузе."""
    names = [str(item.get("name") or item.get("id") or "")
             for item in info.get("projects") or []
             if item.get("installed") and item.get("open")]
    names = [name for name in names if name]
    return f"{PAUSE_NOTICE}: {', '.join(names)}" if names else PAUSE_NOTICE


def pause_channels(rows: list[dict]) -> list[dict]:
    """Куда уходит пуш: по одному адресу на (чат, префикс), а не на проект и не на бота.

    Пауза — жест на всю панель, а текст пуша один и тот же (`pause_text`), поэтому
    «одинаковых сообщений» в чате должно быть одно, от кого бы оно ни пришло. Раньше
    адрес считался парой (токен, чат), а у каждого проекта свой бот — три проекта с
    включёнными уведомлениями давали три одинаковых сообщения в один чат (живой случай
    26.11.2026, 12:12:28: doorsystem и gapaudit записали один и тот же пуш). Токен
    берётся у первого готового проекта этого чата; префикс входит в ключ, потому что
    он часть текста — сообщения с разными префиксами уже не одинаковые.
    """
    settings = proj.read_notify()
    if not settings.get("global"):
        return []
    enabled = settings.get("projects") or {}
    out: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for row in rows:
        wanted = enabled.get(str(row.get("id"))) or {}
        if not wanted.get("enabled"):
            continue
        root = Path(row["root"])
        channel = snap.telegram_state(root)
        env = _project_env(root)
        token = env.get(str(channel.get("token_env") or ""), "")
        chat = str(channel.get("chat") or "")
        if not (channel.get("enabled") and token and chat):
            continue
        prefix = str(channel.get("prefix") or "")
        pair = (chat, prefix)
        if pair in seen:
            continue
        seen.add(pair)
        out.append({"project": str(row.get("id")), "root": root, "token": token,
                    "chat": chat, "prefix": prefix, "env": env})
    return out


def deliver_pause(state: State, info: dict, rows: list[dict]) -> list[dict]:
    """Пуш «Все проекты на паузе» — один раз на жест паузы.

    Отметка доставки лежит в маркере (`notified_at`), а не в памяти процесса: перезапуск
    панели не повторяет то же сообщение. Нет ни одного готового канала — жест всё равно
    помечается доставленным (иначе сторож пытался бы вечно), а причина уходит в журнал.
    """
    marker = proj.read_pause()
    if not marker.get("active") or marker.get("notified_at") or not info.get("all_paused"):
        return []
    now = time.time()
    text = pause_text(info)
    channels = pause_channels(rows)
    if not channels:
        state.note("«все проекты на паузе»: пуш не отправлен — канал Telegram не настроен")
    delivered: list[dict] = []
    for channel in channels:
        message = f"{channel['prefix']}{text}"
        try:
            telegram.send_message(channel["token"], channel["chat"], message,
                                  env=channel["env"])
        except telegram.TelegramError as exc:
            state.note(f"«все проекты на паузе» не отправлено ({channel['project']}): {exc}")
            continue
        row = {"ts": now, "at": snap._fmt_ts(now, with_seconds=True),
               "project": channel["project"], "plan": "", "step": "",
               "kind": "all_paused", "text": message, "channel": "telegram"}
        _append_deliveries(channel["root"], [row])
        delivered.append(row)
    fields: dict[str, Any] = {"notified_at": now}
    if not float(marker.get("completed_at") or 0):
        fields["completed_at"] = now
    panel_pause.mark(**fields)
    return delivered


def pause_rows(server) -> list[dict]:
    """Реестр сервера в короткой форме: жест и его сторож обходят проекты, а не файлы."""
    return [{"id": row["id"], "name": row["name"], "root": str(row["root"])}
            for row in getattr(server.RequestHandlerClass, "registry", []) or []]


def prime_pause_state(server, state=None) -> None:
    """Посчитать паузу один раз сразу после старта сервера, в своём потоке.

    Вызывается из `serve` отдельным потоком, а не из `make_server`: в тестах снимок
    остаётся без запусков движка (бюджет `gate.py`), а рабочая панель не ждёт расчёт
    перед первым ответом — иначе холодный кэш проектов держал порт без ответа.
    Ошибку не поднимаем — сторож повторит.
    """
    state = state or getattr(server, "state")
    try:
        info = panel_pause.state(pause_rows(server), getattr(state, "board", None))
    except Exception as exc:                                # noqa: BLE001
        proj.debug_note("pause", exc)
        return
    with state.pause_lock:
        state.pause = info


def watch_pause(server, interval: float = PAUSE_WATCH) -> threading.Thread:
    """Фоновый сторож глобальной паузы: подпись кнопки и пуш о полной остановке.

    Отдельный поток: снимок не ждёт запуска движка по соседним проектам, а уведомление
    уходит в тот момент, когда закрылась последняя карточка в работе. Отметки времени
    ставит он, а не экран: экран может быть закрыт.
    """
    state = getattr(server, "state")

    def worker() -> None:
        while True:
            try:
                rows = pause_rows(server)
                info = panel_pause.state(rows, getattr(state, "board", None))
                with state.pause_lock:
                    state.pause = info
                if info.get("all_paused"):
                    deliver_pause(state, info, rows)
            except Exception as exc:                        # noqa: BLE001
                proj.debug_note("pause", exc)
            time.sleep(interval)

    thread = threading.Thread(target=worker, daemon=True, name="pipeline-pause")
    thread.start()
    return thread


def attention_block(rows: list[dict]) -> dict:
    """«Требует внимания» по всем проектам реестра (план 26 S4, Д7).

    Источник первый — `problems` диспетчера (`disp.build`, его же 15-секундный кэш:
    своего кэша и второго сканера нет). Второй — стопы `health.json` проектов: стоп,
    который диспетчер уже показал строкой `kind == "stop"`, второй раз не дублируется.
    Сбой диспетчера не роняет снимок: `available: false` и заметка «нет данных».
    """
    simple = [{"id": row.get("id"), "name": row.get("name"), "root": str(row.get("root") or ".")}
              for row in rows or []]
    items: list[dict] = []
    dispatcher_ok = True
    dispatcher_error = ""
    try:
        problems = disp.build(simple).get("problems") or []
    except Exception as exc:                                # noqa: BLE001
        dispatcher_ok = False
        dispatcher_error = f"{type(exc).__name__}: {exc}"
        problems = []
    for row in problems:
        item = dict(row)
        item["card"] = str(row.get("address") or "") if row.get("kind") == "card" else ""
        if not item.get("project_name"):
            item["project_name"] = item.get("project") or ""
        items.append(item)
    for row in simple:
        root = Path(row["root"])
        try:
            raw = (proj.state_dir(root) / snap.HEALTH_FILE).read_text(encoding="utf-8")
            payload = json.loads(raw)
        except (OSError, ValueError):
            continue
        stops = payload.get("stops") if isinstance(payload, dict) else None
        if not isinstance(stops, list):
            continue
        for stop in stops:
            if not isinstance(stop, dict) or not stop.get("plan"):
                continue
            plan_id = str(stop.get("plan"))
            duplicate = any(str(item.get("project")) == str(row["id"])
                            and item.get("kind") == "stop"
                            and str(item.get("address") or "") == plan_id for item in items)
            if duplicate:
                continue
            items.append({
                "project": row["id"], "project_name": row["name"], "kind": "health",
                "severity": "high" if str(stop.get("kind") or "") == "incident" else "normal",
                "code": str(stop.get("code") or ""),
                "text": str(stop.get("reason") or f"стоп плана {plan_id}"),
                "address": plan_id, "at": str(stop.get("at") or ""), "actions": [], "card": "",
            })
    if dispatcher_ok:
        note = (f"проектов в реестре: {len(simple)}, строк: {len(items)}" if items
                else f"проектов в реестре: {len(simple)}, требует внимания ничего")
    else:
        note = "нет данных: диспетчер недоступен (" + dispatcher_error + ")"
    # Времени в теле снимка нет: per-request метка ломает ETag/304 (план 26 S4, F1).
    return {"available": dispatcher_ok, "items": items, "total": len(items), "note": note}


def _step_findings_view(root: Path, cfg: dict, plan_id: str, step_id: str) -> dict:
    """Реестр находок шага для панели: тем же разбором `findings_view.load` (Д4).

    Шапка шага без колонки «Шаг», поэтому `row.step` пустое — это норма. Фраза
    `findings_view` про реестр плана для шага заменяется своей.
    """
    rel = str((cfg.get("paths") or {}).get("reviews") or "docs/reviews")
    path = Path(root) / rel / f"step-{plan_id}-{str(step_id).strip().upper()}-findings.md"
    view = findings_view.load(path)
    if not view.get("exists"):
        view["note"] = "реестра находок шага нет"
    return view


class _FingerprintWatcher:
    """Один фоновый watcher отпечатка источников на сервер (план 25 S2).

    Тик раз в `FINGERPRINT_WATCH_SECONDS` считает `snap.fingerprint` по каждому активному
    ключу `(проект, план, предпросмотр, борда)` и будит подписчиков `Condition`-ом, если
    отпечаток изменился. Соединения SSE в простое отпечаток сами не считают: ждут сигнала
    и сравнивают выданный ключ со своим `stamp`. Подписка ленивая: поток
    `pipeline-fingerprint` поднимается при первом подписчике и выходит, когда подписчиков
    не осталось или watcher остановлен.
    """

    def __init__(self, closing, interval: float | None = None):
        self._closing = closing
        # `None` — интервал читается из `FINGERPRINT_WATCH_SECONDS` в момент ожидания,
        # чтобы подмена модульной константы в тестах действовала.
        self._interval = interval
        self._cond = threading.Condition()
        self._subs: dict[tuple, int] = {}
        self._stamps: dict[tuple, tuple] = {}
        self._thread: threading.Thread | None = None
        self._stopped = False

    def _interval_value(self) -> float:
        return self._interval if self._interval is not None else FINGERPRINT_WATCH_SECONDS

    def _stopping(self) -> bool:
        return self._stopped or (self._closing is not None and self._closing.is_set())

    @staticmethod
    def _probe(key: tuple) -> tuple:
        # Ключ: `(проект, план или "", предпросмотр, борда или "")`.
        return snap.fingerprint(key[0], key[1] or None, key[2], key[3] or None)

    def subscribe(self, key: tuple) -> tuple:
        """Подписать ключ и вернуть текущий отпечаток (новый ключ — первый замер здесь)."""
        with self._cond:
            self._subs[key] = self._subs.get(key, 0) + 1
            if key not in self._stamps:
                try:
                    self._stamps[key] = self._probe(key)
                except Exception:                               # noqa: BLE001 — Д4
                    self._stamps[key] = ()
            stamp = self._stamps[key]
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, daemon=True,
                                                name="pipeline-fingerprint")
                self._thread.start()
            self._cond.notify_all()
            return stamp

    def wait(self, key: tuple, timeout: float) -> tuple | None:
        """Ждать сигнала не дольше `timeout`; вернуть отпечаток ключа или `None` — стоп."""
        with self._cond:
            if self._stopping():
                return None
            self._cond.wait(float(timeout))
            if self._stopping():
                return None
            return self._stamps.get(key)

    def unsubscribe(self, key: tuple) -> None:
        """Снять подписчика; на нуле подписчиков разбудить поток — он выйдет и очистит карту."""
        with self._cond:
            count = self._subs.get(key, 0)
            if count <= 1:
                self._subs.pop(key, None)
            else:
                self._subs[key] = count - 1
            self._cond.notify_all()

    def stop(self) -> None:
        """Остановить watcher и разбудить ожидающих (зовётся из `close_server`)."""
        with self._cond:
            self._stopped = True
            self._cond.notify_all()
            thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=2.0)

    def _finish_locked(self) -> None:
        """Поток выходит: карта отпечатков очищается, следующая подписка снова мерит первый."""
        self._stamps.clear()
        self._thread = None
        self._cond.notify_all()

    def _run(self) -> None:
        while True:
            with self._cond:
                if self._stopping() or not self._subs:
                    self._finish_locked()
                    return
                self._cond.wait(self._interval_value())
                if self._stopping() or not self._subs:
                    self._finish_locked()
                    return
                keys = list(self._subs)
            changed = False
            for key in keys:
                try:
                    stamp = self._probe(key)
                except Exception as exc:                       # noqa: BLE001 — Д4: файл исчез
                    proj.debug_note("ui_watch", exc)
                    continue
                with self._cond:
                    if key in self._subs and self._stamps.get(key) != stamp:
                        self._stamps[key] = stamp
                        changed = True
            if changed:
                with self._cond:
                    self._cond.notify_all()


class Handler(BaseHTTPRequestHandler):
    server_version = "StepPipelineUI/1.0"
    state: State  # задаётся в serve()
    # Реестр проектов (S6) задаётся в make_server: записи реестра и их состояния.
    registry: list[dict] = []
    states: dict[str, State] = {}
    # Замок общего словаря состояний (план 27 S1, F2): `_state_of` дописывает в него из
    # потока запроса, обход делается по снимку под этим замком. В `make_server` — свой
    # замок на сервер, чтобы тесты не делили один.
    states_lock: Any = threading.Lock()
    # Аргументы сборки реестра (S8, D4): без них пересборка после add/remove невозможна.
    _base_project: Path | None = None
    _extra_projects: list[str | Path] = []

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - имя из stdlib
        return

    # ── ответы ──
    def _send(self, code: int, body: bytes, kind: str = "application/json; charset=utf-8",
              extra: dict[str, str] | None = None,
              cache_control: str = "no-store") -> None:
        try:
            headers = dict(extra or {})
            compressible = kind.startswith("application/json") or kind.startswith("text/html")
            if compressible:
                # `Vary` ставится всегда для сжимаемых видов (и со сжатием, и без): прокси
                # не должен отдать сжатое тело клиенту без gzip.
                headers.setdefault("Vary", "Accept-Encoding")
                if (body and code != 304 and len(body) >= GZIP_MIN_BYTES
                        and _accepts_gzip(self.headers.get("Accept-Encoding"))):
                    body = gzip.compress(body)
                    headers["Content-Encoding"] = "gzip"
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache_control)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.send_header("Content-Security-Policy", CSP)
            for name, value in headers.items():
                self.send_header(name, value)
            self.end_headers()
            self.wfile.write(body)
            self.close_connection = True
        except (BrokenPipeError, ConnectionAbortedError, OSError):
            # браузер закрыл соединение на автообновлении — это норма, не ошибка сервера
            return

    def _json(self, code: int, payload: dict) -> None:
        self._send(code, _json_bytes(payload))

    def _local_only(self) -> bool:
        return self.client_address[0] in ("127.0.0.1", "::1")

    def _guard_request(self, method: str) -> bool:
        """Единый guard GET и POST (план 25 S5): петля, `Host`, `Origin`, `Sec-Fetch-Site`.

        `Host` обязан быть одной из трёх форм петли с портом сервера: иначе DNS-rebinding
        (клиент с петли, чужой `Host`) читал бы снимок, файлы и страницу проекта. `Origin` и
        `Sec-Fetch-Site`, если переданы, — только из панели. False — ответ уже отправлен,
        маршрут не выполняется.
        """
        def deny(code: int, error: str) -> bool:
            if method == "POST":
                self._drain_body()
            self._json(code, {"ok": False, "error": error})
            return False

        if not self._local_only():
            return deny(403, "только localhost")
        port = int(self.server.server_address[1])
        host = (self.headers.get("Host") or "").strip()
        if not _host_allowed(host, port):
            return deny(403, "чужой Host")
        return self._guard_origin_site(port, deny)

    def _guard_origin_site(self, port: int, deny) -> bool:
        """`Origin` и `Sec-Fetch-Site`: переданы — только из панели (общий для GET и POST)."""
        origin = (self.headers.get("Origin") or "").strip().rstrip("/").lower()
        if origin and origin not in _allowed_origins(port):
            return deny(403, "запрос не из панели: чужой Origin")
        site = (self.headers.get("Sec-Fetch-Site") or "").strip().lower()
        if site and site not in ("same-origin", "none"):
            return deny(403, "запрос не из панели: Sec-Fetch-Site")
        return True

    def _guard_post(self, panel_header: bool = False) -> bool:
        """Пропустить только JSON-запрос из панели. False — ответ уже отправлен.

        `Host` и `Origin`/`Sec-Fetch-Site` проверяет общий `_guard_request`; здесь остаются
        прежние проверки Content-Type (`415`) и метка панели у маршрутов с `panel_header=True`.
        """
        def deny(code: int, error: str) -> bool:
            self._drain_body()
            self._json(code, {"ok": False, "error": error})
            return False

        kind = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if kind != "application/json":
            return deny(415, "нужен Content-Type: application/json")
        if not self._guard_origin_site(int(self.server.server_address[1]), deny):
            return False
        if panel_header and (self.headers.get(PANEL_HEADER) or "").strip() != PANEL_HEADER_VALUE:
            return deny(403, "запрос не из панели: нет заголовка X-Pipeline-Panel")
        return True

    def _read_json_body(self) -> dict | None:
        """Прочитать тело POST. None — ответ с ошибкой уже отправлен."""
        length = int(self.headers.get("Content-Length") or 0)
        if length > 200_000:
            self._json(413, {"ok": False, "error": "слишком большое тело"})
            return None
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
        except (ValueError, UnicodeDecodeError) as exc:
            self._json(400, {"ok": False, "error": f"кривой JSON: {exc}"})
            return None
        return payload if isinstance(payload, dict) else {}

    def _contract_refusal(self, state: State) -> bool:
        """Отказ действию проекта с чужим или битым контрактом: 409 и протоколы в тексте."""
        if not state.contract.get("read_only"):
            return False
        self._json(409, {"ok": False, "error": state.contract.get("message") or "",
                         "contract": dict(state.contract)})
        return True

    # ── снимок и поток событий ──
    def _query(self) -> dict[str, str]:
        """Параметры строки запроса: значения декодируются (путь приходит с `%20` и `/`)."""
        out: dict[str, str] = {}
        if "?" in self.path:
            for part in self.path.split("?", 1)[1].split("&"):
                if not part:
                    continue
                key, _, value = part.partition("=")
                out[unquote(key)] = unquote(value)
        return out

    def _plan_param(self) -> str | None:
        """Параметр `plan=` из строки запроса (нет параметра — None)."""
        return self._query().get("plan") or None

    # ── реестр проектов: выбор адресата (план 3 S6) ──
    def _state_of(self, row: dict) -> State:
        """Состояние проекта реестра: создаётся при первом обращении (D6)."""
        with self.states_lock:
            state = self.states.get(row["id"])
            if state is None:
                state = State(row["root"], preview=self.state.preview, board=self.state.board,
                              project_id=row["id"], name=row["name"])
                state.port = getattr(self.state, "port", 0)
                state.metrics = self.state.metrics
                self.states[row["id"]] = state
        row["state"] = state
        return state

    def _choose_project(self, raw: Any) -> State | None:
        """Проект запроса: без параметра — серверный, неизвестный `id` — ответ 400.

        Молча работать с чужим проектом нельзя: страница подписана именем проекта,
        значит и ошибка обязана называть, какой `id` не найден (D7).
        """
        wanted = str(raw or "").strip()
        if not wanted:
            self._request_state = self.state
            return self.state
        for row in self.registry:
            if str(row["id"]) == wanted:
                state = self._state_of(row)
                self._request_state = state
                return state
        ids = ", ".join(str(row["id"]) for row in self.registry) or "—"
        self._json(400, {"ok": False, "error": f"неизвестный проект: {wanted}; доступные: {ids}",
                         "projects": [str(row["id"]) for row in self.registry]})
        return None

    def _summary_plans(self, state: State, root: Path, cfg: dict) -> list[dict]:
        """Строки планов проекта для панели: одна точка формы строки (план 6 S2).

        Источник — движок (`gate.py --plans`): в обычном режиме через кэш
        `panel_pause.plans` (отпечаток источников плюс `PLANS_TTL`), поэтому за один
        запрос страницы движок поднимается не больше раза на проект. Предпросмотр берёт движок плагина
        (`proj.ENGINE_SRC`) и кэш не трогает: чужой проект не должен задерживаться в
        памяти панели. Строки кэша не мутируются — каждая строка панели новая копия,
        иначе дописанные поля копились бы в общем кэше паузы.
        """
        if state.preview:
            extra = {"PIPELINE_ASSUME_DEFAULTS": "1"}
            if state.board:
                extra["PIPELINE_BOARD"] = state.board
            data = proj.engine_json(state.project, "gate.py", "--plans", timeout=90,
                                    engine_dir=proj.ENGINE_SRC, extra_env=extra)
            source = [row for row in data if isinstance(row, dict)] if isinstance(data, list) else []
        else:
            source = panel_pause.plans(root)
        return [self._plan_row(root, cfg, row) for row in source]

    def _plan_row(self, root: Path, cfg: dict, row: dict) -> dict:
        """Одна строка плана: тринадцать полей `PLAN_ROW_FIELDS` (план 6 S2).

        Чего в строке движка нет: `name` — `# `-заголовок файла плана без префикса номера
        (разбор `plan_accept._title`), `total` — `snap._steps_total` от `file` той же строки,
        `idle` — простой словарём, как у строки проекта. Движок на строку не запускается.
        """
        rel = str(row.get("file") or "")
        name = plan_accept._title(root / rel) if rel else ""
        since = snap._plan_state(root, str(row.get("id") or "")).get("waiting_since")
        idle = None
        if isinstance(since, (int, float)) and not isinstance(since, bool):
            idle = {"text": snap._duration(max(0, int(time.time() - float(since))))}
        item = {
            "id": str(row.get("id") or ""),
            "name": PLAN_NAME_PREFIX_RE.sub("", name).strip(),
            "state": str(row.get("state") or ""),
            "state_label": str(row.get("state_label") or ""),
            "action": row.get("action"),
            "approval": row.get("approval"),
            "closed": int(row.get("closed") or 0),
            "total": snap._steps_total(root, cfg, rel),
            "next": str(row.get("next") or ""),
            "stop": row.get("stop"),
            "hold": list(row.get("hold") or []),
            "driven": bool(row.get("driven")),
            "idle": idle,
        }
        return {key: item[key] for key in PLAN_ROW_FIELDS}

    def _project_summary(self, row: dict) -> dict:
        """Строка сводки: план, следующий шаг, закрыто, стоп, простой (D8).

        Полный снимок проекта здесь не собирается: на каждый проект хватает одного
        `gate.py --plans` и файла состояния плана — иначе таблица тянула бы движок
        трижды на репозиторий.
        """
        state = self._state_of(row)
        root = Path(row["root"])
        summary = {"id": row["id"], "name": row["name"], "root": str(root),
                   "source": row["source"], "installed": _installed(root),
                   "plan": "", "next": "—", "closed": 0, "total": 0,
                   "state": "", "state_label": "",
                   "stop": None, "idle": None, "error": "", "capacity": None,
                   # Очередь планов (план 15 S4) едет в сводке, как `running` и `drafts`:
                   # один ответ — один расчёт, отдельного запроса на проект нет.
                   "plan_queue": {"ids": [], "next_id": "", "count": 0},
                   "plans": [], "drafts": [], "running": []}
        if not summary["installed"] and not state.preview:
            return summary
        # Занятость слотов от плана не зависит: считается до ранних выходов ниже (D5).
        if summary["installed"]:
            try:
                summary["capacity"] = _capacity(root, state)
            except Exception as exc:                            # noqa: BLE001
                summary["capacity"] = None
                summary["error"] = f"{type(exc).__name__}: {exc}"
        try:
            cfg = proj.read_config(root)
            plans = self._summary_plans(state, root, cfg)
            # Черновики планов (0.33): вкладка «Планы» показывает их по всем проектам реестра,
            # поэтому список едет строкой сводки, а не отдельным запросом на проект.
            summary["drafts"] = snap.drafts(root, cfg) if cfg else []
        except Exception as exc:                                # noqa: BLE001
            summary["error"] = f"{type(exc).__name__}: {exc}"
            return summary
        summary["plans"] = plans
        # Очередь считается из тех же строк, что уходят странице: строки планов не
        # тронуты (13 полей `PLAN_ROW_FIELDS`), очередь — отдельный ключ сводки.
        summary["plan_queue"] = _plans_queue(plans)
        # «В работе» — решение стража (`plan_view`), а не наличие стоп-файла: строки те же,
        # что в `plans`, отфильтрованные по состоянию. Второго сборщика нет.
        summary["running"] = [row for row in plans if row.get("state") == "running"]
        if not plans:
            return summary
        # План, у которого есть открытые шаги, иначе первый — как в снимке.
        chosen = next((p for p in plans if str(p.get("next") or "") not in ("", "—", "None")),
                      plans[0])
        plan_id = str(chosen.get("id") or "")
        summary["plan"] = plan_id
        summary["next"] = str(chosen.get("next") or "—")
        summary["closed"] = int(chosen.get("closed") or 0)
        summary["total"] = int(chosen.get("total") or 0)
        # Состояние — из строки плана: «остановлен» считает движок, а не наличие файла (S2A).
        summary["state"] = str(chosen.get("state") or "")
        summary["state_label"] = str(chosen.get("state_label") or "")
        stop_row = chosen.get("stop")
        stopped = summary["state"] == "stopped" if summary["state"] else bool(stop_row)
        if isinstance(stop_row, dict) and stop_row and stopped:
            summary["stop"] = {"kind": str(stop_row.get("kind") or "owner"),
                               "reason": str(stop_row.get("reason") or "")}
        plan_state = snap._plan_state(root, plan_id)
        since = plan_state.get("waiting_since")
        if isinstance(since, (int, float)) and not isinstance(since, bool):
            summary["idle"] = {"text": snap._duration(max(0, int(time.time() - float(since))))}
        return summary

    def _projects_build(self) -> dict:
        """Собрать сводку реестра с нуля: строки всех проектов реестра (Д6)."""
        return {"ok": True, "default": self.state.id,
                "preview": bool(self.state.preview),
                "projects": [self._project_summary(row) for row in self.registry]}

    def _projects_stamp(self) -> tuple:
        """Дешёвый отпечаток досок реестра: `(id, mtime_ns, size)` файла борды (Д6).

        Доска меняется часто и читается дёшево: если она изменилась с момента сборки
        сводки, старый ответ соврал бы о занятости слотов и очереди — такую сводку
        собираем заново. Не изменилась — старый ответ отдаётся сразу, а свежий
        (с дорогими `gate.py --plans`) собирает фоновый поток.
        """
        entries: list[tuple] = []
        for row in self.registry:
            root = Path(str(row.get("root") or "."))
            state = self._state_of(row)
            db = proj.board_db(root, state.board)
            try:
                st = db.stat()
                entries.append((str(row.get("id") or ""), st.st_mtime_ns, st.st_size))
            except OSError:
                entries.append((str(row.get("id") or ""), 0, 0))
        return tuple(entries)

    def _projects_refresh(self) -> None:
        """Запустить один фоновый поток обновления сводки (Д6, stale-while-revalidate)."""
        state = self.state
        with state.projects_lock:
            if state.projects_refreshing:
                return
            state.projects_refreshing = True
        thread = threading.Thread(target=self._projects_refresh_worker, daemon=True,
                                  name="pipeline-projects")
        try:
            thread.start()
        except Exception as exc:                                # noqa: BLE001
            with state.projects_lock:
                state.projects_refreshing = False
            state.note(f"сводка проектов: {type(exc).__name__}: {exc}")

    def _projects_refresh_worker(self) -> None:
        """Фоновая пересборка сводки: ошибка уходит в журнал состояния, старый ответ живёт."""
        state = self.state
        try:
            payload = self._projects_build()
            state.projects_cache = (time.monotonic(), payload, self._projects_stamp())
        except Exception as exc:                                # noqa: BLE001
            state.note(f"сводка проектов: {type(exc).__name__}: {exc}")
            cached = state.projects_cache
            if cached is not None:
                # Время кэша обновляется: следующий повтор не раньше TTL.
                kept = tuple(cached[2:3])
                state.projects_cache = (time.monotonic(), cached[1], *kept)
        finally:
            with state.projects_lock:
                state.projects_refreshing = False

    def _projects_fresh_capacity(self, payload: dict) -> dict:
        """Копия сводки со свежей занятостью слотов: дешёвый SQL борды, без движка.

        Отпечаток доски `_projects_stamp` меняет каждый heartbeat, поэтому полную сборку
        `_projects_build` на такой запрос не ждём: пересчитываем только `capacity` (одно
        чтение SQLite), остальные поля догоняет фоновый поток `pipeline-projects`.
        """
        by_id = {str(row.get("id") or ""): row for row in self.registry}
        projects: list = []
        for row in payload.get("projects") or []:
            if not isinstance(row, dict):
                projects.append(row)
                continue
            reg = by_id.get(str(row.get("id") or ""))
            if reg is None or not row.get("installed"):
                projects.append(row)
                continue
            fresh = dict(row)
            state = self._state_of(reg)
            try:
                fresh["capacity"] = _capacity(Path(str(reg.get("root") or ".")), state)
            except Exception as exc:                            # noqa: BLE001
                fresh["error"] = f"{type(exc).__name__}: {exc}"
            projects.append(fresh)
        return dict(payload, projects=projects)

    def _projects_payload(self) -> dict:
        """Сводка реестра: кэш на CACHE_TTL, старый ответ — с фоновым обновлением (Д6)."""
        metrics = self.state.metrics
        cached = self.state.projects_cache
        if cached is not None:
            if time.monotonic() - cached[0] <= snap.CACHE_TTL:
                metrics.cache("projects", hit=True)
                return cached[1]
            stamp = cached[2] if len(cached) > 2 else None
            if stamp is not None and stamp != self._projects_stamp():
                # Доска изменилась после сборки: свежую занятость слотов считаем сразу
                # (дешёвый SQL), полную сборку не ждём — её догоняет фоновый поток.
                payload = self._projects_fresh_capacity(cached[1])
                self.state.projects_cache = (time.monotonic(), payload,
                                             self._projects_stamp())
                metrics.cache("projects", hit=True)
                self._projects_refresh()
                return payload
            # Старый ответ отдаётся сразу, свежий собирает один фоновый поток.
            metrics.cache("projects", hit=True)
            self._projects_refresh()
            return cached[1]
        payload = self._projects_build()
        self.state.projects_cache = (time.monotonic(), payload, self._projects_stamp())
        metrics.cache("projects", hit=False)
        return payload

    def _get_dispatcher(self) -> None:
        """Экран «Диспетчер задач»: профили, процессы и проблемы всех проектов.

        Сборка одна на все строки реестра: вкладка одна, и она показывает конвейеры
        рядом, а не по одному проекту. Предпросмотр читает те же файлы, но действий
        не предлагает (их отсекает общий `preview` в POST).
        """
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        rows = [{"id": row["id"], "name": row["name"], "root": str(row["root"])}
                for row in self.registry]
        try:
            body = disp.build(rows)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, body)

    def _get_projects(self) -> None:
        """Сводная таблица репозиториев: только чтение, действий не выполняет."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        try:
            self._json(200, self._projects_payload())
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    # ── уведомления (план 3 S10) ──
    def _notify_payload(self) -> dict:
        """Экран «Уведомления»: глобальный выключатель, строки реестра и история доставок.

        Правится только `projects.json`: проект по умолчанию и разовый путь из командной
        строки в файле не живут, поэтому у них `editable: false` — иначе панель обещала
        бы сохранить то, что некуда писать.
        """
        stored = proj.read_notify()
        try:
            container, _entries = proj._read_registry_raw()
        except ValueError:
            container = None
        rows = []
        deliveries: list[dict] = []
        for row in self.registry:
            state = self._state_of(row)
            settings = notify_settings(state)
            telegram = settings["channel"]["telegram"]
            rows.append({"id": row["id"], "name": row["name"], "root": str(row["root"]),
                         "installed": _installed(Path(row["root"])),
                         "source": row["source"],
                         "editable": row["source"] == "registry",
                         "enabled": settings["project"]["enabled"],
                         "events": settings["project"]["events"],
                         "channels": {"telegram": {
                             "enabled": telegram["enabled"],
                             "available": telegram["available"],
                             "chat": telegram["chat"]}}})
            deliveries.extend(_read_deliveries(Path(row["root"])))
        deliveries.sort(key=lambda item: item.get("ts") or 0, reverse=True)
        return {"ok": True,
                "global": {"enabled": bool(stored.get("global")),
                           "editable": isinstance(container, dict)},
                "kinds": [{"id": kind, "label": NOTIFY_LABELS.get(kind, kind)}
                          for kind in proj.NOTIFY_KINDS],
                "projects": rows,
                "deliveries": deliveries[:NOTIFY_LIMIT],
                "note": "", "error": stored.get("error", "")}

    def _get_notify(self) -> None:
        """Настройки уведомлений: только чтение, ничего не пишет и не отправляет."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        try:
            self._json(200, self._notify_payload())
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})

    def _post_notify(self) -> None:
        """Записать настройки: глобальный выключатель или запись проекта реестра."""
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: уведомления не настраиваются"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            self._json(400, {"ok": False, "error": "нужно поле enabled: true или false"})
            return
        events = payload.get("events")
        if events is not None and not isinstance(events, list):
            self._json(400, {"ok": False, "error": "поле events должно быть списком id"})
            return
        try:
            if payload.get("global"):
                proj.write_notify(global_enabled=enabled)
            else:
                project_id = str(payload.get("project") or "").strip()
                if not project_id:
                    # Две формы тела (§4.3.8): без `project` и без `global` писать некуда.
                    # Иначе забытое поле молча меняло бы настройки проекта по умолчанию.
                    self._json(400, {"ok": False,
                                     "error": "нужен project (id проекта) или global: true"})
                    return
                proj.write_notify(project_id=project_id, enabled=enabled,
                                  events=[str(item) for item in events] if events is not None
                                  else None)
        except ValueError as exc:
            self._json(400, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self.state.projects_cache = None
        self._json(200, self._notify_payload())

    def _post_notify_test(self) -> None:
        """Тестовое уведомление: только ответ браузеру — ни файла истории, ни Telegram."""
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: тест не отправляется"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        notice = {"title": "Проект: тест уведомлений",
                  "text": "🧪 Тестовое уведомление панели (проверка доставки)",
                  "test": True, "at": snap._fmt_ts(time.time(), with_seconds=True)}
        self._json(200, {"ok": True, "test": True, "notice": notice,
                         "project": {"id": state.id, "name": state.name}})

    def _reload_registry(self) -> None:
        """Пересобрать реестр в памяти после подключения или отключения проекта (D4).

        `registry` — атрибут класса, один список на все потоки: свежие строки кладутся
        внутрь него (`[:]`), состояния проектов сохраняются по id. Без этого строка
        появилась бы только через TTL кэша сводки или после перезапуска сервера.
        """
        base = self._base_project or self.state.project
        rows = _registry_rows(base, self._extra_projects)
        for row in rows:
            with self.states_lock:
                state = self.states.get(row["id"])
            if state is not None:
                row["state"] = state
        self.registry[:] = rows
        self.state.projects_cache = None

    # ── глобальная пауза и автозагрузка (0.25.0) ──
    def _pause_view(self, state: State) -> dict:
        """Состояние кнопки паузы: память сторожа, до первого расчёта — только маркер.

        Жест один на весь реестр, поэтому состояние жеста живёт на состоянии сервера, а
        не вкладки: считает его `prime_pause_state` и сторож `watch_pause`. Читать здесь
        `state.pause` выбранного проекта нельзя — у соседних проектов это состояние
        создаётся на первом обращении и пусто всегда, и вкладка чужого проекта показывала
        «остановлены не все планы: нет данных» при живой паузе (25.11.2026).

        Снимок за движком не ходит: `gate.py --plans` — это процесс на проект, а панель
        держит бюджет запусков (тесты `snapshot_cache_*` считают их штуками). В рабочей
        панели состояние считает `serve` до старта сервера и дальше сторож каждые
        `PAUSE_WATCH` секунд; здесь остаётся дешёвая выжимка из маркера, чтобы кнопка
        не врала о самом жесте («пауза запрошена»), пока расчёта ещё нет. Признак
        `pending: True` говорит экрану, что это ещё не расчёт, а ожидание.
        """
        owner = getattr(getattr(self, "server", None), "state", None) or state
        with owner.pause_lock:
            info = dict(owner.pause) if owner.pause else {}
            working = bool(owner.pause_pending)
        if info:
            info["working"] = working
            return info
        marker = proj.read_pause()
        return {"active": bool(marker.get("active")), "all_stopped": False,
                "all_paused": False, "projects": [], "running": [], "unstopped": [],
                "requested_at": float(marker.get("requested_at") or 0.0),
                "requested_at_text": str(marker.get("requested_at_text") or ""),
                "completed_at": float(marker.get("completed_at") or 0.0),
                "notified": bool(marker.get("notified_at")),
                "reason": str(marker.get("reason") or ""),
                "working": working, "pending": True,
                "error": str(marker.get("error") or "")}

    def _autostart_view(self) -> dict:
        """Автозагрузка панели: статус спрашивается у системы один раз на сессию.

        `schtasks` — это процесс, а снимок собирается на каждое движение, поэтому
        каждый кадр его спрашивать нельзя. Переключение чекбокса статус обновляет
        (`act_autostart`).
        """
        info = self.state.autostart
        if info:
            return dict(info)
        try:
            info = autostart.status(self._base_project)
        except Exception as exc:                            # noqa: BLE001
            info = {"platform": "", "supported": False, "enabled": False, "mechanism": "",
                    "path": "", "detail": "", "error": f"{type(exc).__name__}: {exc}"}
        self.state.autostart = info
        return dict(info)

    @staticmethod
    def _line_limit(query: dict[str, str], default: int = snap.STEP_LINES) -> int:
        """Сколько строк блока отдавать: параметр `lines`, иначе умолчание, с потолком."""
        try:
            value = int(str(query.get("lines") or default))
        except (TypeError, ValueError):
            value = default
        return max(1, min(value, 5000))

    def _snapshot_with_version(self, plan: str | None, state: State | None = None,
                              ttl: float | None = SNAPSHOT_MAX_AGE) -> bytes:
        """Снимок + версия UI: панель показывает, что именно ей отдал сервер.

        *ttl* — срок жизни кэша для запроса. `None` — ждать свежий ответ; поток событий так
        больше не делает: он идёт с `ttl=SNAPSHOT_MAX_AGE`, а изменение источников кэш снимает
        отпечатком (план 25 S2). `version` и `ui_sha` кладёт `_snapshot_body` до единственной
        сериализации (план 25 S4, Д4): разбор и повторная сборка тела здесь не нужны.
        """
        return self._snapshot_body(plan, state, ttl=ttl)

    def _snapshot_body(self, plan: str | None, state: State | None = None,
                       ttl: float | None = SNAPSHOT_MAX_AGE) -> bytes:
        """Тело ответа `/api/snapshot`: снимок + журнал сервера + режим планировщика + ok.

        Проект реестра без `.pipeline` получает 200 и пустую форму с объяснением (D9):
        ошибка на этом экране означала бы, что сводка по соседям недоступна.
        """
        state = state or self.state
        if state.preview or _installed(state.project):
            data = snap.snapshot(state.project, plan, preview=state.preview,
                                 board=state.board, max_age=ttl)
        else:
            data = _missing_snapshot(state)
        # Короткая форма проверок для бейджа: прогон запускает вкладка «Проверки», здесь
        # только то, что уже посчитано (или None, пока проверки не было). overview
        # копируется, иначе правка ушла бы в кэш снимка.
        data["overview"] = dict(data.get("overview") or {})
        data["overview"]["checks"] = checks_summary(state)
        # Занятость профилей — в строки ролей (19-S6): счётчики берутся у ёмкости борды,
        # страница их не досчитывает, а кэш снимка не мутируется (строки копируются).
        _roles_with_capacity(data, state)
        data["log"] = state.tail()
        data["plan_mode"] = plan_mode.read_mode(state.project)
        data["installed"] = _installed(state.project)
        # Глобальная пауза и автозагрузка (0.25.0): оба состояния считаются не в снимке,
        # а сторожем паузы и переключателем настроек — снимок их только отдаёт.
        data["pause"] = self._pause_view(state)
        data["autostart"] = self._autostart_view()
        # Обновление плагина: то, что уже посчитал фоновый поток сервера (без сети в
        # самом снимке). Пусто — проверка ещё не закончилась или панель не запускала её.
        with state.update_lock:
            if state.update_info:
                data["update"] = dict(state.update_info)
        data["project_id"] = state.id
        # Фоновые задания проекта (план 25 S3, C5): список присваивается в копию ответа
        # `snap.snapshot`, кэш снимка не мутируется; смена реестра меняет ETag.
        data["jobs"] = jobs_view(state)
        # События внимания (S10): считаются по уже собранному снимку — движок здесь
        # не запускается второй раз (D6), а отметки доставки в тело не попадают (D5).
        data["notify"] = notify_feed(state, plan, data=data)
        # «Требует внимания» по всем проектам реестра (план 26 S4, Д7): сбой внимания
        # снимок не роняет — блок остаётся с `available: false` и заметкой.
        try:
            data["attention"] = attention_block([
                {"id": row["id"], "name": row["name"], "root": str(row["root"])}
                for row in self.registry])
        except Exception as exc:                                # noqa: BLE001
            data["attention"] = {"available": False, "items": [], "total": 0,
                                 "note": f"нет данных: {type(exc).__name__}: {exc}"}
        data["ok"] = True
        data["version"] = plugin_version()
        data["ui_sha"] = ui_sha()
        data["contract"] = dict(state.contract)
        return _json_bytes(data)

    def _event_frame(self, body: bytes) -> None:
        """Один кадр SSE: имя события `snapshot` и JSON в строке `data:`."""
        self.wfile.write(b"event: snapshot\ndata: " + body + b"\n\n")
        self.wfile.flush()

    def _deliver_frame(self, state: State, body: bytes) -> None:
        """Зеркало кадра в Telegram: первый кадр потока только помечает (D7).

        Помечаются сами события кадра, а не один признак «кадр прошёл»: иначе следующий
        кадр считал историю проекта новой и выкладывал её в Telegram по одному сообщению
        в `NOTIFY_GAP` секунд (26.11.2026: открытие проекта в панели дало полсотни
        сообщений о шагах, закрытых неделю назад). Ошибка доставки живёт в журнале
        сервера и поток не рвёт.
        """
        try:
            data = json.loads(body.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            state.notify_primed = True
            return
        feed = data.get("notify") or {}
        if not state.notify_primed:
            state.notify_primed = True
            notify_mark(state, feed)
            return
        try:
            notify_deliver(state, feed)
        except Exception as exc:                                # noqa: BLE001
            state.note(f"уведомления: {type(exc).__name__}: {exc}")

    def _frame_snapshot(self, plan: str | None, state: State,
                        observed: tuple) -> bytes | None:
        """Тело кадра на наблюдённом отпечатке или None, если запись ещё не готова.

        `snap.snapshot(max_age=SNAPSHOT_MAX_AGE)` при чужой сборке по ключу отдаёт прошлую
        запись кэша (stale-while-revalidate): для кадра это потеря изменения — отпечаток
        уже сдвинут, а данные старые, и следующего повода слать кадр не остаётся. Здесь
        кадром идёт только запись кэша с отпечатком наблюдённого состояния (`observed`);
        пока идёт чужая сборка или запись кэша на другом отпечатке, возвращаем None —
        вызывающий не сдвигает `stamp` и повторяет на следующем витке (план 25 S2, F1).
        """
        if not state.preview and not _installed(state.project):
            # Снимок не участвует (проект без `.pipeline`): кэша по ключу нет.
            return self._snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)
        key = (str(Path(state.project).resolve()), str(plan or ""), bool(state.preview),
               str(state.board or ""))
        lock = getattr(snap, "_CACHE_LOCK", None)
        cache = getattr(snap, "_CACHE", None)
        inflight = getattr(snap, "_INFLIGHT", None)
        if lock is None or cache is None:
            return self._snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)
        with lock:
            if inflight is not None and key in inflight:
                return None             # чужая сборка идёт: повторим на следующем витке
        body = self._snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)
        with lock:
            entry = cache.get(key)
        if entry is None or entry[1] != observed:
            return None                 # запись кэша не на наблюдённом отпечатке
        return body

    def _events(self, plan: str | None, state: State | None = None) -> None:
        """Поток событий: первый кадр сразу, дальше — по изменению отпечатка.

        Живёт не дольше EVENTS_MAX_SECONDS и закрывается: переподключение — забота
        EventSource. Любая сетевая ошибка (вкладку закрыли) — норма, а не сбой сервера.
        """
        state = state or self.state
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        metrics = getattr(state, "metrics", None)
        if metrics is not None:
            metrics.sse_open()
        watcher = getattr(self.server, "fingerprints", None)
        if watcher is None:
            watcher = _FingerprintWatcher(getattr(self.server, "closing", None))
            setattr(self.server, "fingerprints", watcher)
        key = (state.project, plan or "", bool(state.preview), state.board or "")
        subscribed = False
        try:
            # Первый отпечаток ключа даёт подписка (Д3): изменение между подпиской и первым
            # кадром не теряется, а в простое отпечаток считает только поток watcher-а.
            stamp = watcher.subscribe(key)
            subscribed = True
            started = time.monotonic()
            last_ping = last_build = started
            closing = getattr(self.server, "closing", None)
            # Оба кадра — из кэша снимка с `SNAPSHOT_MAX_AGE`: reconnect в пределах срока не
            # пересобирает снимок и не запускает движок, а изменение источников кэш снимает
            # отпечатком (план 25 S2, C1). Прошлая запись кэша кадром не идёт: пока запись
            # не на наблюдённом отпечатке, ждём и повторяем, не сдвигая `stamp`.
            body = None
            while time.monotonic() - started < EVENTS_MAX_SECONDS:
                if closing is not None and closing.is_set():
                    return
                body = self._frame_snapshot(plan, state, stamp)
                if body is not None:
                    break
                fresh = watcher.wait(key, EVENTS_POLL)
                if fresh is None:
                    return
                stamp = fresh
            if body is None:
                return
            self._event_frame(body)
            self._deliver_frame(state, body)
            last_ping = last_build = time.monotonic()
            # Подпись реестра заданий после первого кадра (план 25 S3, Д10): дальше
            # кадр задания уходит, когда подпись разошлась с этой.
            jobs_sig = jobs_signature(state)
            while time.monotonic() - started < EVENTS_MAX_SECONDS:
                # Закрытый сервер не держит поток: `close_server` ставит флаг и останавливает
                # watcher, `wait` возвращает None, и поток выходит сразу (F03 прогонов 14-S2).
                current = watcher.wait(key, EVENTS_POLL)
                if current is None:
                    break
                if closing is not None and closing.is_set():
                    break
                now = time.monotonic()
                if current != stamp and now - last_build >= EVENTS_MIN_BUILD:
                    # Пересборка — не чаще EVENTS_MIN_BUILD. Тело берём только на наблюдённом
                    # отпечатке и `stamp` сдвигаем после него: прошлая запись кэша (чужая
                    # сборка) иначе «съедала» изменение — новый отпечаток совпадал со stamp,
                    # а данные оставались старыми до следующей смены источников.
                    last_build = now
                    body = self._frame_snapshot(plan, state, current)
                    if body is not None:
                        stamp = current
                        self._event_frame(body)
                        self._deliver_frame(state, body)
                        jobs_sig = jobs_signature(state)
                        last_ping = now
                    # body is None — чужая сборка или отпечаток уже сменился: stamp не
                    # сдвигаем, кадр уйдёт на следующем витке, когда запись кэша дозреет.
                elif current == stamp and jobs_signature(state) != jobs_sig:
                    # Кадр задания (план 25 S3, Д10): источники не менялись, но реестр
                    # заданий сдвинулся. Тело — только через `_frame_snapshot`, без
                    # `_deliver_frame` (ход задания в Telegram не зеркалится). `None` —
                    # jobs_sig и last_ping не сдвигаем, повтор на следующем витке.
                    body = self._frame_snapshot(plan, state, stamp)
                    if body is not None:
                        jobs_sig = jobs_signature(state)
                        self._event_frame(body)
                        last_ping = now
                # Пинг — отдельным условием, не `elif`: отложенная пересборка его не глушит.
                if now - last_ping >= EVENTS_PING_SECONDS:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last_ping = now
        except (BrokenPipeError, ConnectionResetError, OSError):
            return
        except Exception:                                       # noqa: BLE001
            # pytest.ini считает необработанное исключение в потоке ошибкой теста: ошибку
            # сборки тоже глушим — поток просто закрывается, клиент переподключится.
            return
        finally:
            if subscribed:
                watcher.unsubscribe(key)
            if metrics is not None:
                metrics.sse_close()
            self.close_connection = True

    # ── GET ──
    def do_GET(self) -> None:                                   # noqa: N802 - stdlib API
        if not self._guard_request("GET"):
            return
        self._measure("GET", self._dispatch_get)

    def _measure(self, method: str, run) -> None:
        """Замерить запрос и записать метрику маршрута; `/api/events` не меряется (C4).

        Время меряется `perf_counter()` дважды и округляется в целые миллисекунды один раз:
        этой же величиной пишутся метрика, строка журнала и `last_ms`. Запись идёт после
        ответа (`finally`), поэтому сам `GET /api/metrics` попадает в `routes` со следующего
        вызова. Исключение не перехватывается: коды, тело и заголовки не меняются. Поток
        событий не меряется и обёрткой не ждётся — он идёт своим путём.
        """
        path = self.path.split("?")[0]
        if path == "/api/events":
            run()
            return
        self._request_state = self.state
        # Часы фиксируются один раз на запрос: если клиент получит ответ и подменит
        # модульный `perf_counter` до `finally` (тест витрины), пара чтений всё равно
        # идёт по одним часам, а замер остаётся в `finally` после ответа.
        clock = perf_counter
        started = clock()
        try:
            run()
        finally:
            ms = int(round((clock() - started) * 1000))
            state = getattr(self, "_request_state", None) or self.state
            metrics = getattr(state, "metrics", None) or getattr(self.state, "metrics", None)
            if metrics is not None and metrics.record(f"{method} {path}", ms):
                state.note(f"медленный запрос: {method} {path} {ms} мс")

    def _dispatch_get(self) -> None:
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            try:
                body = UI_FILE.read_bytes()
            except OSError:
                body = "<h1>ui/index.html не найден</h1>".encode("utf-8")
            # ETag/304 по несжатому телу (Д11): одинаков для gzip и identity.
            tag = _etag(body)
            if _if_none_match(self.headers.get("If-None-Match")) == tag.strip('"'):
                self._send(304, b"", "text/html; charset=utf-8", extra={"ETag": tag},
                           cache_control="no-cache")
                return
            self._send(200, body, "text/html; charset=utf-8", extra={"ETag": tag},
                       cache_control="no-cache")
            return
        if path == "/api/snapshot":
            state = self._choose_project(self._query().get("project"))
            if state is None:
                return
            try:
                body = self._snapshot_with_version(self._plan_param(), state)
            except Exception as exc:                            # noqa: BLE001
                self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                return
            tag = _etag(body)
            # no-cache вместо no-store: иначе браузер не перепроверяет и ETag мёртв.
            if _if_none_match(self.headers.get("If-None-Match")) == tag.strip('"'):
                self._send(304, b"", extra={"ETag": tag}, cache_control="no-cache")
                return
            self._send(200, body, extra={"ETag": tag}, cache_control="no-cache")
            return
        if path == "/api/events":
            state = self._choose_project(self._query().get("project"))
            if state is None:
                return
            self._events(self._plan_param(), state)
            return
        if path == "/api/dispatcher":
            self._get_dispatcher()
            return
        if path == "/api/notify":
            self._get_notify()
            return
        if path == "/api/projects":
            self._get_projects()
            return
        if path == "/api/step":
            self._get_step()
            return
        if path == "/api/file":
            self._get_file()
            return
        if path == "/api/checks":
            self._get_checks()
            return
        if path == "/api/setup":
            self._get_setup()
            return
        if path == "/api/config":
            self._get_config()
            return
        if path == "/api/novice":
            self._get_novice()
            return
        if path == "/api/metrics":
            self._get_metrics()
            return
        if path == "/api/health":
            self._json(200, {"ok": True, "root": str(self.state.project),
                                   "version": plugin_version(), "ui_sha": ui_sha()})
            return
        self._json(404, {"ok": False, "error": "нет такого маршрута"})

    # ── витрина работы панели (план 27 S1) ──
    def _jobs_counts(self) -> tuple[int, int]:
        """Очередь заданий для витрины: реестра заданий 25-S3 в дереве нет — 0/0 (Д5).

        Поля обязательны в ответе всегда. Если реестр (`State.jobs`/`start_job`) появится
        в дереве, считаем по нему: `running` — активные, все записи — всего.
        """
        active = total = 0
        seen: list[State] = [self.state]
        with self.states_lock:
            others = list(self.states.values())
        for state in others:
            if state is not self.state:
                seen.append(state)
        for state in seen:
            registry = getattr(state, "jobs", None)
            if not registry:
                continue
            entries = registry.values() if isinstance(registry, dict) else registry
            for job in entries:
                total += 1
                status = job.get("status") if isinstance(job, dict) else getattr(job, "status", "")
                if str(status or "") == "running":
                    active += 1
        return active, total

    def _get_metrics(self) -> None:
        """Витрина работы панели: латентность маршрутов, кэши, движок, SSE, задания.

        Guard — общий `_guard_request` (план 25 S5): только петля и три разрешённые формы
        `Host`; при чужом `Host` счётчики в тело не утекают (Д4).
        """
        active, total = self._jobs_counts()
        self._json(200, self.state.metrics.payload(jobs_active=active, jobs_total=total))

    # ── экран «Шаг» и файлы проекта (план 3 S3) ──
    def _get_step(self) -> None:
        """Экран шага: контракт, постановка, отчёт ревью, коммит и карточки шага."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        query = self._query()
        state = self._choose_project(query.get("project"))
        if state is None:
            return
        plan_id = str(query.get("plan") or "").strip()
        step_id = str(query.get("id") or query.get("step") or "").strip()
        if not plan_id or not step_id:
            self._json(400, {"ok": False, "error": "нужны параметры plan и id (например, ?plan=3&id=S3)"})
            return
        # Кэш экрана шага по отпечатку источников (план 25 S4, Д1): попадание отдаётся
        # из памяти, повтор без изменений — 304; 400/404 не кэшируются.
        limit = self._line_limit(query)
        board = state.board or ""
        finger = snap.step_fingerprint(state.project, plan_id, step_id, board=state.board)
        prefix = (state.id, plan_id, step_id, limit, board)
        key = (*prefix, finger)
        cached = state.step_cache.get(key)
        if cached is not None:
            state.metrics.cache("step", hit=True)
            body, etag = cached
        else:
            state.metrics.cache("step", hit=False)
            try:
                data = snap.step_detail(state.project, plan_id, step_id,
                                        limit=limit, board=state.board)
            except ValueError as exc:
                self._json(400, {"ok": False, "error": str(exc)})
                return
            except Exception as exc:                            # noqa: BLE001
                self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
                return
            if not (data.get("contract") or {}).get("found"):
                self._json(404, {"ok": False,
                                 "error": (data.get("contract") or {}).get("error")
                                 or f"шаг {step_id} не найден в плане {plan_id}"})
                return
            # Реестр находок шага (план 26 S4, Д4): собирается поверх ответа снимка, без правки
            # `snapshot.py`; ошибка чтения реестра шаг не роняет. Входит в тело и в ETag.
            try:
                cfg_view = proj.read_config(Path(state.project))
                data["step_findings"] = _step_findings_view(Path(state.project), cfg_view,
                                                            plan_id, step_id)
            except Exception:                                   # noqa: BLE001
                data["step_findings"] = {
                    "exists": False, "path": "", "rows": [], "open": 0, "blocking": 0,
                    "closed": 0, "shown": 0, "total": 0, "note": "реестр находок шага не прочитан"}
            body = _json_bytes(data)
            etag = _etag(body)
            # На один экран и лимит держим одну запись: старые отпечатки убираются.
            for old in [item for item in state.step_cache if item[:5] == prefix]:
                state.step_cache.pop(old, None)
            state.step_cache[key] = (body, etag)
        if _if_none_match(self.headers.get("If-None-Match")) == etag.strip('"'):
            self._send(304, b"", extra={"ETag": etag}, cache_control="no-cache")
            return
        self._send(200, body, extra={"ETag": etag}, cache_control="no-cache")

    def _get_file(self) -> None:
        """Текст файла проекта: только внутри корня, обрезка с явной пометкой."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        query = self._query()
        state = self._choose_project(query.get("project"))
        if state is None:
            return
        rel = str(query.get("path") or "")
        try:
            data = snap.read_text_safe(state.project, rel, limit=self._line_limit(query))
        except snap.UnsafePath as exc:
            code = 404 if str(exc).startswith("файла нет") else 400
            self._json(code, {"ok": False, "error": str(exc)})
            return
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, {"ok": True, **data})

    # ── наставник (план 21, S6) ──
    def _get_novice(self) -> None:
        """Наставник: шаг, четыре строки, прогон, журнал авто-приёмов и отмена.

        Только чтение: действий маршрут не выполняет, отмена — отдельный жест
        `novice_undo` в `POST /api/action` (Д8). Пустое состояние отвечает 200 и причиной:
        отсутствие брифа или открытого шага — не сбой панели (§6.3).
        """
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        query = self._query()
        state = self._choose_project(query.get("project"))
        if state is None:
            return
        try:
            data = novice_view(state, query.get("plan"))
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, data)

    # ── проверки (план 3 S5) ──
    def _get_checks(self) -> None:
        """Проверки: doctor и линтер планов. Действий не выполняют, файлов не пишут.

        `?refresh=1` — перепроверить; без него отдаётся последний результат или пустой
        вид «не проверяли» (`checked_at: ""`).
        """
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        query = self._query()
        state = self._choose_project(query.get("project"))
        if state is None:
            return
        plan = str(query.get("plan") or "").strip()
        refresh = str(query.get("refresh") or "") not in ("", "0", "false", "no")
        try:
            data = checks(state, plan, refresh=refresh)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._json(200, data)

    # ── мастер установки (план 3 S4) ──
    def _get_setup(self) -> None:
        """Состояние мастера: шаги, следующий и значения формы без секретов (D6)."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        state = self._choose_project(self._query().get("project"))
        if state is None:
            return
        try:
            data = setup_flow.setup_status(state.project)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        preview = bool(getattr(state, "preview", False))
        self._json(200, {"ok": True, "preview": preview, "enabled": not preview,
                         "project": str(state.project),
                         "steps": data["steps"], "next": data["next"],
                         "values": data["values"]})

    # ── конфигурация проекта (план 3 S7) ──
    def _get_config(self) -> None:
        """Конфигурация проекта для формы: файл, ошибки разбора и резервная копия (§6.5).

        Только чтение и только по уже выбранному проекту (D9): панель берёт отсюда
        значения формы, поэтому адресуется запросом проекта реестра, а не проектом
        сервера. Битый файл отдаётся как `config: {}` с объяснением в `errors`, а не
        как 500 — форма обязана нарисоваться и сказать, почему правка не пройдёт (D7).
        """
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        state = self._choose_project(self._query().get("project"))
        if state is None:
            return
        root = Path(state.project)
        path = root / proj.MARKER
        cfg, raw, problem = _read_config_file(path)
        self._json(200, {"ok": True,
                         "project": {"id": state.id, "name": state.name},
                         "preview": bool(state.preview),
                         "path": str(path),
                         "sha256": _config_sha(raw),
                         "config": cfg if cfg is not None else {},
                         "errors": _view_errors(problem),
                         "backup": _backup_info(root)})

    def _drain_body(self) -> None:
        """Дочитать тело POST перед отказом: иначе клиент видит RST вместо ответа."""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            return
        if 0 < length <= 200_000:
            try:
                self.rfile.read(length)
            except OSError:
                pass

    def _post_setup(self) -> None:
        """Один шаг мастера. Токен из формы уходит в `.env` и обратно не возвращается."""
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: мастер установки недоступен"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        step = str(payload.get("step") or "").strip()
        if step not in setup_flow.SETUP_STEPS:
            allowed = ", ".join(setup_flow.SETUP_STEPS)
            self._json(400, {"ok": False, "step": step,
                             "error": f"неизвестный шаг: {step or '—'}; "
                                      f"допустимые: {allowed}"})
            return
        raw_values = payload.get("values")
        values = raw_values if isinstance(raw_values, dict) else {}
        # Редакция тем же значением, которое исполнит шаг: `run_setup_step` срезает
        # значения формы (`.strip()`), поэтому токен с хвостовым переводом строки
        # иначе не совпадает с текстом ошибки и уходит в ответ и в `state.log`.
        token = str(values.get("token") or "").strip()
        stamp = {"id": state.id, "name": state.name}
        # Тяжёлые шаги мастера при `"async": true` идут фоновым заданием (C3, Д11);
        # поиск `detect` остаётся синхронным, даже если клиент прислал флаг.
        detect = bool(str(values.get("detect") or "").strip())
        if payload.get("async") is True and not detect:
            title = setup_flow.SETUP_TITLES.get(step, step)
            action_name = f"setup:{step}"
            job_values = dict(values)

            def run_job(job: dict, _step=step, _values=job_values, _token=token,
                        _title=title) -> dict:
                _job_progress(state, job, f"мастер: {_title}")
                _code, body = self._run_setup_step(state, _step, _values, _token)
                ok = bool(body.get("ok"))
                error = str(body.get("error") or "")
                return {"ok": ok, "error": error, "log": body.get("log") or [],
                        "message": body.get("message")
                        or ("готово" if ok else (error or _step))}

            started = start_job(state, action_name, f"Установка: {title}", run_job)
            if started.get("busy"):
                self._json(409, {"ok": False, "error": started.get("error") or "",
                                 "job_id": started.get("job_id") or "",
                                 "action": action_name, "step": step, "project": stamp})
                return
            self._json(202, {"ok": True, "started": True, "job_id": started["id"],
                             "action": action_name, "step": step, "project": stamp})
            return
        code, body = self._run_setup_step(state, step, values, token)
        self._json(code, body)

    def _run_setup_step(self, state: State, step: str, values: dict,
                        token: str) -> tuple[int, dict]:
        """Один шаг мастера: синхронный путь и фоновое задание зовут его же (Д11)."""
        try:
            result = setup_flow.run_setup_step(state.project, step, values)
        except Exception as exc:                                # noqa: BLE001
            return 500, {"ok": False, "step": step,
                         "error": _redact(f"{type(exc).__name__}: {exc}", token)}
        # Секрет вычищается из всего, что уходит наружу: и в ответ, и в лог панели.
        log = [_redact(str(line), token) for line in result.get("log") or []]
        error = _redact(str(result.get("error") or ""), token)
        state.note(_redact(f"мастер: шаг {step}\n" + "\n".join(log), token))
        if result.get("ok"):
            snap.clear_cache()      # шаг пишет на диск: прежний снимок больше не верен
            self.state.projects_cache = None   # и сводка реестра — тоже
            panel_pause.clear_cache()          # строки планов тоже устарели (план 6 S2)
        body = {"ok": bool(result.get("ok")), "step": step,
                "already": bool(result.get("already")), "next": result.get("next"),
                "log": log}
        # D7: результат detect (chat и owner) — не секрет, страница подставит его в поля.
        if result.get("found"):
            body["found"] = result["found"]
        if error:
            body["error"] = error
        return (200 if body["ok"] else 400), body

    # ── реестр проектов: подключение и отключение (план 3 S8) ──
    def _post_projects(self) -> None:
        """Подключить проект из панели: проверка каталога и конвейера, запись реестра (D2).

        Проверки идут от дешёвых к дорогим и каждая объясняет отказ текстом: 400 —
        кривой ввод или проект без конвейера, 409 — путь уже в реестре, 403 — чтение.
        """
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: добавление проектов недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        raw_path = str(payload.get("path") or "").strip()
        if not raw_path:
            self._json(400, {"ok": False, "error": "нужен параметр path — путь к каталогу проекта"})
            return
        try:
            root = Path(raw_path).expanduser().resolve()
        except OSError as exc:
            self._json(400, {"ok": False, "error": f"путь не разбирается: {exc}"})
            return
        if not root.is_dir():
            self._json(400, {"ok": False, "error": f"каталог не найден: {root}"})
            return
        missing = [name for name, present in ((".pipeline/gate.py", _installed(root)),
                                              (proj.MARKER,
                                               (root / proj.MARKER).is_file())) if not present]
        if missing:
            self._json(400, {"ok": False,
                             "error": f"проект без конвейера: {root} — нет {', '.join(missing)}"})
            return
        try:
            entries = proj.raw_projects()
        except ValueError:
            self._json(400, {"ok": False,
                             "error": "файл реестра не разбирается — поправь его вручную"})
            return
        # Дубль ищем и по памяти сервера (проект по умолчанию, разовые пути), и по файлу.
        seen_roots = [Path(row["root"]) for row in self.registry]
        for item in entries:
            raw_root = item.get("root") or item.get("path")
            if raw_root and str(raw_root).strip():
                seen_roots.append(Path(str(raw_root)).expanduser().resolve())
        if any(candidate == root for candidate in seen_roots):
            self._json(409, {"ok": False, "error": f"проект уже в реестре: {root}"})
            return
        name = str(payload.get("name") or "").strip() or _display_name(root)
        try:
            created = proj.add_project(root, name)
        except ValueError:
            self._json(400, {"ok": False,
                             "error": "файл реестра не разбирается — поправь его вручную"})
            return
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        self._reload_registry()
        self._json(200, {"ok": True, "project": {"id": created["id"], "name": created["name"],
                                                 "root": created["root"]}})

    def do_DELETE(self) -> None:                                # noqa: N802 - stdlib API
        """Отключить проект от панели: запись реестра убирается, каталог не трогается (D3)."""
        if not self._local_only():
            self._json(403, {"ok": False, "error": "только localhost"})
            return
        if self.path.split("?")[0] != "/api/projects":
            self._json(404, {"ok": False, "error": "нет такого маршрута"})
            return
        if getattr(self.state, "preview", False):
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: отключение проектов недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        project_id = str(self._query().get("id") or "").strip()
        if not project_id:
            self._json(400, {"ok": False, "error": "нет параметра id"})
            return
        try:
            removed = proj.remove_project(project_id)
        except ValueError:
            self._json(400, {"ok": False,
                             "error": "файл реестра не разбирается — поправь его вручную"})
            return
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        if not removed:
            # Проект сервера и разовый путь из командной строки в файле не живут.
            self._json(400, {"ok": False,
                             "error": f"нет записи в {proj.projects_file().name} с id: {project_id}"})
            return
        self._reload_registry()
        self._json(200, {"ok": True, "removed": project_id})

    # ── POST ──
    def do_POST(self) -> None:                                  # noqa: N802 - stdlib API
        if not self._guard_request("POST"):
            return
        self._measure("POST", self._dispatch_post)

    def _dispatch_post(self) -> None:
        path = self.path.split("?")[0]
        if path == "/api/plan-mode":
            self._post_plan_mode()
            return
        if path == "/api/plan/accept":
            self._post_plan_accept()
            return
        if path == "/api/plan/start":
            self._post_plan_command("start")
            return
        if path == "/api/plan/stop":
            self._post_plan_command("stop")
            return
        if path == "/api/plan/delete":
            self._post_plan_command("delete")
            return
        if path == "/api/plan/add":
            self._post_plan_add()
            return
        if path == "/api/setup":
            self._post_setup()
            return
        if path == "/api/notify":
            self._post_notify()
            return
        if path == "/api/notify/test":
            self._post_notify_test()
            return
        if path == "/api/rollout/plugin":
            self._post_rollout_plugin()
            return
        if path == "/api/rollout/engine":
            self._post_rollout_engine()
            return
        if path == "/api/projects":
            self._post_projects()
            return
        if path != "/api/action":
            self._drain_body()
            self._json(404, {"ok": False, "error": "нет такого маршрута"})
            return
        if not self._guard_post():
            return
        payload = self._read_json_body()
        if payload is None:
            return
        # Отказ предпросмотра не зависит от проекта (D10): сначала «только чтение»,
        # потом выбор проекта и проверка установки. Закрытие находки пишет на диск,
        # поэтому в предпросмотре — 403 (план 26 S4, Д5); прочие действия — прежний 400.
        if getattr(self.state, "preview", False):
            preview_action = str(payload.get("action") or "").strip()
            if preview_action == "close_finding":
                self._json(403, {"ok": False, "error": "предпросмотр только читает: "
                                                       "закрытие находки недоступно"})
                return
            self._json(400, {"ok": False, "error": "режим предпросмотра: действия выключены — "
                                                   "поставь конвейер (hermes pipeline setup)"})
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        if self._contract_refusal(state):
            return
        action = str(payload.get("action") or "").strip()
        handler = ACTIONS.get(action)
        if handler is None:
            self._json(400, {"ok": False, "error": f"неизвестное действие: {action}"})
            return
        stamp = {"id": state.id, "name": state.name}
        # Жест на всю панель (пауза, автозагрузка): обработчику нужен весь реестр, а не
        # один проект, и `.pipeline` в проекте сервера для него не обязателен — иначе
        # панель отказывала бы в автозагрузке там, где конвейер ещё не поставлен.
        if action in PANEL_WIDE_ACTIONS:
            payload["_registry"] = [{"id": row["id"], "name": row["name"],
                                     "root": str(row["root"])} for row in self.registry]
        # Обновление плагина не зависит от проекта: плагин один на профиль, и обновлять
        # его надо даже там, где конвейер в этот проект ещё не поставлен.
        if action not in PANEL_WIDE_ACTIONS and action != "update" and not _installed(state.project):
            self._json(400, {"ok": False, "project": stamp,
                             "error": f"конвейер не установлен в проект {state.project}: "
                                      f"нет .pipeline/gate.py"})
            return
        # Фоновое задание (план 25 S3, C2): долгие действия при `"async": true` отвечают
        # 202 с `job_id` до вызова движка; синхронный путь без флага остаётся прежним.
        if payload.get("async") is True and action in JOB_ACTIONS:
            plan = str(payload.get("plan") or "").strip()
            if action == "tick" and plan:
                refusal = snap.tick_refusal(state.project, plan)
                if refusal:
                    self._json(400, {"ok": False, "action": action, "project": stamp,
                                     "error": refusal})
                    return
            label = _job_label(action, payload)
            progress_text = _job_progress_text(action, payload)

            def run_job(job: dict, _action=action, _handler=handler, _payload=payload,
                        _state=state) -> dict:
                _job_progress(_state, job, progress_text)
                if _action == "tick":
                    return _handler(_state, _payload,
                                    progress=lambda text: _job_progress(_state, job, text))
                return _handler(_state, _payload)

            started = start_job(state, action, label, run_job)
            if started.get("busy"):
                self._json(409, {"ok": False, "error": started.get("error") or "",
                                 "job_id": started.get("job_id") or "",
                                 "action": action, "project": stamp})
                return
            self._json(202, {"ok": True, "started": True, "job_id": started["id"],
                             "action": action, "project": stamp})
            return
        try:
            result = handler(state, payload)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "project": stamp,
                             "error": f"{type(exc).__name__}: {exc}"})
            return
        result.setdefault("action", action)
        # Действие подписано проектом: иначе по ответу не видно, кого оно коснулось (D7).
        result["project"] = stamp
        # Действие могло записать на диск: кэш снимка сбрасываем, чтобы ответ и следующий
        # запрос не отдавали состояние «до».
        snap.clear_cache()
        self.state.projects_cache = None      # сводка живёт на состоянии сервера (D8)
        panel_pause.clear_cache()             # строки планов тоже устарели (план 6 S2)
        # Экран шага не отдаёт состояние «до» действия (план 27 S1): TTL-кэш шага
        # сбрасывается тем же жестом, что и кэш снимка.
        self.state.step_cache.clear()
        with self.states_lock:
            others = list(self.states.values())
        for other in others:
            other.step_cache.clear()
        # 409 — занятость фоновой работы или подтверждение owner-ключа (план 26 S4, Д1):
        # это не кривой ввод, а решение владельца «покажите дифф и подтвердите».
        code = 200 if result.get("ok") else (
            409 if result.get("busy") or result.get("confirm_required") else 400)
        self._json(code, result)

    def _post_rollout_plugin(self) -> None:
        """Обновить плагин до последнего GitHub-релиза одним жестом владельца.

        Маршрут не входит в `ACTIONS`: плагин один на профиль, поэтому проект из тела не
        выбирается (поле `project`, если пришло, игнорируется). Установка — существующая
        `update.install` через `rollout.update_plugin`: своей загрузки и распаковки здесь
        нет. Итог (версия до/после, ошибка) пишет `rollout` в реестр профиля и возвращает
        тем же ответом. Второй жест во время работы — 409 по полю `busy` (занятость — не
        ошибка ввода), в предпросмотре — 403 и до метки панели, и до чтения тела.
        """
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: обновление плагина "
                                      "недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        tag = str(payload.get("tag") or "")
        try:
            result = rollout.update_plugin(tag=tag)
        except ValueError as exc:
            # Битый реестр: писатель обязан отказать, а не затереть чужие записи (D3).
            self._json(400, {"ok": False,
                             "error": f"реестр проектов не разбирается: {exc}"})
            return
        except (OSError, TypeError) as exc:
            # Отказ записи реестра и не-словарь в `rollout` — не ответ установки (D3).
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        if result.get("ok"):
            _remember_install(self.state, result)
            snap.clear_cache()          # итог попал в реестр: сводка устарела
            self.state.projects_cache = None
        self._json(200 if result.get("ok") else (409 if result.get("busy") else 400), result)

    def _post_rollout_engine(self) -> None:
        """Раздать движок по всем проектам реестра, дожидаясь окна между шагами.

        Маршрут не входит в `ACTIONS` и проекта из тела не выбирает: раскатка — жест по
        всему реестру, а не по одному проекту. Ответ 200 значит «пошло», а не «готово»:
        ожидание окна идёт в фоне `rollout.start_engine`, итог по каждому проекту —
        в реестре профиля (`rollout.engine`). Второй жест во время работы — 409 по полю
        `busy` (занятость — не ошибка ввода), в предпросмотре — 403 и до метки панели,
        и до чтения тела (D11).
        """
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: раскатка движка "
                                      "недоступна"})
            return
        if not self._guard_post(panel_header=True):
            return
        self._drain_body()
        try:
            result = rollout.start_engine(proj.read_projects())
        except ValueError as exc:
            # Битый реестр: писатель обязан отказать, а не затереть чужие записи (D3).
            self._json(400, {"ok": False,
                             "error": f"реестр проектов не разбирается: {exc}"})
            return
        except (OSError, TypeError) as exc:
            # Отказ записи реестра и не-словарь в `rollout` — не ответ раскатки (D3).
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        if result.get("running"):
            # Строки проектов уже в реестре: сводка и планы панели устарели.
            snap.clear_cache()
            self.state.projects_cache = None
            panel_pause.clear_cache()
        self._json(200 if result.get("running") else (409 if result.get("busy") else 400),
                   result)

    def _post_plan_accept(self) -> None:
        """Утвердить план: проверки → перенос черновика → запись с sha256.

        То же, что `hermes pipeline plan --accept N`, но из панели. Утверждение —
        решение владельца, поэтому маршрут не входит в `ACTIONS` (у него нет проекта
        в теле действия) и требует метку панели, как переключатель режима.
        """
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: утверждение плана недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        if self._contract_refusal(state):
            return
        plan_id = str(payload.get("plan") or "").strip()
        if not plan_id.isdecimal():
            self._json(400, {"ok": False, "project": {"id": state.id, "name": state.name},
                             "error": "нужно поле plan: номер плана"})
            return
        try:
            result = plan_accept.approve(state.project, plan_id)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "project": {"id": state.id, "name": state.name},
                             "error": f"{type(exc).__name__}: {exc}"})
            return
        result.setdefault("action", "plan_accept")
        result["project"] = {"id": state.id, "name": state.name}
        # Утверждение переносит файл и пишет состояние: старый снимок больше не верен.
        snap.clear_cache()
        self.state.projects_cache = None
        panel_pause.clear_cache()             # строки планов тоже устарели (план 6 S2)
        self._json(200 if result.get("ok") else 400, result)

    def _post_plan_command(self, action: str) -> None:
        """Запуск (`start`), остановка (`stop`) или удаление (`delete`) плана.

        Каркас тот же, что у `_post_plan_accept`: маршрут не входит в `ACTIONS` (проект
        выбирается полем тела), требует метку панели и в предпросмотре отвечает 403.
        Адрес плана берётся из тела, а не из плана по умолчанию: иначе жест по плану 2
        бил бы по наименьшему номеру проекта.

        `409` выбирается по полю `busy` в ответе ядра, а не по `action`: `start`/`stop`
        этого поля не ставят, их коды не меняются. Занятость — не ошибка ввода: странице
        и владельцу полезно отличать «нельзя сейчас» от «нечего удалять».
        """
        title = {"start": "запуск", "stop": "остановка", "delete": "удаление"}[action]
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": f"предпросмотр только читает: {title} плана недоступен"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        if self._contract_refusal(state):
            return
        plan_id = str(payload.get("plan") or "").strip()
        if not plan_id.isdecimal():
            self._json(400, {"ok": False, "project": {"id": state.id, "name": state.name},
                             "error": "нужно поле plan: номер плана"})
            return
        try:
            if action == "start":
                result = plans_api.start(state.project, plan_id)
            elif action == "stop":
                result = plans_api.stop(state.project, plan_id, payload.get("reason"))
            else:
                # Борда — та же, что у панели (`--board`): карточки лежат в ней, а не в
                # борде конфига, когда панель запущена с флагом.
                result = plans_api.delete(state.project, plan_id,
                                          board=getattr(state, "board", None))
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "project": {"id": state.id, "name": state.name},
                             "error": f"{type(exc).__name__}: {exc}"})
            return
        result.setdefault("action", f"plan_{action}")
        result["project"] = {"id": state.id, "name": state.name}
        # Жест пишет `pipeline.json` и файлы состояния: все три кэша устарели, как в accept.
        snap.clear_cache()
        self.state.projects_cache = None
        panel_pause.clear_cache()             # строки планов тоже устарели (план 6 S2)
        self._json(200 if result.get("ok") else (409 if result.get("busy") else 400), result)

    def _post_plan_add(self) -> None:
        """Добавить план файлом: диалог или поле `path`, линтер, копия `N-слаг.md`.

        Каркас тот же, что у `_post_plan_command`: маршрут не входит в `ACTIONS` (проект
        выбирается полем тела), требует метку панели и в предпросмотре отвечает 403.

        Таймаут диалога берётся из `plans_add.DIALOG_TIMEOUT`, а не из тела запроса: иначе
        клиент задавал бы поведение сервера. «Ручной путь» — тоже 400: странице нужно
        отличить «не вышло» от «получилось», а текст `message` говорит, что делать.
        """
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: добавление плана недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        if self._contract_refusal(state):
            return
        source = str(payload.get("path") or "").strip()
        try:
            result = plans_add.add(state.project, source)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "project": {"id": state.id, "name": state.name},
                             "error": f"{type(exc).__name__}: {exc}"})
            return
        result.setdefault("action", "plan_add")
        result["project"] = {"id": state.id, "name": state.name}
        # Новый файл в каталоге планов: все три кэша устарели, как в accept.
        snap.clear_cache()
        self.state.projects_cache = None
        panel_pause.clear_cache()             # строки планов тоже устарели (план 6 S2)
        self._json(200 if result.get("ok") else 400, result)

    def _post_plan_mode(self) -> None:
        """Переключить режим планировщика: одно идемпотентное действие, без второго «применить»."""
        # Отказ предпросмотра не зависит от заголовков и тела: сначала «только чтение».
        if getattr(self.state, "preview", False):
            self._drain_body()
            self._json(403, {"ok": False,
                             "error": "предпросмотр только читает: переключение режима недоступно"})
            return
        if not self._guard_post(panel_header=True):
            return
        payload = self._read_json_body()
        if payload is None:
            return
        on = payload.get("on")
        if not isinstance(on, bool):
            self._json(400, {"ok": False, "error": "нужно поле on: true или false"})
            return
        state = self._choose_project(payload.get("project"))
        if state is None:
            return
        if self._contract_refusal(state):
            return
        try:
            result = set_plan_mode(state, on)
        except Exception as exc:                                # noqa: BLE001
            self._json(500, {"ok": False, "error": f"{type(exc).__name__}: {exc}"})
            return
        result["project"] = {"id": state.id, "name": state.name}
        self._json(200, result)


def refresh_update(state: State, timeout: float = update.DEFAULT_TIMEOUT) -> dict:
    """Проверить GitHub и запомнить ответ в состоянии (сеть — вне снимка)."""
    try:
        info = update.check(timeout=timeout)
    except Exception as exc:                                   # noqa: BLE001
        info = {"update_available": False, "error": f"{type(exc).__name__}: {exc}"}
    with state.update_lock:
        state.update_info = info
    if info.get("update_available"):
        state.note(f"доступно обновление плагина: v{info.get('current')} → "
                   f"v{info.get('latest')} (обновить: кнопка версии в шапке)")
    return info


def watch_updates(state: State, interval: float = 6 * 3600) -> threading.Thread:
    """Фоновый сторож обновлений: проверка при старте панели и дальше раз в 6 часов.

    Обновление ставит не он: панель только показывает кнопку, а ставит его cron-джоба
    или владелец. Иначе панель меняла бы код под работающим конвейером без спроса.
    """
    def worker() -> None:
        while True:
            refresh_update(state)
            time.sleep(interval)

    thread = threading.Thread(target=worker, daemon=True, name="pipeline-update")
    thread.start()
    return thread


def make_server(project: Path, host: str = "127.0.0.1", port: int = 8770,
                preview: bool = False, board: str | None = None,
                extra_projects: list[str | Path] | None = None) -> ThreadingHTTPServer:
    """Собрать сервер, не запуская его (нужно тестам).

    Реестр строится здесь: проект сервера первым, дальше `projects.json` профиля и
    разовые пути из командной строки. `state` сервера — состояние первого проекта,
    остальные состояния создаются при первом обращении (`states`).

    Слушать можно только петлю (план 25 S5): удалённый доступ — через прокси/Tailscale.
    """
    if not _is_loopback_host(host):
        raise ValueError("UI слушает только петлю; удалённый доступ — через прокси/Tailscale "
                         f"(получено: {host})")
    rows = _registry_rows(project, extra_projects)
    state = State(rows[0]["root"], preview=preview, board=board,
                  project_id=rows[0]["id"], name=rows[0]["name"])
    state.port = int(port or 0)
    # Один объект метрик на сервер: состояния реестра получают ссылку в `_state_of` (Д3).
    state.metrics = Metrics()
    rows[0]["state"] = state
    handler = type("BoundHandler", (Handler,),
                   {"state": state, "registry": rows, "states": {state.id: state},
                    "states_lock": threading.Lock(),
                    "_base_project": rows[0]["root"],
                    "_extra_projects": list(extra_projects or [])})
    server = ThreadingHTTPServer((host, port), handler)
    setattr(server, "state", state)   # состояние первого проекта — для фоновых сторожей
    # Флаг жизни сервера: длинные обработчики (поток событий) ждут его внутри цикла и
    # выходят сразу после `close_server`, а не доживают свой срок.
    setattr(server, "closing", threading.Event())
    # Один watcher отпечатка на сервер (план 25 S2): подписчики SSE делят его тик, а не
    # считают отпечаток каждый в своём соединении.
    setattr(server, "fingerprints", _FingerprintWatcher(getattr(server, "closing", None)))
    return server


def close_server(server) -> None:
    """Остановить сервер целиком: флаг для фоновых обработчиков, затем сокет.

    `shutdown()` перестаёт принимать соединения, но уже начатый поток событий живёт
    свои EVENTS_MAX_SECONDS и может пересобирать снимок — то есть запускать движок уже
    после того, как сервер закрыли (F03 прогонов 14-S2). Поэтому сначала флаг.
    """
    closing = getattr(server, "closing", None)
    if closing is not None:
        closing.set()
    watcher = getattr(server, "fingerprints", None)
    if watcher is not None:
        watcher.stop()
    server.shutdown()
    server.server_close()


def serve(project: Path, host: str = "127.0.0.1", port: int = 8770,
          open_browser: bool = True, preview: bool = False,
          board: str | None = None,
          extra_projects: list[str | Path] | None = None) -> str:
    """Запустить UI в фоновом потоке и вернуть URL."""
    if not _is_loopback_host(host):
        raise ValueError("UI слушает только петлю; удалённый доступ — через прокси/Tailscale "
                         f"(получено: {host})")
    busy = busy_version(host, port)
    if busy:
        # Windows разрешает двум процессам слушать один порт (SO_REUSEADDR), поэтому
        # старый сервер продолжает отвечать, а новый молча простаивает.
        raise RuntimeError(f"порт {port} занят другим UI конвейера (версия {busy}); "
                           f"останови его: hermes pipeline ui --stop, или задай --port")
    server = make_server(project, host, port, preview=preview, board=board,
                         extra_projects=extra_projects)
    server_state = getattr(server, "state")
    # Порт известен только после bind: автозагрузка запишет именно его, а не 0.
    server_state.port = int(server.server_address[1])
    # Сначала отвечаем, потом считаем. Расчёт паузы — это `gate.py --plans` на каждый
    # проект реестра: на холодном кэше минуты. Пока он шёл до старта сервера, порт был
    # занят, но никто не отвечал, и панель в браузере выглядела «не открывается»
    # (02.12.2026). Первый кадр теперь показывает ожидание (`pending`), сторож уточнит.
    thread = threading.Thread(target=server.serve_forever, daemon=True, name="pipeline-ui")
    thread.start()
    threading.Thread(target=prime_pause_state, args=(server, server_state),
                     daemon=True, name="pipeline-pause").start()
    watch_updates(server_state)
    watch_pause(server)
    actual_port = server.server_address[1]
    url = f"http://{host}:{actual_port}/"
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    return url
