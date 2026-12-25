# -*- coding: utf-8 -*-
"""Диагностика конвейера без печати: CLI `doctor` и панель «Проверки» — один код.

`collect()` собирает замечания и проблемы, `format_report()` делает из них текст
команды `hermes pipeline doctor`. Печатает вызывающий: панель берёт те же данные
JSON'ом, поэтому проверки в браузере не могут разойтись с терминалом.
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

try:
    from .engine import plan_lint
    from .engine import config as engine_config
    from . import project as proj
    from . import setup_flow, snapshot as snap, telegram
except ImportError:  # pragma: no cover - отладка файлом
    from engine import plan_lint  # type: ignore
    import config as engine_config  # type: ignore
    import project as proj  # type: ignore
    import setup_flow  # type: ignore
    import snapshot as snap  # type: ignore
    import telegram  # type: ignore

try:  # требования стража: движок на stdlib, состояние проекта не читает
    from . import plan_accept
except ImportError:  # pragma: no cover - плагина рядом нет: P4 молча пропускается
    plan_accept = None  # type: ignore

try:  # P1-P4 отдельным блоком: падение одного импорта не уносит остальные проверки
    from .engine import plan_cycle
except ImportError:  # pragma: no cover - движка рядом нет: строки P1-P4 не печатаются
    plan_cycle = None  # type: ignore

try:  # A6-A8 (план 7, S5) — свой блок по той же причине
    from .engine import analyze
except ImportError:  # pragma: no cover - движка рядом нет: A6-A8 не проверяются
    analyze = None  # type: ignore

try:  # предел ожидания карточки (план 10, S2A): правило живёт в движке, не здесь
    from .engine import gate as gate_mod
except ImportError:  # pragma: no cover - движка рядом нет: строка не печатается
    gate_mod = None  # type: ignore


@dataclass
class Report:
    """Итог диагностики: что в порядке (notes), что сломано (problems) и что заметить (warnings).

    `warnings` — не блокирующие находки линтера (Л20): на код возврата `doctor` и на
    `ИТОГ` они не влияют, но человеку видны — иначе предупреждение не прочитает никто.
    """

    notes: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    lint: plan_lint.LintResult | None = None   # None — линтер не запускали


CYCLE_RESEARCH_DEFAULT = "docs/research"

#: Витрина здоровья конвейера: её пишет тик стража (`gate.write_health`), а `doctor`
#: и панель только читают (план 24, S5). Второй сборки витрины здесь нет.
HEALTH_FILE = "health.json"

try:  # имя файла-выключателя смотрителя — одно правило с движком (шаг 24-S5)
    from .engine import keeper_scan
except ImportError:  # pragma: no cover - движка рядом нет: имя остаётся копией
    keeper_scan = None  # type: ignore

#: Kill-switch смотрителя. Имя берётся из движка, когда он доступен: расхождение
#: копии и оригинала показало бы «включён» у выключенного смотрителя.
OFF_MARKER = getattr(keeper_scan, "OFF_MARKER", "keeper.off")

ANALYZE_UNAVAILABLE = ("A6–A8 не проверены: анализатор недоступен "
                       "(нет модуля analyze или конфиг проекта)")


def _research_dir(project: Path) -> str:
    """Каталог разведки путём от проекта — как `gate.scout_research_dir` (gate.py:617-627)."""
    cfg = proj.read_config(Path(project))
    raw = str((cfg.get("paths") or {}).get("research") or CYCLE_RESEARCH_DEFAULT).strip()
    path = Path(raw or CYCLE_RESEARCH_DEFAULT)
    if path.is_absolute():
        try:
            return path.resolve().relative_to(Path(project).resolve()).as_posix()
        except (ValueError, OSError):
            return CYCLE_RESEARCH_DEFAULT
    return path.as_posix().strip("/") or CYCLE_RESEARCH_DEFAULT


def plan_cycle_rows(project: Path, path: Path) -> list[tuple[str, str, str]] | None:
    """Требования стража P1-P4 для файла плана; `None` — проверять нечем.

    Номер плана берётся из имени файла (`plan_accept.plan_number`): заголовок `# План 7. …`
    шаблон `PLAN_ID_RE` не распознаёт, и P4 молча пропустил бы проверку ссылки на артефакт.
    Функция только читает файл: утверждение, состояние и каталоги проекта не читаются.
    """
    if plan_cycle is None or plan_accept is None:
        return None
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    return plan_cycle.check_plan(text, plan_accept.plan_number(Path(path).name),
                                 _research_dir(project))


def analyze_rows(project: Path, path: Path) -> list[str] | None:
    """Находки A6-A8 анализатора для файла плана; `None` — проверять нечем."""
    if analyze is None:
        return None
    try:
        findings = analyze.analyze(Path(path), Path(project))
    except (OSError, RuntimeError):      # RuntimeError — ConfigError движка (config.py:30)
        return None
    try:
        plan_rel = Path(path).resolve().relative_to(Path(project).resolve()).as_posix()
    except (OSError, ValueError):
        plan_rel = Path(path).as_posix()
    return [finding.render(plan_rel) for finding in findings
            if finding.code in ("A6", "A7", "A8")]


def notify_rows(project: Path, cfg: dict[str, Any], driver: str) -> tuple[list[str], list[str]]:
    """Строки канала уведомлений проекта: причина состояния и команда-рецепт.

    Одна немая строка на все причины сразу никого не лечит (шаг 15-S5): владелец проекта
    не понимает, канал выключен его решением или шаг установки не закрыт, и какой командой
    это правится. Поэтому причина называется словами, а рядом печатается ровно та команда,
    которая её снимает.

    Причина берётся из флагов `notify` конфига проекта: сначала `enabled`, и только у
    выключенного канала — `skipped`. Отметку `skipped` ставит мастер установки, когда
    владелец выбрал «без бота», то есть она и есть осознанный выбор; включённый канал
    означает, что владелец передумал, и значение `skipped` у него не спрашивается
    (`setup_flow._telegram_fact` читает его так же).

    Сети при выключенном канале нет: подтверждать нечего, тик всё равно ничего не
    отправляет, а тест на три состояния обязан проходить без Telegram. Запрос к Bot API
    идёт только у включённого канала и только когда обе переменные уже на месте.

    В текстах — имена переменных, профиль драйвера и путь проекта: значение токена это
    секрет, а chat id печатается лишь в успешной строке, по нему видно, куда уходят
    сообщения.
    """
    notes: list[str] = []
    problems: list[str] = []
    notify = cfg.get("notify") or {}
    if not isinstance(notify, dict):  # битый конфиг — повод молчать о канале, а не падать
        notify = {}
    values = proj.read_env_file(proj.profile_dir(driver) / ".env")
    token_env = str(notify.get("token_env") or setup_flow.TOKEN_ENV)
    chat_env = str(notify.get("chat_env") or setup_flow.CHAT_ENV)
    token = values.get(token_env, "")
    chat = values.get(chat_env, "")
    path = Path(project).resolve().as_posix()
    # Рецепты постановки 15-S5 (Р4): значения в команду не подставляются — только
    # слова-подсказки, иначе токен уехал бы в терминал, в лог и в отчёт шага.
    write_recipe = (f'hermes pipeline setup --project "{path}" --telegram-token ТОКЕН '
                    f'--telegram-chat ЧАТ --yes --no-smoke')
    enable_recipe = f'hermes pipeline config --project "{path}" --set notify.enabled true'
    if notify.get("enabled"):
        missing = [name for name, value in ((token_env, token), (chat_env, chat)) if not value]
        if missing:
            problems.append(f"Telegram: включён, а в .env профиля {driver} нет "
                            f"{' и '.join(missing)} — записать: {write_recipe}")
        else:
            try:
                me = telegram.get_me(token, env=proj.engine_env(project))
                notes.append(f"Telegram: канал настроен — @{me.get('username')} → {chat}")
            except telegram.TelegramError as exc:
                # Текст отказа идёт в панель: токен в него не попадает (telegram.py:22-77).
                problems.append(f"Telegram: {exc}")
        return notes, problems
    if notify.get("skipped"):
        if token and chat:
            notes.append(f"Telegram: выключен владельцем (notify.skipped=true): значения "
                         f"в .env профиля {driver} на месте — включить: {enable_recipe}")
        else:
            notes.append(f"Telegram: выключен владельцем (notify.skipped=true) — "
                         f"включить: {write_recipe}")
        return notes, problems
    notes.append(f"Telegram: выключен (notify.enabled=false), шаг Telegram в установке "
                 f"не закрыт — включить: {write_recipe}")
    return notes, problems


def keeper_silence_limit(cfg: dict[str, Any]) -> int:
    """Порог тишины смотрителя на сыром конфиге проекта (правка F07 шага 24-S5).

    `vitrine_rows` получает `proj.read_config` — словарь `pipeline.json` без умолчаний
    движка, а ключа `keeper` нет ни в шаблоне `templates/pipeline.json.example`, ни в
    конфиге проекта. Пока порог читался только отсюда, он оставался `None` и
    предупреждение о замолчавшем стороже было недостижимо в бою: `doctor` печатал
    замечание там, где сканер той же тишины давал симптом `keeper_silent`.
    Умолчание берётся у движка (`config.DEFAULTS`), а не числом в этом модуле;
    `0` остаётся выключателем, `keeper.off` — второй способ выключить (Д3).
    Мусор в ключе даёт умолчание, как и у движка (`config._keeper_limits`):
    диагностике падать запрещено.
    """
    default = int(engine_config.DEFAULTS["keeper"]["silence_minutes"])
    keeper = cfg.get("keeper")
    if not isinstance(keeper, dict):
        # Строка вместо объекта — тоже не порог: движок в этом случае берёт умолчание.
        return default
    raw = keeper.get("silence_minutes")
    if isinstance(raw, bool):
        return default
    if isinstance(raw, int):
        return raw if raw >= 0 else default
    if isinstance(raw, float):
        return int(raw) if raw >= 0 and raw.is_integer() else default
    if isinstance(raw, str) and raw.strip().isdigit():
        return int(raw.strip())
    return default


def vitrine_rows(project: Path, cfg: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Две строки диагностики из витрины `health.json`: смотритель и доставка (24-S5).

    Витрину здесь никто не собирает: её пишет тик стража, `doctor` зовут и из панели,
    а вторая сборка стоит сотни миллисекунд и разошлась бы с файлом. Единственный вход —
    файл; нет файла или он не разбирается — обе строки честно говорят «нет данных».

    Ни одна из строк не попадает в `problems`: выключенный сторож и отказы доставки —
    состояние установки, а не её поломка. Выключенный сторож — `notes` (так решил
    владелец, как у выключенного Telegram в `notify_rows`), замолчавший — `warnings`.
    """
    notes: list[str] = []
    warnings: list[str] = []
    state = proj.state_dir(project)
    data: Any = None
    try:
        data = json.loads((state / HEALTH_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not isinstance(data, dict):
        notes.append("смотритель: нет данных (витрина health.json не собрана)")
        notes.append("доставка: нет данных (витрина не собрана)")
        return notes, warnings
    keeper_raw = data.get("keeper")
    keeper: dict[str, Any] = keeper_raw if isinstance(keeper_raw, dict) else {}
    notify_raw = data.get("notify")
    notify: dict[str, Any] = notify_raw if isinstance(notify_raw, dict) else {}

    # Смотритель: возраст отметки обхода против порога `keeper.silence_minutes`.
    # Выключение — `keeper.silence_minutes: 0` или файл-выключатель, оба способа
    # названы в тексте одним словом «ключ/файл»: владельцу важен факт, не путь.
    silent = keeper.get("silent_minutes")
    # Порог — из `pipeline.json`, иначе умолчание движка (`keeper_silence_limit`):
    # сырой конфиг проекта ключа `keeper` не содержит вовсе (F07 шага 24-S5).
    limit = keeper_silence_limit(cfg)
    off = (state / OFF_MARKER).is_file() or limit == 0
    if not isinstance(silent, int) or isinstance(silent, bool):
        notes.append("смотритель: нет данных (нет отметки обхода)")
    elif off:
        notes.append(f"смотритель: выключен (ключ/файл), последний обход {silent} мин назад")
    elif silent > limit:
        warnings.append(f"смотритель: последний обход {silent} мин назад — молчит дольше "
                        f"порога {limit} мин; обход: hermes pipeline keeper --scan --now")
    else:
        notes.append(f"смотритель: последний обход {silent} мин назад")

    # Доставка: журнал `notify.jsonl` в витрине уже разобран в `notify.note`.
    code = str(notify.get("code") or "")
    since = str(notify.get("unreachable_since") or "")
    if not notify.get("journal"):
        notes.append("доставка: нет данных (нет журнала доставки)")
    elif since:
        warnings.append(f"доставка: недоступна с {since} (код {code or 'notify_unreachable'})")
    elif code:
        warnings.append(f"доставка: отказ (код {code})")
    else:
        notes.append(f"доставка: жива (последняя успешная {notify.get('last_ok_at') or '—'})")
    return notes, warnings


def runtime_seconds(value: object) -> int:
    """Длительность вида `3h`/`150m` в секундах (план 10, S2A); непонятное — 0.

    Разбор переехал в движок (`config.parse_duration`, план 17, S5): потребителей стало
    двое — эта диагностика и загрузка конфигурации, которой мусор в `runtimes` обязан
    давать `ConfigError`. Второй парсер разошёлся бы с первым на первой же правке формата,
    а диагностике падать запрещено: мусор, `0` и `0m` дают здесь `0` и предупреждения не
    вызывают — иначе владелец увидел бы «предел ожидания меньше обычного шага» из-за
    единицы измерения в чужом ключе.
    """
    seconds = engine_config.parse_duration(value)
    return seconds if seconds and seconds > 0 else 0


def cards_deadline_rows(db: Path, cfg: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Строка «висящие карточки» и предупреждение о коротком пределе (план 10, S2A).

    Считает движок (`gate.stuck_cards`), а не этот модуль: правило «висит» одно, и
    второй его разбор в диагностике разошёлся бы со стражем. Порог берётся там же
    (`gate.watchdog_limits` на сыром конфиге — `config.load` в диагностике падает на
    любом другом сломанном ключе).

    Здесь нет карточек — «нет»; проверка выключена (`card_deadline_hours = 0`) — так и
    пишется: владелец должен видеть, что предел не проверяется, а не что всё в порядке.
    Предупреждение о пределе меньше `runtimes.step` — потому что живой шаг иначе
    объявят висящим: предел обязан быть длиннее обычной работы над шагом.
    """
    notes: list[str] = []
    warnings: list[str] = []
    if gate_mod is None:
        return notes, warnings
    limits = gate_mod.watchdog_limits(cfg)
    limit = int(limits.get("card_deadline_hours") or 0)
    if limit <= 0:
        notes.append("висящие карточки: проверка выключена")
        return notes, warnings
    found = gate_mod.stuck_cards(
        db, deadline_hours=limit,
        fresh_minutes=int(limits.get("heartbeat_fresh_minutes") or 0),
        now=gate_mod._now(), key_prefix="")
    stuck = found.get("stuck") or []
    nearest = found.get("nearest")
    if not stuck:
        notes.append("висящие карточки: нет")
    elif nearest:
        notes.append(f"висящие карточки: {len(stuck)} (ближайшая через "
                     f"{gate_mod._ago((nearest or {}).get('remaining') or 0)})")
    else:
        notes.append(f"висящие карточки: {len(stuck)}")
    step = None
    runtimes = cfg.get("runtimes")
    if isinstance(runtimes, dict):
        step = runtimes.get("step")
    step_seconds = runtime_seconds(step)
    if step_seconds and limit * 3600 < step_seconds:
        warnings.append(f"предел ожидания карточки (watchdog.card_deadline_hours={limit}) "
                        f"меньше runtimes.step={step} — живой шаг объявят висящим; "
                        f"поднять предел в pipeline.json")
    return notes, warnings


CRON_NOTE_PREFIX = "cron-джобы профиля {profile}:"
KEEPER_JOB_HINT = "План: смотритель (конвейер)"
KEEPER_SCRIPT = "pipeline_keeper.py"


def _norm_dir(value: object) -> str:
    """Путь к виду для сравнения: разрешённый и без регистра; непонятное — пусто."""
    if not value:
        return ""
    try:
        return os.path.normcase(str(Path(str(value)).resolve()))
    except (OSError, ValueError, RuntimeError):
        return ""


def cron_jobs_rows(project: Path, profile: str) -> tuple[list[str], list[str], list[str]]:
    """Строки по cron-джобам профиля проекта: (заметки, проблемы, предупреждения).

    Диагностика читает `cron/jobs.json` профиля **только чтением** и не зовёт `hermes`:
    новый вызов CLI стоил бы секунд в панели, а запись в чужой профиль недопустима.
    Замечание шага S7 плана 20: джоба, чей скрипт потерян, падает с первого запуска
    месяцами, а прежняя проверка искала одну свою джобу по имени в `cron list`.

    «Свои» джобы — по `workdir` (Д1): путь нормализуется и сравнивается с корнем
    проекта; пустой `workdir` и чужие пути не проверяются вовсе, иначе `doctor` краснел
    бы из-за джоб других проектов в том же профиле. Три вида строк не исключают друг
    друга: выключенная джоба с потерянным скриптом даёт и проблему, и предупреждение.
    """
    notes: list[str] = []
    problems: list[str] = []
    warnings: list[str] = []
    prefix = CRON_NOTE_PREFIX.format(profile=profile)
    unreadable = f"{prefix} jobs.json нет или не читается — проверять нечего"
    try:
        data = json.loads((proj.profile_dir(profile) / "cron" / "jobs.json")
                          .read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        notes.append(unreadable)
        return notes, problems, warnings
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list):
        notes.append(unreadable)
        return notes, problems, warnings
    root = _norm_dir(project)
    scripts = proj.profile_dir(profile) / "scripts"
    own = foreign = 0
    for raw in jobs:
        if not isinstance(raw, dict):
            foreign += 1
            continue
        workdir = _norm_dir(raw.get("workdir"))
        if not workdir or not root or not (workdir == root or workdir.startswith(root + os.sep)):
            foreign += 1
            continue
        own += 1
        job_id = str(raw.get("id") or "?")
        name = str(raw.get("name") or job_id)
        script = str(raw.get("script") or "").strip()
        fname = Path(script).name if script else ""
        if fname and not (scripts / fname).is_file():
            problems.append(
                f"{prefix} джоба «{name}» не запустится: скрипта {fname} нет в "
                f"{scripts} (id {job_id}) — снять: "
                f"hermes --profile {profile} cron rm {job_id}")
        stem = Path(fname).stem.lower() if fname else ""
        if stem and "watchdog" in stem and stem != Path(KEEPER_SCRIPT).stem:
            warnings.append(
                f"{prefix} второй сторож: джоба «{name}» ({fname}, id {job_id}) дублирует "
                f"штатную джобу «{KEEPER_JOB_HINT}» — оставить одну")
        if raw.get("enabled") is False:
            warnings.append(
                f"{prefix} джоба «{name}» выключена (id {job_id}) — включить: "
                f"hermes --profile {profile} cron resume {job_id}")
    notes.append(f"{prefix} наших {own}, не наших {foreign}"
                 + (" (не проверялись)" if foreign else ""))
    return notes, problems, warnings


class _VersionAdapter:
    """Адаптер под `keeper_scan._src_version`: ровно четыре поля, которые она читает.

    Своего сравнения версий в doctor нет (план 23, S6): обёртка зовёт проверку смотрителя
    и переводит её источник/симптом в замечания и проблемы. Адаптер знает четыре имени
    (`cfg.repo`, `plugin_dir`, `source`, `add`) — переименование полей в движке уронит тест
    шага, и это правильный сигнал.
    """

    def __init__(self, project: Path, plugin_dir: Path | None) -> None:
        self.cfg = SimpleNamespace(repo=str(project))
        self.plugin_dir = plugin_dir
        self.sources: list[dict[str, str]] = []
        self.symptoms: list[dict[str, str]] = []

    def source(self, name: str, status: str, detail: str) -> None:
        self.sources.append({"name": name, "status": status, "detail": detail})

    def add(self, kind: str, address: str, evidence: str) -> None:
        self.symptoms.append({"kind": kind, "address": address, "evidence": evidence})


def _version_plugin_dir(project: Path) -> Path | None:
    """Пакет для сверки версий: пакет-чекаут проекта, иначе пакет, из которого запущен doctor.

    Без первого правила `hermes pipeline doctor` в репозитории плагина сверяет копию с
    установленным в профиле пакетом и молчит, когда пакет-чекаут новее (замер 10.12 07:30).
    """
    own = Path(project) / "step_pipeline"
    if (own / "plugin.yaml").is_file():
        return own
    if (proj.PLUGIN_DIR / "plugin.yaml").is_file():
        return proj.PLUGIN_DIR
    return None


def version_rows(project: Path) -> tuple[list[str], list[str]]:
    """Замечания и проблемы о версии движка (`keeper_scan._src_version` как есть)."""
    notes, problems, _same = _version_check(project)
    return notes, problems


def _version_check(project: Path) -> tuple[list[str], list[str], bool]:
    """Проверка версии движка: `(notes, problems, версии равны)`.

    Сравнение и формулировку даёт `keeper_scan._src_version` — та же проверка, что у
    смотрителя. Предпросмотр (нет `.pipeline/`) строк о версии не даёт, как и раньше.
    """
    project = Path(project)
    notes: list[str] = []
    problems: list[str] = []
    if not (project / ".pipeline").is_dir():
        return notes, problems, False
    if keeper_scan is None:
        notes.append("версия движка: не проверена — модуль keeper_scan недоступен")
        return notes, problems, False
    adapter = _VersionAdapter(project, _version_plugin_dir(project))
    keeper_scan._src_version(adapter)  # type: ignore[arg-type]
    source = next((item for item in adapter.sources if item["name"] == "version"), None)
    skew = next((item for item in adapter.symptoms if item["kind"] == "version_skew"), None)
    if skew is not None:
        problems.append(f"версия движка: {skew['evidence']}")
        return notes, problems, False
    if source is None:
        notes.append("версия движка: не проверена — проверка версии не дала результата")
        return notes, problems, False
    if source["status"] == "ok":
        detail = source["detail"]
        if detail.startswith("версия "):
            detail = detail[len("версия "):]
        notes.append(f"версия движка: {detail}")
        return notes, problems, True
    detail = source["detail"]
    if detail == "маркера .pipeline/VERSION нет":
        notes.append("у движка нет маркера версии — поставь через setup")
    else:
        notes.append(f"версия движка: не проверена — {detail}")
    return notes, problems, False


def _contract_rows(project: Path, notes: list[str], problems: list[str]) -> None:
    """Строка о контракте плагин↔движок (план 27 S6).

    Файла `.pipeline/contract.json` нет — заметка о прежнем поведении (проект без
    контракта не краснит `doctor`). Файл есть: нечитаем или протокол не целое — проблема,
    протоколы разные — проблема с обоими числами, протоколы равны и байты разошлись —
    проблема дрейфа копии, равны и байты — заметка.
    """
    path = project / ".pipeline" / "contract.json"
    if not path.is_file():
        notes.append("контракт: файла contract.json нет — проект без контракта (прежнее поведение)")
        return
    plugin_path = proj.PLUGIN_DIR / "contract.json"
    copy_bad = "контракт: .pipeline/contract.json не читается — hermes pipeline setup --upgrade"
    plugin_bad = ("контракт: step_pipeline/contract.json не читается — виноват пакет плагина, "
                  "переустанови плагин")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        problems.append(copy_bad)
        return
    got = data.get("protocol") if isinstance(data, dict) else None
    if isinstance(got, bool) or not isinstance(got, int):
        problems.append(copy_bad)
        return
    try:
        plugin = json.loads(plugin_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        problems.append(plugin_bad)
        return
    expected = plugin.get("protocol") if isinstance(plugin, dict) else None
    if isinstance(expected, bool) or not isinstance(expected, int):
        problems.append(plugin_bad)
        return
    if got != expected:
        problems.append(f"контракт: протокол {got}, ожидался {expected} — "
                        f"hermes pipeline setup --upgrade")
        return
    try:
        same_bytes = path.read_bytes() == plugin_path.read_bytes()
    except OSError:
        same_bytes = False
    if not same_bytes:
        problems.append("контракт: копия расходится с плагином — hermes pipeline setup --upgrade")
        return
    notes.append(f"контракт: протокол {expected}, копия совпадает")


def collect(project: Path, plan: str = "", *, with_lint: bool = True,
            preview: bool = False, board: str = "") -> Report:
    """Проверить установку конвейера: движок, борда, доверие, ключи, cron, Telegram.

    *with_lint=False* — структурный линтер планов не запускать: панель зовёт его
    отдельно и показывает находки ссылками на файл и строку.
    *preview* — проект без установленного конвейера: файлы только читаются.
    """
    project = Path(project)
    report = Report()
    problems = report.problems
    notes = report.notes
    cfg = proj.read_config(project)
    notes.append(f"проект {project}")
    board_name = cfg.get("board") or board
    if board_name:
        notes.append(f"борда {board_name}")
    else:
        # Явный вид вместо пустой строки «борда » (стилистическая находка ревью 3-S5).
        notes.append("борда не задана")
    try:
        proj.engine(project, "gate.py")
        notes.append("движок .pipeline/gate.py на месте")
    except proj.ProjectNotFound as exc:
        problems.append(str(exc))
    plans = sorted((project / "docs" / "plans").glob("*.md"))
    notes.append(f"файлов планов: {len(plans)}")
    if with_lint:
        # Линтер формата: неверный план должен быть виден до запуска, а не через сутки простоя.
        lint = plan_lint.lint_project(project, plan)
        report.lint = lint
        if lint.problems:
            for problem in lint.problems:
                problems.append(f"план {problem}")
        elif plan:
            notes.append(f"планы: линтер проверил только план «{plan}», проблем нет")
        else:
            notes.append(f"планы: линтер — файлов {len(lint.files)}, проблем нет")
        # Предупреждения — свой канал: план без строки `Конституция:` (Л20) утверждение
        # не блокирует, но знать о нём надо (шаг 5-S9).
        for problem in lint.warnings:
            report.warnings.append(f"план {problem}")
        # Требования стража P1-P4: ровно те, по которым gate.plan_checks заворачивает план
        # до ревью (gate.py:2764-2771). Печатаются только для адресного плана: панель считает
        # свой «критично» и зовёт collect с with_lint=False, а legacy-планы каталога — не повод.
        if plan and lint.files:
            rows = plan_cycle_rows(project, Path(lint.files[0]))
            if rows is None:
                report.warnings.append("P1–P4 не проверены: модуль plan_cycle не найден")
            else:
                for level, code, message in rows:
                    (notes if level == "PASS" else problems).append(f"план {code}: {message}")
            findings = analyze_rows(project, Path(lint.files[0]))
            if findings is None:
                report.warnings.append(ANALYZE_UNAVAILABLE)
            else:
                for finding in findings:
                    report.warnings.append(f"план {finding}")
    version_notes, version_problems, same_version = _version_check(project)
    notes.extend(version_notes)
    problems.extend(version_problems)
    # Дрейф копии движка (S3 0.23.0): версия могла совпасть, а содержимое — нет.
    # Проверяем после версии, чтобы не писать два раза про одно и то же.
    if (project / ".pipeline" / "gate.py").is_file():
        broken = setup_flow.engine_marker_problem(project)
        if broken:
            problems.append(f"движок: {broken} — hermes pipeline setup --upgrade")
        elif same_version:
            drift = setup_flow.engine_drift(project)
            if drift:
                shown = ", ".join(drift[:5]) + (f" и ещё {len(drift) - 5}" if len(drift) > 5 else "")
                problems.append(f"движок: копия расходится с плагином при равной версии "
                                f"({shown}) — hermes pipeline setup --upgrade")
            else:
                notes.append("движок: копия совпадает с плагином")
        # Лишние `.py` в каталоге движка — не дрейф и не в хеше (S7 0.27.0): вспомогательные
        # скрипты проекта законны. Строка остаётся предупреждением, чтобы мусор был виден,
        # но не поднимала код возврата и не запрещала обновление.
        for name in setup_flow.engine_extra(project):
            report.warnings.append(f"в каталоге движка лежит не-движковый файл: {name}")
        _contract_rows(project, notes, problems)
    if not plans:
        notes.append("! ни одного плана — конвейеру нечего вести")
    db = proj.board_db(project, board or None)
    notes.append(f"борда БД: {db} ({'есть' if db.is_file() else 'НЕТ'})")
    if not db.is_file():
        problems.append("нет sqlite борды — карточки не создадутся (проверь --board)")
    else:
        # Предел ожидания карточки (план 10, S2A): счёт — движком, строка — здесь.
        deadline_notes, deadline_warnings = cards_deadline_rows(db, cfg)
        notes.extend(deadline_notes)
        report.warnings.extend(deadline_warnings)
    roles = setup_flow.roles_from_config(cfg)
    driver = roles[0]
    # Доверие проверяем чтением конфига профиля: `skills trust` с путём ПИШЕТ в него.
    untrusted = [role for role in roles if not setup_flow.is_project_trusted(role, project)]
    for role in untrusted:
        problems.append(f'доверие ({role}): проект не доверен этому профилю — '
                        f'hermes -p {role} skills trust "{project}"')
    if not untrusted:
        notes.append(f"доверие: проект доверен всем ролям ({', '.join(roles)})")
    # Один профиль — один проект: общий профиль роли держит шаги двух проектов в очереди
    # (`max_in_progress_per_profile: 1`), поэтому дележ — предупреждение с именем соседа.
    shared_profiles = setup_flow.role_profile_conflicts(
        project, dict(cfg.get("profiles") or {}))
    for role, profile, owner in shared_profiles:
        report.warnings.append(
            f"профиль {role} «{profile}» обслуживает ещё проект {owner} — шаги двух проектов "
            f"встанут в очередь; свой профиль: {setup_flow.role_profile_default(project, role)}")
    if not shared_profiles:
        own = ", ".join(f"{role}={value}" for role, value in
                        sorted((cfg.get("profiles") or {}).items())
                        if role in setup_flow.ROLE_PROFILE_KEYS and value)
        notes.append(f"профили ролей: у проекта свои ({own or 'не заданы'})")
    # Ключ должен быть сохранён в профиле: под демоном шлюза запись `env:*` выпадает
    # из ротации (`No usable credentials found for provider`), а в интерактивной
    # сессии та же запись работает — зелёная установка с мёртвым конвейером.
    no_key: list[tuple[str, str]] = []
    for role in roles:
        saved, provider = setup_flow.has_saved_credential(role)
        if not saved:
            no_key.append((role, provider))
    for role, provider in no_key:
        if provider:
            problems.append(f"ключ ({role}): в профиле нет сохранённого ключа провайдера "
                            f"{provider} — hermes -p {role} auth add {provider} --type api-key")
        else:
            problems.append(f"ключ ({role}): в профиле нет сохранённого ключа — "
                            f"провайдер не определён, hermes -p {role} auth list")
    if not no_key:
        notes.append(f"ключи: сохранённый ключ провайдера есть у всех ролей "
                     f"({', '.join(roles)})")
    # Канал проекта — из `.env` его профиля и с его прокси: чужой `STEP_PIPELINE_TELEGRAM_*`
    # из окружения оболочки (например, профиля Hermes) проверку бы испортил (0.20.1).
    # Причину выключенного канала и команду-рецепт печатает `notify_rows` (15-S5):
    # значения секретов в текст не попадают, а у выключенного канала сети нет вовсе.
    channel_notes, channel_problems = notify_rows(project, cfg, driver)
    notes.extend(channel_notes)
    problems.extend(channel_problems)
    # Витрина здоровья (24-S5): смотритель и доставка — сразу после строк канала, чтобы
    # «выключено владельцем» и «доставка недоступна» читались рядом. Замечания, не ошибки.
    vitrine_notes, vitrine_warnings = vitrine_rows(project, cfg)
    notes.extend(vitrine_notes)
    report.warnings.extend(vitrine_warnings)
    marker = project / ".pipeline" / "cron.json"
    job_name = ""
    if marker.is_file():
        try:
            info = json.loads(marker.read_text(encoding="utf-8"))
            job_name = str(info.get("name") or "")
            driver = info.get("driver") or driver
        except (OSError, json.JSONDecodeError):
            pass
        # Список джоб спрашиваем только когда маркер есть: у проекта без конвейера
        # cron-джобы быть не может, а вызов тянет `hermes` целиком (секунды в панели).
        cron = proj.run_hermes("-p", driver, "cron", "list")
        text = cron.stdout or ""
        # Признак тика — не имя, а пара «префикс имени + workdir проекта» (S10 плана 19):
        # джоба с нашим именем, но чужим workdir — это тик чужого проекта, и в заметку
        # «есть» она попасть не должна.
        jobs = setup_flow.parse_cron_jobs(text)
        candidates = [item for item in jobs
                      if str(item.get("name") or "").startswith(setup_flow.CRON_NAME_PREFIX)]
        ours = [item for item in candidates
                if setup_flow._same_dir(str(item.get("workdir") or ""), str(project))]
        desired = setup_flow.cron_job_name(project)
        if ours:
            found = str(ours[0].get("name") or "")
            notes.append(f"cron-джоба стража: есть ({found}, профиль {driver})")
            if job_name and job_name != found:
                notes.append(f"cron-джоба стража: имя в метке «{job_name}» разошлось со "
                             f"списком — переименует мастер")
        elif not jobs and setup_flow.CRON_NAME_PREFIX in text:
            # Список не разобрался вовсе, но строка имени в нём есть: это заметка, а не
            # проблема — так же, как в мастере (вторую джобу он не заводит). Признак —
            # ПУСТОЙ разбор, а не сам префикс в тексте: разобранный список без нашей
            # джобы — это джобы стража соседних проектов, и их видно ниже проблемой.
            notes.append(f"cron-джоба стража: строка «{setup_flow.CRON_NAME_PREFIX}» в списке "
                         f"профиля {driver} есть, но вывод не разобрать — проверь вручную: "
                         f"hermes -p {driver} cron list")
        elif candidates:
            # Список разобран, но ни одна его джоба стража не привязана к нашему проекту
            # (Д4 §5 п.6): пустой workdir — мертвец, его привяжет мастер; непустой чужой —
            # тик соседнего проекта. Оба состояния — проблема, а не тихая заметка.
            for item in candidates:
                workdir = str(item.get("workdir") or "")
                if workdir:
                    problem = (f"cron-джоба стража «{item.get('name')}» ({item.get('id')}) "
                               f"привязана к чужому каталогу {workdir} — тик идёт в чужом "
                               f"проекте")
                else:
                    problem = (f"cron-джоба стража «{item.get('name')}» ({item.get('id')}) "
                               f"не привязана к проекту (workdir пуст) — мастер привяжет её "
                               f"при прогоне")
                problems.append(
                    f"{problem}; вручную: hermes -p {driver} cron edit {item.get('id')} "
                    f"--name \"{desired}\" --workdir \"{project}\"")
        else:
            problems.append(f"cron-джоба «{job_name or desired}» "
                            f"не найдена у профиля {driver} — конвейер не будет двигаться сам")
    else:
        # Отсутствие cron — не поломка: `setup --no-cron` его и не заводит, конвейер
        # тогда идёт по кнопке «Тик». В проблемы это писать нельзя, иначе владелец,
        # осознанно выбравший ручной режим, видит красное «критично» на пустом месте.
        report.warnings.append("cron для этого проекта не заводился — "
                               "конвейер работает только по кнопке «Тик»")
    # Джобы профиля проекта — чтением `cron/jobs.json` (S7 плана 20): проверка идёт
    # и при маркере, и без него, потому что мёртвая джоба опасна и без стража.
    job_notes, job_problems, job_warnings = cron_jobs_rows(project, driver)
    notes.extend(job_notes)
    problems.extend(job_problems)
    report.warnings.extend(job_warnings)
    status = snap.snapshot(project, preview=preview)
    decision = status.get("decision") or {}
    notes.append(f"решение стража: {decision.get('action')} — {decision.get('reason')}")
    return report


def format_report(report: Report) -> str:
    """Текст команды `doctor`: замечания «·», проблемы «✗», предупреждения «!», итог.

    Итог и код возврата смотрят только на `problems`: предупреждения (Л20) не превращают
    установку в «ЕСТЬ ПРОБЛЕМЫ» — legacy-план не поломка (решение D1 шага S1).
    """
    lines = ["Диагностика конвейера:"]
    lines.extend(f"  · {note}" for note in report.notes)
    lines.extend(f"  ✗ {problem}" for problem in report.problems)
    if report.warnings:
        lines.append("  предупреждения:")
        lines.extend(f"  ! {warning}" for warning in report.warnings)
    lines.append("")
    lines.append("ИТОГ: " + ("OK" if not report.problems else "ЕСТЬ ПРОБЛЕМЫ"))
    return "\n".join(lines)
