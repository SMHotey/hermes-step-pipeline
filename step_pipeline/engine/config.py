# -*- coding: utf-8 -*-
"""Конфигурация конвейера: один файл `pipeline.json` в корне проекта.

Смысл: движок (`gate.py`, `registry.py`, `next_step.py`) не знает ни одного
проектного имени. Борда, профили, скиллы, каталоги планов и ревью, тексты
маркеров журнала — всё берётся отсюда. Другой проект = другой `pipeline.json`,
правки кода не нужны.

Переменные среды (перекрывают файл, нужны тестам и песочнице):
    PIPELINE_CONFIG      — путь к файлу конфигурации;
    PIPELINE_REPO        — корень проекта (иначе — каталог над `.pipeline/`);
    PIPELINE_BOARD       — борда канбана;
    PIPELINE_STATE_DIR   — каталог состояния/стоп-флагов;
    PIPELINE_PLANS       — список ведомых планов через запятую (`*` — все);
    PIPELINE_KANBAN_DB   — путь к базе борды (для проверок без гейтвея);
    STEP_PIPELINE_DEBUG  — `1` включает вывод подавленных исключений в stderr.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from dataclasses import dataclass
from pathlib import Path

CONFIG_NAME = "pipeline.json"
#: Машинный контракт плагин↔движок рядом с движком (план 27 S6): словари и протокол.
CONTRACT_NAME = "contract.json"
#: Версия протокола плагин↔движок: контракт с другим целым движок не запускает.
PROTOCOL = 1
# Чтение конфига: 10 попыток по 20 мс (0.46.0). См. `_read_text`.
_READ_ATTEMPTS = 10
_READ_PAUSE = 0.02


class ConfigError(RuntimeError):
    """Конфигурация отсутствует или непригодна — конвейер стартовать не должен."""


def _load_contract(folder: Path | None = None) -> dict:
    """Прочитать машинный контракт плагин↔движок (`contract.json` рядом с движком).

    Файла нет (репозиторий, стенды без контракта) — пустой словарь: значения остаются
    встроенными литералами, поведение прежнее. Файл есть, но не объект JSON или
    `protocol` не целое — `ConfigError`: движок не угадывает протокол, с которым говорит.
    """
    base = Path(folder) if folder is not None else Path(__file__).resolve().parent
    path = base / CONTRACT_NAME
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{CONTRACT_NAME} не читается: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{CONTRACT_NAME} должен быть объектом JSON")
    protocol = data.get("protocol")
    if isinstance(protocol, bool) or not isinstance(protocol, int):
        raise ConfigError(f"{CONTRACT_NAME}: protocol должен быть целым числом, получено: {protocol!r}")
    return data


DEFAULTS: dict = {
    "project": "project",
    "board": "default",
    "profiles": {"driver": "default", "prompter": "prompter", "reviewer": "reviewer"},
    # Маршрут «предметка → профиль»: `routing` в pipeline.json (план 5, S7). Пустой словарь —
    # маршрута нет: предметка ведёт к драйверу, как до шага. Ключи владельца не трогаем —
    # `profiles` описывает профили по ролям, а здесь предметки шага.
    "routing": {},
    "skills": {
        "step": ["pipeline-next-step"],
        "review": ["pipeline-reviewer"],
        "prompt": ["pipeline-prompter", "agent-prompt-authoring"],
        # Проверка доверия профиля-ассайни к проекту (план 19, S7): `warn` — предупреждение
        # владельцу, `enforce` — инцидентный стоп вместо карточки. Правило, которое
        # останавливает конвейер, не включается само (допущение 4): умолчание — `warn`.
        "trust_check": "warn",
    },
    # Каталог ревью хранит и реестр находок плана (`plan-N-findings.md`), и реестр находок
    # постановки (`prompt-N-ШАГ-findings.md`): путь реестра выводится из отчёта ревью (план)
    # или из префикса и номера шага (постановка), отдельного ключа нет — второй источник
    # пути разошёлся бы.
    "paths": {
        "plans": "docs/plans",
        "reviews": "docs/reviews",
        "prompts": "docs/prompts",
        "state": ".pipeline/state",
    },
    "markers": {"journal": "журнал", "steps": "шаг"},
    # Идентификатор шага: буквы + номер + необязательная буква + необязательный «-номер».
    # Годится для S3a, T10, E15a, S25-8; список идентификаторов не нужен.
    "step_id_regex": r"(?P<id>[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?)",
    "default_plan": None,
    # Какие планы ведёт `--run` без `--plan`. `["*"]` — все с распознанным журналом.
    # Пустой список запрещает автозапуск: черновик плана не начнёт исполняться сам.
    "driven_plans": ["*"],
    # Шаг без промта-постановки не начинается: страж закажет постановку роли prompter.
    "require_prompt": True,
    # Полная автономия (решение владельца): `true` — страж сам принимает решения владельца
    # и не останавливает конвейер: вопросы шага закрываются сразу (рекомендация → первый
    # вариант → «продолжать»), ручной допуск не держит, а стопы-решения владельца и
    # исчерпанные лимиты автоматических кругов сменяются решением по умолчанию («принять
    # как есть» либо ещё круг без потолка — таблица в PLAN-FORMAT §7b). Ручной `--stop`
    # владельца и инцидентные стопы (дефект, среда, жёсткие бюджеты) остаются. Строгий
    # bool: строка `"false"` от `false` неотличима, поэтому не-bool — `ConfigError`.
    "autonomy": False,
    # Предзаказ постановки N+1, пока шаг N в работе, и гейт закрытия без неё (план 2, S6).
    "prefetch_prompt": True,
    # Одно дерево — один шаг (план 17, S8): пока в борде есть живая карточка шага другого
    # ведомого плана, шаг этого плана не заказывается — он ждёт очереди строкой в
    # `.pipeline/state/queue.json`. `false` выключает правило целиком: несколько планов
    # одного репозитория снова идут параллельно и снова протухают друг другу постановки.
    "one_step_per_repo": True,
    # Предел ожидания очереди: дольше — стоп владельцу «очередь не движется». `0h`/`0m` —
    # предела нет. Число без единицы и любой другой мусор — `ConfigError` (Д11): молчаливое
    # умолчание скрыло бы, что владелец думает, будто предел поднял.
    "queue_wait_limit": "12h",
    # Ревью постановки против текущего HEAD: auto — только устаревшая, always — каждая,
    # never — поведение как до шага (правило 3 плана 2 S6). Вердикт ревью постановки с шага
    # 12-S2 считается по реестру находок (`prompt-N-ШАГ-findings.md`), а строка отчёта
    # остаётся разбором: отчёт APPROVE при открытой находке шаг не открывает.
    "prompt_review": "auto",
    # Риск-гейт высокорискового шага (8-S2B). `spec` (умолчание) — до кода шаг получает
    # спецификацию в постановке (блок «Спека»): спеки нет — страж заказывает круг правок
    # постановки, а не держит шаг. `hold` — прежнее поведение целиком: шаг ждёт ручного
    # `--unhold` владельца. Неизвестное значение — `ConfigError`, а не молчаливое `spec`.
    "risk_gate": "spec",
    # Сколько автоматических кругов правок делает страж (шаг и план), прежде чем
    # остановиться. 1 — стоп на первом же отказе после круга; 2 — ещё один круг до решения
    # владельца. Останавливает лимит, а не первый отказ: у ревью плана каждый
    # `REQUEST_CHANGES` даёт карточку правок, пока круги не исчерпаны (0.25.2).
    "max_fix_rounds": 2,
    # Предел кругов правок для шага с `Риск: high` (план 12, S3). 6 — цена ошибки в опасном
    # шаге — разбор плана, а не ещё один круг; ступеней выше `high` нет, потому что `_risk_of`
    # знает три значения (`low`/`normal`/`high`) и любую нераспознанную пометку сводит к `high`.
    # `high < база` разрешён и означает «для опасного шага строже» — выключатель без второго
    # ключа, как `max_stale_rebuilds: 0`.
    "max_fix_rounds_high": 6,
    # Лимит автоматических пересборок протухшей постановки (план 12, S1). Считается по
    # карточкам `:promptfix-stale:` и НЕ входит в `max_fix_rounds`: сдвиг HEAD и правка по
    # ревью — разные события, иначе пересбор по свежести съедает бюджет правок (6-S8A
    # израсходовал два круга из шести на сдвиг HEAD). 0 — пересборок нет, расхождение
    # версий снова останавливает конвейер.
    "max_stale_rebuilds": 2,
    # Лимит расширения плана правкой (план 7, S4). Правка по ревью закрывает находки,
    # а не объясняет план ревьюеру: площадь проверки иначе растёт быстрее, чем закрываются
    # находки. Допуск — меньшее из `percent` процентов версии плана (без журнала) и
    # `chars_per_finding` символов на каждую находку, ради которой правку заказывали.
    # Ответственность за рост с 19.11.2026 не блокирующая: замер пишется в состояние плана
    # и в карточку правок, но шаги не останавливает (`enforce: false` — умолчание). Причина
    # решения владельца: ревью существует, чтобы менять план, а рост объёма — следствие
    # правки; стоп срабатывал на первом же круге, где закрытых находок ещё ноль.
    "max_plan_growth": {"percent": 10, "chars_per_finding": 400, "enforce": False},
    # Прогоны шага (план 9, S2): страж исполняет пункты «Прогон» до ревью, и красный прогон
    # отсекает шаг карточкой правок, а не кругом ревью. `timeout` — предел одного прогона,
    # `budget` — суммарный бюджет шага: исчерпанный бюджет — инцидентный стоп, который
    # снимает не `--resume`, а новый коммит (sha меняется) или решение владельца.
    # `budget: null` — авто (17-S5): полтора объявленных таймаута прогонов шага. Заданное
    # число главнее авто, а фиксированного умолчания больше нет — 600 с при честном
    # прогоне на 1800 с давали гарантированный стоп (находка 14-S3, 23.11.2026).
    # В `pipeline.json` проекта ключ не пишется вовсе: умолчание живёт в коде.
    # `path` — где искать первый токен пункта «Прогон» (17-S10): `venv` — сначала в
    # `.venv` проекта (`Scripts` на Windows, `bin` на POSIX), затем в `PATH`; `off` —
    # только `PATH`, прежнее поведение. Умолчание `venv`: инструмент из venv проекта —
    # норма, а `off` — выход владельца для чужого окружения.
    "step_runs": {"timeout": 120, "budget": None, "path": "venv"},
    # Авто-приём плана новичком (план 21, S4): дверь выключена по умолчанию — её открывает
    # владелец ключом `auto_accept`. Принимается только план, прошедший тот же линтер, что
    # `plan --check`, без риск-слов и без шагов класса `high`. `undo_hours` — окно, в
    # которое приём отменяется одной командой (`start --undo N`); позже отмена остаётся
    # ручной (правка файла и `plan --accept`), но не жестом новичка.
    "novice": {"auto_accept": False, "undo_hours": 24},
    # Потолки попытки по роли карточки (план 17, S5): сколько вызовов модели и токенов
    # вывода допускается за одну попытку. Роли — `step`, `review`, `prompt` (в карточках
    # `step`/`fix`, `review`/`rereview`, `prompt`/`promptfix`/`promptreview`). Роль не
    # названа — потолка нет: умолчание не имеет права внезапно останавливать живые
    # проекты. Превышение — инцидентный стоп с комментарием в карточку, а не ожидание
    # таймаута борды.
    "budgets": {},
    # Залипание инструмента (план 17, S2): в журнале метрики отмечается попытка, где один
    # инструмент шёл `stall_seconds` секунд в `stall_repeats` вызовах подряд (или упал по
    # таймауту). Отметка — комментарий в карточку и строка «ПРАВИЛО МЕТОДА» следующей
    # карточке шага; шаг при этом не останавливается. Мусор в полях — `ConfigError`:
    # молчаливая подмена умолчанием скрыла бы, что порог владельца не действует.
    "tools": {"stall_seconds": 300, "stall_repeats": 2},
    # Защита от цикла (план 17, S4): повтор убитой по лимиту попытки разрешён только
    # с эскалацией — лимит новой карточки в `factor` раз больше убитого; второй подряд
    # при тех же условиях — стоп владельцу. `enabled` — выключатель владельца,
    # `escalations` — потолок подъёмов на шаг (0 — не поднимать вовсе, только стоп).
    # Умолчание в коде — «включено»; в `pipeline.json` проекта ключ может быть выключен
    # (замер 17-S4: 6 из 7 убийств по лимиту — первые для своих шагов).
    "runtime_guard": {"enabled": True, "escalations": 2, "factor": 1.5},
    "runtimes": {"step": "3h", "review": "150m", "prompt": "45m"},
    # Смотритель и страж: один порог «висит» на двоих (план 10, S2). Возраст карточки —
    # от последнего события карточки, а не от `waiting_since` стража; `running` со свежим
    # heartbeat висящей не считается. `card_deadline_hours = 0` выключает проверку.
    # Мусор в значении (`abc`, `-1`, `null`) — умолчание и WARNING в stderr, а не стоп
    # конвейера: владелец, поправивший ключ руками, не должен останавливать тик проекта.
    # `ready_stranded_minutes` — сколько карточка в `ready` может ждать воркера
    # (`0` выключает вид); `run_deadline_grace_minutes` — надбавка к лимиту роли, после
    # которой незавершённая попытка считается зависшей (`0` — без надбавки).
    # `crash_loop_runs`/`crash_loop_hours` — сколько падений ОДНОЙ карточки за окно
    # считаются циклом (вид `worker_crash_loop`, `0` выключает вид). Падения ран считаются
    # по `task_runs`, а не по сердцебиению: живой поток heartbeat маскирует мёртвого
    # воркера, и без этого порога карточка «моргает» часами, а страж видит `idle`.
    "watchdog": {"heartbeat_fresh_minutes": 30, "card_deadline_hours": 12,
                 "ready_stranded_minutes": 30, "run_deadline_grace_minutes": 15,
                 "crash_loop_runs": 3, "crash_loop_hours": 2},
    # Пауза по расписанию: окна локального времени ОС, в которые тик не работает.
    # Выключено — поведение проектов не меняется. Интервалов не больше двух: владелец
    # просил два (ночь и обед), а длинный список настраивать руками никто не будет.
    # Окно может идти через полночь (`23:00`–`07:00`); конец окна — не включается.
    "quiet_hours": {"enabled": False, "windows": [], "scope": "pause"},
    "kanban": {"tenant": "plan"},
    "git": {"commit": True, "push": True},
    # Уведомления владельцу. Выключено — сообщения идут в stdout (видит `hermes cron runs`).
    "notify": {
        "enabled": False,
        "token_env": "PIPELINE_TG_TOKEN",
        "chat_env": "PIPELINE_TG_CHAT",
        "prefix": "",
        # Сторож простоя: дольше этого ожидание — одно напоминание на причину (не чаще раза
        # в час). digest_at — время суточной сводки по локальным часам.
        "watchdog_hours": 3,
        "digest_at": "09:00",
        # Вопрос шага без ответа (план 8, S5): через столько секунд принимается названная
        # автором рекомендация. 0 — автовыбора нет, вопрос ждёт человека.
        "answer_timeout": 3600,
        # Приём команд владельца из чата (getUpdates в тике). Включён там, где включены
        # уведомления; `wait` — секунды длинного опроса в отдельной джобе.
        "commands": {"enabled": True, "wait": 0},
        # Диалог со свободным текстом (S4): потолки держат ответ в 240 секундах и не дают
        # агенту превратить вопрос в прогон тестов. toolsets — список через запятую для
        # `hermes chat -t`; terminal/execute_code/pipeline_run в нём быть не должно.
        "dialog": {
            "enabled": True,
            "max_turns": 8,
            "run_budget": 200,
            "timeout": 240,
            "session_max_messages": 40,
            "session_max_tokens": 120000,
            "tokens_per_char": 0.34,
            "toolsets": "web,file,skills,todo,memory,session_search",
        },
        # Витрина и доклад о стопах (план 24, S1): с какого возраста стоп считается
        # старым и как часто повторять доклад о нём. Разбираются терпимо, как `watchdog`:
        # мусор даёт умолчание и одну строку WARNING, а не `ConfigError` — опечатка
        # владельца не должна останавливать тик.
        "stop_age_minutes": 30,
        "repeat_minutes": 60,
        # С какого возраста блокировка карточки докладывается владельцу (план 24, S5).
        # Было константой суток в `keeper_scan`: ответ владельцу мог понадобиться в ту же
        # минуту, а доклад приходил на следующий день. Ноль здесь не выключатель —
        # выключение смотрителя живёт в `keeper.silence_minutes`/`keeper.off`.
        "blocked_age_minutes": 60,
    },
    # Живость смотрителя (план 24, S4): сколько минут тишины скана — пропуск обхода.
    # `0` — законное значение: вид `keeper_silent` выключен (второй способ выключить
    # смотрителя — файл `keeper.off`, Д3). Мусор даёт умолчание и одну строку WARNING,
    # а не `ConfigError`: опечатка владельца не должна останавливать тик. Разбор —
    # `_keeper_limits`, тот же приём, что у `_watchdog` (`number is None`, а не
    # `if not number:`) — иначе явный `0` ушёл бы в умолчание 120.
    "keeper": {"silence_minutes": 120},
}


#: Маркер целостности движка и перечень установленных файлов — два имени рядом с
#: `config.py`. Оба пишет мастер установки в каталог движка проекта, а читает их
#: `_engine_files_here` при импорте (план 19, S12).
ENGINE_MARKER = "ENGINE.sha256"
ENGINE_LIST = "ENGINE.files"

#: Прежний список файлов движка — запасное чтение для копий, где перечня ещё нет
#: (план 19, S12). Раньше он был единственным источником и требовал правки руками:
#: модуль, положенный в каталог без записи в кортеж, не доезжал до проекта, а страж
#: в cron падал на импорте уже после установки. Оставлен ровно для легаси-копий —
#: перечня нет, **маркер есть** (все установки до S12 и копия этого репозитория):
#: `glob` по такому каталогу втянул бы сторонние `.py` проекта в хеш и вернул
#: прецедент раскатки 07.11.2026 (три скрипта проверок роняли doctor и маркер).
#: Порядок — по имени: и копирование, и хеш идут по сортированным именам.
#: Новый модуль движка дописывается и сюда: у легаси-копии нет перечня, и без записи
#: в этот кортеж модуль не попал бы ни в копирование, ни в хеш — страж такой копии
#: упал бы на импорте (19-S13: `card_texts.py`, `questions.py`).
ENGINE_FILES_LEGACY = ("__init__.py", "analyze.py", "approval.py", "card_texts.py",
                       "check_task_prompt.py", "config.py", "gate.py", "health.py",
                       "journal.py", "keeper_heal.py", "keeper_scan.py", "next_step.py",
                       "observer.py", "plan_cycle.py", "plan_lint.py", "questions.py",
                       "registry.py", "scout_report.py", "state_io.py", "step_card.py",
                       "step_metrics.py", "tick.py")


def _engine_files_here(base: Path | None = None) -> tuple[str, ...]:
    """Файлы движка для каталога, где лежит этот `config.py` (план 19, S12).

    Список вычисляется, а не берётся из литерального кортежа: новый модуль движка
    обязан доехать до проекта установкой, без правки каких-либо списков. Случаев
    четыре, и различает их наличие маркера, а не только перечня (Д2 постановки S12):

    1) перечень `ENGINE.files` есть → имена из перечня (поставленный проект);
    2) перечня нет и маркера нет → `*.py` этого же каталога (стенды без установки,
       сам пакет плагина в `step_pipeline/engine/`);
    3) перечня нет, **маркер есть** → запасной кортеж: легаси-копия, поставленная до
       S12; `glob` здесь вернул бы регресс 07.11.2026;
    4) каталог пуст (ни перечня, ни маркера, ни `*.py`) → тоже запасной кортеж.
    """
    folder = Path(__file__).resolve().parent if base is None else Path(base)
    try:
        listed = (folder / ENGINE_LIST).read_text(encoding="utf-8")
    except OSError:
        listed = ""
    names = tuple(line.strip() for line in listed.splitlines() if line.strip())
    if names:
        return names
    if (folder / ENGINE_MARKER).is_file():
        return ENGINE_FILES_LEGACY
    found = tuple(sorted(path.name for path in folder.glob("*.py") if path.is_file()))
    return found or ENGINE_FILES_LEGACY


#: Файлы движка — единственный источник списка (план 7, S7). По нему мастер установки
#: копирует движок в проект, по нему же считаются хеш, маркер `ENGINE.sha256` и дрейф
#: копии. Список живёт в движке, а не в `setup_flow`: движок копируется в проект и обязан
#: работать без плагина, а вспомогательный `.py` в `.pipeline/` (скрипт проекта) не должен
#: считаться ни файлом движка, ни дрейфом (прецедент раскатки 07.11.2026 — три таких файла
#: в DoorSystem роняли doctor и маркер).
ENGINE_FILES = _engine_files_here()

# Режимы ревью постановки: иное значение в pipeline.json — ошибка конфигурации, а не
# молчаливое «auto»: владелец должен узнать, что его настройка не подействовала.
PROMPT_REVIEW_MODES = ("auto", "always", "never")

# Режимы риск-гейта высокорискового шага (8-S2B): `spec` — спецификация в постановке,
# `hold` — прежний ручной допуск. Мусор — `ConfigError`, а не молчаливое умолчание:
# владелец должен узнать, что его настройка не подействовала.
RISK_GATE_MODES = ("spec", "hold")

# Режимы проверки доверия профиля к проекту (план 19, S7): `warn` — карточка заказывается,
# владелец получает строку; `enforce` — карточки нет, инцидентный стоп с командой доверия.
# Мусор — `ConfigError`: владелец должен узнать, что ключ не подействовал, а не получить
# молчаливое умолчание.
TRUST_CHECK_MODES = ("warn", "enforce")

# Предметки, которые движок знает по имени (план 5, S7). Их не надо объявлять в конфиге:
# маршрут лишь говорит, какому профилю предметка соответствует. Предметки без записи в
# `routing` ведут к драйверу — поведение проектов до шага сохраняется.
SUBJECT_AREAS = ("frontend", "backend", "devops", "designer", "security")

# Ключ маршрута — то же ограничение, что у токена владельца в заголовке шага.
ROUTING_KEY_RE = re.compile(r"[a-z][a-z0-9_-]{1,30}")

# Время окна паузы: 24-часовой формат `ЧЧ:ММ`, только цифры с ведущим нулём — «7:00» и
# «25:00» в pipeline.json означали бы окно не там, где его ждёт владелец.
PAUSE_TIME_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
# Предел интервалов паузы: два. Больше окон — это уже расписание смен, а не «поставить
# паузу на ночь и на обед»; предел держится и в панели, и в движке одним числом.
PAUSE_WINDOWS_MAX = 2

# Режим тихих часов (план 29, S5): `pause` — окна глушат тик (как было), `notify` — окна
# глушат только уведомления, тик идёт. Значения вне списка — ошибка конфигурации.
QUIET_SCOPES = ("pause", "notify")
QUIET_SCOPE_DEFAULT = "pause"
#: Строка режима окон для витрины: одна и та же в health, панели и CLI.
QUIET_SCOPE_LINES = {"pause": "окна: пауза", "notify": "окна: только уведомления"}


def quiet_scope_line(scope: object) -> str:
    """Строка режима окон; неизвестное значение — строка умолчания, не исключение."""
    return QUIET_SCOPE_LINES.get(str(scope), QUIET_SCOPE_LINES[QUIET_SCOPE_DEFAULT])


def _deep_merge(base: dict, override: dict) -> dict:
    """Слить конфигурацию: словари рекурсивно, списки и скаляры — заменой."""
    out = dict(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def _env_list(name: str) -> tuple[str, ...] | None:
    raw = os.environ.get(name)
    if not raw:
        return None
    items = tuple(part.strip() for part in raw.split(",") if part.strip())
    return items or None


def _autonomy_flag(value: object) -> bool:
    """Полная автономия включена: строго JSON-`true`/`false`, остальное — `ConfigError`.

    Строгость та же, что у `one_step_per_repo`: строку `"false"` от `false` не отличить,
    и правило молча включилось бы там, где владелец его выключил. Отсутствующий ключ сюда
    не доходит — умолчание из `DEFAULTS`, а явный `null` в `pipeline.json` — ошибка.
    """
    if not isinstance(value, bool):
        raise ConfigError(f"autonomy должен быть true или false (JSON), получено: {value!r}")
    return value


def _fix_rounds(value: object) -> int:
    """Лимит автоматических кругов правок: целое ≥ 1 (по умолчанию 2).

    Мусор в `pipeline.json` — ошибка конфигурации, а не молчаливое умолчание: иначе
    владелец будет думать, что правило действует, а движок остановится, как раньше.
    """
    if value is None:
        return 2
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigError(f"max_fix_rounds должен быть целым числом, получено: {value!r}")
    try:
        rounds = int(value)
    except ValueError as exc:
        raise ConfigError(f"max_fix_rounds должен быть целым числом, получено: {value!r}") from exc
    if rounds < 1:
        raise ConfigError(f"max_fix_rounds должен быть ≥ 1, получено: {rounds}")
    return rounds


def _fix_rounds_high(value: object) -> int:
    """Предел кругов правок для шага `Риск: high`: целое ≥ 1 (по умолчанию 6).

    Форма — копия `_stale_rebuilds`: мусор в `pipeline.json` — ошибка конфигурации, а не
    молчаливое умолчание, иначе владелец думает, что ступень действует, а страж работает по
    базе. Перекрёстной проверки «не меньше базы» нет: `high < база` — законный выключатель
    «для опасного шага строже».
    """
    if value is None:
        return 6
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigError(f"max_fix_rounds_high должен быть целым числом, получено: {value!r}")
    try:
        rounds = int(value)
    except ValueError as exc:
        raise ConfigError(f"max_fix_rounds_high должен быть целым числом, "
                          f"получено: {value!r}") from exc
    if rounds < 1:
        raise ConfigError(f"max_fix_rounds_high должен быть ≥ 1, получено: {rounds}")
    return rounds


def _stale_rebuilds(value: object) -> int:
    """Лимит пересборок протухшей постановки: целое ≥ 0 (по умолчанию 2).

    Форма та же, что у `_fix_rounds`, с одним осознанным отличием: **0 разрешён** и означает
    «пересборок нет, расхождение версий снова останавливает конвейер» — выключатель без
    второго ключа, как `prompt_review: never` у ревью постановок. Мусор в `pipeline.json` —
    ошибка конфигурации, а не молчаливое умолчание: иначе владелец будет думать, что
    лимит действует, а страж остановится на первом же расхождении.
    """
    if value is None:
        return 2
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ConfigError(f"max_stale_rebuilds должен быть целым числом, получено: {value!r}")
    try:
        rounds = int(value)
    except ValueError as exc:
        raise ConfigError(f"max_stale_rebuilds должен быть целым числом, "
                          f"получено: {value!r}") from exc
    if rounds < 0:
        raise ConfigError(f"max_stale_rebuilds должен быть ≥ 0, получено: {rounds}")
    return rounds


def _one_step_per_repo(value: object) -> bool:
    """Очередь дерева включена: строго JSON-`true`/`false`, остальное — `ConfigError`.

    Строгий, а не `bool(raw.get(...))`, как у `require_prompt`: строка `"false"` от
    `false` неотличима, и правило молча включилось бы там, где владелец его выключил
    (Д11). Отсутствующий ключ сюда не доходит — умолчание приходит из `DEFAULTS`, —
    а явный `null` в `pipeline.json` остаётся ошибкой, как и обещает PLAN-FORMAT §7.
    """
    if not isinstance(value, bool):
        raise ConfigError(f"one_step_per_repo должен быть true или false (JSON), "
                          f"получено: {value!r}")
    return value


def _queue_wait_limit(value: object) -> int:
    """Предел ожидания очереди в секундах: длительность вида `12h`/`720m`, `0` — нет предела.

    Разбор — `parse_duration` (он не бросает), строгость здесь: число без единицы
    (`12`) длительностью не считается — именно на такой записи владелец не отличит
    секунды от часов, а правило молча ждало бы не то время (Д11). Умолчание — из
    `DEFAULTS` (`12h`); явный `null` — ошибка, а не умолчание (PLAN-FORMAT §7).
    """
    seconds = parse_duration(value)
    if seconds is None:
        raise ConfigError(f"queue_wait_limit должен быть длительностью вида 12h/720m "
                          f"(0h — предела нет), получено: {value!r}")
    return seconds


def _plan_growth(value: object) -> dict:
    """Лимит расширения плана правкой: `percent` и `chars_per_finding` (план 7, S4).

    Умолчание — 10 % объёма версии плана и 400 символов на каждую закрытую находку. Мусор
    в `pipeline.json` — ошибка конфигурации, а не молчаливое умолчание (тот же принцип, что
    у `_fix_rounds`): иначе владелец думает, что правило действует, а страж работает по
    прежнему лимиту. Отсутствующий ключ или отсутствующее поле внутри него — умолчание:
    так проект может задать только процент.
    """
    default = DEFAULTS["max_plan_growth"]
    if value is None:
        return dict(default)
    if not isinstance(value, dict):
        raise ConfigError(f"max_plan_growth должен быть объектом JSON, получено: {value!r}")
    out = dict(default)
    if value.get("enforce") is not None:
        raw = value["enforce"]
        if not isinstance(raw, bool):
            raise ConfigError(f"max_plan_growth.enforce должен быть true или false, "
                              f"получено: {raw!r}")
        out["enforce"] = raw
    for key in ("percent", "chars_per_finding"):
        if value.get(key) is None:
            continue
        raw = value[key]
        if isinstance(raw, bool) or not isinstance(raw, (int, float, str)):
            raise ConfigError(f"max_plan_growth.{key} должен быть числом, получено: {raw!r}")
        try:
            number = float(raw)
        except ValueError as exc:
            raise ConfigError(f"max_plan_growth.{key} должен быть числом, "
                              f"получено: {raw!r}") from exc
        if number < 0:
            raise ConfigError(f"max_plan_growth.{key} должен быть ≥ 0, получено: {raw!r}")
        if key == "percent" and number != int(number):
            raise ConfigError(f"max_plan_growth.percent должен быть целым числом процентов, "
                              f"получено: {raw!r}")
        out[key] = int(number)
    return out


_DURATION_RE = re.compile(r"(?P<number>\d+)\s*(?P<unit>[hm])")


def parse_duration(value: object) -> int | None:
    """Длительность вида `45m`, `270m`, `3h` в секундах; непонятное — `None`.

    Читают двое: загрузка конфигурации (`runtimes.<роль>` обязан разбираться, мусор —
    `ConfigError`) и диагностика (`doctor.runtime_seconds`, мусор — `0` и предупреждения
    нет). Поэтому парсер не бросает исключений вовсе: диагностике падать запрещено, а
    строгость проверки живёт в вызывающем. Регистр единицы и пробел перед ней не важны
    (`3H`, `3 h`); число без единицы (`45`) длительностью не считается — именно на такой
    записи владелец не отличит секунды от минут. `0m` разбирается в `0` секунд: форма
    верная, а что значение негодное — решает `load`.
    """
    if not isinstance(value, str):
        return None
    match = _DURATION_RE.fullmatch(value.strip().lower())
    if match is None:
        return None
    number = int(match.group("number"))
    return number * 3600 if match.group("unit") == "h" else number * 60


def _step_runs(value: object) -> dict:
    """Прогоны шага (план 9, S2): `timeout` одного прогона, `budget` шага и `path` поиска.

    Умолчание — 120 с на прогон и авто-бюджет шага (`None`, план 17, S5): страж
    исполняет пункты «Прогон» сам, до ревью, и это поведение по умолчанию — план обязан
    чем-то доказываться, а не пересказом исполнителя. Мусор в `pipeline.json` — ошибка
    конфигурации, а не молчаливое умолчание (тот же принцип, что у `_fix_rounds`): иначе
    владелец думает, что поднял бюджет, а страж работает по прежнему лимиту.
    Отсутствующий ключ — умолчание целиком; поля целые не меньше 1, неизвестные поля —
    тоже ошибка. `budget: null` — законное значение «авто»: предел считается по
    объявленным таймаутам прогонов шага (`gate.run_step_runs`). Фиксированного бюджета по
    умолчанию нет: 600 с при честном прогоне на 1800 с — гарантированный стоп.

    `path` (план 17, S10): `venv` (умолчание) — первый токен пункта ищется сначала в
    `.venv` проекта, затем в `PATH`; `off` — только `PATH`, прежнее поведение. Значение
    нормализуется (регистр и пробелы по краям, как у `risk_gate`), `null` — умолчание,
    иное — ошибка с полным именем ключа: молчаливое «не подействовало» здесь стоило бы
    красного прогона на ровном месте.
    """
    default = DEFAULTS["step_runs"]
    if value is None:
        return dict(default)
    if not isinstance(value, dict):
        raise ConfigError(f"step_runs должен быть объектом JSON, получено: {value!r}")
    out = dict(default)
    unknown = sorted(str(key) for key in value if key not in default)
    if unknown:
        raise ConfigError(f"step_runs: неизвестные поля {unknown}, "
                          f"допустимы {sorted(default)}, получено: {value!r}")
    for key in ("timeout", "budget"):
        raw = value.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ConfigError(f"step_runs.{key} должен быть целым числом секунд, "
                              f"получено: {raw!r}")
        if raw < 1:
            raise ConfigError(f"step_runs.{key} должен быть ≥ 1, получено: {raw!r}")
        out[key] = raw
    raw_path = value.get("path")
    if raw_path is not None:
        if not isinstance(raw_path, str):
            raise ConfigError(f"step_runs.path должен быть строкой `venv` или `off`, "
                              f"получено: {raw_path!r}")
        mode = raw_path.strip().lower()
        if mode not in ("venv", "off"):
            raise ConfigError(f"step_runs.path: допустимы `venv` и `off`, "
                              f"получено: {raw_path!r}")
        out["path"] = mode
    return out


def _novice(value: object) -> dict:
    """Ключи авто-приёма плана (план 21, S4): `auto_accept` и окно отмены `undo_hours`.

    Строгий разбор по образцу `_step_runs`: неизвестное поле — `ConfigError` со списком
    допустимых, `auto_accept` — только `bool`, `undo_hours` — целое не меньше 1. Причина:
    дверь приёма — решение владельца, и опечатка в `pipeline.json` не должна ни молча
    открывать её, ни молча закрывать без имени ключа в ошибке.
    """
    default = DEFAULTS["novice"]
    if value is None:
        return dict(default)
    if not isinstance(value, dict):
        raise ConfigError(f"novice должен быть объектом JSON, получено: {value!r}")
    out = dict(default)
    unknown = sorted(str(key) for key in value if key not in default)
    if unknown:
        raise ConfigError(f"novice: неизвестные поля {unknown}, "
                          f"допустимы {sorted(default)}, получено: {value!r}")
    raw = value.get("auto_accept")
    if raw is not None:
        if not isinstance(raw, bool):
            raise ConfigError(f"novice.auto_accept должен быть true или false, "
                              f"получено: {raw!r}")
        out["auto_accept"] = raw
    raw = value.get("undo_hours")
    if raw is not None:
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ConfigError(f"novice.undo_hours должен быть целым числом часов, "
                              f"получено: {raw!r}")
        if raw < 1:
            raise ConfigError(f"novice.undo_hours должен быть ≥ 1, получено: {raw!r}")
        out["undo_hours"] = raw
    return out


#: Роли, для которых `budgets` задаёт потолки попытки (план 17, S5): вид карточки
#: сводится к роли в `gate.BUDGET_CARD_ROLES`, потолок ищется по роли. Разведка и
#: карточки уровня плана сюда не входят: они лежат вне `ctx["cards"]`, и проверять их
#: на тике нечем.
BUDGET_ROLES = ("step", "review", "prompt")
BUDGET_FIELDS = ("max_calls", "max_output_tokens")


def _apply_contract(contract: dict | None = None) -> dict:
    """Перекрыть словари-умолчания движка значениями `contract.json` (план 27 S6).

    Строки-литералы выше остаются в тексте модуля как умолчание: их находит регулярка
    `tests/test_ui_server.py::test_new_key_rules_match_engine`. Значения контракта ложатся
    переприсваиванием; файла нет — всё остаётся как было.
    """
    data = _load_contract() if contract is None else contract
    if not data:
        return data
    global PROMPT_REVIEW_MODES, RISK_GATE_MODES, BUDGET_ROLES, BUDGET_FIELDS
    if isinstance(data.get("prompt_review_modes"), list):
        PROMPT_REVIEW_MODES = tuple(str(item) for item in data["prompt_review_modes"])
    if isinstance(data.get("risk_gate_modes"), list):
        RISK_GATE_MODES = tuple(str(item) for item in data["risk_gate_modes"])
    if isinstance(data.get("budget_roles"), list):
        BUDGET_ROLES = tuple(str(item) for item in data["budget_roles"])
    if isinstance(data.get("budget_fields"), list):
        BUDGET_FIELDS = tuple(str(item) for item in data["budget_fields"])
    roles = data.get("roles")
    if isinstance(roles, dict) and roles:
        DEFAULTS["profiles"] = {str(key): str(value) for key, value in roles.items()}
    runtimes = data.get("runtimes_defaults")
    if isinstance(runtimes, dict) and runtimes:
        DEFAULTS["runtimes"] = {str(key): str(value) for key, value in runtimes.items()}
    return data


try:
    _apply_contract()
except ConfigError:
    # Битый `contract.json` на импорте не роняет движок трейсбеком (план 27 S6): значения
    # остаются встроенными, а чистый отказ `ошибка: …` с кодом 2 отдаёт `load()` — та же
    # единая точка, что и для чужого протокола.
    pass


def _budgets(value: object) -> dict:
    """Потолки попытки по роли карточки (план 17, S5): `{роль: {поле: число}}`.

    Форма — как у `_tools` и `_runtime_guard`: неизвестная роль, неизвестное поле, мусор
    в значении (в том числе `true`/`false`, `0` и отрицательное) дают `ConfigError` с
    полным путём (`budgets.review.max_output_tokens`). Потолок `0` не значит «без
    потолка»: отсутствие поля — вот это значит, а ноль означал бы «первый же вызов над
    потолком» и останавливал бы любую попытку. Пустой раздел — прежнее поведение шага.
    """
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ConfigError(f"budgets должен быть объектом JSON, получено: {value!r}")
    out: dict[str, dict] = {}
    for role, limits in value.items():
        name = str(role).strip()
        if name not in BUDGET_ROLES:
            raise ConfigError(f"budgets: неизвестная роль {name!r}, допустимы "
                              f"{list(BUDGET_ROLES)}, получено: {value!r}")
        if limits is None:
            continue
        if not isinstance(limits, dict):
            raise ConfigError(f"budgets.{name} должен быть объектом JSON, получено: {limits!r}")
        block: dict[str, int] = {}
        unknown = sorted(str(key) for key in limits if key not in BUDGET_FIELDS)
        if unknown:
            raise ConfigError(f"budgets.{name}: неизвестные поля {unknown}, допустимы "
                              f"{list(BUDGET_FIELDS)}, получено: {limits!r}")
        for field in BUDGET_FIELDS:
            raw = limits.get(field)
            if raw is None:
                continue
            if isinstance(raw, bool) or not isinstance(raw, int):
                raise ConfigError(f"budgets.{name}.{field} должен быть целым числом, "
                                  f"получено: {raw!r}")
            if raw < 1:
                raise ConfigError(f"budgets.{name}.{field} должен быть ≥ 1, "
                                  f"получено: {raw!r}")
            block[field] = raw
        if block:
            out[name] = block
    return out


def _runtimes(value: object) -> dict[str, int]:
    """Роль → секунды из раздела `runtimes` (план 17, S5).

    Строки раздела уходят в аргумент борды (`--max-runtime`) как записаны, но движку они
    нужны числом: по лимиту роли считается бюджет прогонов и объясняется стоп. Мусор —
    `ConfigError` с полным именем ключа (`runtimes.step`), а не тихое умолчание: иначе
    «три часа» доехало бы до борды строкой и стало ошибкой CLI вместо ошибки конфига.
    Умолчания `step`/`review`/`prompt` остаются: раздел может называть только часть ролей.
    """
    default = DEFAULTS["runtimes"]
    if value is None:
        merged: dict = dict(default)
    elif not isinstance(value, dict):
        raise ConfigError(f"runtimes должен быть объектом JSON, получено: {value!r}")
    else:
        merged = dict(default)
        merged.update(value)
    out: dict[str, int] = {}
    for role, raw in merged.items():
        seconds = parse_duration(raw)
        if seconds is None:
            raise ConfigError(f"runtimes.{role}: ожидается длительность вида 45m или 3h, "
                              f"получено: {raw!r}")
        if seconds <= 0:
            raise ConfigError(f"runtimes.{role}: ожидается длительность больше нуля, "
                              f"получено: {raw!r}")
        out[str(role)] = seconds
    return out


def _tools(value: object) -> dict:
    """Порог залипания инструмента (план 17, S2): `stall_seconds` и `stall_repeats`.

    Форма — как у `_step_runs`, и это осознанно (Д3 постановки 17-S2): у порога нет
    значения-выключателя (`0` секунд означало бы «залипло всё»), а тихая подмена умолчанием
    скрыла бы от владельца, что его настройка не действует. Мусор — `ConfigError` с именем
    поля, а не `WARNING`: порог читает и карточка, и комментарий стража.
    """
    default = DEFAULTS["tools"]
    if value is None:
        return dict(default)
    if not isinstance(value, dict):
        raise ConfigError(f"tools должен быть объектом JSON, получено: {value!r}")
    out = dict(default)
    unknown = sorted(str(key) for key in value if key not in default)
    if unknown:
        raise ConfigError(f"tools: неизвестные поля {unknown}, "
                          f"допустимы {sorted(default)}, получено: {value!r}")
    for key in ("stall_seconds", "stall_repeats"):
        raw = value.get(key)
        if raw is None:
            continue
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ConfigError(f"tools.{key} должен быть целым числом, получено: {raw!r}")
        if raw < 1:
            raise ConfigError(f"tools.{key} должен быть ≥ 1, получено: {raw!r}")
        out[key] = raw
    return out


def _runtime_guard(value: object) -> dict:
    """Правило «повтор только с изменением условий» (план 17, S4): выключатель, потолок, множитель.

    Форма — как у `_tools` (Д6 постановки 17-S4): неизвестное поле и мусор в значении дают
    `ConfigError` с именем поля, а не тихое умолчание. Выключатель здесь — решение владельца
    (в этом проекте он выключен по замеру), и подмена его умолчанием скрыла бы, что правило
    снова работает; множитель ≤ 1.0 означал бы «повтор с тем же лимитом», то есть ровно ту
    петлю, ради которой правило и заведено.
    """
    default = DEFAULTS["runtime_guard"]
    if value is None:
        return dict(default)
    if not isinstance(value, dict):
        raise ConfigError(f"runtime_guard должен быть объектом JSON, получено: {value!r}")
    out = dict(default)
    unknown = sorted(str(key) for key in value if key not in default)
    if unknown:
        raise ConfigError(f"runtime_guard: неизвестные поля {unknown}, "
                          f"допустимы {sorted(default)}, получено: {value!r}")
    enabled = value.get("enabled")
    if enabled is not None:
        if not isinstance(enabled, bool):
            raise ConfigError(f"runtime_guard.enabled должен быть true или false, "
                              f"получено: {enabled!r}")
        out["enabled"] = enabled
    escalations = value.get("escalations")
    if escalations is not None:
        if isinstance(escalations, bool) or not isinstance(escalations, int):
            raise ConfigError(f"runtime_guard.escalations должен быть целым числом, "
                              f"получено: {escalations!r}")
        if escalations < 0:
            raise ConfigError(f"runtime_guard.escalations должен быть ≥ 0, "
                              f"получено: {escalations!r}")
        out["escalations"] = escalations
    factor = value.get("factor")
    if factor is not None:
        if isinstance(factor, bool) or not isinstance(factor, (int, float)):
            raise ConfigError(f"runtime_guard.factor должен быть числом, получено: {factor!r}")
        if float(factor) <= 1.0:
            raise ConfigError(f"runtime_guard.factor должен быть больше 1.0, "
                              f"получено: {factor!r}")
        out["factor"] = float(factor)
    return out


def _watchdog_number(value: object, default: int) -> int | None:
    """Целое ≥ 0 из настройки: строка из цифр и целое `1.0` годятся, `bool` — нет.

    `None` — значение не принято (вызывающий берёт умолчание и пишет WARNING).
    `0` — законное значение: проверка выключена, а не «мусор».
    """
    if value is None:
        return default
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value >= 0 else None
    if isinstance(value, float):
        return int(value) if value >= 0 and value.is_integer() else None
    if isinstance(value, str):
        text = value.strip()
        return int(text) if text.isdigit() else None
    return None


def _notify_limits(notify: dict) -> dict:
    """Пределы доклада (план 24): `stop_age_minutes`, `repeat_minutes`, `blocked_age_minutes`.

    Разбор терпимый, как у `watchdog`: это предел, а не гейт, поэтому опечатка владельца
    не роняет загрузку. Мусор, ноль, отрицательное и `bool` дают умолчание и одну строку
    WARNING в stderr — молча подменять порог владельца тоже нельзя. Остальные ключи
    `notify` не трогаются: их разбирают свои потребители.
    """
    default = {"stop_age_minutes": DEFAULTS["notify"]["stop_age_minutes"],
               "repeat_minutes": DEFAULTS["notify"]["repeat_minutes"],
               # Возраст блокировки карточки (план 24, S5): ниже — владелец ждёт ответа
               # молча, выше — сообщение с командой `unblock`.
               "blocked_age_minutes": DEFAULTS["notify"]["blocked_age_minutes"]}
    out = dict(notify)
    for key, fallback in default.items():
        raw = out.get(key, fallback)
        number = _watchdog_number(raw, fallback)
        if not number:
            print(f"WARNING: notify.{key}={raw!r} — беру {fallback}", file=sys.stderr)
            out[key] = fallback
            continue
        out[key] = number
    return out


def _keeper_limits(value: object) -> dict:
    """Порог живости смотрителя (план 24, S4): `keeper.silence_minutes`.

    Разбор терпимый, как у `_watchdog`: это предел, а не гейт, поэтому опечатка
    владельца не роняет конвейер. Приём «принято / не принято» — `number is None`,
    а не `if not number:` как у `_notify_limits`: `0` здесь законное значение
    (вид выключен, Д3), и полночное `if not number:` увело бы его в умолчание 120.
    Мусор даёт умолчание и одну строку WARNING в stderr.
    """
    default = DEFAULTS["keeper"]
    out = dict(default)
    if value is None:
        return out
    if not isinstance(value, dict):
        print(f"WARNING: keeper={value!r} — ожидается объект, беру умолчания {default}",
              file=sys.stderr)
        return out
    for key, raw in value.items():
        if key not in default:
            print(f"WARNING: keeper.{key}={raw!r} — неизвестный ключ, беру"
                  f" {sorted(default)}", file=sys.stderr)
            continue
        number = _watchdog_number(raw, default[key])
        if number is None:
            print(f"WARNING: keeper.{key}={raw!r} — беру {default[key]}", file=sys.stderr)
            continue
        out[key] = number
    return out


def _watchdog(value: object) -> dict:
    """Пороги смотрителя и стража (план 10, S2): терпимый разбор, а не `ConfigError`.

    Форма осознанно отличается от `_fix_rounds` и `_quiet_hours`: там мусор — ошибка
    конфигурации, потому что значение гейт. Здесь предел не гейт — тик не должен
    вставать из-за опечатки владельца, поэтому мусор даёт умолчание и одну строку
    WARNING в stderr (его видит cron-лог; stdout читают панель и cron — туда нельзя).
    """
    default = DEFAULTS["watchdog"]
    out = dict(default)
    if value is None:
        return out
    if not isinstance(value, dict):
        print(f"WARNING: watchdog={value!r} — ожидается объект, беру умолчания"
              f" {default}", file=sys.stderr)
        return out
    for key, raw in value.items():
        if key not in default:
            print(f"WARNING: watchdog.{key}={raw!r} — неизвестный ключ, беру"
                  f" {sorted(default)}", file=sys.stderr)
            continue
        number = _watchdog_number(raw, default[key])
        if number is None:
            print(f"WARNING: watchdog.{key}={raw!r} — беру {default[key]}", file=sys.stderr)
            continue
        out[key] = number
    return out


#: Вид карточки → роль, чей лимит времени к ней применяется (план 20, S1).
#: Та же карта, что `gate.BUDGET_CARD_ROLES`: у стража она про бюджет прогонов, здесь —
#: про предел незавершённой попытки. Паритет двух карт стережёт тест
#: `tests/engine/test_keeper_zombie.py::test_role_map_matches_gate`; вторая карта не
#: заводится, потому что «сколько идёт карточка шага» и «сколько ей бюджета» — один вопрос.
CARD_ROLE_BY_KIND = {
    "step": "step",
    "fix": "step",
    "prompt": "prompt",
    "promptfix": "prompt",
    "promptfix-stale": "prompt",
    "promptreview": "prompt",
    "review": "review",
    "rereview": "review",
}


def run_deadline_seconds(runtime_seconds: dict, role: str, grace_minutes: int) -> int:
    """Предел незавершённой попытки: лимит роли плюс надбавка, в секундах.

    Единственная формула возраста попытки в проекте (план 20, S1): её зовут сканер
    симптомов, тик (S3) и страж (план 19, S3). Второй такой формулы быть не должно —
    иначе «зависла ли попытка» получит два ответа. Роли нет в `runtime_seconds` — `0`:
    порога нет, вид молчит вместо выдуманной находки.
    """
    seconds = int((runtime_seconds or {}).get(role) or 0)
    if seconds <= 0:
        return 0
    return seconds + max(0, int(grace_minutes or 0)) * 60


def _pause_time(value: object, where: str) -> int:
    """Время окна паузы в минутах суток; всё, кроме `ЧЧ:ММ`, — ошибка конфигурации.

    Молчаливого умолчания здесь нет намеренно (тот же принцип, что у `_fix_rounds`):
    пауза выключает конвейер, и окно, тихо прочитанное не так, означало бы простой
    или работу не в те часы, которых ждёт владелец.
    """
    text = str(value if value is not None else "").strip()
    match = PAUSE_TIME_RE.match(text)
    if not match:
        raise ConfigError(f"{where}: ожидается время ЧЧ:ММ (например, 23:00), "
                          f"получено: {value!r}")
    return int(match.group(1)) * 60 + int(match.group(2))


def _quiet_hours(value: object) -> dict:
    """Окна тихих часов: `enabled`, до двух интервалов `ЧЧ:ММ`–`ЧЧ:ММ` и `scope`.

    `scope`: `pause` (умолчание — окна глушат тик) или `notify` (окна глушат только
    уведомления, тик идёт); иное значение — ошибка с именем поля. Пустой список окон
    законен и при `enabled: true`: пауза включена, но расписания нет — тики идут
    круглосуточно (так настройка, начатая в панели, не выключает конвейер, пока
    интервалы не заданы). Пересечение окон не ошибка: два окна — это «когда не работать»,
    и лишнее покрытие ни на что не влияет.
    """
    default = DEFAULTS["quiet_hours"]
    if value is None:
        return {"enabled": bool(default["enabled"]), "windows": [],
                "scope": QUIET_SCOPE_DEFAULT}
    if not isinstance(value, dict):
        raise ConfigError(f"quiet_hours должен быть объектом JSON, получено: {value!r}")
    enabled = value.get("enabled", default["enabled"])
    if not isinstance(enabled, bool):
        raise ConfigError(f"quiet_hours.enabled должен быть true или false, "
                          f"получено: {enabled!r}")
    scope = value.get("scope", default["scope"])
    if not isinstance(scope, str) or scope not in QUIET_SCOPES:
        raise ConfigError(f"quiet_hours.scope: ожидается pause или notify, "
                          f"получено: {scope!r}")
    raw_windows = value.get("windows")
    if raw_windows is None:
        raw_windows = []
    if not isinstance(raw_windows, list):
        raise ConfigError(f"quiet_hours.windows должен быть списком интервалов, "
                          f"получено: {raw_windows!r}")
    if len(raw_windows) > PAUSE_WINDOWS_MAX:
        raise ConfigError(f"quiet_hours.windows: интервалов не больше {PAUSE_WINDOWS_MAX}, "
                          f"получено: {len(raw_windows)}")
    windows: list[dict] = []
    for index, item in enumerate(raw_windows, start=1):
        if not isinstance(item, dict):
            raise ConfigError(f"quiet_hours.windows[{index}]: нужен объект "
                              f'{{"from": "23:00", "to": "07:00"}}, получено: {item!r}')
        start = _pause_time(item.get("from"), f"quiet_hours.windows[{index}].from")
        end = _pause_time(item.get("to"), f"quiet_hours.windows[{index}].to")
        if start == end:
            raise ConfigError(f"quiet_hours.windows[{index}]: начало и конец совпадают — "
                              f"интервал не задан")
        window = {"from": _hhmm(start), "to": _hhmm(end)}
        if window in windows:
            raise ConfigError(f"quiet_hours.windows[{index}]: интервал "
                              f"{window['from']}–{window['to']} уже задан")
        windows.append(window)
    return {"enabled": enabled, "windows": windows, "scope": scope}


def _hhmm(minutes: int) -> str:
    """Минуты суток обратно в `ЧЧ:ММ` — форма, в которой окно живёт в конфиге."""
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def _in_window(minute: int, start: int, end: int) -> bool:
    """Минута суток внутри интервала `[start, end)`; конец раньше начала — через полночь."""
    if end > start:
        return start <= minute < end
    return minute >= start or minute < end


def pause_state(cfg: Config, now: float | None = None) -> dict:
    """Тихие часы на момент *now* (epoch; локальное время ОС, как у сводки).

    Одна форма ответа и для панели, и для CLI, и для тика: `enabled`, `windows`,
    `scope` и `scope_line` (режим окон и его готовая строка), `in_window` (окно
    действует сейчас, при любом режиме), `paused` (тик на паузе: окно действует и
    `scope == "pause"`), `window` (активное окно или None), `until` (конец окна) и
    `reason` — готовая строка для владельца. Часы читаются ровно здесь: решение о
    тихих часах — функция состояния и времени, без модели и без истории.
    """
    data = cfg.quiet_hours if isinstance(cfg.quiet_hours, dict) else {}
    windows = list(data.get("windows") or [])
    enabled = bool(data.get("enabled"))
    scope = data.get("scope")
    if not isinstance(scope, str) or scope not in QUIET_SCOPES:
        scope = QUIET_SCOPE_DEFAULT
    moment = time.time() if now is None else float(now)
    local = time.localtime(moment)
    minute = local.tm_hour * 60 + local.tm_min
    state = {"enabled": enabled, "windows": windows, "scope": scope,
             "scope_line": quiet_scope_line(scope), "in_window": False,
             "paused": False, "window": None,
             "until": "", "at": time.strftime("%H:%M", local), "reason": ""}
    if not enabled:
        state["reason"] = "пауза по расписанию выключена"
        return state
    if not windows:
        state["reason"] = "пауза по расписанию включена, интервалы не заданы"
        return state
    for window in windows:
        start = _pause_time(window.get("from"), "quiet_hours.windows.from")
        end = _pause_time(window.get("to"), "quiet_hours.windows.to")
        if _in_window(minute, start, end):
            state.update({"in_window": True, "window": window, "until": window["to"]})
            if scope == "notify":
                state["reason"] = (
                    f"тихие часы: окно {window['from']}–{window['to']} действует "
                    f"(сейчас {state['at']}), тики идут, уведомления до {window['to']} "
                    f"не отправляются")
            else:
                state.update({
                    "paused": True,
                    "reason": (f"пауза по расписанию: окно {window['from']}–{window['to']} "
                               f"действует (сейчас {state['at']}), тики до {window['to']}"),
                })
            return state
    span = ", ".join(f"{w['from']}–{w['to']}" for w in windows)
    if scope == "notify":
        state["reason"] = (f"тихие часы: сейчас не окно ({span}), "
                           f"тики идут, уведомления уходят")
    else:
        state["reason"] = f"пауза по расписанию: сейчас не окно ({span}), тики идут"
    return state


def quiet_notify(cfg: Config, now: float | None = None) -> bool:
    """Окна глушат только уведомления (scope notify в окне), тик при этом идёт."""
    state = pause_state(cfg, now)
    return bool(state.get("in_window")) and state.get("scope") == "notify"


@dataclass(frozen=True)
class Config:
    """Разобранная конфигурация одного проекта."""

    repo: Path
    project: str
    board: str
    driver: str
    prompter: str
    reviewer: str
    step_skills: tuple[str, ...]
    review_skills: tuple[str, ...]
    prompt_skills: tuple[str, ...]
    # Режим проверки доверия профиля-ассайни к проекту (план 19, S7): `warn` | `enforce`.
    trust_check: str
    plans_dir: Path
    reviews_dir: Path
    prompts_dir: Path
    state_dir: Path
    journal_marker: str
    steps_marker: str
    step_regex: re.Pattern
    default_plan: str | None
    driven: tuple[str, ...]
    require_prompt: bool
    prefetch_prompt: bool
    autonomy: bool
    # Очередь дерева (план 17, S8): одно дерево — один шаг, и предел ожидания в секундах.
    one_step_per_repo: bool
    queue_wait_limit: int
    prompt_review: str
    risk_gate: str
    max_fix_rounds: int
    max_fix_rounds_high: int
    max_stale_rebuilds: int
    max_plan_growth: dict
    step_runs: dict
    novice: dict
    tools: dict
    runtime_guard: dict
    watchdog: dict
    # Живость смотрителя (план 24, S4): `silence_minutes` — порог тишины скана.
    keeper: dict
    quiet_hours: dict
    budgets: dict
    step_runtime: str
    review_runtime: str
    prompt_runtime: str
    # Роль → секунды (17-S5): строки `runtimes` остаются как записаны (они уходят в
    # аргумент борды), а разобранные значения живут здесь — по ним считаются бюджеты.
    runtime_seconds: dict
    tenant: str
    git_commit: bool
    git_push: bool
    notify: dict
    kanban_db: Path

    def rel(self, path: Path) -> str:
        """Путь относительно корня проекта (`docs/plans/01-x.md`); вне репо — имя."""
        try:
            return Path(path).resolve().relative_to(self.repo.resolve()).as_posix()
        except ValueError:
            return Path(path).name

    def abs(self, rel: str) -> Path:
        return (self.repo / rel).resolve()

    @property
    def state(self) -> dict:
        """Сырой словарь конфигурации (для ролей-скиллов и отчётов)."""
        return self._raw

    _raw: dict = None  # type: ignore[assignment]


def routing_map(cfg: Config) -> dict[str, str]:
    """Маршрут «предметка → профиль» из слитого конфига; мусор — `ConfigError`.

    Ключ — предметка шага (ограничение токена владельца), значение — непустая строка
    (имя профиля Hermes). Молчаливого отбрасывания нет: владелец должен узнать, что его
    маршрут не подействовал (тот же принцип, что у `_fix_rounds`).
    """
    raw = (cfg._raw or {}).get("routing")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"routing должен быть объектом JSON, получено: {raw!r}")
    out: dict[str, str] = {}
    for key, target in raw.items():
        name = str(key).strip()
        if not ROUTING_KEY_RE.fullmatch(name):
            raise ConfigError(
                f"routing: ключ {name!r} не подходит под шаблон [a-z][a-z0-9_-]{{1,30}}")
        if not isinstance(target, str) or not target.strip():
            raise ConfigError(
                f"routing: значение ключа {name!r} должно быть непустой строкой, "
                f"получено: {target!r}")
        out[name] = target.strip()
    return out


def known_profiles(cfg: Config) -> set[str]:
    """Допустимые профили: значения `profiles` плюс значения маршрута.

    Идёт в текст ошибки «неизвестный исполнитель»: владельцу нужен список того, что
    действительно можно писать в «Исполнитель:».
    """
    raw = cfg._raw or {}
    names: set[str] = set()
    profiles = raw.get("profiles")
    if isinstance(profiles, dict):
        for value in profiles.values():
            name = str(value).strip()
            if name:
                names.add(name)
    names.update(routing_map(cfg).values())
    return names


def setup_stdio() -> None:
    """UTF-8 в stdout/stderr.

    Без этого на Windows-консолях (cp1251) любой русский вывод движка падает
    с UnicodeEncodeError, и страж выглядит «сломанным». Вызывается из main().
    """
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if reconf is None:  # подменённый поток (pytest, IDE)
            continue
        try:
            reconf(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


DEBUG_ENV = "STEP_PIPELINE_DEBUG"


def debug_enabled() -> bool:
    """Отладочный вывод включён: `STEP_PIPELINE_DEBUG=1`.

    Зачем отдельная ручка: часть `except` в движке глотает исключение намеренно
    (необязательный шаг не должен ронять тик), но молчать о нём совсем нельзя —
    иначе «почему не сработало» не выяснить. По умолчанию вывод молчит: stdout
    движка читают cron-лог и панель, лишняя строка там — шум.
    """
    value = (os.environ.get(DEBUG_ENV) or "").strip().lower()
    return value not in ("", "0", "false", "нет", "no")


def debug_note(where: str, exc: object) -> None:
    """Сказать в stderr, что исключение поймано и подавлено (только в отладке)."""
    if debug_enabled():
        print(f"[{where}] подавлено: {exc}", file=sys.stderr)


def _kanban_db(board: str) -> Path:
    override = os.environ.get("PIPELINE_KANBAN_DB")
    if override:
        return Path(override)
    local = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(local) / "hermes" / "kanban" / "boards" / board / "kanban.db"


def _read_text(path: Path) -> str:
    """Прочитать файл, пережив короткий замок замены на Windows (0.46.0).

    Панель пишет `pipeline.json` через `os.replace`: на Windows имя файла на миг
    занято, и без повтора тик падал бы `PermissionError` ровно в момент, когда
    владелец сохраняет настройки. Повтор короткий (200 мс) и только на этот код.
    """
    for attempt in range(_READ_ATTEMPTS):
        try:
            return path.read_text(encoding="utf-8")
        except PermissionError:
            if attempt == _READ_ATTEMPTS - 1:
                raise
            time.sleep(_READ_PAUSE)
    raise AssertionError("недостижимо")


def load(repo: Path | str | None = None) -> Config:
    """Прочитать `pipeline.json` проекта. Нет файла — ошибка, а не молчаливые умолчания."""
    contract = _load_contract()
    if contract and contract["protocol"] != PROTOCOL:
        raise ConfigError(f"протокол {contract['protocol']}, ожидался {PROTOCOL}")
    root = Path(repo or os.environ.get("PIPELINE_REPO")
                or Path(__file__).resolve().parents[1]).resolve()
    path = Path(os.environ.get("PIPELINE_CONFIG") or root / CONFIG_NAME)
    if not path.is_file():
        if os.environ.get("PIPELINE_ASSUME_DEFAULTS") == "1":
            # режим предпросмотра: читаем проект, в котором конвейер ещё не установлен
            data = json.loads(json.dumps(DEFAULTS))
        else:
            raise ConfigError(
                f"нет файла конфигурации конвейера: {path}. "
                f"Скопируй шаблон (templates/pipeline.json.example) или запусти install.py")
    else:
        try:
            data = json.loads(_read_text(path))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"pipeline.json не разбирается как JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError("pipeline.json должен быть объектом JSON")
    raw = _deep_merge(DEFAULTS, data)

    profiles = raw.get("profiles") or {}
    skills = raw.get("skills") or {}
    paths = raw.get("paths") or {}
    runtimes = raw.get("runtimes") or {}
    notify = _notify_limits(dict(raw.get("notify") or {}))

    board = os.environ.get("PIPELINE_BOARD") or str(raw.get("board") or "").strip()
    if not board:
        raise ConfigError("в pipeline.json не задана борда (`board`)")

    driven = _env_list("PIPELINE_PLANS")
    if driven is None:
        driven = tuple(str(item).strip() for item in raw.get("driven_plans") or [] if str(item).strip())
    if not driven:
        driven = ()

    state_dir = Path(os.environ.get("PIPELINE_STATE_DIR") or paths.get("state") or ".pipeline/state")
    if not state_dir.is_absolute():
        state_dir = root / state_dir

    regex = str(raw.get("step_id_regex") or DEFAULTS["step_id_regex"])
    pattern = regex if regex.startswith("^") else "^" + regex
    try:
        step_regex = re.compile(pattern)
    except re.error as exc:
        raise ConfigError(f"step_id_regex не компилируется: {pattern}: {exc}") from exc
    if "id" not in step_regex.groupindex:
        raise ConfigError(f"в step_id_regex нет именованной группы id: {pattern}")

    prompt_review = str(raw.get("prompt_review") or "auto").strip().lower()
    if prompt_review not in PROMPT_REVIEW_MODES:
        raise ConfigError(f"prompt_review: неизвестный режим {prompt_review!r}; допустимо: "
                          f"auto | always | never")

    risk_gate = str(raw.get("risk_gate") or DEFAULTS["risk_gate"]).strip().lower()
    if risk_gate not in RISK_GATE_MODES:
        raise ConfigError(f"risk_gate: неизвестный режим {risk_gate!r}; допустимо: "
                          f"spec | hold")

    # Доверие профиля к проекту (план 19, S7): регистр и пробелы не значимы, мусор — ошибка
    # конфигурации. Молчаливое `warn` скрыло бы от владельца, что его `enforce` не работает.
    trust_check = str(skills.get("trust_check") or DEFAULTS["skills"]["trust_check"]).strip().lower()
    if trust_check not in TRUST_CHECK_MODES:
        raise ConfigError(f"skills.trust_check: неизвестный режим {trust_check!r}; допустимо: "
                          f"warn | enforce")

    cfg = Config(
        repo=root,
        project=str(raw.get("project") or root.name),
        board=board,
        driver=str(profiles.get("driver") or "default"),
        prompter=str(profiles.get("prompter") or "prompter"),
        reviewer=str(profiles.get("reviewer") or "reviewer"),
        step_skills=tuple(skills.get("step") or ()),
        review_skills=tuple(skills.get("review") or ()),
        prompt_skills=tuple(skills.get("prompt") or ()),
        trust_check=trust_check,
        plans_dir=root / str(paths.get("plans") or "docs/plans"),
        reviews_dir=root / str(paths.get("reviews") or "docs/reviews"),
        prompts_dir=root / str(paths.get("prompts") or "docs/prompts"),
        state_dir=state_dir,
        journal_marker=str((raw.get("markers") or {}).get("journal") or "журнал").lower(),
        steps_marker=str((raw.get("markers") or {}).get("steps") or "шаг").lower(),
        step_regex=step_regex,
        default_plan=(str(raw["default_plan"]) if raw.get("default_plan") else None),
        driven=driven,
        require_prompt=bool(raw.get("require_prompt", True)),
        prefetch_prompt=bool(raw.get("prefetch_prompt", True)),
        autonomy=_autonomy_flag(raw["autonomy"]),
        one_step_per_repo=_one_step_per_repo(raw["one_step_per_repo"]),
        queue_wait_limit=_queue_wait_limit(raw["queue_wait_limit"]),
        prompt_review=prompt_review,
        risk_gate=risk_gate,
        max_fix_rounds=_fix_rounds(raw.get("max_fix_rounds")),
        max_fix_rounds_high=_fix_rounds_high(raw.get("max_fix_rounds_high")),
        max_stale_rebuilds=_stale_rebuilds(raw.get("max_stale_rebuilds")),
        max_plan_growth=_plan_growth(raw.get("max_plan_growth")),
        step_runs=_step_runs(raw.get("step_runs")),
        novice=_novice(raw.get("novice")),
        tools=_tools(raw.get("tools")),
        runtime_guard=_runtime_guard(raw.get("runtime_guard")),
        watchdog=_watchdog(raw.get("watchdog")),
        keeper=_keeper_limits(raw.get("keeper")),
        quiet_hours=_quiet_hours(raw.get("quiet_hours")),
        budgets=_budgets(raw.get("budgets")),
        step_runtime=str(runtimes.get("step") or "3h"),
        review_runtime=str(runtimes.get("review") or "150m"),
        prompt_runtime=str(runtimes.get("prompt") or "45m"),
        runtime_seconds=_runtimes(runtimes),
        tenant=str((raw.get("kanban") or {}).get("tenant") or "plan"),
        git_commit=bool((raw.get("git") or {}).get("commit", True)),
        git_push=bool((raw.get("git") or {}).get("push", True)),
        notify=notify,
        kanban_db=_kanban_db(board),
    )
    object.__setattr__(cfg, "_raw", raw)
    # Маршрут предметок проверяется на загрузке: мусор в `routing` роняет конвейер с
    # именем ключа, а не превращается в молчаливое «маршрута нет» (S7).
    routing_map(cfg)
    return cfg
