# -*- coding: utf-8 -*-
"""Починки смотрителя по белому списку, предохранители, часовой обход и находки (план 10, S3–S5).

Модуль берёт симптомы сканера (`keeper_scan.py`) и применяет закрытую таблицу
«вид → действие» (`ACTIONS`): снять мёртвый `tick.lock`, перезапустить упавшую
панель, привести движок и роли к пакету через `hermes pipeline setup --upgrade`,
снять зависшую попытку, поднять застрявшую карточку штатным диспетчером
(`queue_nudge`) и снять протухший инцидентный стоп-флаг (`stop_clear`).
Всё, чего в таблице нет, остаётся эскалацией: починки «по смыслу» нет.

Часовой обход (`--hourly`, S4) — один вход для cron-джобы: скан, починки белого
списка, карточка со скиллом `pipeline-keeper` на профиль `profiles.keeper`
(умолчание — `profiles.driver`) с JSON симптомов и отчётом, сообщение владельцу
при находке `severity=high`. Карточка заводится при находках в любом режиме
починок: `keeper.on` разрешает команды, а не извещение. Пустой скан не заводит
карточку вовсе — модель не будится на целом проекте. Обход не идёт, пока
держится живой `tick.lock` или на борде идёт карточка конвейера (`running` со
свежим heartbeat): две работы разом не запускаются.

Запускают его cron-часовой (S4) командой `python .pipeline/keeper_heal.py --hourly`
и роль `pipeline-keeper`, которая читает журнал. Своих решений о шагах, планах и
карточках шага модуль не принимает: вердикт, закрытие шага и строка журнала — не
работа смотрителя.

Что модуль пишет: только журнал `keeper.jsonl`, реестр находок `keeper-findings.md`
(строка на кодовый дефект, `atomic_write_text`), (по команде человека) маркеры
`keeper.on`/`keeper.off` в каталоге состояния проекта и — в режиме apply — одну
карточку на борде. Удаляет он ровно два файла в том же каталоге состояния: `tick.lock`,
и только если pid в полезной нагрузке мёртв (`lock_clear`), и `plan_<N>_stop.json` —
только у инцидентного стопа, когда адресный `gate.py --status` печатает «Решение: …
стоп-причина снята» (`stop_clear`; владельческий стоп и живая причина не снимаются
никогда). Код проекта, файлы пакета плагина, `pipeline.json`, `driven_plans` не
меняются никогда:
запретов здесь нет, просто нет таких действий — функция, которая правит движок,
в модуле отсутствует.

Импорты плоские (`import config as config_mod`, `import state_io`, `import keeper_scan`):
модуль копируется в `.pipeline/` проекта и запускается файлом, движок обязан работать
без установленного плагина. Зависимости — stdlib и CLI `hermes` из PATH.

Режим по умолчанию — dry-run: пока владелец не положил `state/keeper.on`, ни одна
внешняя команда не запускается и журнал не пишется. Файл `state/keeper.off` сильнее
подтверждения: он выключает починки целиком.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Плоский импорт: модуль запускают файлом (`python .pipeline/keeper_heal.py`) и он лежит
# рядом с остальными файлами движка в копии проекта.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as config_mod  # noqa: E402 - модуль рядом
import health  # noqa: E402 - модуль рядом: правило срока доклада (план 24, S2)
import keeper_scan  # noqa: E402 - модуль рядом: симптомы, живость pid, внешние вызовы
import observer  # noqa: E402 - модуль рядом: режим наблюдения (план 17, S9)
import registry  # noqa: E402 - модуль рядом: единственное место имени стоп-файла
import state_io  # noqa: E402 - модуль рядом: замок тика
import step_metrics  # noqa: E402 - модуль рядом: вид карточки из её ключа

# ───────────────────────────── константы шага ─────────────────────────────

JOURNAL_NAME = "keeper.jsonl"        # журнал починок: строка JSON на симптом
OFF_MARKER = "keeper.off"            # kill-switch: файл есть — починок нет
ON_MARKER = "keeper.on"              # подтверждение владельца: без файла только dry-run
MAX_HEALS_PER_HOUR = 3               # лимит действий в час
HEAL_WINDOW_SECONDS = 3600.0         # окно лимита
COOLDOWN_MINUTES = 120.0             # кулдаун на тот же symptom_id
RUN_TIMEOUT = 120.0                  # потолок одной внешней команды (обновление движка)
DETAIL_LIMIT = 200                   # длина `detail` в строке журнала

#: Ровно пять исходов: `planned` — dry-run, команда не запускалась; `found` — заведена
#: находка реестра (кодовый дефект), а это не починка (D2).
STATUSES = ("ok", "failed", "refused", "planned", "found")

REASON_OFF = "off"
REASON_BLACKLIST = "not_in_whitelist"
REASON_LIVE_TICK = "live_tick"
REASON_COOLDOWN = "cooldown"
REASON_LIMIT = "limit"
REASON_NO_HERMES = "no_hermes"
#: План 20, S2: политика необратимого действия и три отказа перепроверки по борде.
REASON_RECLAIM_DISABLED = "reclaim_disabled"
REASON_FRESH_ATTEMPT = "fresh_attempt"
REASON_NOTHING_TO_RECLAIM = "nothing_to_reclaim"
REASON_BOARD_UNREADABLE = "board_unreadable"
#: План 22, S1: отказы снятия стопа. `owner_stop` — владельческий флаг (снимает только
#: человек), `reason_alive` — инцидент ещё держится, `status_unreadable` — адресный
#: `--status` не дал строки «Решение:», проверить причину нечем.
REASON_OWNER_STOP = "owner_stop"
REASON_REASON_ALIVE = "reason_alive"
REASON_STATUS_UNREADABLE = "status_unreadable"

#: Условие снятия протухшего стопа — последняя строка «Решение:» адресного `--status`.
#: Строка «СТОП-ФЛАГ» условием быть не может: она печатается из того самого файла,
#: который действие удаляет (план 9 печатает и её, и «снята»). Живая причина сильнее
#: ушедшей: обе фразы в одном выводе — отказ.
STOP_REASON_GONE = "стоп-причина снята"
STOP_REASON_ALIVE = "инцидент ждёт устранения"
DECISION_PREFIX = "Решение:"

#: Ключ политики снятия попытки: `warn` (умолчание) — только уведомлять, `enforce` —
#: снимать. Читается сырым `cfg.state`: типизированный `_watchdog` знает только числа (Д9).
RECLAIM_POLICY_KEY = "reclaim_stalled"
RECLAIM_POLICY_ENFORCE = "enforce"

#: Ключ владельца «сколько починок можно»: явный ноль выключает смотрителя (Д5).
MAX_ACTIONS_KEY = "max_actions"

#: Подсказка владельцу для вида вне белого списка: у вида нет известной починки,
#: но строка называет выход, а не «вид вне белого списка».
KIND_HINTS = {
    # План 20, S5: диспетчер шлюза молчит, очередь `ready` непустая. Рестарт — решение
    # владельца (§Допущение 6 плана), поэтому вид вне белого списка, а строка смотрителя
    # называет команду: иначе владелец читает «вид вне белого списка» без выхода.
    "dispatch_stuck": ("диспетчер шлюза не поднимает воркеров: очередь ready непустая,"
                       " рестарт — `hermes gateway restart`"),
    # План 20, S6: карточка заблокирована и ждёт человека. Починки у вида нет —
    # разблокировка это решение владельца, — но строка называет выход, а не
    # «вид вне белого списка». Адресное уведомление шлёт `notify_blocked`.
    "card_blocked_owner": ("карточка заблокирована и ждёт решения владельца: разблокировать —"
                           " `hermes kanban --board <борда> unblock <id>`"),
    # План 24, S4: смотритель молчит дольше порога. Починки у вида нет (расписание
    # обхода — вне плагина), поэтому строка называет команду обхода, а не «вид вне
    # белого списка»: владельцу нужен выход, а не диагноз.
    "keeper_silent": ("смотритель молчит: обхода не было дольше порога — обход —"
                      " `hermes pipeline keeper --scan --now`"),
}

#: Белый список — единственный источник права на действие: вид → действие.
#: Ключи обязаны совпадать с `healable=True` в `keeper_scan.KIND_RULES`; соответствие
#: стережёт тест. Вид вне таблицы — отказ `not_in_whitelist`: пометка сканера
#: предварительная, таблица шага сильнее (и правку движка делает человек, а не модуль).
ACTIONS = {
    "tick_lock_dead": "lock_clear",
    "panel_down": "panel_restart",
    "engine_drift": "engine_upgrade",
    "version_skew": "engine_upgrade",
    "skills_drift": "engine_upgrade",
    # План 20, S2: незавершённая попытка дольше лимита роли и без heartbeat. Снятие
    # claim возвращает карточку в очередь; работа шага при этом не переписывается —
    # следующая попытка начинает с того же контракта и доказательств.
    "run_no_heartbeat": "reclaim_card",
    # План 22, S1: карточка висит в `ready` без claim и без воркера. Лечится не бордой
    # руками, а штатным диспетчером: он делает claim сам, поэтому успех проверяется
    # повторным чтением борды, а не кодом возврата.
    "ready_stranded": "queue_nudge",
    # План 22, S1: инцидентный стоп-флаг, чья причина уже ушла. Владельческий стоп
    # не снимается никогда (`owner_stop`), живая причина — `reason_alive`.
    "stop_stale": "stop_clear",
}

#: Порядок `results`: severity по убыванию, внутри — вид, затем адрес.
SEVERITY_ORDER = {"high": 0, "normal": 1, "low": 2}

#: Действия с внешней командой; `lock_clear` работает с файлом замка, `stop_clear` —
#: через `python gate.py --status` рядом с модулем, поэтому `hermes` ему не нужен.
COMMAND_ACTIONS = ("panel_restart", "engine_upgrade", "reclaim_card", "queue_nudge")

#: Умолчание порта панели — как у `step_pipeline/cli.py::cmd_ui`.
DEFAULT_UI_PORT = 8770


# ─────────────────── константы часового обхода (S4) ───────────────────

#: Скилл карточки: вид работы различает он, а не профиль (S1).
KEEPER_SKILL = "pipeline-keeper"

#: Потолок карточки, если `runtimes.keeper` не задан: обход — не шаг плана.
DEFAULT_KEEPER_RUNTIME = "30m"

#: Ключ своих карточек смотрителя и префикс ключей конвейера (D5): по первому
#: обход узнаёт себя, по второму — идущую работу.
KEEPER_KEY_PREFIX = "keeper:"
PLANLOOP_KEY_PREFIX = "planloop:"

#: Замок обхода — свой файл в каталоге состояния (D11): взять `tick.lock` значило бы
#: отключить все починки белого списка (`heal` отказывает при живом держателе), включая
#: снятие мёртвого замка. Форма нагрузки и признак протухания — как у `state_io`, имя
#: своё; правка `state_io` вне трёх путей шага (Г7).
KEEPER_LOCK_NAME = "keeper.lock"
KEEPER_LOCK_STALE = 1800.0

#: Окно «работа идёт сейчас», если `watchdog.heartbeat_fresh_minutes` не задан:
#: то же умолчание, что в шаблоне `pipeline.json`.
DEFAULT_FRESH_MINUTES = 30

CARD_TITLE_LIMIT = 90       # заголовок карточки — одна строка борды
NOTIFY_TEXT_LIMIT = 300     # сообщение владельцу — одна строка
NOTIFY_HIGH_LIMIT = 3       # сколько high-симптомов перечислять в сообщении

#: Приоритет карточки-симптома (план 23, S4): отчёт смотрителя не живёт в рабочей
#: очереди — он обгоняет шаговую карточку, а не стоит за ней (CONTEXT §8, F13: 95
#: карточек-симптомов за чужим слотом на борде `gapaudit`).
#: Замер борды `step-pipeline` 14.12.2026: шаговые карточки идут умолчанием борды `0`,
#: выше нуля на доске пять карточек — три конвейерные `1`–`3` (приоритет им поднимали
#: руками при разборе застрявших шагов) и две владельческие без ключа, обе `1`.
#: Отсюда `1`: минимальный шаг выше шагового нуля и не выше владельческого.
KEEPER_CARD_PRIORITY = 1

#: Вид симптома «карточку заблокировали и забыли» (план 20, S6) и журнал суточного
#: дедупа: `{"date": "ГГГГ-ММ-ДД", "ids": [symptom_id, …]}` в каталоге состояния.
#: Отметка ставится только при успешной отправке: иначе ночная пауза или сбой канала
#: съели бы уведомление навсегда (Д8). Смена даты обнуляет список.
BLOCKED_KIND = "card_blocked_owner"
NOTIFIED_NAME = "keeper-notified.json"

SEVERITY_HIGH = "high"

#: Причины пропуска прогона — значения `reason` в схеме §4.1.
REASON_KEEPER_RUNNING = "keeper_running"
REASON_TICK_RUNNING = "tick_running"
REASON_CONVEYOR_BUSY = "conveyor_busy"


# ─────────────────── константы маршрута находки (S5) ───────────────────

#: Вид симптома «кодовый дефект движка»: сканер его не производит (это ограничение S2),
#: он приходит переданным списком симптомов и уходит в реестр находок, а не в починку.
CODE_KIND = "code"

#: Реестр находок в каталоге состояния проекта (D3): `docs/reviews/` — чужой файл
#: ревьюера плана, а запись в отслеживаемый git делала бы дерево грязным.
FINDINGS_NAME = "keeper-findings.md"

#: Класс строки — из закрытого словаря `gate.FINDING_KINDS` (D5): `замысел` + `открыто`
#: означает «нужна правка кодом», то есть шаг плана.
FINDING_CLASS = "замысел"
FINDING_STATUS = "открыто"           # закрывает человек фактом правки, не смотритель
FINDING_STEP = "—"                   # дефект движка не принадлежит шагу плана (D4)
FINDING_TODO = ("правка движка шагом плана: устранить дефект по адресу"
                " и закрыть находку фактом правки")
FINDING_ACTION = "finding"           # имя действия в записи отчёта (D1)
FINDING_TOKEN = "симптом"            # хвост «Находки»: `(симптом 1a2b3c4d5e6f7a8b)` (D7)
REASON_NO_PROOF = "no_proof"         # находке не хватает адреса `путь:строка` или доказательства

#: Шапка реестра плана — буквальная копия `gate.FINDINGS_HEADER` (D4): своя шапка
#: разошлась бы с читателем движка, и `gate.load_findings` перестал бы находить таблицу.
#: Паритет копии стережёт тест.
FINDING_HEADER = ("ID", "Шаг", "Класс", "Находка", "Что сделать", "Статус")
FINDING_ID_RE = re.compile(r"F-?(\d+)")
ADDRESS_RE = re.compile(r".+:\d+")
FINDING_TITLE = "# Реестр находок смотрителя"
FINDING_NOTE = ("Файл ведёт движок (`keeper_heal.py`): строки дописываются прогоном,"
                " ручные правки перезаписываются.")
#: Разделитель ячеек — как у `gate._finding_cells`: `\|` внутри ячейки остаётся литералом.
_CELL_SPLIT_RE = re.compile(r"(?<!\\)\|")


# ───────────────────────────── состояние прогона ─────────────────────────────

@dataclass
class HealState:
    """Всё, что нужно одному прогону: конфигурация, режим и подменяемые зависимости."""

    cfg: config_mod.Config
    state_dir: Path
    plugin_dir: Path | None
    now: float
    mode: str                       # "off" | "apply" | "dry-run"
    hermes: str                     # путь к CLI; не найден — слово `hermes`
    hermes_found: bool
    run: Callable
    probe: Callable
    commit: str | None = None
    #: D7: обновление одно на прогон — исход первого вызова делится на всю группу.
    upgrade: tuple[str, str] | None = field(default=None)
    #: План 20, S2: замер возраста попытки по борде — один на прогон и адрес карточки.
    #: Им пользуются отчёт действия и текст `--reason`: второго чтения борды нет (Д2).
    measure: dict = field(default_factory=dict)

    @property
    def dry_run(self) -> bool:
        return self.mode != "apply"


# ───────────────────────────── маркеры и журнал ─────────────────────────────

def marker_path(state_dir, name: str) -> Path:
    """Путь маркера режима в каталоге состояния."""
    return Path(state_dir) / name


def journal_path(state_dir) -> Path:
    """Путь журнала починок в каталоге состояния."""
    return Path(state_dir) / JOURNAL_NAME


def read_journal(state_dir) -> list[dict]:
    """Записи журнала; битая строка пропускается и файл не переписывается (риск 6)."""
    try:
        lines = journal_path(state_dir).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines:
        if not line.strip():
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def append_journal(state_dir, line: dict) -> Path:
    """Дописать строку журнала: append, UTF-8, без перезаписи (журнал только растёт)."""
    path = journal_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(line, ensure_ascii=False) + "\n")
    return path


def _stamp(value: object) -> int:
    """Метка времени в epoch; кривое значение — 0 (журнал не должен ронять прогон)."""
    try:
        return int(value or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def heals_in_window(state_dir, now: float) -> int:
    """Сколько починок действительно запускалось за последний час (`ran: true`)."""
    return sum(1 for line in read_journal(state_dir)
               if line.get("ran") is True
               and str(line.get("result") or "") in ("ok", "failed")
               and now - _stamp(line.get("ts")) < HEAL_WINDOW_SECONDS)


def last_entry(state_dir, symptom_id: str) -> dict | None:
    """Последняя строка журнала по этому симптому (источник кулдауна)."""
    last: dict | None = None
    for line in read_journal(state_dir):
        if str(line.get("symptom_id") or "") != str(symptom_id):
            continue
        if last is None or _stamp(line.get("ts")) > _stamp(last.get("ts")):
            last = line
    return last


# ───────────────────────────── предохранители ─────────────────────────────

def live_tick_pid(state_dir) -> int:
    """pid живого тика из `tick.lock` или 0: под живым тиком починок нет."""
    payload = state_io.holder(Path(state_dir))
    if not payload:
        return 0
    pid = _stamp(payload.get("pid"))
    return pid if pid > 0 and keeper_scan._alive(pid) else 0


def _raw_state(cfg: config_mod.Config) -> dict:
    """Сырой `pipeline.json`: ключи, которых нет в типизированном `Config` (Ф8, Ф11)."""
    return cfg.state if isinstance(cfg.state, dict) else {}


def _reclaim_policy(cfg: config_mod.Config) -> str:
    """`watchdog.reclaim_stalled` сырым словарём: `enforce` или всё остальное (Д9)."""
    watchdog = _raw_state(cfg).get("watchdog")
    if not isinstance(watchdog, dict):
        return ""
    value = watchdog.get(RECLAIM_POLICY_KEY)
    return value.strip().lower() if isinstance(value, str) else ""


def _heals_disabled(cfg: config_mod.Config) -> bool:
    """Явный ноль `max_actions` — «починки выключены» (Д5).

    Проверяется значение ключа, а не `_int`: `_int(None) == 0`, и отсутствие ключа
    выключило бы починки всем проектам. `true`/`false` и мусор — прежнее поведение.
    """
    value = _raw_state(cfg).get(MAX_ACTIONS_KEY)
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value == 0
    if isinstance(value, str):
        return value.strip() == "0"
    return False


def _measure_attempt(symptom: dict, state: HealState) -> tuple[dict | None, str, str]:
    """Возраст текущей попытки по борде в момент действия (Д2).

    Возврат — `(замер, код причины, пояснение)`. Замер `None` значит «действовать
    нельзя»; код называет, почему:

    * `board_unreadable` — борды нет, она не читается или роль/предел не определились:
      возраст проверить нечем, слепое снятие запрещено;
    * `nothing_to_reclaim` — карточки нет на борде либо попытка завершена, а карточка
      не `running`;
    * `fresh_attempt` — возраст не больше предела роли: попытка жива, не трогаю.

    Замер `{card, number, age, limit}` переиспользуется строкой действия и `--reason`.
    """
    cfg = state.cfg
    address = str(symptom.get("address") or "")
    db = Path(cfg.kanban_db)
    if not db.is_file():
        return None, REASON_BOARD_UNREADABLE, f"борды нет: {db}"
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = keeper_scan._read_cards(con)
            runs = keeper_scan._read_runs(con)
        finally:
            con.close()
    except sqlite3.Error as exc:
        return None, REASON_BOARD_UNREADABLE, f"борда не читается ({db}): {exc}"
    card = next((item for item in cards if str(item.get("id")) == address), None)
    if card is None:
        return None, REASON_NOTHING_TO_RECLAIM, f"карточки {address} нет на борде"
    items = (runs or {}).get(address) or []
    open_runs = [run for run in items if _stamp(run.get("ended_at")) <= 0]
    started = 0
    number = 0
    if open_runs:
        current = max(open_runs, key=lambda run: (_stamp(run.get("started_at")),
                                                  _stamp(run.get("id"))))
        started = _stamp(current.get("started_at"))
        number = items.index(current) + 1
    elif str(card.get("status") or "") == "running":
        started = _stamp(card.get("started_at"))     # строки попытки нет, карточка идёт
    else:
        status = str(card.get("status") or "?")
        return (None, REASON_NOTHING_TO_RECLAIM,
                f"карточка {address} в статусе {status}: незавершённой попытки нет")
    kind = step_metrics.card_kind(card.get("idempotency_key"))
    role = config_mod.CARD_ROLE_BY_KIND.get(kind, "")
    runtimes = cfg.runtime_seconds if isinstance(cfg.runtime_seconds, dict) else {}
    grace = _int((cfg.watchdog or {}).get("run_deadline_grace_minutes"))
    limit = config_mod.run_deadline_seconds(runtimes, role, grace) if role else 0
    if started <= 0 or limit <= 0:
        return (None, REASON_BOARD_UNREADABLE,
                f"возраст попытки {address} проверить нечем: роль {role or '?'},"
                f" предел {limit}")
    age = max(0.0, state.now - started)
    measure = {"card": address, "number": number, "age": age, "limit": limit}
    if age <= limit:
        return (None, REASON_FRESH_ATTEMPT,
                f"попытка {number or 'без строки'} идёт {keeper_scan._hours(age)}"
                f" при пределе {keeper_scan._hours(limit)} — не трогаю")
    return measure, "", ""


def _queue_card(state: HealState, address: str) -> tuple[dict | None, str, str]:
    """Карточка борды с claim и воркером (только чтение): `(карточка, код, пояснение)`.

    Свой SELECT, а не `keeper_scan._read_cards`: тому нужны `id/status`, а перепроверке
    очереди — пара `claim_lock`/`worker_pid`, которой в его выборке нет (схема борды
    терпимая: нет колонок — `board_unreadable`, а не падение). Замер `None` значит
    «действовать нельзя», код называет, почему.
    """
    db = Path(state.cfg.kanban_db)
    if not db.is_file():
        return None, REASON_BOARD_UNREADABLE, f"борды нет: {db}"
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
            if not {"id", "status", "claim_lock", "worker_pid"} <= have:
                return (None, REASON_BOARD_UNREADABLE,
                        f"в таблице tasks борды {db} нет колонок claim_lock/worker_pid")
            row = con.execute("SELECT id, status, claim_lock, worker_pid FROM tasks"
                              " WHERE id = ?", (address,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error as exc:
        return None, REASON_BOARD_UNREADABLE, f"борда не читается ({db}): {exc}"
    if row is None:
        return None, REASON_NOTHING_TO_RECLAIM, f"карточки {address} нет на борде"
    pid = _stamp(row[3])
    card = {"id": str(row[0]), "status": str(row[1] or ""),
            "claim_lock": str(row[2] or ""), "worker_pid": pid,
            "worker_alive": keeper_scan._alive(pid)}
    return card, "", ""


def _measure_queue(symptom: dict, state: HealState) -> tuple[dict | None, str, str]:
    """Состояние карточки в `ready` в момент действия (Д5).

    Действие по «слепому» симптому запрещено: карточку могли взять между сканом и
    тиком. Отказы те же, что у снятия попытки:

    * `board_unreadable` — борды нет, она не читается или в `tasks` нет пары
      `claim_lock`/`worker_pid`: взяли ли карточку, проверить нечем;
    * `nothing_to_reclaim` — карточки нет либо её статус уже не `ready`;
    * `fresh_attempt` — `ready`, но claim непуст или воркер жив: карточку уже взяли.

    Возраст заново не пересчитывается: симптом уже назван сканером по порогу, а
    `dispatch` карточку не забирает сам — он лишь поднимает диспетчер.
    """
    address = str(symptom.get("address") or "")
    card, reason, detail = _queue_card(state, address)
    if card is None:
        return None, reason, detail
    if card["status"] != "ready":
        return (None, REASON_NOTHING_TO_RECLAIM,
                f"карточка {address} в статусе {card['status'] or '?'}: в очереди её нет")
    if card["claim_lock"] or card["worker_alive"]:
        who = (f"claim {card['claim_lock']}" if card["claim_lock"]
               else f"живой воркер {card['worker_pid']}")
        return (None, REASON_FRESH_ATTEMPT,
                f"карточку {address} уже взяли: {who} — не трогаю")
    measure = {"card": address, "status": card["status"]}
    return measure, "", ""


def stop_kind(stop: dict) -> str:
    """Вид стопа правилом стража (`gate.stop_kind`), а не вторым правилом рядом.

    Импорт ленивый: `gate.py` — весь страж на пять тысяч строк, а смотрителю нужна одна
    функция; цикла нет (`gate` не импортирует `keeper_heal`).
    """
    import gate as gate_mod
    return gate_mod.stop_kind(stop)


def _decision_line(text: str) -> str:
    """Последняя строка вывода `--status`, начинающаяся с «Решение:» (нет — пусто)."""
    lines = [line.strip() for line in str(text or "").splitlines()
             if line.strip().startswith(DECISION_PREFIX)]
    return lines[-1] if lines else ""


def guard(symptom: dict, state: HealState) -> tuple[str, str] | None:
    """Предохранители до действия: `(код причины, пояснение)` или `None`, если можно.

    Порядок один и тот же в dry-run и в apply: `off` → белый список → выключенные
    починки (`max_actions: 0`) → политика `reclaim_stalled` → владельческий стоп
    (читается из файла) → живой тик → кулдаун → лимит → перепроверка по борде (возраст
    попытки, очередь `ready`). Проверка CLI (`no_hermes`) стоит не здесь, а внутри
    действия: dry-run ничего не запускает, и отсутствие `hermes` ему безразлично.
    """
    if state.mode == "off":
        return REASON_OFF, (f"kill-switch: {OFF_MARKER} в каталоге состояния —"
                            " починки выключены владельцем")
    kind = str(symptom.get("kind") or "")
    if kind not in ACTIONS:
        hint = KIND_HINTS.get(kind)
        if hint:
            return REASON_BLACKLIST, hint
        return REASON_BLACKLIST, (f"вид {kind or '?'} вне белого списка починок:"
                                  f" {', '.join(sorted(ACTIONS))}")
    if _heals_disabled(state.cfg):
        return REASON_LIMIT, "починки выключены: max_actions=0"
    if kind == "run_no_heartbeat" and _reclaim_policy(state.cfg) != RECLAIM_POLICY_ENFORCE:
        plan = plan_action("reclaim_card", state, str(symptom.get("address") or ""))
        return (REASON_RECLAIM_DISABLED,
                f"{RECLAIM_POLICY_KEY} не enforce (умолчание warn): только уведомляю;"
                f" команда для человека: {plan.command}")
    # План 22, S1: владельческий стоп отсекается до кулдауна и лимита — по файлу, без
    # внешних команд. Флаг владельца не снимается никогда, даже если причина «ушла»:
    # решает человек, и строка называет ему команду. Нет файла — снимать нечего.
    if kind == "stop_stale":
        address = str(symptom.get("address") or "")
        try:
            stop_path = registry.stop_file_for(state.cfg, address)
        except registry.PlanNotFound:
            return (REASON_NOTHING_TO_RECLAIM,
                    f"адрес {address!r} не номер плана: стоп-файла нет")
        stop = _read_json(stop_path)
        if not stop:
            return (REASON_NOTHING_TO_RECLAIM,
                    f"стоп-флага {stop_path.name} нет: снимать нечего")
        if stop_kind(stop) == "owner":
            return (REASON_OWNER_STOP,
                    f"стоп-флаг {stop_path.name} владельческий: снимает только человек —"
                    f" python .pipeline/gate.py --plan {address} --resume")
    pid = live_tick_pid(state.state_dir)
    if pid:
        return REASON_LIVE_TICK, f"тик идёт: {state_io.LOCK_NAME} держит живой pid {pid}"
    entry = last_entry(state.state_dir, str(symptom.get("symptom_id") or ""))
    if entry is not None:
        age = state.now - _stamp(entry.get("ts"))
        if age <= COOLDOWN_MINUTES * 60:
            return (REASON_COOLDOWN,
                    f"кулдаун: симптом чинился {age / 60:.0f} мин назад,"
                    f" предел {COOLDOWN_MINUTES:.0f} мин")
    heals = heals_in_window(state.state_dir, state.now)
    if heals >= MAX_HEALS_PER_HOUR:
        return REASON_LIMIT, (f"лимит починок {MAX_HEALS_PER_HOUR}/час исчерпан:"
                              f" за час запущено {heals}")
    if kind == "run_no_heartbeat":
        measure, reason, detail = _measure_attempt(symptom, state)
        if measure is None:
            return reason, detail
        state.measure[str(measure["card"])] = measure
    if kind == "ready_stranded":
        measure, reason, detail = _measure_queue(symptom, state)
        if measure is None:
            return reason, detail
        state.measure[str(measure["card"])] = measure
    return None


# ───────────────────────────── действия ─────────────────────────────

@dataclass
class Plan:
    """Что действие сделало бы: команда (пустая у `lock_clear`) и адрес панели."""

    command: str = ""
    argv: list[str] = field(default_factory=list)
    host: str = ""
    port: int = 0


def _read_json(path: Path) -> dict:
    """Объект из JSON-файла; нет файла или мусор — пустой словарь."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _int(value: object) -> int:
    """Целое из значения конфигурации или метки; мусор — 0."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return 0


def panel_target(cfg: config_mod.Config) -> tuple[str, int]:
    """Адрес панели: `ui.json` → `ui_port` конфига → 8770; хост `ui.json` → 127.0.0.1.

    Порядок тот же, что у `hermes pipeline ui`: команда и проба обязаны смотреть на
    одну пару host/port, иначе успешный перезапуск выглядел бы как `failed` и съел бы
    кулдаун на тот же симптом.
    """
    info = _read_json(Path(cfg.repo) / ".pipeline" / "ui.json")
    host = str(info.get("host") or "127.0.0.1")
    port = _int(info.get("port")) or _int((cfg.state or {}).get("ui_port")) or DEFAULT_UI_PORT
    return host, port


def plan_action(action: str, state: HealState, address: str = "") -> Plan:
    """Команда действия: одна и та же в dry-run (показать) и в apply (запустить).

    `address` нужен `reclaim_card`: это id карточки, чью зависшую попытку снимают.
    """
    if action == "lock_clear":
        return Plan()
    if action == "reclaim_card":
        measure = state.measure.get(address) or {}
        if measure:
            tail = (f"попытка {measure['number'] or 'без строки'} идёт"
                    f" {keeper_scan._hours(measure['age'])} при пределе"
                    f" {keeper_scan._hours(measure['limit'])}")
        else:
            tail = "попытка без heartbeat дольше лимита роли"
        argv = [state.hermes, "kanban", "--board", str(state.cfg.board or ""),
                "reclaim", address, "--reason",
                f"смотритель: {tail} ({state.mode})"]
        return Plan(command=" ".join(argv), argv=argv)
    if action == "queue_nudge":
        argv = [state.hermes, "kanban", "--board", str(state.cfg.board or ""), "dispatch"]
        return Plan(command=" ".join(argv), argv=argv)
    if action == "stop_clear":
        # Та же пара «интерпретатор + соседний gate.py», что у `watchdog.plan_decisions`;
        # `hermes` этому действию не нужен, поэтому его нет в `COMMAND_ACTIONS`.
        gate_py = Path(__file__).resolve().parent / "gate.py"
        argv = [sys.executable, str(gate_py), "--plan", str(address or ""), "--status"]
        return Plan(command=" ".join(argv), argv=argv)
    if action == "panel_restart":
        host, port = panel_target(state.cfg)
        argv = [state.hermes, "pipeline", "ui", "--project", str(Path(state.cfg.repo)),
                "--detach", "--port", str(port), "--host", host]
        return Plan(command=" ".join(argv), argv=argv, host=host, port=port)
    argv = [state.hermes, "pipeline", "setup", "--project", str(Path(state.cfg.repo)),
            "--upgrade"]
    return Plan(command=" ".join(argv), argv=argv)


def _call(state: HealState, argv: list[str]):
    """Внешняя команда через подменяемый `run`; сбой запуска — `None`, не исключение."""
    try:
        return state.run(argv, RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None


def _tail(res) -> str:
    """Короткий хвост вывода команды для `detail`."""
    text = " ".join(((res.stderr or res.stdout) or "").split())
    return text[:120] or "без текста ошибки"


def clear_lock(state: HealState) -> tuple[str, str]:
    """Снять `tick.lock` с мёртвым pid; успех подтверждается повторным чтением замка."""
    path = Path(state.state_dir) / state_io.LOCK_NAME
    payload = state_io.holder(state.state_dir)
    if payload is None:
        return "failed", f"{state_io.LOCK_NAME} уже нет: снимать нечего"
    pid = _stamp(payload.get("pid"))
    if keeper_scan._alive(pid):
        return "failed", f"{state_io.LOCK_NAME} держит живой pid {pid}: чужой замок не снимаю"
    try:
        path.unlink()
    except FileNotFoundError:
        return "failed", f"{state_io.LOCK_NAME} исчез до снятия"
    except OSError as exc:
        return "failed", f"не смог снять {state_io.LOCK_NAME}: {exc}"
    if state_io.holder(state.state_dir) is not None:
        return "failed", f"{state_io.LOCK_NAME} остался после снятия: нужен человек"
    return "ok", f"{state_io.LOCK_NAME} мёртвого pid {pid or 'без pid'} снят"


def restart_panel(state: HealState, plan: Plan) -> tuple[str, str]:
    """Перезапустить панель и подтвердить успех пробой по той же паре host/port."""
    res = _call(state, plan.argv)
    if res is None:
        return "failed", "не смог запустить hermes pipeline ui"
    if res.returncode != 0:
        return "failed", f"hermes pipeline ui вышел с {res.returncode}: {_tail(res)}"
    if not state.probe(plan.host, plan.port):
        return "failed", f"код 0, но панель не отвечает на {plan.host}:{plan.port}"
    return "ok", f"панель отвечает на {plan.host}:{plan.port}"


def reclaim_card(state: HealState, plan: Plan, address: str = "") -> tuple[str, str, int | None]:
    """Снять зависшую попытку карточки: `hermes kanban reclaim <id>`.

    Смотритель лечит только вид `run_no_heartbeat` — попытку, которая идёт дольше
    лимита роли и молчит дольше надбавки. Снятие claim возвращает карточку в очередь
    диспетчера; работа не переписывается, следующая попытка идёт тем же контрактом.

    Возврат — `(результат, деталь, код возврата)`: код едет отдельным полем отчёта,
    а `detail` называет id, возраст попытки из замера по борде и хвост вывода.
    Ошибка команды — строка `failed`, а не исключение: проход продолжается.
    """
    card_id = address or (plan.argv[plan.argv.index("reclaim") + 1]
                          if "reclaim" in plan.argv else "")
    measure = state.measure.get(card_id) or {}
    age_value = measure.get("age")
    age = keeper_scan._hours(float(age_value)) if isinstance(age_value, (int, float)) \
        else "неизвестен"
    res = _call(state, plan.argv)
    if res is None:
        return "failed", f"карточка {card_id}: hermes kanban reclaim не запустился", None
    if res.returncode != 0:
        return ("failed",
                f"карточка {card_id}: kanban reclaim вышел с {res.returncode},"
                f" возраст {age}: {_tail(res)}",
                int(res.returncode))
    detail = f"карточка {card_id}: попытка освобождена, возраст {age}, код 0"
    if (res.stdout or "").strip() or (res.stderr or "").strip():
        detail += f": {_tail(res)}"
    return "ok", detail, 0


def queue_nudge(state: HealState, plan: Plan, address: str = "") -> tuple[str, str, int | None]:
    """Поднять застрявшую карточку штатным диспетчером и проверить эффект (Д6).

    `hermes kanban --board <борд> dispatch` карточку не берёт сам: claim делает
    диспетчер перед запуском воркера. Поэтому успех — не код 0, а изменившаяся борда:
    карточка ушла из `ready` либо у неё появился claim/живой воркер. Код 0 при карточке
    в `ready` без claim — `failed`: молчаливый нулевой подъём и есть та поломка, ради
    которой действие заведено.

    Возврат — `(результат, деталь, код возврата)`, как у `reclaim_card`: код едет
    отдельным полем отчёта, ошибка команды — строка, а не исключение.
    """
    res = _call(state, plan.argv)
    if res is None:
        return "failed", f"карточка {address}: hermes kanban dispatch не запустился", None
    code = int(res.returncode)
    if code != 0:
        return ("failed",
                f"карточка {address}: kanban dispatch вышел с {code}: {_tail(res)}", code)
    card, _reason, detail = _queue_card(state, address)
    if card is None:
        return ("failed",
                f"карточка {address}: код 0, но борда не перечиталась — {detail}", 0)
    if card["status"] != "ready" or card["claim_lock"] or card["worker_alive"]:
        return ("ok",
                f"карточка {address}: диспетчер взял её в работу"
                f" (статус {card['status'] or '?'}), код 0", 0)
    return ("failed",
            f"карточка {address}: код 0, но диспетчер карточку не взял —"
            f" она по-прежнему в ready без claim: {_tail(res)}", 0)


def stop_clear(state: HealState, plan: Plan, address: str = "") -> tuple[str, str, int | None, str]:
    """Снять протухший инцидентный стоп-флаг и подтвердить эффект (Д3).

    Порядок условий fail-safe: отказ сильнее действия. Владельческий стоп отсечён ещё
    в `guard` по файлу; здесь — адресный `--status`: «инцидент ждёт устранения» сильнее
    «стоп-причина снята»; нет ни той, ни другой строки, код не 0 или вывод пуст —
    `status_unreadable`, флаг остаётся. Удаление флага подтверждается повторным чтением,
    как у `clear_lock`.

    Возврат — `(результат, деталь, код возврата, причина отказа)`: `reason` у отказа
    машинный (`heal_one` кладёт его в строку отчёта), пояснение — в `detail`.
    """
    try:
        path = registry.stop_file_for(state.cfg, str(address))
    except registry.PlanNotFound:
        return ("refused", f"адрес {address!r} не номер плана: стоп-файла нет",
                None, REASON_STATUS_UNREADABLE)
    if not path.is_file():
        return "failed", f"стоп-флага {path.name} уже нет: снимать нечего", None, ""
    res = _call(state, plan.argv)
    if res is None:
        return "failed", f"{path.name}: gate.py --status не запустился", None, ""
    code = int(res.returncode)
    text = res.stdout or ""
    if code != 0 or not text.strip():
        empty = "вывод пуст" if not text.strip() else _tail(res)
        return ("refused", f"{path.name}: --status не прочитался (код {code}): {empty}",
                code, REASON_STATUS_UNREADABLE)
    line = _decision_line(text)
    if STOP_REASON_ALIVE in line:
        return ("refused", f"{path.name}: причина жива — {line}", code, REASON_REASON_ALIVE)
    if STOP_REASON_GONE not in line:
        return ("refused", f"{path.name}: строка «Решение:» не названа:"
                f" {line or 'нет строки'} — флаг не трогаю", code, REASON_STATUS_UNREADABLE)
    try:
        path.unlink()
    except FileNotFoundError:
        return "failed", f"{path.name} исчез до снятия", code, ""
    except OSError as exc:
        return "failed", f"не смог снять {path.name}: {exc}", code, ""
    if path.exists():
        return "failed", f"{path.name} остался после снятия: нужен человек", code, ""
    return "ok", f"{path.name}: причина ушла, стоп-флаг снят ({line})", code, ""


def upgrade_engine(state: HealState, plan: Plan) -> tuple[str, str, bool]:
    """Обновить движок и роли; вторая и следующие попытки переиспользуют исход первой.

    Возврат — `(результат, деталь, запускалась ли команда)`: флаг `ran` уходит в
    журнал, и лимит в час считает только `ran: true` — три симптома одного
    обновления не съедают три слота из трёх (D7).
    """
    if state.upgrade is not None:
        outcome, detail = state.upgrade
        if outcome == "ok":
            return "ok", "выполнено тем же обновлением", False
        return "failed", f"тем же обновлением: {detail}", False
    res = _call(state, plan.argv)
    if res is None:
        result = ("failed", "не смог запустить hermes pipeline setup --upgrade")
    elif res.returncode != 0:
        result = ("failed", f"setup --upgrade вышел с {res.returncode}: {_tail(res)}")
    else:
        result = ("ok", "движок и роли приведены к пакету")
    state.upgrade = result
    return result[0], result[1], True


def _commit(state: HealState) -> str:
    """HEAD проекта через подменяемый `run`; git недоступен — пустая строка."""
    if state.commit is not None:
        return state.commit
    state.commit = ""
    res = _call(state, ["git", "-C", str(Path(state.cfg.repo)), "rev-parse", "HEAD"])
    if res is not None and res.returncode == 0:
        lines = (res.stdout or "").strip().splitlines()
        state.commit = lines[0].strip()[:40] if lines else ""
    return state.commit


def _journal_line(record: dict, state: HealState, ran: bool) -> dict:
    """Строка журнала: время, симптом, действие, `ran`, результат, коммит (D7)."""
    detail = " ".join(str(record["detail"]).split())[:DETAIL_LIMIT]
    return {
        "ts": int(state.now),
        "at": datetime.fromtimestamp(state.now).strftime("%d.%m.%Y %H:%M:%S"),
        "symptom_id": record["symptom_id"],
        "kind": record["kind"],
        "action": record["action"],
        "ran": bool(ran),
        "result": record["status"],
        "detail": detail,
        "commit": _commit(state),
    }


# ───────────────────────────── один симптом ─────────────────────────────

def _record(symptom: dict) -> dict:
    """Каркас строки отчёта: поля схемы §1.7 со значениями по умолчанию."""
    return {
        "symptom_id": str(symptom.get("symptom_id") or ""),
        "kind": str(symptom.get("kind") or ""),
        "address": str(symptom.get("address") or ""),
        "severity": str(symptom.get("severity") or ""),
        "action": "",
        "status": "refused",
        "reason": "",
        "detail": "",
        "command": "",
        # Код возврата внешней команды: у строки действия — целое, у прочих — отсутствие
        # кода (`None`), чтобы поле было у каждой строки (план 20, S2, Д7).
        "returncode": None,
    }


def _refuse(record: dict, reason: str, detail: str) -> dict:
    """Отказ: права на действие нет, значит нет и команды."""
    record.update(status="refused", reason=reason, detail=detail)
    return record


# ─────────────────── маршрут кодового дефекта: реестр находок (S5) ───────────────────

def findings_path(state_dir) -> Path:
    """Путь реестра находок в каталоге состояния проекта (D3, как `journal_path`)."""
    return Path(state_dir) / FINDINGS_NAME


class FindingsError(Exception):
    """Реестр находок не читается: нет шапки таблицы или строка не той формы (Т6)."""


def _finding_cells(line: str) -> list[str]:
    """Ячейки строки markdown-таблицы; `\\|` внутри ячейки — литерал (как у `gate`)."""
    body = str(line).strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|") and not body.endswith("\\|"):
        body = body[:-1]
    return [cell.replace("\\|", "|").strip() for cell in _CELL_SPLIT_RE.split(body)]


def _merge_extra_cells(cells: list[str]) -> list[str]:
    """Склейка лишних ячеек строго по правилу движка (план 23 S1, решение Д2).

    Читатель смотрителя обязан видеть реестр теми же глазами, что страж: иначе строка с
    дописанной шестой колонкой `Закрыто: …` валила бы починку, хотя страж её уже читает
    (находка F1 ревью 23-S1). Само правило не дублируется — берётся `gate._merge_extra_cells`;
    импорт внутри функции: `observer` тянет этот модуль, а `gate` — самый тяжёлый файл движка.
    """
    import gate as gate_mod                                  # noqa: PLC0415 - ленивый импорт

    return gate_mod._merge_extra_cells(list(cells), FINDING_HEADER, gate_mod.FINDING_STATUSES)


def parse_registry(text: str) -> list[dict]:
    """Строки реестра по порядку: `{"id", "number", "cells", "line"}`.

    Пустой текст — пустой список (файла ещё нет). Без шапки непустой файл — `FindingsError`:
    «реестр не читается» и «находок нет» — разные факты, и молча стереть чужой файл нельзя.
    Полного разбора с валидацией классов здесь и нет (D4): для номера и дедупа достаточно
    шапки, `F`-номеров и токена симптома; строгость проверяет читатель движка в тесте.
    """
    if not str(text).strip():
        return []
    lines = str(text).splitlines()
    start = None
    for index, line in enumerate(lines):
        if tuple(_finding_cells(line)) == FINDING_HEADER:
            start = index + 1
            break
    if start is None:
        raise FindingsError("нет шапки таблицы находок")
    rows: list[dict] = []
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            continue
        cells = _finding_cells(line)
        if all(cell and set(cell) <= set("-: ") for cell in cells):
            continue                                  # строка-разделитель
        if len(cells) < len(FINDING_HEADER):
            raise FindingsError(f"строка с {len(cells)} ячейками вместо {len(FINDING_HEADER)}")
        if len(cells) > len(FINDING_HEADER):
            # Тот же класс, что чинил шаг 23-S1 у читателя движка: лишняя колонка
            # `Закрыто: …` не повод отказывать — страж такую строку уже читает, и
            # смотритель обязан видеть реестр его глазами, иначе починка встанет.
            cells = _merge_extra_cells(cells)
        match = FINDING_ID_RE.fullmatch(cells[0])
        if match is None:
            raise FindingsError(f"идентификатор {cells[0]!r} не вида F<число>")
        rows.append({"id": f"F{int(match.group(1))}", "number": int(match.group(1)),
                     "cells": cells, "line": "| " + " | ".join(cells) + " |"})
    return rows


def _escape_cell(value: object) -> str:
    """Ячейка таблицы: `|` → `/`, переводы строк → пробелы (как `gate.findings_table`)."""
    return str(value or "").replace("|", "/").replace("\n", " ").strip()


def finding_cells(number: int, symptom: dict) -> list[str]:
    """Ячейки новой строки в порядке `FINDING_HEADER` (D4).

    Токен `(симптом <id>)` едет хвостом «Находки»: отдельной колонки под ключ дедупа в
    реестре плана нет (D7), а дедуп по адресу ломался бы от правки формулировки.
    """
    address = str(symptom.get("address") or "")
    evidence = " ".join(str(symptom.get("evidence") or "").split())
    return [f"F{number}", FINDING_STEP, FINDING_CLASS,
            _escape_cell(f"{address}: {evidence} {_token_of(symptom)}"),
            _escape_cell(FINDING_TODO), FINDING_STATUS]


def _finding_line(number: int, symptom: dict) -> str:
    """Строка таблицы: `| F7 | — | замысел | … | … | открыто |`."""
    return "| " + " | ".join(finding_cells(number, symptom)) + " |"


def _registry_doc(rows: list[str]) -> str:
    """Текст нового реестра: заголовок, пояснение одной строкой и таблица."""
    return "\n".join([FINDING_TITLE, "", FINDING_NOTE, "",
                      "| " + " | ".join(FINDING_HEADER) + " |",
                      "|" + "|".join("---" for _ in FINDING_HEADER) + "|",
                      *rows]) + "\n"


def _read_registry(path: Path) -> str:
    """Текст реестра; файла нет — пустая строка (его создаст запись)."""
    try:
        return Path(path).read_text(encoding="utf-8")
    except FileNotFoundError:
        return ""


def registry_rows(state_dir) -> tuple[Path, list[dict]]:
    """Путь и строки реестра; битый файл — `FindingsError`, а не «пустой реестр»."""
    path = findings_path(state_dir)
    return path, parse_registry(_read_registry(path))


def _token_of(symptom: dict) -> str:
    """Токен дедупа: `(симптом <symptom_id>)` — 16 hex от `проект|вид|адрес` (D7)."""
    return f"({FINDING_TOKEN} {symptom.get('symptom_id') or ''})"


def preview_finding(state_dir, symptom: dict) -> dict:
    """Что записалось бы: `{"id", "path", "known"}`; ничего не пишет (Т3).

    Реестр при dry-run читается, чтобы `detail` сказал правду: «записал бы находку F2»
    или «находка F1 уже в реестре». Битый реестр — `FindingsError`, как и в apply.
    """
    path, rows = registry_rows(state_dir)
    token = _token_of(symptom)
    for row in rows:
        if token in row["line"]:
            return {"id": row["id"], "path": path, "known": True}
    return {"id": f"F{max((row['number'] for row in rows), default=0) + 1}",
            "path": path, "known": False}


def add_finding(state_dir, symptom: dict) -> dict:
    """Записать находку: `{"id", "path", "added"}`; повтор по токену — прежняя строка (D7).

    Запись — только `state_io.atomic_write_text` (Ф10): реестр либо старый целиком, либо
    новый целиком. Битый реестр — `FindingsError` до записи: данные не перезаписываются.
    """
    path, rows = registry_rows(state_dir)
    token = _token_of(symptom)
    for row in rows:
        if token in row["line"]:
            return {"id": row["id"], "path": path, "added": False}
    number = max((row["number"] for row in rows), default=0) + 1
    line = _finding_line(number, symptom)
    text = _read_registry(path)
    state_io.atomic_write_text(path, text.rstrip("\n") + "\n" + line + "\n"
                               if text.strip() else _registry_doc([line]))
    return {"id": f"F{number}", "path": path, "added": True}


def heal_code(symptom: dict, state: HealState) -> dict:
    """Один кодовый симптом: отказ, план или строка реестра; команд не запускает (D8).

    Предохранители белого списка сюда не приходят (D1): находка не трогает проект и не
    пишет журнал починок, а от повторов защищена дедупом по `symptom_id`. Kill-switch
    остаётся абсолютным: `off` — отказ, файл не пишется.
    """
    record = _record(symptom)
    record["action"] = FINDING_ACTION
    record["finding"] = {"id": "", "path": "", "added": False}
    if state.mode == "off":
        return _refuse(record, REASON_OFF,
                       f"kill-switch: {OFF_MARKER} в каталоге состояния —"
                       " находки выключены владельцем")
    relative = state.cfg.rel(findings_path(state.state_dir))
    address = str(symptom.get("address") or "")
    missing: list[str] = []
    if not ADDRESS_RE.fullmatch(address):
        missing.append(f"адрес вида путь:строка (пришёл {address or 'пустой'})")
    if not str(symptom.get("evidence") or "").strip():
        missing.append("доказательство (evidence пустое)")
    if missing:
        return _refuse(record, REASON_NO_PROOF, "находке не хватает: " + ", ".join(missing))
    try:
        if state.dry_run:
            plan = preview_finding(state.state_dir, symptom)
            record["finding"] = {"id": plan["id"], "path": relative, "added": False}
            says = (f"находка {plan['id']} уже в реестре" if plan["known"]
                    else f"записал бы находку {plan['id']}")
            record.update(status="planned", detail=f"{says}: {relative}")
            return record
        written = add_finding(state.state_dir, symptom)
    except (FindingsError, OSError) as exc:
        record.update(status="failed",
                      detail=f"реестр находок не перезаписан ({relative}): {exc}")
        return record
    record["finding"] = {"id": written["id"], "path": relative, "added": written["added"]}
    tail = "заведена" if written["added"] else "уже в реестре"
    record.update(status="found", detail=f"находка {written['id']} {tail}: {relative}")
    return record


def heal_one(symptom: dict, state: HealState) -> dict:
    """Один симптом: кодовый дефект — находка, остальное — предохранители и действие."""
    if str(symptom.get("kind") or "") == CODE_KIND:
        return heal_code(symptom, state)
    record = _record(symptom)
    blocked = guard(symptom, state)
    if blocked is not None:
        return _refuse(record, blocked[0], blocked[1])
    action = ACTIONS[record["kind"]]
    record["action"] = action
    plan = plan_action(action, state, str(record.get("address") or ""))
    record["command"] = plan.command
    if state.dry_run:
        record.update(status="planned",
                      detail=f"выполнил бы {action}" + (f": {plan.command}" if plan.command else ""))
        return record
    if action in COMMAND_ACTIONS and not state.hermes_found:
        return _refuse(record, REASON_NO_HERMES, "CLI hermes не найден в PATH")
    ran = True
    if action == "lock_clear":
        status, detail = clear_lock(state)
    elif action == "panel_restart":
        status, detail = restart_panel(state, plan)
    elif action == "reclaim_card":
        status, detail, record["returncode"] = reclaim_card(
            state, plan, str(record.get("address") or ""))
    elif action == "queue_nudge":
        status, detail, record["returncode"] = queue_nudge(
            state, plan, str(record.get("address") or ""))
    elif action == "stop_clear":
        status, detail, record["returncode"], refusal = stop_clear(
            state, plan, str(record.get("address") or ""))
        if refusal:
            record["reason"] = refusal
    else:
        status, detail, ran = upgrade_engine(state, plan)
    record.update(status=status, detail=detail)
    if status in ("ok", "failed"):
        append_journal(state.state_dir, _journal_line(record, state, ran))
    return record


# ───────────────────────────── API шага ─────────────────────────────

def mode_of(state_dir, dry_run: bool | None = None) -> str:
    """Режим прогона по маркерам (D5): `off` сильнее `on`, без `on` — dry-run.

    `dry_run=True` принудительно включает dry-run; `dry_run=False` не делает apply
    вопреки маркерам — подтверждение владельца это файл `keeper.on`, а не флаг.
    """
    if marker_path(state_dir, OFF_MARKER).is_file():
        return "off"
    confirmed = marker_path(state_dir, ON_MARKER).is_file()
    return "apply" if confirmed and dry_run is not True else "dry-run"


def _order(symptoms: list[dict]) -> list[dict]:
    """Порядок `results`: severity по убыванию, внутри — вид, затем адрес."""
    return sorted(symptoms, key=lambda item: (SEVERITY_ORDER.get(str(item.get("severity")), 3),
                                              str(item.get("kind") or ""),
                                              str(item.get("address") or "")))


def heal(cfg: config_mod.Config | None = None, symptoms: list[dict] | None = None, *,
         plugin_dir=None, now: float | None = None, run=None, probe=None,
         hermes: str | None = None, dry_run: bool | None = None) -> dict:
    """Применить белый список к симптомам и отчитаться по каждому.

    `symptoms=None` — скан делается здесь же теми же зависимостями, что у сканера;
    переданный список берётся как есть (точка инъекции для тестов и для S5).
    `dry_run=None` — режим по маркерам; `True` — принудительный dry-run.
    `plugin_dir` — каталог пакета плагина: сканеру он нужен для источников версии и
    ролей, модулю — чтобы понимать, что пакет на месте.
    """
    if cfg is None:
        cfg = config_mod.load()
    moment = time.time() if now is None else float(now)
    package = keeper_scan._package_root(plugin_dir) if plugin_dir else None
    run_fn = keeper_scan._default_run if run is None else run
    probe_fn = keeper_scan._default_probe if probe is None else probe
    found = shutil.which("hermes") if hermes is None else (hermes or None)
    state_dir = Path(cfg.state_dir)
    state = HealState(
        cfg=cfg,
        state_dir=state_dir,
        plugin_dir=package,
        now=moment,
        mode=mode_of(state_dir, dry_run),
        hermes=found or "hermes",
        hermes_found=bool(found),
        run=run_fn,
        probe=probe_fn,
    )
    if symptoms is None:
        symptoms = keeper_scan.scan(cfg, plugin_dir=package, now=moment, run=run_fn,
                                    probe=probe_fn, hermes=hermes)["symptoms"]
    results = [heal_one(symptom, state) for symptom in _order(list(symptoms or []))]
    counts = {name: sum(1 for item in results if item["status"] == name) for name in STATUSES}
    return {
        "project": str(cfg.project),
        "repo": Path(cfg.repo).resolve().as_posix(),
        "healed_at": datetime.fromtimestamp(moment).strftime("%d.%m.%Y %H:%M:%S"),
        "healed_ts": int(moment),
        "mode": state.mode,
        "dry_run": state.dry_run,
        "results": results,
        "counts": counts,
        "journal": cfg.rel(journal_path(state_dir)),
    }


# ───────────────────────────── часовой обход (S4) ─────────────────────────────

def keeper_profile(cfg: config_mod.Config) -> str:
    """Исполнитель карточки обхода (D4): `profiles.keeper`, иначе `profiles.driver`.

    Поля для `profiles.keeper` в `Config` нет (Ф9), поэтому ключ читается из сырого
    `cfg._raw`. Имя, которого нет в `config_mod.known_profiles(cfg)`, — опечатка
    владельца: карточка с таким исполнителем не доставляется вовсе, поэтому берётся
    драйвер, а владелец видит строку в stderr. Пустой драйвер — `ConfigError`
    (код 2): карточки без исполнителя не бывает.
    """
    raw = cfg.state if isinstance(cfg.state, dict) else {}
    profiles = raw.get("profiles") if isinstance(raw.get("profiles"), dict) else {}
    value = (profiles or {}).get("keeper")
    name = value.strip() if isinstance(value, str) else ""
    driver = str(cfg.driver or "").strip()
    if not driver:
        raise config_mod.ConfigError(
            "нет исполнителя карточки смотрителя: profiles.driver не задан")
    if not name:
        return driver
    # Своё значение `known_profiles` тоже считает объявленным (оно лежит в `profiles`),
    # поэтому из набора вычитается вклад самого ключа: иначе проверка не проверяла бы
    # ничего и любая опечатка уходила бы в карточку несуществующему профилю.
    own = {str(item).strip() for key, item in (profiles or {}).items() if key == "keeper"}
    declared = (set(config_mod.known_profiles(cfg)) - own) | {driver}
    if name in declared:
        return name
    print(f"[keeper] профиль {name} из profiles.keeper не объявлен в конфиге"
          f" — карточка идёт на {driver}", file=sys.stderr)
    return driver


def keeper_runtime(cfg: config_mod.Config) -> str:
    """Потолок карточки: `runtimes.keeper` из сырого конфига, умолчание 30m (Ф9)."""
    raw = cfg.state if isinstance(cfg.state, dict) else {}
    runtimes = raw.get("runtimes") if isinstance(raw.get("runtimes"), dict) else {}
    value = (runtimes or {}).get("keeper")
    name = value.strip() if isinstance(value, str) else ""
    return name or DEFAULT_KEEPER_RUNTIME


def fresh_window(cfg: config_mod.Config) -> float:
    """Окно «работа идёт сейчас» в секундах: `watchdog.heartbeat_fresh_minutes`."""
    data = cfg.watchdog if isinstance(cfg.watchdog, dict) else {}
    minutes = _int(data.get("heartbeat_fresh_minutes"))
    return (minutes if minutes > 0 else DEFAULT_FRESH_MINUTES) * 60


def card_in_board(cfg: config_mod.Config, card_id: str) -> bool | None:
    """Есть ли карточка на борде: `True`/`False`, `None` — проверить нечем.

    Проверка повторяет урок `_create_card` стража: id из вывода CLI — ещё не
    карточка. Борды нет или она не читается — `None`: смотритель не выдумывает
    сбой из недоступной проверки, но и не выдаёт непроверенное за успех.
    """
    db = Path(cfg.kanban_db)
    if not card_id or not db.is_file():
        return None
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            row = con.execute("SELECT 1 FROM tasks WHERE id = ?", (str(card_id),)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return row is not None


def conveyor_busy(cfg: config_mod.Config, now: float | None = None) -> tuple[bool, str]:
    """Идёт ли карточка конвейера прямо сейчас (D5): `(да/нет, описание для лога)`.

    «Идёт» — ровно `running` со свежим heartbeat не старше
    `watchdog.heartbeat_fresh_minutes`. `todo`/`ready`/`blocked` — очередь, а не
    работа: висящая карточка как раз и есть самый важный симптом смотрителя, и
    запрещать из-за неё обход значило бы терять находку. Считаются только карточки
    с ключом `planloop:`; `running` без heartbeat окно не включает.

    Борды нет или схема чужая — `(False, "")`: обход продолжается, а причину назовёт
    сканер источником `board`.
    """
    moment = time.time() if now is None else float(now)
    db = Path(cfg.kanban_db)
    if not db.is_file():
        return False, ""
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = keeper_scan._read_cards(con)
            have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
            keys: dict[str, str] = {}
            if "idempotency_key" in have:
                for card_id, key in con.execute("SELECT id, idempotency_key FROM tasks"):
                    keys[str(card_id)] = str(key or "")
        finally:
            con.close()
    except sqlite3.Error:
        return False, ""
    window = fresh_window(cfg)
    for card in cards:
        card_id = str(card.get("id") or "")
        if not keys.get(card_id, "").startswith(PLANLOOP_KEY_PREFIX):
            continue
        if str(card.get("status") or "") != "running":
            continue
        heartbeat = _stamp(card.get("last_heartbeat_at")) or _stamp(card.get("last_event"))
        if heartbeat <= 0 or moment - heartbeat > window:
            continue
        age = max(0, int(moment - heartbeat))
        return True, f"{card_id} (running, heartbeat {age} с назад)"
    return False, ""


# ───────────────────────────── свой замок обхода ─────────────────────────────

def keeper_lock_holder(state_dir) -> dict | None:
    """Полезная нагрузка чужого `keeper.lock` (для строки пропуска)."""
    try:
        data = json.loads((Path(state_dir) / KEEPER_LOCK_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _keeper_payload() -> dict:
    """Нагрузка своего замка — та же форма, что пишет `state_io`."""
    return {"pid": os.getpid(), "host": socket.gethostname(),
            "at": time.strftime("%d.%m.%Y %H:%M:%S"), "at_ts": time.time(),
            "what": "keeper"}


def _keeper_lock_stale(payload: dict | None, now: float) -> bool:
    """Замок протух: возраст, чужой хост или мёртвый PID (как `state_io._stale`)."""
    if not payload:
        return True
    at_ts = _stamp(payload.get("at_ts"))
    if at_ts <= 0 or now - at_ts > KEEPER_LOCK_STALE:
        return True
    if str(payload.get("host") or "") != socket.gethostname():
        return True
    return not keeper_scan._alive(_stamp(payload.get("pid")))


def take_keeper_lock(state_dir, now: float | None = None) -> Path | None:
    """Взять свой замок обхода `keeper.lock`; `None` — держит живой чужой (D11).

    Примитив тот же, что у тика (`os.open` с `O_CREAT | O_EXCL`, без `msvcrt` и
    `fcntl`). Гонку за протухший замок проигравшая сторона не ждёт: прогон просто
    пропускается, следующий будет через час.
    """
    path = Path(state_dir) / KEEPER_LOCK_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    moment = time.time() if now is None else float(now)
    payload = _keeper_payload()
    for attempt in (1, 2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            if attempt == 2 or not _keeper_lock_stale(keeper_lock_holder(state_dir), moment):
                return None
            try:
                path.unlink()
            except OSError:
                return None
            continue
        try:
            os.write(fd, json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        except BaseException:
            os.close(fd)
            try:
                path.unlink()
            except OSError:
                pass
            raise
        os.close(fd)
        return path
    return None


def release_keeper_lock(path: Path | None) -> None:
    """Снять ТОЛЬКО свою запись: сверка pid и host, как у `state_io.release`."""
    if path is None:
        return
    path = Path(path)
    current = keeper_lock_holder(path.parent)
    if not current:
        return
    if _stamp(current.get("pid")) != os.getpid():
        return
    if str(current.get("host") or "") != socket.gethostname():
        return
    try:
        path.unlink()
    except OSError:
        pass


# ───────────────────────────── карточка смотрителя ─────────────────────────────

def _severity_counts(symptoms: list[dict]) -> dict:
    """Счёт по трём классам severity (схема §4.1)."""
    counts = {name: 0 for name in SEVERITY_ORDER}
    for item in symptoms:
        name = str(item.get("severity") or "")
        if name in counts:
            counts[name] += 1
    return counts


def card_title(cfg: config_mod.Config, symptoms: list[dict]) -> str:
    """Заголовок карточки: проект и счёт находок (одна строка борды)."""
    high = sum(1 for item in symptoms if str(item.get("severity")) == SEVERITY_HIGH)
    return f"[смотритель] {cfg.project}: симптомов {len(symptoms)} (high {high})"[:CARD_TITLE_LIMIT]


def card_key(cfg: config_mod.Config, symptoms: list[dict]) -> str:
    """Ключ идемпотентности: один и тот же набор находок не даёт вторую карточку.

    Хеш от набора `symptom_id`, а не от времени и не от `evidence` (D6): повторный
    обход того же простоя получает ту же карточку из борды, а растущий список
    изменённых путей новую не порождает.
    """
    ids = sorted(str(item.get("symptom_id") or "") for item in symptoms)
    digest = hashlib.sha256("|".join(ids).encode("utf-8")).hexdigest()[:16]
    return f"{KEEPER_KEY_PREFIX}{cfg.project}:{digest}"


def _heal_tail(item: dict) -> str:
    """Хвост строки результатов починки: причина и деталь."""
    reason = str(item.get("reason") or "")
    detail = str(item.get("detail") or "")
    head = f" (причина: {reason})" if reason else ""
    return f"{head}: {detail}" if detail else head


def card_body(cfg: config_mod.Config, healed: dict, symptoms: list[dict]) -> str:
    """Тело карточки: шапка, ПОЛНЫЙ JSON симптомов и строки результатов починки.

    JSON не усекается: карточка — единственный вход роли `pipeline-keeper`.
    """
    severity = _severity_counts(symptoms)
    lines = [
        "# Смотритель: находки часового обхода",
        "",
        f"- Проект: {cfg.project} (`{Path(cfg.repo).as_posix()}`)",
        f"- Режим починок: {healed.get('mode') or '—'}",
        f"- Находок: {len(symptoms)} (high {severity['high']},"
        f" normal {severity['normal']}, low {severity['low']})",
        f"- Журнал починок: `{healed.get('journal') or '—'}`",
        "",
        "Симптомы пришли из сканера: нет симптома — нет действия.",
        "",
        "## JSON симптомов",
        "",
        "```json",
        json.dumps(symptoms, ensure_ascii=False, indent=2),
        "```",
        "",
        "## Отчёт починок",
        "",
    ]
    results = healed.get("results") or []
    if not results:
        lines.append("- починок не было: симптомы вне белого списка или режим dry-run")
    for item in results:
        action = item.get("action") or "—"
        lines.append(f"- {item.get('kind')} {item.get('address')} → {action}:"
                     f" {item.get('status')}{_heal_tail(item)}")
    return "\n".join(lines) + "\n"


def create_card(cfg: config_mod.Config, healed: dict, symptoms: list[dict],
                state: HealState, profile: str) -> tuple[str, str]:
    """Одна карточка на прогон: `(id, пояснение)`.

    Отказ CLI и невидимая борде карточка не роняют обход: строка в stderr, пустой
    `card` в схеме, следующий час повторит с тем же ключом (идемпотентность CLI
    вернёт уже созданную карточку). Видимость проверяется один раз (D10).
    """
    key = card_key(cfg, symptoms)
    body_path = ""
    try:
        fd, body_path = tempfile.mkstemp(prefix="keeper-", suffix=".md")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(card_body(cfg, healed, symptoms))
        argv = [state.hermes, "kanban", "--board", cfg.board,
                "create", card_title(cfg, symptoms),
                # Приоритет — после заголовка (23-S4, T4): заглушка `hermes` в тестах
                # (`stub_hermes.parse`) читает заголовок первым словом после `create`,
                # и флаг, поставленный перед ним, оставил бы карточку без заголовка.
                "--priority", str(KEEPER_CARD_PRIORITY),
                "--body-file", body_path,
                "--assignee", profile, "--tenant", cfg.tenant,
                "--workspace", f"dir:{Path(cfg.repo).as_posix()}",
                "--idempotency-key", key,
                "--max-runtime", keeper_runtime(cfg),
                "--skill", KEEPER_SKILL]
        res = state.run(argv, RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        tail = f"hermes kanban create не запустился: {str(exc)[:140]}"
        print(f"[card] не создано: {tail}", file=sys.stderr)
        return "", f"карточка не создана: {tail}"
    finally:
        if body_path:
            try:
                os.unlink(body_path)
            except OSError:
                pass
    out = ((res.stdout or "") + (res.stderr or "")).strip()
    match = re.search(r"t_[0-9a-f]{6,}", out)
    if res.returncode != 0 or not match:
        tail = " ".join(out.split())[:160] or "пустой вывод hermes"
        print(f"[card] не создано: {tail}", file=sys.stderr)
        return "", f"карточка не создана: {tail}"
    card_id = match.group(0)
    visible = card_in_board(cfg, card_id)
    if visible is False:
        print(f"[card] создано, но борды {cfg.board} её не знает: {card_id}", file=sys.stderr)
        return "", f"карточка {card_id} заказана, но борды {cfg.board} её не знает"
    detail = f"карточка {card_id} на профиле {profile}"
    if visible is None:
        detail += " (борда не читается — видимость не проверена)"
    return card_id, detail


# ───────────────────────────── сообщение владельцу ─────────────────────────────

def notify_owner(cfg: config_mod.Config, text: str) -> bool:
    """Единственный канал проекта (Ф5): ленивый `import gate` и `gate.notify`.

    Импорт ленивый: `gate` тянет полдвижка, а нужен он только при `high`. Отказ
    импорта и сбой доставки — строка в stderr и `False`, не исключение: обход не
    падает из-за канала, карточка на борде остаётся доказательством.
    """
    try:
        import gate as gate_mod  # noqa: PLC0415 - канал нужен только при high
    except Exception as exc:                        # noqa: BLE001 - канал не обязателен
        print(f"[notify] канал недоступен: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False
    try:
        return bool(gate_mod.notify(cfg, text))
    except Exception as exc:                        # noqa: BLE001 - обход не падает
        print(f"[notify] сбой доставки: {type(exc).__name__}: {exc}", file=sys.stderr)
        return False


def escalation_text(cfg: config_mod.Config, findings: list[dict], card_id: str) -> str:
    """Одна строка владельцу: сколько high-симптомов, каких видов и где карточка."""
    kinds = [str(item.get("kind") or "") for item in findings]
    shown = ", ".join(kinds[:NOTIFY_HIGH_LIMIT])
    if len(kinds) > NOTIFY_HIGH_LIMIT:
        shown += f" и ещё {len(kinds) - NOTIFY_HIGH_LIMIT}"
    where = (f"карточка {card_id} (борда {cfg.board})" if card_id
             else "карточка не создана")
    text = f"смотритель {cfg.project}: high-симптомов {len(findings)} ({shown}), {where}"
    return text[:NOTIFY_TEXT_LIMIT]


def escalate(cfg: config_mod.Config, findings: list[dict], card_id: str,
             now: float) -> bool:
    """Одно сообщение владельцу за прогон и только вне окна паузы (D7).

    Пауза — про «не будить», а не про «не видеть»: карточка к этому моменту уже
    заведена, в лог уходит `[notify] отложено до ЧЧ:ММ`, `notified` остаётся ложным.
    """
    pause = config_mod.pause_state(cfg, now)
    if pause.get("paused"):
        print(f"[notify] отложено до {pause.get('until') or '—'}:"
              f" high-симптомов {len(findings)}", file=sys.stderr)
        return False
    return notify_owner(cfg, escalation_text(cfg, findings, card_id))


# ───────────────── уведомление о заблокированной карточке (S6) ─────────────────

def notified_path(state_dir) -> Path:
    """Путь журнала суточного дедупа уведомлений о блокировке (Д8)."""
    return Path(state_dir) / NOTIFIED_NAME


def blocked_day(moment: float) -> str:
    """Календарные сутки момента: смена даты обнуляет список отмеченных карточек."""
    return datetime.fromtimestamp(float(moment)).strftime("%Y-%m-%d")


def notified_ids(path) -> tuple[str, set[str]]:
    """`(дата журнала, отмеченные за неё symptom_id)`; чужая дата — пустой список.

    Журнал читается терпимо: битый файл — «сегодня ещё не уведомляли», а не падение
    обхода. Второго уведомления от этого не появится — отправка всё равно одна за прогон
    на карточку, а отметка перезапишет мусор.
    """
    data = _read_json(Path(path))
    ids = data.get("ids")
    if not isinstance(ids, list):
        return "", set()
    return str(data.get("date") or ""), {str(item) for item in ids if str(item)}


def mark_notified(path, day: str, ids: set[str]) -> Path:
    """Записать отметку атомарной заменой: журнал — один объект с датой и списком."""
    target = Path(path)
    state_io.save_json(target, {"date": day, "ids": sorted(ids)})
    return target


def blocked_text(cfg: config_mod.Config, symptom: dict) -> str:
    """Одна строка владельцу: карточка, доказательство смотрителя и команда `unblock`.

    Причины в тексте нет осознанно (Д6): её собирает `gate.card_failure_detail` по
    порядку источников, а второе правило «что считать причиной» разъехалось бы с первым.
    Владелец читает причину командой из того же сообщения.
    """
    card_id = str(symptom.get("address") or "")
    evidence = " ".join(str(symptom.get("evidence") or "").split())
    text = (f"смотритель {cfg.project}: заблокирована карточка {card_id} — {evidence};"
            f" разблокировать: hermes kanban --board {cfg.board} unblock {card_id}")
    return text[:NOTIFY_TEXT_LIMIT]


def notify_blocked(cfg: config_mod.Config, symptoms: list[dict], state: HealState,
                   moment: float) -> list[dict]:
    """Уведомить владельца о заблокированных карточках: не чаще раза в сутки на каждую.

    Причины записи: `sent`, `already_today`, `dry_run`, `paused`, `failed`. Отметка в
    журнале ставится только при `sent`: иначе пауза или сбой канала съели бы уведомление.
    В dry-run сообщение строится и печатается строкой, но не отправляется (Д8); окно
    тишины соблюдается как у `escalate`.
    """
    items = [item for item in (symptoms or []) if str(item.get("kind")) == BLOCKED_KIND]
    if not items:
        return []
    path = notified_path(cfg.state_dir)
    day = blocked_day(moment)
    stored_day, seen = notified_ids(path)
    if stored_day != day:
        seen = set()
    pause = config_mod.pause_state(cfg, moment)
    records: list[dict] = []
    for item in items:
        sid = str(item.get("symptom_id") or "")
        text = blocked_text(cfg, item)
        record = {"карточка": str(item.get("address") or ""), "symptom_id": sid,
                  "текст": text, "отправлено": False, "причина": ""}
        if sid and sid in seen:
            record["причина"] = "already_today"
        elif state.dry_run:
            record["причина"] = "dry_run"
            print(f"[notify] не отправлено (dry-run): {text}", file=sys.stderr)
        elif pause.get("paused"):
            record["причина"] = "paused"
            print(f"[notify] отложено до {pause.get('until') or '—'}:"
                  f" карточка {record['карточка']}", file=sys.stderr)
        elif notify_owner(cfg, text):
            record["отправлено"] = True
            record["причина"] = "sent"
            seen.add(sid)
            mark_notified(path, day, seen)
        else:
            record["причина"] = "failed"
        records.append(record)
    return records


# ──────────── уведомление об инциденте cron (S7 плана 20) ────────────

CRON_KIND = "cron_incident"


def cron_text(cfg: config_mod.Config, symptom: dict) -> str:
    """Одна строка владельцу: проект, вид находки и `evidence` с командой снятия.

    Команда уже стоит в `evidence` симптома (`keeper_scan._cron_evidence`), поэтому
    текст её не повторяет; обрезка — по общему пределу сообщения.
    """
    address = str(symptom.get("address") or "")
    evidence = " ".join(str(symptom.get("evidence") or "").split())
    text = f"смотритель {cfg.project}: вид {CRON_KIND} {address} — {evidence}"
    return text[:NOTIFY_TEXT_LIMIT]


def notify_cron_incident(cfg: config_mod.Config, symptoms: list[dict], state: HealState,
                         moment: float) -> list[dict]:
    """Уведомить владельца об инцидентах cron: не чаще раза в сутки на `symptom_id`.

    Своя функция и свой ключ ответа (Д5): записи `notify_blocked` несут поле «карточка»,
    и инцидент cron в нём был бы ложью. Журнал суточного дедупа — тот же
    `state/keeper-notified.json`, отметка ставится только при `sent`; причины те же:
    `sent`, `already_today`, `dry_run`, `paused`, `failed`. В dry-run строка строится
    и печатается, но не отправляется.
    """
    items = [item for item in (symptoms or []) if str(item.get("kind")) == CRON_KIND]
    if not items:
        return []
    path = notified_path(cfg.state_dir)
    day = blocked_day(moment)
    stored_day, seen = notified_ids(path)
    if stored_day != day:
        seen = set()
    pause = config_mod.pause_state(cfg, moment)
    records: list[dict] = []
    for item in items:
        sid = str(item.get("symptom_id") or "")
        text = cron_text(cfg, item)
        record = {"адрес": str(item.get("address") or ""), "symptom_id": sid,
                  "текст": text, "отправлено": False, "причина": ""}
        if sid and sid in seen:
            record["причина"] = "already_today"
        elif state.dry_run:
            record["причина"] = "dry_run"
            print(f"[notify] не отправлено (dry-run): {text}", file=sys.stderr)
        elif pause.get("paused"):
            record["причина"] = "paused"
            print(f"[notify] отложено до {pause.get('until') or '—'}:"
                  f" инцидент cron {record['адрес']}", file=sys.stderr)
        elif notify_owner(cfg, text):
            record["отправлено"] = True
            record["причина"] = "sent"
            seen.add(sid)
            mark_notified(path, day, seen)
        else:
            record["причина"] = "failed"
        records.append(record)
    return records


# ─────── сообщение о недоступном канале карточки (S4 плана 23) ───────

def card_channel_text(cfg: config_mod.Config, symptoms: list[dict], detail: str) -> str:
    """Одна строка владельцу: проект, счёт симптомов, `high` и причина отказа канала.

    Причина берётся из `detail` создания карточки как есть: там уже стоит «карточка не
    создана: …» либо «борды … карточку не знает», и второе правило «что считать отказом»
    разъехалось бы с первым. Обрезка — общий предел сообщения.
    """
    symptoms = symptoms or []
    high = len([item for item in symptoms
                if str(item.get("severity")) == SEVERITY_HIGH])
    text = (f"смотритель {cfg.project}: симптомов {len(symptoms)} (high {high}), "
            f"карточка недоступна — {detail}")
    return text[:NOTIFY_TEXT_LIMIT]


def notify_card_channel(cfg: config_mod.Config, symptoms: list[dict], state: HealState,
                        moment: float, detail: str) -> list[dict]:
    """Сообщить владельцу, что карточка не создана: без неё диагностика молчит (S4).

    «Канал карточки недоступен» — это отказ CLI либо невидимая борде карточка (F5):
    симптом `normal` иначе не доходит до владельца ничем, кроме строки в выводе cron, а
    карточки на борде нет — читать её тоже некому. Окно паузы соблюдается как у
    `escalate` (`[notify] отложено до ЧЧ:ММ` в stderr), `dry_run` — как у `notify_blocked`
    (текст строится и печатается, но не отправляется).

    Записей ровно одна либо ноль: сообщение одно на обход. Дедупа нет осознанно —
    механика суточного журнала в объём шага не входит (вопрос Q1 постановки): пока
    канал лежит, владелец получает по строке за часовой обход. Вызов стоит после
    адресных каналов S6/S7 и молчит, если они уже высказались об этих же симптомах:
    «не больше одного сообщения за прогон» — то же правило, что у `escalate`.
    """
    if not symptoms:
        return []
    text = card_channel_text(cfg, symptoms, detail)
    # «Карточка» пустая осознанно: борда карточку не знает (иначе ИД был бы непустым),
    # и подставлять в это поле заказанный, но невидимый id значило бы назвать её живой.
    record = {"карточка": "", "текст": text, "отправлено": False, "причина": ""}
    pause = config_mod.pause_state(cfg, moment)
    if state.dry_run:
        record["причина"] = "dry_run"
        print(f"[notify] не отправлено (dry-run): {text}", file=sys.stderr)
    elif pause.get("paused"):
        record["причина"] = "paused"
        print(f"[notify] отложено до {pause.get('until') or '—'}:"
              f" карточка недоступна, симптомов {len(symptoms)}", file=sys.stderr)
    elif notify_owner(cfg, text):
        record["отправлено"] = True
        record["причина"] = "sent"
    else:
        record["причина"] = "failed"
    return [record]


# ───────────────────────────── API часового обхода ─────────────────────────────

def _result_stub(cfg: config_mod.Config, moment: float) -> dict:
    """Каркас ответа по схеме §4.1: заказанные ключи на своих местах."""
    return {
        "project": str(cfg.project),
        "repo": Path(cfg.repo).resolve().as_posix(),
        "ran_at": datetime.fromtimestamp(moment).strftime("%d.%m.%Y %H:%M:%S"),
        "ran_ts": int(moment),
        "status": "skipped",
        "reason": "",
        "symptoms": 0,
        "severity": {"high": 0, "normal": 0, "low": 0},
        "card": "",
        "key": "",
        "profile": "",
        "mode": "",
        "heal": {},
        "notified": False,
        # План 20, S6: адресные уведомления о заблокированных карточках за прогон
        # (не путать с `notified` — эскалацией `high`). Ключ есть всегда, как у схемы.
        "blocked_notify": [],
        # План 20, S7: адресные уведомления об инцидентах cron (свой ключ — Д5):
        # записи S6 несут поле «карточка», инцидент cron в нём был бы ложью.
        "cron_notify": [],
        # План 23, S4: сообщение владельцу о недоступном канале карточки (симптом `normal`
        # иначе не доходит ничем). Ключ есть всегда и всегда список, как `blocked_notify`:
        # карточка создана — `[]`, канал отказал — ровно одна запись.
        "card_notify": [],
        # План 17, S9: режим наблюдения за прогон — свой ключ, схема починок не меняется.
        "observe": {},
        # План 24, S2: доклад о стопах с живой причиной из этого обхода. Ключ есть
        # всегда, чтобы форма ответа не зависела от случая (`{}` — докладов не было).
        "reports": {},
        # Расширение схемы: готовая строка итога для истории cron (одна строка).
        "line": "",
        "detail": "",
    }


def _skip(result: dict, reason: str, detail: str) -> dict:
    """Пропуск прогона: причина окон, карточки нет, код 0."""
    result.update(status="skipped", reason=reason, detail=detail,
                  line=f"смотритель {result['project']}: пропуск — {detail}")
    return result


def _findings_line(cfg: config_mod.Config, result: dict, detail: str) -> str:
    """Строка итога при находках: счёт, режим и карточка (или причина отказа)."""
    severity = result.get("severity") or {}
    head = (f"смотритель {cfg.project}: симптомов {result.get('symptoms')}"
            f" (high {severity.get('high', 0)}), режим {result.get('mode') or '—'}")
    if result.get("card"):
        return f"{head}, карточка {result['card']} (ключ {result.get('key')})"
    return f"{head}, карточка не создана: {detail}"


def _observe(cfg: config_mod.Config, moment: float, hermes: str | None, run) -> dict:
    """Режим наблюдения в составе обхода: результат или строка ошибки.

    Наблюдение — чтение и порядок починок не меняет, поэтому его сбой не отменяет
    обход: строка в stderr и ключ `observe` со статусом `error` (п.9 постановки S9).
    """
    try:
        return observer.observe(cfg, now=moment, run=run, hermes=hermes or None)
    except Exception as exc:                        # noqa: BLE001 - обход не падает
        print(f"[observe] режим упал: {type(exc).__name__}: {exc}", file=sys.stderr)
        return {"status": "error", "reason": f"{type(exc).__name__}: {exc}",
                "line": f"наблюдение {cfg.project}: сбой — {type(exc).__name__}"}


def _health_reports(cfg: config_mod.Config, moment: float) -> dict:
    """Доклад владельцу о стопах с живой причиной из часового обхода (план 24, S2).

    Режим смотрителя на сообщения не влияет: `keeper.on`/`keeper.off` и `dry_run`
    управляют починками, а не уведомлениями, поэтому `dry_run` сюда не передаётся.
    Пауза соблюдается: в окне «не будить» доклада нет и метки нет (Д9). Сбой канала и
    исключение гасятся строкой в stderr — обход из-за доклада не падает (Д7).
    """
    try:
        pause = config_mod.pause_state(cfg, moment)
        return health.report(cfg, Path(cfg.repo), now=moment,
                             paused=bool(pause.get("paused")),
                             send=lambda text: notify_owner(cfg, text))
    except Exception as exc:  # noqa: BLE001 - доклад не повод ронять обход
        print(f"[health] доклад не отправлен: {exc}", file=sys.stderr)
        return {"rule": health.REPORT_RULE, "due": [], "sent": [], "failed": [],
                "skipped": "error", "ok": False, "dry_run": False}


def hourly(cfg: config_mod.Config | None = None, *, symptoms: list[dict] | None = None,
           plugin_dir=None, now: float | None = None, run=None, probe=None,
           hermes: str | None = None, dry_run: bool | None = None) -> dict:
    """Один часовой обход: окна → скан → починки белого списка → карточка → владелец.

    Правила шага, каждое проверяется своим тестом:

    * порядок до скана: свой замок `keeper.lock` → живой `tick.lock` → идущая
      карточка конвейера; пропуск — `status="skipped"`, причина в `reason`, код 0;
    * пустой скан — `status="idle"` и одна строка в лог: `heal` не зовётся вовсе,
      чтобы не создавать каталог состояния на целом проекте;
    * находки — `heal` теми же зависимостями, затем ОДНА карточка со скиллом
      `pipeline-keeper` на `profiles.keeper` (умолчание `profiles.driver`) и полным
      JSON симптомов; режим починок карточку не отменяет (`keeper.on` разрешает
      команды, а не извещение);
    * `severity=high` — не больше одного сообщения владельцу за прогон, вне окна
      паузы (`config.pause_state`).
    """
    if cfg is None:
        cfg = config_mod.load()
    moment = time.time() if now is None else float(now)
    package = keeper_scan._package_root(plugin_dir) if plugin_dir else None
    run_fn = keeper_scan._default_run if run is None else run
    probe_fn = keeper_scan._default_probe if probe is None else probe
    found = shutil.which("hermes") if hermes is None else (hermes or None)
    state_dir = Path(cfg.state_dir)
    result = _result_stub(cfg, moment)
    lock = take_keeper_lock(state_dir, moment)
    if lock is None:
        holder = keeper_lock_holder(state_dir) or {}
        return _skip(result, REASON_KEEPER_RUNNING,
                     f"другой смотритель уже идёт: {KEEPER_LOCK_NAME} держит"
                     f" живой pid {_stamp(holder.get('pid')) or '?'}")
    try:
        # Режим наблюдения (план 17, S9): сразу после своего замка и ДО предохранителей
        # `tick.lock`/идущей карточки — он только читает и не мешает шагу, а «что шло» —
        # как раз случай идущей карточки. Сбой режима обход не роняет (строка в stderr).
        result["observe"] = _observe(cfg, moment, found, run_fn)
        pid = live_tick_pid(state_dir)
        if pid:
            return _skip(result, REASON_TICK_RUNNING,
                         f"идёт тик стража: {state_io.LOCK_NAME} держит живой pid {pid}")
        busy, who = conveyor_busy(cfg, moment)
        if busy:
            return _skip(result, REASON_CONVEYOR_BUSY, f"идёт карточка конвейера {who}")
        # Доклад о стопах — после предохранителей и ДО раннего возврата «симптомов 0»
        # (Д7, F11): стоп 40 минут ещё не симптом смотрителя, а владельцу он уже нужен.
        result["reports"] = _health_reports(cfg, moment)
        result["profile"] = keeper_profile(cfg)
        state = HealState(cfg=cfg, state_dir=state_dir, plugin_dir=package, now=moment,
                          mode=mode_of(state_dir, dry_run), hermes=found or "hermes",
                          hermes_found=bool(found), run=run_fn, probe=probe_fn)
        if symptoms is None:
            symptoms = keeper_scan.scan(cfg, plugin_dir=package, now=moment, run=run_fn,
                                        probe=probe_fn, hermes=found)["symptoms"]
        symptoms = _order(list(symptoms or []))
        result["symptoms"] = len(symptoms)
        result["severity"] = _severity_counts(symptoms)
        if not symptoms:
            result.update(status="idle",
                          line=f"смотритель {cfg.project}: симптомов 0 — карточка не нужна")
            return result
        healed = heal(cfg, symptoms=symptoms, plugin_dir=package, now=moment,
                      run=run_fn, probe=probe_fn, hermes=found, dry_run=dry_run)
        result["heal"] = healed
        # План 24, S4 (C8): отметка дополняется счётчиками прогона тем же писателем,
        # что у скана. `ts`/`at`/`version`/`pid` остаются от скана, а отметки нет —
        # обход её не создаёт: прогон с готовыми симптомами скана не делал.
        keeper_scan.update_scan_mark(
            cfg, symptoms=len(symptoms),
            healed=int((healed.get("counts") or {}).get("ok") or 0))
        result["mode"] = str(healed.get("mode") or "")
        result["key"] = card_key(cfg, symptoms)
        card_id, detail = create_card(cfg, healed, symptoms, state, result["profile"])
        result.update(status="carded", card=card_id, detail=detail)
        result["line"] = _findings_line(cfg, result, detail)
        # План 20, S6: адресное уведомление владельцу о карточках, заблокированных
        # дольше суток. Идёт после строки итога и до эскалации `high`: это отдельный
        # получатель и отдельный дедуп, `notified` не трогается (Д7/Д8).
        result["blocked_notify"] = notify_blocked(cfg, symptoms, state, moment)
        # План 20, S7: инцидент cron не полагается на карточку смотрителя как на
        # единственный канал — владелец получает адресную строку с командой снятия.
        result["cron_notify"] = notify_cron_incident(cfg, symptoms, state, moment)
        # План 23, S4: канал карточки недоступен — диагностика не замолкает вместе с ней.
        # Условие — пустой ИД: борда карточку не знает либо CLI отказал (F5). Случай
        # «борда не читается» (`card_in_board` → None) сюда не попадает: ИД непустой,
        # и сообщение «карточка не создана» было бы там ложью (Д3). Правило «не больше
        # одного сообщения за прогон» (как у `escalate`): если адресный канал S6/S7 об этих
        # же симптомах уже высказался, второе сообщение — шум, а владелец уже предупреждён.
        if not card_id and not (result["blocked_notify"] or result["cron_notify"]):
            result["card_notify"] = notify_card_channel(cfg, symptoms, state, moment, detail)
        findings = [item for item in symptoms
                    if str(item.get("severity")) == SEVERITY_HIGH]
        if findings:
            result["notified"] = escalate(cfg, findings, card_id, moment)
        return result
    finally:
        release_keeper_lock(lock)


def format_hourly(result: dict) -> str:
    """Человеческий вывод обхода: ровно одна строка итога (история cron)."""
    line = str(result.get("line") or "").strip()
    return line or f"смотритель {result.get('project')}: {result.get('status')}"


def format_human(result: dict) -> str:
    """Человеческий вывод: шапка с режимом и счётчиками, строка на симптом.

    Статусы перечисляются поимённо, поэтому пятый (`found`) добавлен в шапку: иначе находка
    кодового дефекта в сводке не видна. Слово «починок» заменено на «строк» — находка не
    починка; строка на симптом осталась прежней, ID находки и путь реестра читаются в `detail`.
    """
    counts = result.get("counts") or {}
    results = result.get("results") or []
    named = ", ".join(f"{name} {counts.get(name, 0)}" for name in STATUSES)
    lines = [f"Проект {result.get('project')}: режим {result.get('mode')},"
             f" строк {len(results)} ({named})"]
    for item in results:
        action = item.get("action") or "—"
        lines.append(f"{item['status']}  {item['kind']}  {item['address']} → {action}:"
                     f" {item['detail']}")
    lines.append(f"журнал: {result.get('journal') or '—'}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    """`--heal | --hourly [--dry-run] [--json] [--report PATH] [--plugin-dir] [--project]`.

    `--heal` — только починки белого списка (S3); `--hourly` — часовой обход
    целиком (S4): скан, починки, карточка, эскалация. Коды возврата как у сканера:
    `0` — прогон выполнен (отказы и сбои починок — строки отчёта, а не ошибка
    запуска), `2` — конфигурация не читается или аргументы противоречат друг другу,
    `1` — непойманный сбой.
    """
    parser = argparse.ArgumentParser(
        prog="keeper_heal.py", description="Починки смотрителя по белому списку")
    parser.add_argument("--heal", action="store_true",
                        help="выполнить починки белого списка (действие по умолчанию)")
    parser.add_argument("--hourly", action="store_true",
                        help="часовой обход: скан, починки, карточка, эскалация")
    parser.add_argument("--observe", action="store_true",
                        help="режим наблюдения: разбор всех конвейеров списка (план 17, S9)")
    parser.add_argument("--now", action="store_true",
                        help="разбор наблюдения немедленно, не дожидаясь интервала")
    parser.add_argument("--dry-run", action="store_true",
                        help="только показать, что было бы сделано")
    parser.add_argument("--json", action="store_true", help="машинный вывод")
    parser.add_argument("--report", default="", help="записать JSON отчёта в файл")
    parser.add_argument("--plugin-dir", default="", help="каталог пакета плагина")
    parser.add_argument("--project", default="", help="корень проекта")
    parser.add_argument("--hermes", default="", help="путь к CLI hermes")
    args = parser.parse_args(argv)
    if args.hourly and args.heal:
        print("--hourly и --heal взаимоисключающие: выбери один режим", file=sys.stderr)
        return 2
    # Наблюдение — третий режим (п.9): со `--heal` оно не совместимо, а `--hourly` его
    # и так содержит; `--now` без `--observe` — подсказка, а не ошибка.
    if args.observe and (args.heal or args.hourly):
        print("--observe несовместим с --heal/--hourly: выбери один режим", file=sys.stderr)
        return 2
    if args.project:
        os.environ["PIPELINE_REPO"] = str(Path(args.project).expanduser().resolve())
    try:
        if args.observe:
            result = observer.observe(force=bool(args.now), hermes=args.hermes or None)
        elif args.hourly:
            result = hourly(plugin_dir=args.plugin_dir or None,
                            hermes=args.hermes or None,
                            dry_run=True if args.dry_run else None)
        else:
            result = heal(plugin_dir=args.plugin_dir or None, hermes=args.hermes or None,
                          dry_run=True if args.dry_run else None)
    except config_mod.ConfigError as exc:
        print(f"конфигурация не читается: {exc}", file=sys.stderr)
        return 2
    except Exception:                        # noqa: BLE001 - код 1: починки сломаны
        traceback.print_exc()
        return 1
    if args.report:
        state_io.atomic_write_text(Path(args.report).expanduser(),
                                   json.dumps(result, ensure_ascii=False, indent=2))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.observe:
        print(result.get("line") or f"наблюдение: {result.get('status')}")
    else:
        print(format_hourly(result) if args.hourly else format_human(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
