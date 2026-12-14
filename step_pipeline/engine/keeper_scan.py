# -*- coding: utf-8 -*-
"""Детерминированный сканер симптомов конвейера (план 10, S2).

Симптом — наблюдаемый факт о состоянии проекта, а не мнение: его даёт уже
существующий источник (борда, файлы состояния, cron, git, каталог скиллов), а не
модель. Один вызов `scan(...)` (или `python .pipeline/keeper_scan.py --scan --json`)
за секунды собирает список, на который опираются cron-часовой (S4) и панель.

Схема вывода — единственное описание контракта:
    {project, repo, scanned_at, scanned_ts, symptoms[], sources[]}
    симптом:  {project, symptom_id, kind, severity, address, evidence, healable}
    источник: {name, status, detail}, status — ok | skipped | error
`symptom_id` — хеш от `(проект, вид, адрес)`, без времени и текста: дедупликация S4
и повторный скан не зависят от переформулировки причины.

Жёсткие ограничения шага: скан **ничего не чинит и не переписывает** — единственная его
запись — отметка живости смотрителя `keeper_last_scan.json` в каталоге состояния (план 24,
S4); в борду, план и файлы проекта он не пишет (починка принадлежит S3). Без моделей, без
внешней сети (единственное исключение — health-check панели на 127.0.0.1), без новых
пакетов: stdlib и `hermes` из PATH. Каталог пакета плагина приходит флагом
`--plugin-dir`: движок работает копией в `.pipeline/` и пакета не видит, а
`ENGINE_FILES` — единственный список файлов движка, по которому идут копирование,
хеш и проверка дрейфа.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import time
import traceback
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

# Плоский импорт: модуль запускают файлом (`python .pipeline/keeper_scan.py`), и он
# лежит рядом с остальными файлами движка в копии проекта.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as config_mod  # noqa: E402 - модуль рядом
import state_io  # noqa: E402 - модуль рядом: содержимое замка и живость pid
import step_metrics  # noqa: E402 - модуль рядом: вид карточки из её ключа

#: Стоп-флаг старше этого возраста — симптом (D2). Ключа конфига нет: план заводит
#: в `config.py` ровно два ключа для смотрителя и стража, у этого владельца нет.
STOP_AGE_MINUTES = 60

#: Сколько назад смотрим инциденты cron: «cron incidents за 24 ч» по плану.
CRON_WINDOW_HOURS = 24

#: Окно сигнала диспетчера шлюза (план 20, S5). Ключа конфига нет — Д1 постановки:
#: третий ключ поведения противоречил бы §Допущениям 7 плана, а ключ без строки в
#: `DEFAULTS` — мёртвая настройка (`config._watchdog` отбрасывает незнакомый ключ).
DISPATCH_WINDOW_MINUTES = 30

#: Сколько последних строк журнала шлюза читать: сегодня файл 3,1 МБ и 21 715 строк
#: (снимок Ф3), целиком его читать на каждом проходе сканера незачем.
DISPATCH_TAIL_LINES = 400

#: Молчащий воркер (план 23, S5). Пороги — константы модуля, а не ключи
#: `pipeline.json` (Д2): третье правило возраста в конфигурации разъехалось бы с
#: §Допущениями плана, а `config.py` в объём шага не входит. Heartbeat свежий —
#: 3 минуты (замер: биения раз в минуту, это 2–3 пропущенных), тишина — 10 минут.
SILENT_WORKER_HEARTBEAT_MINUTES = 3
SILENT_WORKER_SILENCE_MINUTES = 10

#: Сколько последних строк журнала профиля читать: живой журнал 2,6 МБ, целиком
#: его читать на каждом проходе сканера незачем (тот же приём, что у журнала шлюза).
WORKER_TAIL_LINES = 200

#: Тег сессии в строке журнала профиля: `[local-…]` (либо legacy-вид) стоит между
#: уровнем и именем логгера — `… INFO [local-abc] agent.conversation_loop: …`.
LOG_TAG_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}(?:[,.]\d+)?\s+\w+\s+\[([^\]]+)\]")

#: Строка завершённого инструмента воркера: `tool terminal completed (…)`.
WORKER_TOOL_RE = re.compile(r"\btool \S+ completed\b")

#: Точная фраза строки, которую пишет диспетчер шлюза (Д4): тегированная форма
#: (`kanban dispatcher [имя]: …`) и служебные строки (`reaped …`, `max_in_progress=`)
#: находкой не считаются — это другая борда или другой смысл строки.
DISPATCH_MARK = "gateway.run: kanban dispatcher stuck: ready queue non-empty"

#: Метка времени в начале строки журнала: `%Y-%m-%d %H:%M:%S`, миллисекунды после
#: запятой допускаются.
LOG_STAMP_RE = re.compile(r"^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})(?:[,.]\d+)?")

#: Остальные статусы борды нетерминальны: `blocked` висит так же, как `todo`.
TERMINAL_STATUSES = ("done", "archived")

#: Живость панели на 127.0.0.1 — как у `ui_control.is_up`.
PROBE_TIMEOUT = 1.5

#: Предел одной внешней команды (`git`, `hermes`): скан не должен висеть на них.
RUN_TIMEOUT = 30.0

#: Вид симптома → (severity, healable). D5: `healable` — предварительная пометка
#: «у вида есть известная команда починки», а не белый список: его делает S3.
KIND_RULES = {
    "card_stuck": ("high", False),
    # План 22, S1: стоп-флаг плана висит дольше часа. Починка — `stop_clear`: снять
    # флаг, только если адресный `--status` говорит «стоп-причина снята»; владельческий
    # стоп не снимается никогда, живая причина — отказ `reason_alive`.
    "stop_stale": ("normal", True),
    "cron_incident": ("high", False),
    "tick_lock_dead": ("high", True),
    "panel_down": ("low", True),
    "engine_drift": ("high", True),
    "version_skew": ("normal", True),
    "skills_drift": ("normal", True),
    "git_dirty": ("low", False),
    # План 20, S1. `run_no_heartbeat` — незавершённая попытка дольше лимита роли (лимит
    # роли плюс `watchdog.run_deadline_grace_minutes`): команда починки — снятие claim
    # (`reclaim_card`, S2). План 22, S1 добавил починку и двум видам ниже:
    # `ready_stranded` → `queue_nudge` (поднять штатным диспетчером), `stop_stale` →
    # `stop_clear` (снять протухший инцидентный флаг). Белый список — по-прежнему
    # `keeper_heal.ACTIONS`; равенство таблицы и healable-видов держит
    # `test_actions_cover_every_healable_kind`.
    "run_no_heartbeat": ("high", True),
    "ready_stranded": ("high", True),
    # Цикл падений одной карточки: воркер умирает на платформе (потеря владельца,
    # `worker_receipt_timeout`), борда поднимает его снова, heartbeat при этом выглядит
    # живым. Починки у вида нет: лечится не карточкой, а окружением (бюджет квитанции,
    # снапшоты чекпоинтов, размер state.db), поэтому `healable` — False.
    "worker_crash_loop": ("high", False),
    # План 20, S5. Диспетчер шлюза не поднимает воркеров: очередь `ready` непустая,
    # а воркеров ноль. Починки у вида нет осознанно: рестарт шлюза — решение
    # владельца (§Допущение 6 плана), в `keeper_heal.ACTIONS` вид не попадает, а
    # строка `KIND_HINTS` называет ему команду рестарта.
    "dispatch_stuck": ("high", False),
    # План 20, S6; порог изменён шагом 24-S5 на ключ `notify.blocked_age_minutes` (60).
    # Карточка в `blocked` старше порога: разблокировка — решение владельца, поэтому
    # починки у вида нет (в `keeper_heal.ACTIONS` он не попадает), а строка `KIND_HINTS`
    # называет команду `unblock`. Уведомление адресное — `keeper_heal.notify_blocked`,
    # не чаще раза в календарные сутки на карточку через `<state>/notified.json`;
    # второго докладчика у одной блокировки нет (F-3 плана 24).
    "card_blocked_owner": ("normal", False),
    # План 24, S4. Смотритель молчит: отметка обхода старше `keeper.silence_minutes`.
    # Починки у вида нет — расписание обхода живёт вне плагина, поэтому `healable`
    # False и в `keeper_heal.ACTIONS` вид не попадает; строка `KIND_HINTS` называет
    # команду обхода. `high`: тишина смотрителя значит, что не работают все виды.
    "keeper_silent": ("high", False),
    # План 23, S5. Воркер держит heartbeat, но не зовёт модель и не завершает
    # инструментов: борда считает карточку живой, а работа стоит. Починки у вида
    # нет — молчание лечится рестартом шлюза или разбором воркера владельцем,
    # поэтому `healable` False и `keeper_heal.ACTIONS` не расширяется. `high`:
    # владельцу сообщает только `high`; без этого о молчании он не узнаёт вовсе.
    "silent_worker": ("high", False),
}

#: Отметка обхода (план 24, S4) — единственное доказательство того, что скан шёл.
#: Имя обязано совпадать с `health.KEEPER_SCAN_FILE` (держится тестом T1): витрина
#: читает этот файл, а пишет его скан.
SCAN_FILE = "keeper_last_scan.json"

#: Метки повтора симптома `keeper_silent`: «адрес → {at, ts}». Свой файл, а не
#: `health.MARK_NAME`: у того свои ключи (`code`, `step`, `age_minutes`) и свой смысл.
MARKS_FILE = "keeper_marks.json"

#: Повтор симптома — не чаще раза в столько часов (C4): тишина сама не рассасывается,
#: и без метки один и тот же симптом шёл бы на каждом прогоне скана.
SILENCE_REPEAT_HOURS = 6

#: Метки старше столько часов выкидываются при записи — файл не растёт вечно.
MARKS_KEEP_HOURS = 24

#: Kill-switch смотрителя: то же имя, что `keeper_heal.OFF_MARKER`. Импорт дал бы
#: цикл — `keeper_heal` сам импортирует этот модуль.
OFF_MARKER = "keeper.off"

#: Формат `at` в отметке — тот же, который уже разбирает `health._keeper`.
STAMP_FORMAT = "%d.%m.%Y %H:%M:%S"

#: Статусы попытки, которыми борда сообщает о падении воркера, а не о работе шага.
CRASH_STATUSES = ("crashed", "failed")

#: Порядок источников в выводе: два прогона отличаются только временем и находками.
SOURCE_NAMES = ("cron", "board", "attempts", "dispatcher", "worker", "stop_flags", "tick_lock",
                "panel", "git", "engine", "version", "skills")

#: Ровно эти три статуса источника (D4): нечитаемый источник — строка, не симптом.
SOURCE_STATUSES = ("ok", "skipped", "error")

#: Пустой ответ `hermes cron incidents list`.
CRON_EMPTY = "No cron failure incidents recorded."

#: Инциденты в этих состояниях действующей поломкой не считаются: владелец
#: подтвердил (`closed`) или джоба отработала после сбоя (`resolved`).
CRON_CALM_STATES = ("closed", "resolved")


# ───────────────────────────── сборка симптома ─────────────────────────────

def symptom_id(project: str, kind: str, address: str) -> str:
    """Стабильный id: sha256 от `проект|вид|адрес`, первые 16 знаков.

    Ни времени, ни текста причины в хеше нет — иначе дедупликация S4 ломалась бы
    на каждой переформулировке `evidence`.
    """
    key = f"{project}|{kind}|{address}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def make_symptom(cfg: config_mod.Config, kind: str, address: str, evidence: str) -> dict:
    """Симптом по схеме: severity и healable берутся из `KIND_RULES`."""
    if kind not in KIND_RULES:
        raise KeyError(f"неизвестный вид симптома: {kind}")
    severity, healable = KIND_RULES[kind]
    text = " ".join(str(evidence).split())[:199]
    return {
        "project": str(cfg.project),
        "symptom_id": symptom_id(str(cfg.project), kind, str(address)),
        "kind": kind,
        "severity": severity,
        "address": str(address),
        "evidence": text,
        "healable": bool(healable),
    }


def engine_digest(base: Path) -> str:
    """sha256 по файлам движка из `ENGINE_FILES`: имя, `\\0`, байты, `\\0`.

    Алгоритм тот же, что у `gate.py::engine_digest`, и это не дублирование «на
    всякий случай»: `gate.py` в объём шага S2 не входит, а после S2A страж сам
    импортирует `keeper_scan` — импорт в обратную сторону дал бы цикл. Паритет
    реализаций стережёт тест `test_engine_digest_matches_gate_digest`.
    """
    digest = hashlib.sha256()
    for name in sorted(config_mod.ENGINE_FILES):
        path = Path(base) / name
        if not path.is_file():
            continue
        digest.update(name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


# ───────────────────────────── контекст прогона ─────────────────────────────

class _Scan:
    """Состояние одного прогона: конфигурация, подменяемые зависимости, находки."""

    def __init__(self, cfg: config_mod.Config, plugin_dir, now: float, run, probe,
                 hermes: str) -> None:
        self.cfg = cfg
        self.plugin_dir = _package_root(plugin_dir) if plugin_dir else None
        self.now = float(now)
        self.run = run
        self.probe = probe
        self.hermes = hermes
        self.symptoms: list[dict] = []
        self.sources: list[dict] = []

    # находки и строки источников
    def add(self, kind: str, address: str, evidence: str) -> None:
        self.symptoms.append(make_symptom(self.cfg, kind, address, evidence))

    def source(self, name: str, status: str, detail: str) -> None:
        if status not in SOURCE_STATUSES:
            raise ValueError(f"недопустимый статус источника {status!r}")
        self.sources.append({"name": name, "status": status,
                             "detail": " ".join(str(detail).split())})

    def has_source(self, name: str) -> bool:
        return any(item["name"] == name for item in self.sources)

    def watchdog(self, key: str) -> int:
        """Порог смотрителя из `Config.watchdog`: общий со стражем (S2A)."""
        data = self.cfg.watchdog if isinstance(self.cfg.watchdog, dict) else {}
        return int(data.get(key) or 0)

    def call(self, cmd: list[str]):
        """Вызов внешней команды через подменяемый `run` (в тестах — фейк)."""
        return self.run(cmd, RUN_TIMEOUT)


def _package_root(plugin_dir) -> Path:
    """Каталог пакета: `plugin_dir` — он сам или корень установки с `step_pipeline/`.

    Плагин передаёт `proj.PLUGIN_DIR` (каталог пакета: `engine/`, `roles/`,
    `plugin.yaml`), а человек или тест может назвать корень установки — принимаем
    обе формы, чтобы источник не выдумывал «пакета нет» из-за лишнего уровня.
    """
    path = Path(plugin_dir)
    if (path / "engine").is_dir() or (path / "plugin.yaml").is_file():
        return path
    nested = path / "step_pipeline"
    return nested if nested.is_dir() else path


def _alive(pid: int) -> bool:
    """Жив ли pid (D7): публичной обёртки в `state_io` нет, файл вне объёма шага."""
    if pid <= 0:
        return False
    return bool(state_io._pid_alive(pid))


def _stamp(value: object) -> int:
    """Метка времени в epoch; кривое значение — 0, а не исключение."""
    try:
        return int(value or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _hours(seconds: float) -> str:
    """Часы одной цифрой после запятой: «31.0 ч», «0.5 ч»."""
    return f"{max(0.0, seconds) / 3600:.1f} ч"


def _minutes(seconds: float) -> int:
    """Минуты целым числом: «65 мин», а не «1.1 ч» (порог блокировки, план 24, S5)."""
    return int(max(0.0, seconds) // 60)


def _names(items: list[str], limit: int = 5) -> str:
    """Первые имена списка и «и ещё N» — чтобы `evidence` оставался строкой."""
    head = ", ".join(items[:limit])
    return head + (f" и ещё {len(items) - limit}" if len(items) > limit else "")


def _read_json(path: Path) -> dict:
    """Объект из JSON-файла; нет файла или мусор — пустой словарь."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


# ───────────────────────────── дом установки и журнал ─────────────────────────────

def install_home() -> Path:
    """Корень установки Hermes — зеркало `step_pipeline.project.install_home` (Ф5).

    Импорт `step_pipeline.project` из движка запрещён: его нет в `ENGINE_FILES`, в
    копии `.pipeline/` он не появится, и импорт уронил бы источник в проекте. Поэтому
    правила повторены здесь, а паритет двух реализаций стережёт тест
    `test_install_home_matches_project_module` — как `engine_digest` против `gate`.

    `HERMES_HOME` в кроне и в панели, запущенной из профиля, указывает на
    `<корень>/profiles/<имя>`; всё, что принадлежит установке (журнал шлюза), живёт
    в корне. Профиль поэтому схлопывается до корня — ровно как у мастера установки.
    """
    env = os.environ.get("HERMES_HOME")
    if env:
        home = Path(env).expanduser()
        return home.parent.parent if home.parent.name == "profiles" else home
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) / "hermes" if local else Path.home() / ".hermes"
    profile = os.environ.get("HERMES_PROFILE")
    if profile and (base / "profiles" / profile).is_dir():
        base = base / "profiles" / profile
    return base.parent.parent if base.parent.name == "profiles" else base


def _tail_lines(path: Path, limit: int) -> list[str]:
    """Последние `limit` строк файла: чтение блоками от конца, а не `read_text()`.

    Журнал шлюза — 3,1 МБ и десятки тысяч строк (снимок Ф3), сканер идёт каждый час
    и читать его целиком незачем. Байты декодируются с `errors="replace"`: битая
    кодировка в середине файла не роняет проход (требование тестов плана).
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


def _log_stamp(line: str) -> float | None:
    """Метка времени строки журнала в epoch; строка без неё — `None`, не исключение."""
    match = LOG_STAMP_RE.match(line)
    if not match:
        return None
    try:
        return datetime.strptime(match.group(1), "%Y-%m-%d %H:%M:%S").timestamp()
    except ValueError:
        return None


# ───────────────────────────── источники ─────────────────────────────

#: Бюджет `evidence` симптома: `make_symptom` схлопывает текст до 199 символов (F4).
CRON_EVIDENCE_LIMIT = 199


def cron_job_id(profile: str, job_name: str) -> str:
    """id джобы профиля по её точному имени из `cron/jobs.json`; пусто — не нашли.

    Поле `Job:` инцидента сверяется с `name` джобы точным совпадением после `strip`
    (решение Д4): связь «инцидент → джоба» не выводится из обрезков id. Файл читается
    только чтением, без вызовов `hermes`; нет файла или он бит — это не ошибка
    источника `cron`, симптом остаётся, а команда деградирует до `cron list`.
    """
    name = str(job_name or "").strip()
    profile = str(profile or "").strip()
    if not name or not profile:
        return ""
    data = _read_json(install_home() / "profiles" / profile / "cron" / "jobs.json")
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        return ""
    for raw in jobs:
        if isinstance(raw, dict) and str(raw.get("name") or "").strip() == name:
            return str(raw.get("id") or "").strip()
    return ""


def _cron_evidence(profile: str, incident_id: str, state: str, job: str,
                   err: str, tail: str) -> str:
    """Текст симптома `cron_incident` с командой снятия в хвосте (Д3, Д6).

    Команда важнее текста ошибки: ошибка обрезается по остатку бюджета с многоточием,
    а не вытесняет команду — иначе обрезка `make_symptom` до 199 символов (F4) съела
    бы именно хвост. Неизвестное имя джобы даёт команду `cron list` без id: владелец
    увидит id в списке, а шаг не выдумывает связь из обрезков.
    """
    profile = str(profile or "").strip()
    job_id = cron_job_id(profile, job)
    if job_id:
        command = f"hermes --profile {profile} cron rm {job_id}"
    elif profile:
        command = f"hermes --profile {profile} cron list"
    else:
        command = "hermes cron list"
    suffix = f";{tail}; снять: {command}"
    lead = f"инцидент cron {incident_id} ({state}) джобы {job or '?'}: "
    budget = CRON_EVIDENCE_LIMIT - len(lead) - len(suffix)
    if budget < 0:
        # Имя джобы съело бюджет: команда остаётся, многословный префикс — нет.
        lead = f"инцидент cron {incident_id}: "
        budget = CRON_EVIDENCE_LIMIT - len(lead) - len(suffix)
    err_text = " ".join(str(err or "без текста ошибки").split())
    if budget <= 0:
        err_text = ""
    elif len(err_text) > budget:
        err_text = err_text[:budget - 1] + "…"
    text = lead + err_text + suffix
    if len(text) > CRON_EVIDENCE_LIMIT:
        room = max(CRON_EVIDENCE_LIMIT - len(suffix), 0)
        text = f"инцидент cron {incident_id}: "[:room] + suffix
    return text


def _src_cron(s: _Scan) -> None:
    """Открытые инциденты cron профиля драйвера за `CRON_WINDOW_HOURS` часов.

    Профиль — из метки `.pipeline/cron.json` (её пишет мастер установки), `cfg.driver`
    — запасной источник. Метки нет или в ней `skipped: true` — cron при установке не
    заводили, проверять нечего.
    """
    marker = _read_json(Path(s.cfg.repo) / ".pipeline" / "cron.json")
    if not marker:
        s.source("cron", "skipped", "нет .pipeline/cron.json — cron при установке не заводили")
        return
    if marker.get("skipped") is True:
        s.source("cron", "skipped", "cron при установке не заводили (skipped)")
        return
    profile = str(marker.get("driver") or "").strip() or str(s.cfg.driver or "").strip()
    cmd = ([s.hermes, "-p", profile] if profile else [s.hermes]) + ["cron", "incidents", "list"]
    try:
        res = s.call(cmd)
    except (OSError, subprocess.SubprocessError) as exc:
        s.source("cron", "skipped", f"hermes недоступен: {exc}")
        return
    out = res.stdout or ""
    if res.returncode != 0:
        detail = " ".join(((res.stderr or out) or "").split())[:160]
        s.source("cron", "error", f"hermes cron incidents list вышел с {res.returncode}: {detail}")
        return
    if not out.strip() or CRON_EMPTY in out:
        s.source("cron", "ok", "действующих инцидентов нет")
        return
    found = 0
    for incident in _parse_incidents(out):
        state = str(incident["state"]).lower()
        if state in CRON_CALM_STATES:
            continue
        seen, parsed = _parse_time(incident["fields"].get("last seen", ""))
        if parsed and s.now - seen > CRON_WINDOW_HOURS * 3600:
            continue
        found += 1
        job = incident["fields"].get("job", "")
        err = incident["fields"].get("error", "")
        tail = f" последний раз {_hours(s.now - seen)}" if parsed else " время не разобрано"
        s.add("cron_incident", incident["id"],
              _cron_evidence(profile, incident["id"], state, job, err, tail))
    s.source("cron", "ok", f"действующих инцидентов {found}")


def _parse_incidents(text: str) -> list[dict]:
    """Разобрать блоки `hermes cron incidents list`.

    Блок — строка с двумя пробелами в начале (`идентификатор  состояние`), затем поля
    с отступом четыре пробела (`Job:`, `Type:`, `First seen:`, `Last seen:`, `Error:`
    — первый токен времени поэтому берётся по двоеточию, а не по пробелу). Итоговая
    строка вида `  N incident(s) | ...` пропускается: она тоже с двумя пробелами, но
    токенов в ней больше двух.
    """
    incidents: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        if not raw.startswith("  "):
            continue
        if raw.startswith("    "):
            match = re.match(r"^\s{4}([A-Za-z][A-Za-z ]*):\s?(.*)$", raw)
            if match and current is not None:
                current["fields"][match.group(1).strip().lower()] = match.group(2).strip()
            continue
        if "incident(s)" in raw:
            continue
        parts = raw.strip().split()
        if len(parts) != 2:
            continue
        current = {"id": parts[0], "state": parts[1], "fields": {}}
        incidents.append(current)
    return incidents


def _parse_time(value: str) -> tuple[float, bool]:
    """Время ISO из вывода cron в epoch; не разобралось — `(0.0, False)`."""
    text = str(value or "").strip()
    if not text:
        return 0.0, False
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return 0.0, False
    return moment.timestamp(), True


def _src_board(s: _Scan) -> None:
    """Карточки в нетерминальном статусе, у которых последнее событие старше предела.

    Колонки читаются по фактической схеме (`PRAGMA table_info`): в поддельной борде
    тестов части колонок и таблиц нет, и падать на «no such column» сканер не должен.
    Возраст — от последнего события карточки, а не от `waiting_since` стража: иначе
    карточка, созданная до простоя, не детектируется.
    """
    deadline_hours = s.watchdog("card_deadline_hours")
    # Порог доклада о блокировке — ключ `notify.blocked_age_minutes` (план 24, S5):
    # константы суток больше нет, а разбор ключа гарантирует положительное число
    # (`config._notify_limits`), поэтому запасное `or 60` — только страховка.
    blocked_minutes = int((s.cfg.notify or {}).get("blocked_age_minutes") or 60)
    if deadline_hours <= 0:
        s.source("board", "skipped", "предел watchdog.card_deadline_hours=0 — проверка выключена")
        return
    db = Path(s.cfg.kanban_db)
    if not db.is_file():
        s.source("board", "skipped", "борды нет")
        return
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = _read_cards(con)
            runs = _read_runs(con) or {}
        finally:
            con.close()
    except sqlite3.Error as exc:
        s.source("board", "error", f"борда не читается: {exc}")
        return
    fresh = s.watchdog("heartbeat_fresh_minutes") * 60
    deadline = deadline_hours * 3600
    stuck = 0
    blocked_old = 0
    nonterminal = 0
    for card in cards:
        status = str(card.get("status") or "")
        if status in TERMINAL_STATUSES:
            continue
        nonterminal += 1
        heartbeat = _stamp(card.get("last_heartbeat_at"))
        # `running` со свежим heartbeat — живой шаг, а не висящая карточка.
        if status == "running" and heartbeat and s.now - heartbeat <= fresh:
            continue
        last = max(_stamp(card.get("created_at")), _stamp(card.get("started_at")),
                   heartbeat, _stamp(card.get("last_event")))
        if last <= 0:
            continue                      # времени нет — возраст не вычислить, не гадаем
        age = s.now - last
        # План 24, S5: блокировка старше `notify.blocked_age_minutes` (60) — адресный
        # симптом владельцу с командой разблокировки. Порог был константой суток (S6
        # плана 20), и доклад опаздывал на день. Проверка стоит ДО общего предела (Д5):
        # при `card_deadline_hours` больше порога вид иначе молчал бы на старых карточках.
        # Причины в тексте нет (Д6): её собирает `gate.card_failure_detail`, второго
        # правила «что считать причиной» нет, а команда `unblock` — в самом сообщении.
        if status == "blocked" and age > blocked_minutes * 60:
            blocked_old += 1
            s.add("card_blocked_owner", str(card.get("id")),
                  f"в blocked {_minutes(age)} мин (порог {blocked_minutes} мин): "
                  f"{str(card.get('title') or '')[:60]}")
        if age <= deadline:
            continue
        stuck += 1
        title = str(card.get("title") or "")
        s.add("card_stuck", str(card.get("id")),
              f"карточка в статусе {status} висит {_hours(age)} (предел {deadline_hours} ч):"
              f" {title[:60]}")
    loops = _crash_loops(s, cards, runs)
    s.source("board", "ok",
             f"карточек {len(cards)}, нетерминальных {nonterminal}, висящих {stuck},"
             f" заблокированных дольше {blocked_minutes} мин {blocked_old},"
             f" в цикле падений {loops}")


def _crash_loops(s: _Scan, cards: list[dict], runs: dict[str, list[dict]]) -> int:
    """Цикл падений: одна карточка падала `crash_loop_runs` раз за `crash_loop_hours`.

    Считаются только попытки, начатые внутри окна: карточка, падавшая утром и ожившая
    днём, циклом не считается. Живой heartbeat карточки роли не играет — падение
    фиксируется в `task_runs`, а поток сердцебиения продолжает стучать и после выхода
    воркера, из-за чего страж видел `idle` часами.
    """
    limit = s.watchdog("crash_loop_runs")
    window = s.watchdog("crash_loop_hours") * 3600
    if limit <= 0 or window <= 0 or not runs:
        return 0
    titles = {str(card.get("id")): str(card.get("title") or "") for card in cards}
    loops = 0
    for card_id, items in runs.items():
        recent = [run for run in items
                  if str(run.get("status") or "") in CRASH_STATUSES
                  and run["started_at"] and s.now - run["started_at"] <= window]
        if len(recent) < limit:
            continue
        loops += 1
        reason = " ".join(str(recent[-1].get("error") or "").split())[:90]
        s.add("worker_crash_loop", card_id,
              f"карточка падала {len(recent)} раз за {_hours(window)}:"
              f" {titles.get(card_id, '')[:50]}"
              + (f" — последняя причина: {reason}" if reason else ""))
    return loops


def _read_cards(con: sqlite3.Connection) -> list[dict]:
    """Карточки борды с вычисленным «последним событием» (только чтение)."""
    have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
    if not {"id", "status"} <= have:
        raise sqlite3.Error("в таблице tasks нет колонок id/status")
    columns = [name for name in ("id", "title", "status", "created_at", "started_at",
                                 "last_heartbeat_at", "idempotency_key", "assignee",
                                 "worker_pid", "session_id") if name in have]
    rows = [dict(zip(columns, row))
            for row in con.execute("SELECT " + ", ".join(columns) + " FROM tasks")]
    events: dict[str, int] = {}
    for table, column in (("task_events", "created_at"),
                          ("task_runs", "last_heartbeat_at"),
                          ("task_runs", "ended_at")):
        try:
            for card_id, stamp in con.execute(
                    f"SELECT task_id, MAX({column}) FROM {table} GROUP BY task_id"):
                if stamp is None:
                    continue
                events[str(card_id)] = max(events.get(str(card_id), 0), _stamp(stamp))
        except sqlite3.Error:
            continue                      # таблицы или колонки нет — берём, что есть
    for card in rows:
        card["last_event"] = events.get(str(card.get("id")), 0)
    return rows


def _read_runs(con: sqlite3.Connection) -> dict[str, list[dict]] | None:
    """Попытки карточек по фактической схеме, порядок — по `started_at` (только чтение).

    Строка без `started_at` остаётся в списке, но `started_at = 0`: возраст по ней
    не считается, а номер попытки считается — иначе «попытка 1» съехала бы на двойку.
    Нет таблицы `task_runs` или её колонок — `None`: схема без попыток это не поломка
    базы, а повод сказать `skipped` с причиной (§4.1). Ошибка чтения — исключение.
    """
    have = {row[1] for row in con.execute("PRAGMA table_info(task_runs)")}
    if not {"task_id", "started_at", "ended_at"} <= have:
        return None
    # `status` и `error` не обязательны: на борде без них цикл падений не считается,
    # а остальные источники работают как раньше.
    columns = [name for name in ("id", "task_id", "started_at", "ended_at", "status", "error")
               if name in have]
    runs: dict[str, list[dict]] = {}
    for row in con.execute("SELECT " + ", ".join(columns) + " FROM task_runs"):
        item = dict(zip(columns, row))
        item["started_at"] = _stamp(item.get("started_at"))
        item["ended_at"] = _stamp(item.get("ended_at"))
        runs.setdefault(str(item.get("task_id")), []).append(item)
    for items in runs.values():
        items.sort(key=lambda run: (run["started_at"], _stamp(run.get("id"))))
    return runs


def _src_attempts(s: _Scan) -> None:
    """Зависшая попытка и карточка в `ready` без воркера (план 20, S1).

    Возраст попытки — от `task_runs.started_at` незавершённой строки (`ended_at IS NULL`),
    а не от последнего события карточки: `claim_extended` и `heartbeat` диспетчера
    обновляют событие, поэтому зависший цикл с живым heartbeat выглядел бы живым.
    Возраст `ready` — наоборот, от последнего события: карточку, которую только что
    вернули в `ready`, видом не называем (Д3).

    Предел берётся из одной формулы `config.run_deadline_seconds` (Д4): своей арифметики
    источник не держит, иначе «зависла ли попытка» получило бы два ответа.
    """
    db = Path(s.cfg.kanban_db)
    if not db.is_file():
        s.source("attempts", "skipped", "борды нет")
        return
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = _read_cards(con)
            runs = _read_runs(con)
        finally:
            con.close()
    except sqlite3.Error as exc:
        s.source("attempts", "error", f"борда не читается: {exc}")
        return
    if runs is None:
        s.source("attempts", "skipped", "в борде нет таблицы попыток task_runs")
        return
    grace = s.watchdog("run_deadline_grace_minutes")
    ready_minutes = s.watchdog("ready_stranded_minutes")
    runtimes = s.cfg.runtime_seconds if isinstance(s.cfg.runtime_seconds, dict) else {}
    unfinished = zombie = stranded = norole = 0
    for card in cards:
        status = str(card.get("status") or "")
        if status in TERMINAL_STATUSES:
            continue
        card_id = str(card.get("id"))
        items = runs.get(card_id) or []
        open_runs = [run for run in items if run["ended_at"] <= 0]
        started = 0
        number = 0
        if open_runs:
            unfinished += 1
            current = max(open_runs, key=lambda run: run["started_at"])
            started = current["started_at"]
            number = items.index(current) + 1
        elif status == "running":
            # Строки попытки нет вовсе: единственный случай, когда верим карточке (Ф13).
            started = _stamp(card.get("started_at"))
        if started > 0:
            kind = step_metrics.card_kind(card.get("idempotency_key"))
            role = config_mod.CARD_ROLE_BY_KIND.get(kind, "")
            limit = config_mod.run_deadline_seconds(runtimes, role, grace) if role else 0
            if limit <= 0:
                norole += 1          # чужой ключ или лимита роли нет — не гадаем (Д5)
            else:
                age = s.now - started
                if age > limit:
                    zombie += 1
                    who = (f"попытка {number}, роль {role}" if number
                           else f"попытка без строки, роль {role}")
                    tail = ("попытка не завершена" if number
                            else "строки попытки нет, возраст от старта карточки")
                    s.add("run_no_heartbeat", card_id,
                          f"{who}: идёт {_hours(age)} при пределе"
                          f" {_hours(int(runtimes.get(role) or 0))} + {grace} мин,"
                          f" карточка {status}, {tail}")
        if status == "ready" and ready_minutes > 0:
            last = max(_stamp(card.get("created_at")), _stamp(card.get("started_at")),
                       _stamp(card.get("last_heartbeat_at")), _stamp(card.get("last_event")))
            if last > 0 and s.now - last > ready_minutes * 60:
                stranded += 1
                title = str(card.get("title") or "")
                s.add("ready_stranded", card_id,
                      f"карточка в ready висит {_hours(s.now - last)} без воркера"
                      f" (порог {ready_minutes} мин): {title[:60]}")
    detail = (f"карточек {len(cards)}, незавершённых попыток {unfinished}, зависших {zombie},"
              f" готовых без воркера {stranded}, роль не определена {norole}")
    if ready_minutes <= 0:
        detail += "; ready_stranded выключено (ready_stranded_minutes=0)"
    s.source("attempts", "ok", detail)


def _src_dispatcher(s: _Scan) -> None:
    """Диспетчер шлюза не поднимает воркеров (план 20, S5).

    Журнал шлюза — единственный источник сигнала: борда о молчащем диспетчере не
    пишет, а строки `stuck` в журнале уже есть. Читается хвост (`DISPATCH_TAIL_LINES`),
    находкой считается только точная фраза `DISPATCH_MARK` в окне
    `DISPATCH_WINDOW_MINUTES` (Д4). Один симптом на проход (Д3): причина одна, а строк
    в окне было 147 на снимке Ф3 — симптом на строку забил бы реестр находок.

    Адрес — стабильный `gateway.log`, а не «число строк и время последней» (Д2):
    `symptom_id` считается от адреса, и время в нём ломало бы кулдаун смотрителя.
    """
    path = install_home() / "logs" / "gateway.log"
    if not path.is_file():
        s.source("dispatcher", "skipped", "журнала шлюза нет: logs/gateway.log")
        return
    try:
        lines = _tail_lines(path, DISPATCH_TAIL_LINES)
    except OSError as exc:
        s.source("dispatcher", "error", f"журнал шлюза не читается: {exc}")
        return
    window = DISPATCH_WINDOW_MINUTES * 60
    inside = 0
    last = 0.0
    for line in lines:
        if DISPATCH_MARK not in line:
            continue
        stamp = _log_stamp(line)
        if stamp is None or s.now - stamp > window:
            continue
        inside += 1
        last = max(last, stamp)
    if inside <= 0:
        s.source("dispatcher", "ok", "строк stuck в окне нет")
        return
    moment = datetime.fromtimestamp(last).strftime("%d.%m.%Y %H:%M")
    s.add("dispatch_stuck", "gateway.log",
          f"строк stuck в окне {inside} (порог {DISPATCH_WINDOW_MINUTES} мин),"
          f" последняя {moment} — рестарт: hermes gateway restart")
    s.source("dispatcher", "ok", f"строк stuck в окне: {inside}")


def _worker_session(card: dict) -> str:
    """Известная сессия карточки: только непустая строка вида `local-…` (Д3).

    NULL, пустая строка и legacy-вид `20261112_195120_04c82c` — «сессия неизвестна»:
    чтение «известна = непусто» отсекло бы у legacy-карточки почти все строки, и
    симптом поднялся бы на живой работе.
    """
    value = card.get("session_id")
    if isinstance(value, str) and value.startswith("local-"):
        return value
    return ""


def _is_worker_event(line: str) -> bool:
    """Событие воркера — вызов модели либо завершённый инструмент (T3)."""
    return "API call #" in line or WORKER_TOOL_RE.search(line) is not None


def _src_worker(s: _Scan) -> None:
    """Воркер держит heartbeat, но работы нет (план 23, S5).

    Для каждой идущей карточки (`status = running`) берётся возраст последнего
    события воркера из хвоста журнала её профиля (`profiles/<профиль>/logs/agent.log`,
    `WORKER_TAIL_LINES`). Симптом `silent_worker` поднимается, только если heartbeat
    моложе `SILENT_WORKER_HEARTBEAT_MINUTES` и тишина строго больше
    `SILENT_WORKER_SILENCE_MINUTES`; мёртвый heartbeat остаётся делом `card_stuck`.
    Карточка, у которой после фильтра сессии в хвосте нет ни одного события, тишиной
    не измеряется (T4): возраст от нуля времени поднял бы `high` только что
    стартовавшему воркеру. Профиль, pid, heartbeat и сессия читаются из `tasks` (Д4).
    """
    db = Path(s.cfg.kanban_db)
    if not db.is_file():
        s.source("worker", "skipped", "борды нет")
        return
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = _read_cards(con)
        finally:
            con.close()
    except sqlite3.Error as exc:
        s.source("worker", "error", f"борда не читается: {exc}")
        return
    running = [card for card in cards if str(card.get("status") or "") == "running"]
    if not running:
        s.source("worker", "ok", "идущих карточек: 0")
        return
    home = install_home()
    tails: dict[str, tuple[list[str] | None, str]] = {}
    read_ok = no_log = no_profile = no_events = silent = 0
    heartbeat_limit = SILENT_WORKER_HEARTBEAT_MINUTES * 60
    silence_limit = SILENT_WORKER_SILENCE_MINUTES * 60
    for card in running:
        profile = str(card.get("assignee") or "").strip()
        if not profile:
            no_profile += 1
            continue
        if profile not in tails:
            path = home / "profiles" / profile / "logs" / "agent.log"
            if not path.is_file():
                tails[profile] = (None, f"журнала профиля нет: {path.as_posix()}")
            else:
                try:
                    tails[profile] = (_tail_lines(path, WORKER_TAIL_LINES), "")
                except OSError as exc:
                    tails[profile] = (
                        None, f"журнал профиля не читается: {path.as_posix()}: {exc}")
        lines, reason = tails[profile]
        if lines is None:
            no_log += 1
            continue
        read_ok += 1
        session = _worker_session(card)
        last = 0.0
        for line in lines:
            if not _is_worker_event(line):
                continue
            stamp = _log_stamp(line)
            if stamp is None:
                continue
            tag = LOG_TAG_RE.match(line)
            tag_value = tag.group(1) if tag else ""
            # Д3: при известной сессии чужая метка не считается; строка без тега
            # считается всегда. Неизвестная сессия — считаются все строки профиля.
            if session and tag_value and tag_value != session:
                continue
            last = max(last, stamp)
        if last <= 0:
            no_events += 1
            continue
        heartbeat = _stamp(card.get("last_heartbeat_at"))
        if not (heartbeat > 0 and s.now - heartbeat <= heartbeat_limit):
            continue
        silence = s.now - last
        if silence <= silence_limit:
            continue
        silent += 1
        pid = card.get("worker_pid")
        pid_text = str(pid) if pid not in (None, "") else "—"
        moment = datetime.fromtimestamp(last).strftime("%d.%m.%Y %H:%M")
        s.add("silent_worker", str(card.get("id")),
              f"воркер молчит {int(silence // 60)} мин"
              f" (порог {SILENT_WORKER_SILENCE_MINUTES} мин), профиль {profile},"
              f" pid {pid_text}, последнее событие {moment}")
    if read_ok == 0:
        reasons = "; ".join(sorted({reason for lines, reason in tails.values()
                                    if lines is None}))
        if not reasons:
            reasons = f"профиль не указан у карточек: {no_profile}"
        s.source("worker", "skipped", reasons)
        return
    s.source("worker", "ok",
             f"идущих {len(running)}, журналов прочитано {read_ok}, без журнала {no_log},"
             f" без профиля {no_profile}, без событий {no_events}, молчащих {silent}")


def _src_stop_flags(s: _Scan) -> None:
    """Стоп-флаги планов старше `STOP_AGE_MINUTES` — забытый стоп, а не свежий.

    Возраст — по `st_mtime` (Ф6): `at` внутри файла — строка без epoch, разбирать её
    ради возраста значит зависеть от формата даты.
    """
    state_dir = Path(s.cfg.state_dir)
    if not state_dir.is_dir():
        s.source("stop_flags", "skipped", "каталога состояния нет")
        return
    flags = sorted(state_dir.glob("plan_*_stop.json"))
    stale = 0
    for path in flags:
        try:
            age = s.now - path.stat().st_mtime
        except OSError:
            continue
        if age <= STOP_AGE_MINUTES * 60:
            continue
        stale += 1
        plan = re.sub(r"^plan_|_stop\.json$", "", path.name)
        payload = _read_json(path)
        reason = str(payload.get("reason") or payload.get("source") or "")
        s.add("stop_stale", plan,
              f"стоп-флаг плана {plan} висит {_hours(age)} (предел {STOP_AGE_MINUTES} мин):"
              f" {reason[:80] or 'без причины'}")
    s.source("stop_flags", "ok", f"стоп-флагов {len(flags)}, старше {STOP_AGE_MINUTES} мин {stale}")


def _src_tick_lock(s: _Scan) -> None:
    """`tick.lock` с мёртвым pid: блокировку держит процесс, которого уже нет."""
    payload = state_io.holder(Path(s.cfg.state_dir))
    if not payload:
        s.source("tick_lock", "skipped", "блокировки нет")
        return
    pid = _stamp(payload.get("pid"))
    if _alive(pid):
        s.source("tick_lock", "ok", f"тик идёт, держит pid {pid}")
        return
    s.add("tick_lock_dead", state_io.LOCK_NAME,
          f"{state_io.LOCK_NAME} держит мёртвый pid {pid or 'не записан'}"
          f" (с {payload.get('at') or '?'})")
    s.source("tick_lock", "ok", "блокировка с мёртвым pid")


def _src_panel(s: _Scan) -> None:
    """Панель, которая запускалась (`ui.json`), но не отвечает.

    Метки нет — панель не запускалась, проверять нечего: иначе чистый проект на
    машине без панели получал бы симптом без всякой поломки.
    """
    marker = Path(s.cfg.repo) / ".pipeline" / "ui.json"
    if not marker.is_file():
        s.source("panel", "skipped", "панель не запускалась (нет .pipeline/ui.json)")
        return
    info = _read_json(marker)
    pid = _stamp(info.get("pid"))
    host = str(info.get("host") or "127.0.0.1")
    port = _stamp(info.get("port"))
    if not _alive(pid):
        s.add("panel_down", "ui",
              f"панель не работает: pid {pid or 'не записан'} мёртв (метка ui.json)")
        s.source("panel", "ok", "метка ui.json с мёртвым pid")
        return
    if not port:
        s.add("panel_down", "ui", f"панель с pid {pid} не указала порт в ui.json")
        s.source("panel", "ok", "в ui.json нет порта")
        return
    if not s.probe(host, port):
        s.add("panel_down", "ui", f"панель не отвечает на порту {port} (pid {pid})")
        s.source("panel", "ok", f"порт {port} не отвечает")
        return
    s.source("panel", "ok", f"панель отвечает на {host}:{port}")


def _src_git(s: _Scan) -> None:
    """Грязное рабочее дерево проекта: изменённые пути по `git status --porcelain`."""
    try:
        res = s.call(["git", "-C", str(Path(s.cfg.repo)), "status", "--porcelain"])
    except (OSError, subprocess.SubprocessError) as exc:
        s.source("git", "skipped", f"git недоступен: {exc}")
        return
    if res.returncode != 0:
        detail = " ".join(((res.stderr or res.stdout) or "").split())[:120]
        s.source("git", "skipped", f"git не отвечает ({res.returncode}): {detail}")
        return
    paths = [" ".join(line.split()) for line in (res.stdout or "").splitlines() if line.strip()]
    if not paths:
        s.source("git", "ok", "рабочее дерево чистое")
        return
    s.add("git_dirty", "repo", f"в рабочем дереве {len(paths)} изменённых путей: {_names(paths)}")
    s.source("git", "ok", f"изменённых путей {len(paths)}")


def _src_engine(s: _Scan) -> None:
    """Дрейф копии движка: маркер `ENGINE.sha256`, пропавшие файлы, отличие от пакета.

    Один симптом на причину, а не на файл (D6): имена файлов идут в `evidence`, иначе
    одна рассинхронизация давала бы до четырнадцати симптомов.
    """
    base = Path(s.cfg.repo) / ".pipeline"
    problems: list[str] = []
    missing = [name for name in sorted(config_mod.ENGINE_FILES)
               if not (base / name).is_file()]
    if missing:
        problems.append(f"в копии нет файла движка: {_names(missing)}")
    marker = base / "ENGINE.sha256"
    if marker.is_file() and not missing:
        try:
            text = marker.read_text(encoding="utf-8").strip()
        except OSError as exc:
            problems.append(f"маркер целостности не читается: {exc}")
            text = ""
        expected = text.split()[0].removeprefix("sha256:") if text else ""
        if not text:
            problems.append("маркер целостности пуст")
        elif expected:
            actual = engine_digest(base)
            if actual != expected:
                problems.append("движок изменён после установки:"
                                f" {actual[:12]} != {expected[:12]}")
    if s.plugin_dir is not None:
        package_engine = s.plugin_dir / "engine"
        if not package_engine.is_dir():
            problems.append("в пакете нет каталога engine")
        else:
            differs = [name for name in sorted(config_mod.ENGINE_FILES)
                       if (package_engine / name).is_file()
                       and (base / name).is_file()
                       and (package_engine / name).read_bytes() != (base / name).read_bytes()]
            if differs:
                problems.append(f"копия расходится с пакетом: {len(differs)} файла"
                                f" ({_names(differs)})")
    if problems:
        s.add("engine_drift", "engine", "; ".join(problems))
        s.source("engine", "ok", f"причин дрейфа {len(problems)}")
        return
    s.source("engine", "ok",
             "копия сходится с маркером" + ("" if s.plugin_dir else " (пакет не проверялся)"))


def _src_version(s: _Scan) -> None:
    """Версия движка проекта (`.pipeline/VERSION`) против версии пакета (`plugin.yaml`)."""
    if s.plugin_dir is None:
        s.source("version", "skipped", "нет --plugin-dir")
        return
    try:
        project_version = (Path(s.cfg.repo) / ".pipeline" / "VERSION").read_text(
            encoding="utf-8").strip()
    except OSError:
        s.source("version", "skipped", "маркера .pipeline/VERSION нет")
        return
    package_version = _plugin_version(s.plugin_dir / "plugin.yaml")
    if not package_version:
        s.source("version", "skipped", "в пакете нет plugin.yaml")
        return
    if project_version == package_version:
        s.source("version", "ok", f"версия {project_version}")
        return
    s.add("version_skew", "version",
          f"проект {project_version}, пакет {package_version} — hermes pipeline setup --upgrade")
    s.source("version", "ok", f"проект {project_version}, пакет {package_version}")


def _plugin_version(path: Path) -> str:
    """`version:` из `plugin.yaml` без PyYAML — тот же разбор, что у мастера установки."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return ""
    match = re.search(r"(?m)^version:\s*['\"]?([^'\"\s]+)", text)
    return match.group(1) if match else ""


def _src_skills(s: _Scan) -> None:
    """Роли пакета против `.hermes/skills/*/<роль>` проекта.

    Сравниваются только файлы пакета: свои файлы проекта расхождением не считаются
    (Ф12) — иначе проектный скилл считался бы поломкой установки.
    """
    if s.plugin_dir is None:
        s.source("skills", "skipped", "нет --plugin-dir")
        return
    roles_dir = s.plugin_dir / "roles"
    if not roles_dir.is_dir():
        s.source("skills", "skipped", "в пакете нет каталога roles")
        return
    roles = sorted(item.name for item in roles_dir.iterdir() if item.is_dir())
    skills_root = Path(s.cfg.repo) / ".hermes" / "skills"
    drifted = 0
    for role in roles:
        package_role = roles_dir / role
        installed = sorted(skills_root.glob(f"*/{role}"))
        if not installed:
            drifted += 1
            s.add("skills_drift", role, f"роль {role} не установлена в .hermes/skills")
            continue
        bad: list[str] = []
        for rel in _files(package_role):
            want = (package_role / rel).read_bytes()
            if any(not (target / rel).is_file() or (target / rel).read_bytes() != want
                   for target in installed):
                bad.append(rel)
        if bad:
            drifted += 1
            s.add("skills_drift", role,
                  f"роль {role} расходится с пакетом: файлов {len(bad)}"
                  f" ({_names(sorted(set(bad)), 3)})")
    s.source("skills", "ok", f"ролей в пакете {len(roles)}, расходятся {drifted}")


def _files(root: Path) -> list[str]:
    """Файлы каталога рекурсивно, относительно корня, без `__pycache__`."""
    out: list[str] = []
    for path in sorted(Path(root).rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if "__pycache__" in rel.parts:
            continue
        out.append(rel.as_posix())
    return out


#: Источник → функция. Порядок вывода задаёт `SOURCE_NAMES`, не этот словарь.
_SOURCES = {
    "cron": _src_cron,
    "board": _src_board,
    "attempts": _src_attempts,
    "dispatcher": _src_dispatcher,
    "worker": _src_worker,
    "stop_flags": _src_stop_flags,
    "tick_lock": _src_tick_lock,
    "panel": _src_panel,
    "git": _src_git,
    "engine": _src_engine,
    "version": _src_version,
    "skills": _src_skills,
}


# ───────────────────────────── внешние зависимости ─────────────────────────────

def _default_run(cmd: list[str], timeout: float):
    """`subprocess.run` с выключенным цветом: вывод cron разбирается текстом."""
    env = dict(os.environ)
    env["NO_COLOR"] = "1"
    return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, env=env)


def _default_probe(host: str, port: int) -> bool:
    """Живость панели: единственный сетевой обход сканера, только localhost."""
    url = f"http://{host}:{port}/api/health"
    try:
        with urllib.request.urlopen(url, timeout=PROBE_TIMEOUT) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


# ───────────────────── живость смотрителя: отметка и тишина (S4) ─────────────────────

def scan_mark_path(cfg: config_mod.Config) -> Path:
    """Путь отметки обхода: каталог состояния проекта, а не корень репозитория (C1)."""
    return Path(cfg.state_dir) / SCAN_FILE


def marks_path(cfg: config_mod.Config) -> Path:
    """Путь меток повтора симптома `keeper_silent` (Д5)."""
    return Path(cfg.state_dir) / MARKS_FILE


def mark_version(cfg: config_mod.Config) -> str:
    """Версия движка копии проекта из `.pipeline/VERSION`; файла нет — пустая строка.

    Читается тот же маркер, что и `_src_version`, но без `plugin_dir`: отметке нужна
    версия проекта, а не сверка с пакетом.
    """
    try:
        return (Path(cfg.repo) / ".pipeline" / "VERSION").read_text(
            encoding="utf-8").strip()
    except OSError:
        return ""


def write_scan_mark(cfg: config_mod.Config, now: float, *, symptoms: int = 0,
                    healed: int = 0) -> Path:
    """Записать отметку обхода — ровно шесть ключей, атомарно (C1, Д7).

    Пишется на каждом прогоне `scan()`, включая пустой: отметка — доказательство
    того, что смотритель жив, а не сообщение о находках.
    """
    path = scan_mark_path(cfg)
    state_io.save_json(path, {
        "ts": int(now),
        "at": datetime.fromtimestamp(float(now)).strftime(STAMP_FORMAT),
        "symptoms": int(symptoms),
        "healed": int(healed),
        "version": mark_version(cfg),
        "pid": os.getpid(),
    })
    return path


def update_scan_mark(cfg: config_mod.Config, *, symptoms: int,
                     healed: int) -> Path | None:
    """Дополнить существующую отметку счётчиками обхода (C8), не трогая момент скана.

    `ts`, `at`, `version` и `pid` остаются от скана: отметка доказывает скан, а не
    обход. Отметки нет — `None` и файл не создаётся: прогон с готовыми симптомами
    скана не делал, и следа «обход был только что» он оставлять не должен.
    """
    path = scan_mark_path(cfg)
    payload = _read_json(path)
    if not payload or "ts" not in payload:
        return None
    payload["symptoms"] = int(symptoms)
    payload["healed"] = int(healed)
    state_io.save_json(path, payload)
    return path


def _silence_marks(cfg: config_mod.Config) -> dict:
    """Метки повтора из `keeper_marks.json`; нет файла или мусор — пустой словарь."""
    marks = _read_json(marks_path(cfg))
    return marks if isinstance(marks, dict) else {}


def silence_due(cfg: config_mod.Config, now: float) -> bool:
    """Пора ли повторять симптом: метки нет, она битая или старше `SILENCE_REPEAT_HOURS`."""
    row = _silence_marks(cfg).get(str(cfg.project))
    ts = _stamp(row.get("ts")) if isinstance(row, dict) else 0
    return ts <= 0 or (float(now) - ts) >= SILENCE_REPEAT_HOURS * 3600


def mark_silence(cfg: config_mod.Config, now: float) -> Path:
    """Поставить метку повтора на адрес проекта, выкинув записи старше суток (Д5)."""
    path = marks_path(cfg)
    horizon = float(now) - MARKS_KEEP_HOURS * 3600
    marks = {key: row for key, row in _silence_marks(cfg).items()
             if isinstance(row, dict) and _stamp(row.get("ts")) >= horizon}
    marks[str(cfg.project)] = {
        "ts": int(now),
        "at": datetime.fromtimestamp(float(now)).strftime(STAMP_FORMAT),
    }
    state_io.save_json(path, marks)
    return path


def silence_minutes(cfg: config_mod.Config) -> int:
    """Порог тишины из `keeper.silence_minutes`; 0 — вид выключен (C3, Д3)."""
    data = getattr(cfg, "keeper", None)
    data = data if isinstance(data, dict) else {}
    value = data.get("silence_minutes")
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


def _check_silence(s: _Scan) -> None:
    """Симптом `keeper_silent`: прошлая отметка старше порога (C2–C5, Д3, Д4).

    Возраст считается по ПРОШЛОЙ отметке и до её перезаписи — иначе он всегда ноль.
    Отсутствие отметки симптомом не считается: свежая установка неотличима от
    стёртого файла, а шум дороже пропуска (Д4). Выключенный сторож — файл
    `keeper.off` либо порог `0` — молчит, отметка при этом пишется (C5).
    """
    threshold = silence_minutes(s.cfg)
    if threshold <= 0:
        return
    if (Path(s.cfg.state_dir) / OFF_MARKER).is_file():
        return
    payload = _read_json(scan_mark_path(s.cfg))
    ts = payload.get("ts") if isinstance(payload, dict) else None
    if isinstance(ts, bool) or not isinstance(ts, (int, float)):
        return
    minutes = int(max(0.0, s.now - float(ts)) // 60)
    if minutes <= threshold:
        return
    if not silence_due(s.cfg, s.now):
        return
    s.add("keeper_silent", str(s.cfg.project), f"последний обход {minutes} минут назад")
    mark_silence(s.cfg, s.now)


# ───────────────────────────── API шага ─────────────────────────────

def scan(cfg: config_mod.Config | None = None, *, plugin_dir: Path | str | None = None,
         now: float | None = None, run=None, probe=None, hermes: str | None = None) -> dict:
    """Собрать симптомы проекта и оставить отметку обхода (C1).

    Скан по-прежнему ничего не чинит и не переписывает: единственная запись —
    `keeper_last_scan.json` в каталоге состояния (Д1, Д9). Через эту функцию идут и
    CLI, и часовой обход, поэтому второго места записи нет.

    `plugin_dir` — каталог пакета плагина (`None` — источники `version`, `skills` и
    пакетная часть `engine` помечаются `skipped`); `now` — epoch для тестов;
    `run` — `(cmd, timeout) → объект с returncode/stdout/stderr` (через него идут `git`
    и `hermes`, поэтому тесты не зависят от PATH); `probe` — живость панели;
    `hermes` — путь к CLI (по умолчанию из PATH).
    """
    if cfg is None:
        cfg = config_mod.load()
    session = _Scan(
        cfg=cfg,
        plugin_dir=plugin_dir,
        now=time.time() if now is None else now,
        run=_default_run if run is None else run,
        probe=_default_probe if probe is None else probe,
        hermes=(shutil.which("hermes") or "hermes") if hermes is None else hermes,
    )
    for name in SOURCE_NAMES:
        try:
            _SOURCES[name](session)
        except Exception as exc:          # noqa: BLE001 - один сбой не отменяет остальных
            session.source(name, "error", f"сбой источника: {type(exc).__name__}: {exc}")
        if not session.has_source(name):
            # Молчаливая потеря проверки хуже строки в `sources`: источник обязан отчитаться.
            session.source(name, "error", "источник не отчитался о результате")
    # Живость (S4): возраст считается по ПРОШЛОЙ отметке, поэтому проверка идёт до
    # перезаписи. Отметку пишет сам скан — включая пустой (Д1, C1).
    _check_silence(session)
    try:
        write_scan_mark(cfg, session.now, symptoms=len(session.symptoms))
    except OSError as exc:  # отметка не должна ронять скан проекта
        print(f"WARNING: отметка обхода не записана: {exc}", file=sys.stderr)
    symptoms = sorted(session.symptoms, key=lambda item: (item["kind"], item["address"]))
    return {
        "project": str(cfg.project),
        "repo": Path(cfg.repo).resolve().as_posix(),
        "scanned_at": datetime.fromtimestamp(session.now).strftime("%d.%m.%Y %H:%M:%S"),
        "scanned_ts": int(session.now),
        "symptoms": symptoms,
        "sources": session.sources,
    }


def format_human(result: dict) -> str:
    """Человеческий вывод: шапка, строка на симптом, строка источников. Без цвета."""
    lines = [f"Проект {result.get('project')}: симптомов {len(result.get('symptoms') or [])}"]
    for item in result.get("symptoms") or []:
        lines.append(f"{item['severity']}  {item['kind']}  {item['address']} — {item['evidence']}")
    source_lines = ", ".join(
        f"{item['name']}={item['status']}"
        + (f" ({item['detail']})" if item["status"] != "ok" else "")
        for item in result.get("sources") or [])
    lines.append(f"источники: {source_lines}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """Точка входа процесса: `--scan [--json] [--plugin-dir PATH] [--project PATH]`.

    Коды возврата: `0` — сканирование выполнено (найденные симптомы — не ошибка),
    `2` — конфигурация не читается, `1` — непойманный сбой. Для cron (S4) ненулевой
    код означает «сканер сломан», а не «есть находки».
    """
    parser = argparse.ArgumentParser(
        prog="keeper_scan.py", description="Детерминированный сканер симптомов конвейера")
    parser.add_argument("--scan", action="store_true", help="собрать симптомы (по умолчанию)")
    parser.add_argument("--json", action="store_true", help="машинный вывод")
    parser.add_argument("--plugin-dir", default="", help="каталог пакета плагина")
    parser.add_argument("--project", default="", help="корень проекта")
    parser.add_argument("--hermes", default="", help="путь к CLI hermes")
    args = parser.parse_args(argv)
    if args.project:
        os.environ["PIPELINE_REPO"] = str(Path(args.project).expanduser().resolve())
    try:
        result = scan(plugin_dir=args.plugin_dir or None, hermes=args.hermes or None)
    except config_mod.ConfigError as exc:
        print(f"конфигурация не читается: {exc}", file=sys.stderr)
        return 2
    except Exception:                     # noqa: BLE001 - код 1: сканер сломан
        traceback.print_exc()
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json else format_human(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
