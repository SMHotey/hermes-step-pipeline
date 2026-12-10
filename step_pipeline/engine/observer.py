# -*- coding: utf-8 -*-
"""Наблюдение за конвейерами: один проход смотрителя за интервал (план 17, S9).

Режим только читает. Его артефакты — вход (`state/observer/input-*.json`), отчёт
(`state/observer/report-*.md`), отметка интервала (`state/observer/last.json`), строка
`observer_report` в истории хоста и ОДНА карточка наблюдения. Ни карточек шагов, ни
тика стража, ни снятия стопов, ни починок, ни коммитов режим не делает: лечит
смотритель (`--heal`, белый список плана 10).

Включается блоком `observer` корневого реестра проектов и по умолчанию выключен:

```json
{"observer": {"enabled": true, "interval_minutes": 45, "projects": ["*"],
              "notify": "decisions", "notify_min_gap_hours": 6}}
```

Хост разбора — проект, чей cron тикнул: там же `last.json` и строка истории, поэтому
вход, отчёт, карточка и лента говорят об одном прогоне (Д8).

Правила поиска реестра повторены здесь, а не импортированы из `step_pipeline.project`:
пакета в движке нет (`config.ENGINE_FILES`), и импорт уронил бы движок в проекте.
Паритет с `project.projects_file` стережёт `tests/test_observer.py` — прецедент
`keeper_scan.install_home`.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import config as config_mod
import keeper_heal
import keeper_scan
import registry
import state_io

# ───────────────────────────── константы ─────────────────────────────

#: Каталог артефактов разбора внутри каталога состояния хоста (Д8).
OBSERVER_DIR = "observer"
INPUT_PREFIX = "input-"
REPORT_PREFIX = "report-"
LAST_NAME = "last.json"

#: Префикс ключа карточки наблюдения. Метка в хвосте обязательна (Д10): ключ без неё
#: идемпотентностью борды вернул бы закрытую карточку, и наблюдение встало бы навсегда.
CARD_KEY_PREFIX = "observer:"
OBSERVER_SKILL = "pipeline-keeper"

#: Действие строки истории. Своей записи режим не заводит: `gate.append_history` (Д11).
ACTION = "observer_report"

#: Умолчания блока `observer` (п.1 постановки).
DEFAULT_INTERVAL_MINUTES = 45
DEFAULT_PROJECTS = ("*",)
DEFAULT_NOTIFY = "decisions"
DEFAULT_NOTIFY_GAP_HOURS = 6.0
NOTIFY_MODES = ("decisions", "off")

#: Статусы карточки, после которых наблюдение вправе заказать новую. `blocked` сюда не
#: входит намеренно: заблокированная карточка ждёт человека, и новый разбор каждый час
#: был бы спамом, а не наблюдением.
CARD_DONE_STATUSES = ("done", "archived", "cancelled", "failed", "crashed", "timed_out",
                      "gave_up")

#: Пределы объёма: разбор — сводка, а не второй сканер.
ACTIONS_LIMIT = 40              # действий за интервал в разборе проекта
HISTORY_SCAN_LINES = 500        # сколько последних строк истории читать
LOG_TAIL_LINES = 40             # хвост лога роли, который читается перед отбором ошибок
ERROR_LINES_LIMIT = 3           # строк ошибок на роль

#: Мера молчания cron (Д6). Период джобы смотрителя — часовой обход (`5 * * * *`,
#: `setup_flow.KEEPER_CRON`), и история проекта обновляется не чаще одного раза за
#: проход наблюдения. Поэтому нормальный возраст последней записи равен периоду джобы,
#: а не интервалу наблюдения: при `interval_minutes: 45` живой часовой cron иначе
#: объявлялся бы мёртвым на каждом тихом проходе. Запас покрывает задержку тика cron.
CRON_PERIOD_MINUTES = 60        # период джобы смотрителя (`5 * * * *`)
CRON_GRACE_MINUTES = 15         # запас сверх периода: тик cron вправе опоздать

#: Строка ошибки в логе роли: модели пишут и `ERROR`, и `Traceback`.
ERROR_RE = re.compile(r"(?i)\b(error|traceback|exception)\b")

STATUS_OK = "ok"
STATUS_DISABLED = "disabled"
STATUS_BAD_CONFIG = "bad_config"
STATUS_SKIPPED = "skipped"
STATUS_PAUSED = "paused"
STATUS_REPORTED = "reported"
STATUS_ERROR = "error"

REASON_INTERVAL = "interval"
REASON_NO_PROJECTS = "no_projects"

#: Метки строк разбора: что снимется само и что требует решения владельца.
MARK_SELF = "само"
MARK_DECISION = "решение"

PAUSE_TEXT = "на паузе по расписанию"


# ───────────────────────────── реестр проектов ─────────────────────────────

def hermes_home() -> Path:
    """Каталог профиля Hermes — зеркало `project.hermes_home` (Д2, паритет тестом)."""
    env = os.environ.get("HERMES_HOME")
    if env:
        return Path(env).expanduser()
    local = os.environ.get("LOCALAPPDATA")
    base = Path(local) / "hermes" if local else Path.home() / ".hermes"
    profile = os.environ.get("HERMES_PROFILE")
    if profile and (base / "profiles" / profile).is_dir():
        return base / "profiles" / profile
    return base


def install_home() -> Path:
    """Корень установки: профильный путь схлопывается (как `keeper_scan.install_home`)."""
    return keeper_scan.install_home()


def projects_path() -> Path:
    """Реестр проектов: env `PIPELINE_PROJECTS_FILE` → корень установки → профиль.

    Копия правил `project.projects_file` (Д2). Порядок важен: реестр корня сильнее
    профильного, иначе панель и cron, запущенные в профиле, видели бы только свой проект.
    """
    env = os.environ.get("PIPELINE_PROJECTS_FILE")
    if env:
        return Path(env).expanduser()
    root_file = install_home() / "projects.json"
    if root_file.is_file():
        return root_file
    return hermes_home() / "projects.json"


def _registry_entries(path: Path | None = None) -> list[dict]:
    """Записи реестра `{id, name, root}` без проверки существования каталогов.

    Битый файл — пустой список: разбор без проектов полезнее падения. О самом файле
    скажет `settings` (битый реестр там — `bad_config`).
    """
    source = Path(path) if path is not None else projects_path()
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = data.get("projects") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    taken: set[str] = set()
    for index, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        root = str(item.get("root") or item.get("path") or "").strip()
        if not root:
            continue
        name = str(item.get("name") or "").strip() or Path(root).name
        project_id = str(item.get("id") or "").strip() or f"project-{index + 1}"
        while project_id in taken:
            project_id = f"{project_id}-2"
        taken.add(project_id)
        out.append({"id": project_id, "name": name, "root": root})
    return out


# ───────────────────────────── настройки режима ─────────────────────────────

def _number(value: object, key: str, minimum: float) -> float:
    """Число из блока `observer`; bool числом не считается (`True` — не минуты)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"observer.{key}: ожидается число, получено {value!r}")
    if float(value) < minimum:
        raise ValueError(f"observer.{key}: значение {value!r} меньше {minimum:g}")
    return float(value)


def settings(path: Path | None = None) -> dict:
    """Нормализованные настройки режима из блока `observer` реестра проектов.

    Статусы: `ok` (включено), `disabled` (блока нет или `enabled: false`), `bad_config`
    (значение не того типа). Тихая выгрузка наблюдения из-за опечатки запрещена:
    `bad_config` называет ключ, и режим молчит так же, как выключенный (п.1).
    """
    source = Path(path) if path is not None else projects_path()
    out = {"status": STATUS_DISABLED, "reason": "", "path": str(source),
           "enabled": False, "interval_minutes": DEFAULT_INTERVAL_MINUTES,
           "projects": list(DEFAULT_PROJECTS), "notify": DEFAULT_NOTIFY,
           "notify_min_gap_hours": DEFAULT_NOTIFY_GAP_HOURS}
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except FileNotFoundError:
        out["reason"] = f"реестр проектов не найден: {source}"
        return out
    except (OSError, ValueError) as exc:
        out.update(status=STATUS_BAD_CONFIG,
                   reason=f"реестр проектов не читается: {source}: {exc}")
        return out
    if not isinstance(data, dict):
        out.update(status=STATUS_BAD_CONFIG, reason="реестр проектов не объект JSON")
        return out
    block = data.get("observer")
    if block is None:
        out["reason"] = "блока observer в реестре нет"
        return out
    if not isinstance(block, dict):
        out.update(status=STATUS_BAD_CONFIG, reason="observer: блок должен быть объектом")
        return out
    try:
        if "enabled" in block and not isinstance(block["enabled"], bool):
            raise ValueError(f"observer.enabled: ожидается true/false,"
                             f" получено {block['enabled']!r}")
        out["enabled"] = bool(block.get("enabled", False))
        if "interval_minutes" in block:
            out["interval_minutes"] = int(_number(block["interval_minutes"],
                                                  "interval_minutes", 1))
        if "projects" in block:
            items = block["projects"]
            if not isinstance(items, list) or not items or \
                    any(not isinstance(item, str) or not item.strip() for item in items):
                raise ValueError("observer.projects: ожидается непустой список строк")
            out["projects"] = [str(item).strip() for item in items]
        if "notify" in block:
            mode = block["notify"]
            if not isinstance(mode, str):
                raise ValueError(f"observer.notify: ожидается строка, получено {mode!r}")
            # Неизвестное значение — «decisions» (Д9): строже молчания.
            lowered = mode.strip().lower()
            out["notify"] = lowered if lowered in NOTIFY_MODES else DEFAULT_NOTIFY
        if "notify_min_gap_hours" in block:
            out["notify_min_gap_hours"] = _number(block["notify_min_gap_hours"],
                                                  "notify_min_gap_hours", 0)
    except ValueError as exc:
        out.update(status=STATUS_BAD_CONFIG, reason=str(exc), enabled=False)
        return out
    if not out["enabled"]:
        out["status"] = STATUS_DISABLED
        out["reason"] = "наблюдение выключено (observer.enabled: false)"
        return out
    out["status"] = STATUS_OK
    out["reason"] = ""
    return out


def select_projects(st: dict, entries: list[dict] | None = None) -> list[dict]:
    """Проекты списка настроек: `*` — все записи реестра, у которых есть `pipeline.json`."""
    found = _registry_entries(Path(st["path"])) if entries is None else list(entries)
    wanted = [str(item) for item in st.get("projects") or DEFAULT_PROJECTS]
    if "*" in wanted:
        chosen = found
    else:
        chosen = [item for item in found
                  if item["id"] in wanted or item["name"] in wanted
                  or Path(item["root"]).name in wanted]
    out: list[dict] = []
    for item in chosen:
        root = Path(item["root"]).expanduser()
        if (root / "pipeline.json").is_file():
            out.append({**item, "root": root})
    return out


# ───────────────────────────── артефакты ─────────────────────────────

def observer_dir(state_dir) -> Path:
    """Каталог разбора в каталоге состояния хоста."""
    return Path(state_dir) / OBSERVER_DIR


def last_path(state_dir) -> Path:
    """Отметка интервала: `ts` последнего разбора и `notified_ts` уведомления."""
    return observer_dir(state_dir) / LAST_NAME


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _stamp(value: object) -> int:
    """Метка времени в epoch из числа и строки; мусор — 0, а не исключение."""
    if isinstance(value, bool):
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value or "").strip()
    if not text:
        return 0
    try:
        return int(float(text))
    except ValueError:
        pass
    for fmt in ("%d.%m.%Y %H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return int(datetime.strptime(text, fmt).timestamp())
        except ValueError:
            continue
    return 0


def _age_text(seconds: object) -> str:
    """Возраст для отчёта: `2 ч 5 мин`, `40 мин`, `12 с`."""
    if isinstance(seconds, bool) or not isinstance(seconds, (int, float)):
        seconds = 0
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    if hours:
        return f"{hours} ч {rest // 60} мин"
    if rest >= 60:
        return f"{rest // 60} мин"
    return f"{rest} с"


def _rel(root: Path, path: Path) -> str:
    """Путь отчёта относительно корня проекта — форма поля `report` строки истории."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError:
        return Path(path).as_posix()


# ───────────────────────────── вход наблюдения ─────────────────────────────

def _source(data: dict, name: str, status: str, detail: str) -> None:
    """Строка `sources`: `ok` | `skipped` | `error` (п.2 постановки)."""
    data["sources"].append({"name": name, "status": status, "detail": detail})


def _plans(cfg_p: config_mod.Config, data: dict) -> None:
    """Планы и их шаги: журнал закрытых и первый открытый."""
    try:
        specs = registry.driven_specs(cfg_p)
    except Exception as exc:                                    # noqa: BLE001
        _source(data, "plans", "error", f"{type(exc).__name__}: {exc}")
        return
    for spec in specs:
        try:
            closed = registry.closed_steps(spec, cfg_p)
            steps = registry.journal_steps(spec, cfg_p)
        except Exception as exc:                                # noqa: BLE001
            _source(data, "plans", "error", f"план {spec.id}: {type(exc).__name__}: {exc}")
            continue
        open_steps = [step for step in steps if step not in closed]
        data["plans"].append({"id": spec.id, "file": Path(spec.file).as_posix(),
                              "closed": closed, "open": open_steps,
                              "next": open_steps[0] if open_steps else ""})
    _source(data, "plans", "ok", f"планов {len(data['plans'])}")


def _stops(cfg_p: config_mod.Config, moment: float, data: dict) -> None:
    """Стоп-флаги проекта: причина, вид (владельческий/инцидентный) и возраст."""
    found = 0
    for path in sorted(Path(cfg_p.state_dir).glob("plan_*_stop.json")):
        payload = _read_json(path)
        if not payload:
            continue
        plan_id = path.name[len("plan_"):].split("_")[0]
        stamp = _stamp(payload.get("at_ts")) or _stamp(payload.get("at"))
        if not stamp:
            try:
                stamp = int(path.stat().st_mtime)
            except OSError:
                stamp = 0
        stamp = int(stamp or 0)
        data["stops"].append({"plan": plan_id,
                              "reason": str(payload.get("reason") or ""),
                              "kind": str(payload.get("kind") or "owner"),
                              "age_s": max(0, int(moment - stamp)) if stamp else 0})
        found += 1
    _source(data, "stops", "ok", f"стоп-флагов {found}")


def _assignees(con: sqlite3.Connection) -> dict[str, str]:
    """Профили карточек борды своим запросом (только чтение).

    `keeper_scan._read_cards` колонку `assignee` в выборку не берёт, поэтому профиль
    исполнителя читается здесь отдельной картой `id → assignee`. Колонки нет в старой
    борде — пустая карта: проход не падает, а строка карточки честно печатает «профиль —».
    """
    have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
    if "assignee" not in have:
        return {}
    return {str(card_id): str(profile or "")
            for card_id, profile in con.execute("SELECT id, assignee FROM tasks")}


def _cards(cfg_p: config_mod.Config, moment: float, data: dict) -> None:
    """Карточки `running`/`blocked` со свежестью heartbeat — только чтение борды."""
    db = Path(cfg_p.kanban_db)
    if not db.is_file():
        _source(data, "board", "skipped", "борды нет")
        return
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            cards = keeper_scan._read_cards(con)
            # Профиль карточки сканер не отдаёт (его выборка колонку `assignee` не берёт),
            # а без него мёртв источник «хвосты ошибок из логов карточек»: режим читает
            # колонку своим запросом, не расширяя чужой файл вне §3 постановки.
            assignees = _assignees(con)
        finally:
            con.close()
    except sqlite3.Error as exc:
        _source(data, "board", "error", f"борда не читается: {exc}")
        return
    for card in cards:
        status = str(card.get("status") or "")
        if status not in ("running", "blocked"):
            continue
        heartbeat = _stamp(card.get("last_heartbeat_at")) or _stamp(card.get("last_event"))
        card_id = str(card.get("id") or "")
        data["cards"].append({
            "id": card_id,
            "title": str(card.get("title") or ""),
            "status": status,
            "assignee": str(card.get("assignee") or assignees.get(card_id) or ""),
            "key": str(card.get("idempotency_key") or ""),
            "heartbeat_age_s": max(0, int(moment - heartbeat)) if heartbeat else 0,
        })
    _source(data, "board", "ok", f"карточек running/blocked {len(data['cards'])}")


def _actions(cfg_p: config_mod.Config, moment: float, window: float, data: dict) -> None:
    """Последние действия проекта за интервал — из истории, которую пишет страж."""
    gate_mod = _gate()
    path = gate_mod.history_path(cfg_p)
    if not path.is_file():
        _source(data, "history", "skipped", "истории ещё нет")
        return
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        _source(data, "history", "error", f"история не читается: {exc}")
        return
    rows: list[dict] = []
    for line in reversed(lines[-HISTORY_SCAN_LINES:]):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict) or _stamp(record.get("ts")) <= 0:
            continue
        stamp = _stamp(record.get("ts"))
        if moment - stamp > window:
            continue
        rows.append({"ts": stamp, "at": str(record.get("at") or ""),
                     "plan": str(record.get("plan") or ""),
                     "step": str(record.get("step") or ""),
                     "action": str(record.get("action") or ""),
                     "detail": str(record.get("detail") or "")})
        if len(rows) >= ACTIONS_LIMIT:
            break
    rows.reverse()
    data["actions"] = rows
    _source(data, "history", "ok", f"действий за интервал {len(rows)}")


def _errors(cfg_p: config_mod.Config, data: dict) -> None:
    """Хвосты ошибок из логов ролей карточек: второй способ искать лог не заводим."""
    import step_metrics                         # noqa: PLC0415 - нужен только здесь
    roles = sorted({card["assignee"] for card in data["cards"] if card["assignee"]})
    if not roles:
        # Причина называется точно: пустой профиль и отсутствие карточек — разные беды.
        _source(data, "logs", "skipped",
                "у карточек нет профиля-исполнителя" if data["cards"]
                else "карточек running/blocked нет")
        return
    found = 0
    for role in roles:
        path = step_metrics.agent_log(role)
        if path is None:
            continue
        try:
            tail = keeper_scan._tail_lines(Path(path), LOG_TAIL_LINES)
        except OSError:
            continue
        hits = [line.strip() for line in tail if ERROR_RE.search(line)]
        if not hits:
            continue
        data["errors"].append({"role": role, "path": Path(path).as_posix(),
                               "lines": hits[-ERROR_LINES_LIMIT:]})
        found += 1
    _source(data, "logs", "ok", f"ролей с ошибками в хвосте {found}")


def _gate():
    """Ленивый импорт стража: тяжёлый модуль нужен только на самом проходе."""
    import gate as gate_mod                     # noqa: PLC0415
    return gate_mod


def _queue(cfg_p: config_mod.Config, moment: float, data: dict) -> None:
    """Очередь дерева (S8) — живой источник: пустая норма, битая — строка `error` (Д5)."""
    gate_mod = _gate()
    # Утиная типизация: `load_queue` читает только `cfg.state_dir` и `plan_id`, а
    # `gate.Paths` требует разобранного плана — у проекта без планов его не собрать.
    paths = SimpleNamespace(cfg=cfg_p, plan_id="")
    try:
        queue = gate_mod.load_queue(paths)      # type: ignore[arg-type]
    except gate_mod.GateError as exc:
        data["queue"] = {"ok": False, "error": str(exc), "entries": []}
        _source(data, "queue", "error", str(exc))
        return
    entries: list[dict] = []
    for plan_id, item in sorted(queue.items()):
        if not isinstance(item, dict):
            continue
        since = _stamp(item.get("since"))
        entries.append({
            "plan": str(plan_id),
            "step": str(item.get("step") or ""),
            "waits_for": str(item.get("waits_for") or ""),
            "holder_plan": str(item.get("holder_plan") or ""),
            "holder_card": str(item.get("holder_card") or ""),
            "since": since,
            "age_s": max(0, int(moment - since)) if since else 0,
        })
    data["queue"] = {"ok": True, "error": "", "entries": entries}
    _source(data, "queue", "ok",
            "очередь пуста" if not entries else f"ожиданий {len(entries)}")


def _history_age(cfg_p: config_mod.Config, moment: float) -> int | None:
    """Возраст последней записи истории хоста (Д6); нет файла или меток — `None`.

    Точное время прогона cron `hermes cron list` не отдаёт, поэтому свежесть меряется
    косвенно — молчанием истории (`gate.append_history`). Второй источник не заводим.
    """
    path = _gate().history_path(cfg_p)
    if not path.is_file():
        return None
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return None
    for line in reversed(lines[-HISTORY_SCAN_LINES:]):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        stamp = _stamp(record.get("ts"))
        if stamp > 0:
            return max(0, int(moment - stamp))
    return None


def _silence_limit(interval_seconds: float) -> float:
    """Порог молчания истории: период джобы смотрителя плюс запас (Д6).

    Мера берётся от периода cron, а не от интервала наблюдения: история проекта
    обновляется самим проходом, поэтому при живом часовом cron нормальный возраст
    последней записи ≈ час. Если интервал наблюдения больше периода (разбор раз в
    2 часа), нормальным становится именно интервал — он и берётся за основу.
    """
    period = float(CRON_PERIOD_MINUTES) * 60
    base = max(period, float(interval_seconds)) if interval_seconds > 0 else period
    return base + float(CRON_GRACE_MINUTES) * 60


def _cron(cfg_p: config_mod.Config, moment: float, interval_seconds: float,
          data: dict) -> None:
    """Свежесть cron косвенно (Д6): метка `.pipeline/cron.json` и возраст истории.

    Метка без возраста истории не доказывает, что джоба жива: мёртвый cron читается
    успокаивающе («метка есть, профиль есть»). Поэтому возраст считается всегда, когда
    метка на месте, и молчание сверх периода джобы плюс запас становится строкой разбора.
    """
    marker = Path(cfg_p.repo) / ".pipeline" / "cron.json"
    payload = _read_json(marker) if marker.is_file() else {}
    silence = _history_age(cfg_p, moment) if marker.is_file() else None
    limit = _silence_limit(interval_seconds)
    data["cron"] = {"marker": marker.is_file(),
                    "skipped": bool(payload.get("skipped")),
                    "profile": str(payload.get("driver") or ""),
                    "silence_s": silence,
                    "limit_s": int(limit),
                    "silent": bool(silence is not None and silence > limit)}
    if not marker.is_file():
        _source(data, "cron", "skipped", "метки cron нет — проект, похоже, не установлен")
        return
    if silence is None:
        _source(data, "cron", "skipped",
                "метка cron есть, истории нет — свежесть cron не измерить")
        return
    _source(data, "cron", "ok",
            f"метка cron есть, профиль {data['cron']['profile'] or '—'},"
            f" последняя запись истории {_age_text(silence)} назад")


def build_input(cfg_p: config_mod.Config, moment: float, interval_seconds: float,
                project: dict) -> dict:
    """Вход одного проекта: группы данных по источникам (п.2 постановки).

    Непрочитанный источник даёт строку в `sources` со статусом `error`/`skipped`, а не
    падение прохода: разбор без одной графы полезнее молчания.
    """
    data = {"id": project["id"], "name": project["name"],
            "root": Path(project["root"]).as_posix(),
            "paused": bool(project.get("paused")),
            "pause": dict(project.get("pause") or {}),
            "plans": [], "stops": [], "cards": [], "actions": [], "errors": [],
            "queue": {}, "cron": {}, "sources": []}
    _plans(cfg_p, data)
    _stops(cfg_p, moment, data)
    _cards(cfg_p, moment, data)
    _actions(cfg_p, moment, interval_seconds, data)
    _errors(cfg_p, data)
    _queue(cfg_p, moment, data)
    _cron(cfg_p, moment, interval_seconds, data)
    return data


# ───────────────────────────── строки разбора ─────────────────────────────

def _rows(data: dict, wait_limit: int) -> dict:
    """Три графы разбора проекта: `goes`, `stands`, `self`, `decision` (п.3)."""
    goes: list[str] = []
    stands: list[dict] = []
    for card in data["cards"]:
        where = {"running": "идёт", "blocked": "заблокирована"}.get(card["status"],
                                                                   card["status"])
        heart = (f", heartbeat {_age_text(card['heartbeat_age_s'])} назад"
                 if card["heartbeat_age_s"] else ", heartbeat нет")
        text = (f"карточка {card['id']} ({where}{heart}, профиль {card['assignee'] or '—'}):"
                f" {card['title'][:80]}")
        if card["status"] == "running":
            goes.append(text)
        else:
            stands.append({"text": text, "mark": MARK_DECISION,
                           "why": "заблокированную карточку разблокирует владелец"})
    for action in data["actions"]:
        where = f"план {action['plan'] or '—'}, шаг {action['step'] or '—'}"
        goes.append(f"{where}: {action['action']}"
                    + (f" — {action['detail'][:120]}" if action["detail"] else ""))
    for plan in data["plans"]:
        if plan["next"]:
            goes.append(f"план {plan['id']}: следующий шаг {plan['next']}"
                        f" (закрыто {len(plan['closed'])})")
    for stop in data["stops"]:
        incident = stop["kind"] != "owner"
        stands.append({
            "text": (f"стоп плана {stop['plan']} ({'инцидентный' if incident else 'владельца'},"
                     f" {_age_text(stop['age_s'])} назад):"
                     f" {stop['reason'] or 'причина не названа'}"),
            "mark": MARK_SELF if incident else MARK_DECISION,
            "why": ("инцидентный стоп снимется сам, как только причина уйдёт"
                    if incident else "владельческий стоп снимает только человек"),
        })
    queue = data.get("queue") or {}
    for entry in queue.get("entries") or []:
        holder = entry["holder_plan"] or "—"
        card = f", карточка {entry['holder_card']}" if entry["holder_card"] else ""
        overdue = bool(wait_limit) and entry["age_s"] > wait_limit
        stands.append({
            "text": (f"очередь: дерево держит шаг {entry['step'] or '—'}"
                     f" плана {holder}{card}, ждёт {_age_text(entry['age_s'])}"
                     f" (since {entry['since']})"),
            "mark": MARK_DECISION if overdue else MARK_SELF,
            "why": (f"ожидание сверх предела {wait_limit} с — страж уже поставил стоп"
                    if overdue else "ожидание в пределах предела очереди"),
        })
    if data.get("paused"):
        until = (data.get("pause") or {}).get("until") or ""
        stands.append({"text": f"{PAUSE_TEXT} до {until or '—'}",
                       "mark": MARK_SELF, "why": "пауза снимется сама по расписанию"})
    cron = data.get("cron") or {}
    if cron.get("silent"):
        # Д6: мёртвый cron виден по молчанию истории — без этой строки он выглядел бы живым.
        limit = int(cron.get("limit_s") or 0)
        stands.append({"text": (f"cron молчит {_age_text(cron['silence_s'])}:"
                                f" последняя запись истории старше периода джобы"
                                f" с запасом ({_age_text(limit)})"),
                       "mark": MARK_DECISION,
                       "why": "разбор cron не перезапускает: джобу чинит владелец"})
    for error in data["errors"]:
        stands.append({"text": f"ошибки в логе роли {error['role']}:"
                               f" {error['lines'][-1][:120]}",
                       "mark": MARK_DECISION,
                       "why": "разбор хвоста лога не лечит: причина ошибки — решение владельца"})
    for source in data["sources"]:
        if source["status"] != "error":
            continue
        stands.append({"text": f"источник {source['name']} не прочитался:"
                               f" {source['detail'][:120]}",
                       "mark": MARK_DECISION,
                       "why": "непрочитанный источник разбор не скрывает"})
    return {"goes": goes, "stands": stands,
            "self": [row for row in stands if row["mark"] == MARK_SELF],
            "decision": [row for row in stands if row["mark"] == MARK_DECISION]}


def _section(title: str, lines: list[str]) -> list[str]:
    """Раздел отчёта: заголовок и строки; пустота остаётся явным «—», а не исчезает."""
    return [f"### {title}", *(lines or ["—"]), ""]


def build_report(payload: dict) -> str:
    """Отчёт разбора: шапка и по каждому проекту три графы (п.3 постановки)."""
    projects = payload.get("projects") or []
    paused = sum(1 for item in projects if item.get("paused"))
    lines = [
        f"# Разбор конвейеров — {payload['at']}",
        "",
        f"- Хост: {payload['host']} (`{payload['root']}`)",
        f"- Интервал: {payload['interval_minutes']} мин"
        f"{', разбор вручную (--now)' if payload.get('manual') else ''}",
        f"- Проектов: {len(projects)}, на паузе: {paused}",
        f"- Вход: `{payload.get('input_rel') or '—'}`",
        "",
    ]
    for item in projects:
        rows = item["rows"]
        lines += [f"## Проект {item['id']} (`{item['root']}`)", ""]
        lines += _section("Идёт", [f"- {text}" for text in rows["goes"]])
        lines += _section("Стоит и почему",
                          [f"- {row['text']} ({row['mark']}: {row['why']})"
                           for row in rows["stands"]])
        closing = ([f"- {MARK_SELF}: {row['text']}" for row in rows["self"]]
                   + [f"- {MARK_DECISION}: {row['text']}" for row in rows["decision"]])
        lines += _section("Снимется само либо нужно решение владельца", closing)
    total_dec = sum(len(item["rows"]["decision"]) for item in projects)
    total_self = sum(len(item["rows"]["self"]) for item in projects)
    lines += ["# Итог", "",
              f"- идёт строк: {sum(len(item['rows']['goes']) for item in projects)}",
              f"- снимется само: {total_self}",
              f"- нужно решение владельца: {total_dec}", ""]
    return "\n".join(lines)


# ───────────────────────────── карточка и уведомление ─────────────────────────────

def _other_card(cfg: config_mod.Config) -> str:
    """Идущая карточка наблюдения: ключ `observer:` в нетерминальном статусе (п.5).

    Список карточек второй раз не заводится — читается борда, как в
    `keeper_heal.conveyor_busy`. Борды нет или схема чужая — пустая строка: причина
    назовётся в строке источника, а наблюдение не выдумывает сбой.
    """
    db = Path(cfg.kanban_db)
    if not db.is_file():
        return ""
    try:
        con = sqlite3.connect(f"file:{db.as_posix()}?mode=ro", uri=True)
        try:
            have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
            if not {"id", "status"} <= have:
                return ""
            key_col = ", idempotency_key" if "idempotency_key" in have else ""
            for row in con.execute("SELECT id, status" + key_col + " FROM tasks"):
                status = str(row[1] or "")
                key = str(row[2] if len(row) > 2 else "") or ""
                if status in CARD_DONE_STATUSES or not key.startswith(CARD_KEY_PREFIX):
                    continue
                return str(row[0])
        finally:
            con.close()
    except sqlite3.Error:
        return ""
    return ""


def card_key(cfg: config_mod.Config, label: str) -> str:
    """Ключ карточки наблюдения `observer:ПРОЕКТ:МЕТКА` (Д10)."""
    return f"{CARD_KEY_PREFIX}{cfg.project}:{label}"


def card_title(host: str, payload: dict) -> str:
    """Заголовок карточки: одна строка борды с числом проектов и решений."""
    projects = payload.get("projects") or []
    decisions = sum(len(item["rows"]["decision"]) for item in projects)
    return (f"[наблюдатель] {host}: разбор {len(projects)} проектов,"
            f" решений {decisions}")[:90]


def card_body(report_text: str, report_rel: str) -> str:
    """Тело карточки: разбор целиком плюс путь файла — второго входа у роли нет."""
    return (f"{report_text}\n\n---\n\nФайл разбора: `{report_rel}`\n"
            f"Разбор собран смотрителем в режиме наблюдения; действий режим не делает.\n")


def create_card(cfg: config_mod.Config, payload: dict, report_text: str, report_rel: str,
                *, run, hermes: str) -> tuple[str, str]:
    """Одна карточка наблюдения: `(id, пояснение)`; отказ не роняет проход.

    Исполнитель и потолок берутся у смотрителя (`profiles.keeper`, `runtimes.keeper`):
    наблюдение — его режим, отдельной роли не появилось (Д1).
    """
    import tempfile                             # noqa: PLC0415 - нужен только здесь
    profile = keeper_heal.keeper_profile(cfg)
    key = card_key(cfg, payload["label"])
    path = ""
    try:
        fd, path = tempfile.mkstemp(prefix="observer-", suffix=".md")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(card_body(report_text, report_rel))
        argv = [hermes or "hermes", "kanban", "--board", cfg.board,
                "create", card_title(cfg.project, payload),
                "--body-file", path,
                "--assignee", profile, "--tenant", cfg.tenant,
                "--workspace", f"dir:{Path(cfg.repo).as_posix()}",
                "--idempotency-key", key,
                "--max-runtime", keeper_heal.keeper_runtime(cfg),
                "--skill", OBSERVER_SKILL]
        res = run(argv, keeper_heal.RUN_TIMEOUT)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"[observe] карточка не создана: {str(exc)[:140]}", file=sys.stderr)
        return "", f"карточка не создана: {str(exc)[:140]}"
    finally:
        if path:
            try:
                os.unlink(path)
            except OSError:
                pass
    out = ((getattr(res, "stdout", "") or "") + (getattr(res, "stderr", "") or "")).strip()
    match = re.search(r"t_[0-9a-f]{6,}", out)
    if getattr(res, "returncode", 0) != 0 or not match:
        tail = " ".join(out.split())[:160] or "пустой вывод hermes"
        print(f"[observe] карточка не создана: {tail}", file=sys.stderr)
        return "", f"карточка не создана: {tail}"
    return match.group(0), f"карточка {match.group(0)} на профиле {profile} (ключ {key})"


def decision_text(payload: dict) -> str:
    """Одна строка владельцу: сколько решений и по каким проектам."""
    parts: list[str] = []
    total = 0
    for item in payload.get("projects") or []:
        count = len(item["rows"]["decision"])
        if count:
            parts.append(f"{item['id']}: {count}")
            total += count
    return (f"наблюдатель {payload['host']}: разбор {payload['at']}, решений {total}"
            f" ({', '.join(parts) or '—'})")


# ───────────────────────────── проход ─────────────────────────────

def _result_stub(cfg: config_mod.Config | None, moment: float) -> dict:
    """Каркас ответа: ключи схемы на своих местах даже при выключенном режиме."""
    at = datetime.fromtimestamp(moment).strftime("%d.%m.%Y %H:%M:%S")
    return {"status": STATUS_DISABLED, "reason": "", "at": at, "ts": int(moment),
            "host": str(getattr(cfg, "project", "") or ""),
            "root": str(getattr(cfg, "repo", "") or ""),
            "projects": [], "input_path": "", "input_rel": "",
            "report_path": "", "report": "", "card": "", "key": "", "profile": "",
            "notified": False, "notified_ts": 0, "detail": "",
            "rows": {"goes": 0, "stands": 0, "self": 0, "decision": 0},
            "sources": [], "line": ""}


def observe(cfg: config_mod.Config | None = None, *, now: float | None = None,
            force: bool = False, project_file: Path | str | None = None,
            run=None, hermes: str | None = None) -> dict:
    """Один проход наблюдения. Только чтение; действия — у смотрителя, не у режима.

    Порядок: настройки → интервал → проекты и пауза → вход → отчёт → строка истории →
    отметка интервала → одна карточка → уведомление по решениям. Любой шаг до отчёта
    может закончить проход тишиной (`disabled`, `bad_config`, `skipped`, `paused`) —
    и тогда не создаётся ни файла, ни карточки, ни строки.
    """
    moment = time.time() if now is None else float(now)
    st = settings(Path(project_file) if project_file else None)
    result = _result_stub(cfg, moment)
    if st["status"] != STATUS_OK:
        result.update(status=st["status"], reason=st["reason"],
                      line=f"наблюдение {result['host'] or '—'}: {st['status']}"
                           f" — {st['reason']}")
        return result
    if cfg is None:
        cfg = config_mod.load()
    result.update(host=str(cfg.project), root=Path(cfg.repo).as_posix())
    state = Path(cfg.state_dir)
    last = _read_json(last_path(state))
    last_ts = _stamp(last.get("ts"))
    interval_seconds = float(st["interval_minutes"]) * 60
    if not force and last_ts and moment - last_ts < interval_seconds:
        result.update(status=STATUS_SKIPPED, reason=REASON_INTERVAL,
                      line=f"наблюдение {cfg.project}: интервал не истёк"
                           f" ({_age_text(moment - last_ts)} из {st['interval_minutes']} мин)")
        return result

    projects = select_projects(st)
    if not projects:
        result.update(status=STATUS_SKIPPED, reason=REASON_NO_PROJECTS,
                      line=f"наблюдение {cfg.project}: в реестре нет проектов"
                           f" с pipeline.json")
        return result

    # Пауза по расписанию — функция конфига каждого проекта (п.8).
    loaded: list[tuple[dict, config_mod.Config]] = []
    for item in projects:
        try:
            cfg_p = config_mod.load(item["root"])
        except config_mod.ConfigError as exc:
            result["sources"].append({"name": item["id"], "status": "error",
                                      "detail": f"конфигурация не читается: {exc}"})
            continue
        pause = config_mod.pause_state(cfg_p, moment)
        loaded.append(({**item, "paused": bool(pause.get("paused")), "pause": pause}, cfg_p))
    if not loaded:
        result.update(status=STATUS_ERROR, reason="ни один проект списка не читается",
                      line=f"наблюдение {cfg.project}: ни один проект списка не читается")
        return result
    paused = [item for item, _cfg in loaded if item["paused"]]
    if len(paused) == len(loaded):
        until = ", ".join(sorted({(item["pause"] or {}).get("until") or "—"
                                  for item in paused}))
        result.update(status=STATUS_PAUSED, reason=f"{PAUSE_TEXT} до {until}",
                      projects=[item["id"] for item, _cfg in loaded],
                      line=f"наблюдение {cfg.project}: все проекты списка {PAUSE_TEXT}"
                           f" до {until}")
        return result

    # Вход и отчёт — в каталоге состояния хоста (Д8).
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(moment))
    obs = observer_dir(state)
    obs.mkdir(parents=True, exist_ok=True)
    payload = {"ts": int(moment), "at": result["at"], "host": cfg.project,
               "root": Path(cfg.repo).as_posix(),
               "interval_minutes": st["interval_minutes"],
               "manual": bool(force), "label": stamp, "projects": [],
               "settings": {key: st[key] for key in ("interval_minutes", "projects",
                                                     "notify", "notify_min_gap_hours")}}
    for item, cfg_p in loaded:
        data = build_input(cfg_p, moment, interval_seconds, item)
        data["rows"] = _rows(data, int(getattr(cfg_p, "queue_wait_limit", 0) or 0))
        payload["projects"].append(data)

    input_path = obs / f"{INPUT_PREFIX}{stamp}.json"
    input_rel = _rel(cfg.repo, input_path)
    payload["input_rel"] = input_rel
    state_io.save_json(input_path, payload)
    report_path = obs / f"{REPORT_PREFIX}{stamp}.md"
    report_rel = _rel(cfg.repo, report_path)
    report_text = build_report(payload)
    state_io.atomic_write_text(report_path, report_text)

    rows = payload["projects"]
    result.update(status=STATUS_REPORTED, projects=[item["id"] for item in rows],
                  input_path=str(input_path), input_rel=input_rel,
                  report_path=str(report_path), report=report_rel,
                  rows={"goes": sum(len(item["rows"]["goes"]) for item in rows),
                        "stands": sum(len(item["rows"]["stands"]) for item in rows),
                        "self": sum(len(item["rows"]["self"]) for item in rows),
                        "decision": sum(len(item["rows"]["decision"]) for item in rows)},
                  sources=rows[0]["sources"] if len(rows) == 1 else [])

    # Строка ленты — общей записью истории (Д11): план и шаг пустые, путь в `report`.
    detail = (f"разбор {len(rows)} проектов: идёт {result['rows']['goes']},"
              f" стоит {result['rows']['stands']}, решений {result['rows']['decision']}")
    _gate().append_history(cfg, {"ts": int(moment), "at": result["at"], "plan": "",
                                 "step": "", "action": ACTION, "detail": detail,
                                 "report": report_rel})
    state_io.save_json(last_path(state), {**last, "ts": int(moment)})

    # Карточка — по интервалу и только одна (п.5). Все на паузе сюда не доходят.
    existing = _other_card(cfg)
    if existing:
        result["detail"] = f"разбор уже взят карточкой {existing}: вторая не заказана"
    else:
        try:
            card_id, note = create_card(cfg, payload, report_text, report_rel,
                                        run=run or keeper_scan._default_run,
                                        hermes=hermes or "hermes")
        except config_mod.ConfigError as exc:
            card_id, note = "", f"карточка не заказана: {exc}"
        result.update(card=card_id, key=card_key(cfg, stamp), detail=note)

    # Уведомление — только по решениям и не чаще промежутка (п.7, Д9).
    if st["notify"] != "off" and result["rows"]["decision"]:
        gap = float(st["notify_min_gap_hours"]) * 3600
        notified_ts = _stamp(last.get("notified_ts"))
        if not gap or not notified_ts or moment - notified_ts >= gap:
            if keeper_heal.notify_owner(cfg, decision_text(payload)):
                result.update(notified=True, notified_ts=int(moment))
                state_io.save_json(last_path(state),
                                   {**last, "ts": int(moment),
                                    "notified_ts": int(moment)})
    result["line"] = (f"наблюдение {cfg.project}: разбор {len(rows)} проектов,"
                      f" решений {result['rows']['decision']},"
                      f" карточка {result['card'] or '—'}")
    return result
