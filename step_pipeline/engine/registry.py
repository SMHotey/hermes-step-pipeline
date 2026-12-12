# -*- coding: utf-8 -*-
"""Реестр планов: какой план ведёт конвейер, где у него журнал и файлы состояния.

Что считается планом (без списков номеров в коде):
    1. файл `<plans_dir>/<НОМЕР>-<имя>.md`;
    2. есть раздел, в заголовке которого встречается маркер журнала («журнал»);
    3. в таблице раздела хотя бы одна строка со идентификатором шага во ВТОРОЙ колонке.

Журнал проекта устроен так: `| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |`.
Ограничение обобщения сознательное: колонка шага обязана быть второй.
Идентификатор шага в строке журнала распознаётся выражением `step_id_regex` из
`pipeline.json`, а строка журнала — ровно пять колонок (`JOURNAL_COLUMNS`).

Файлы состояния — по одному комплекту на план: `plan_<НОМЕР>_state.json` и
`plan_<НОМЕР>_stop.json` в каталоге `paths.state`.

Здесь же читается запись утверждения плана (`plan_<НОМЕР>_approval.json` в том же
каталоге состояния): модуль только сверяет её с файлом плана по sha256. Пишет запись
не он — утверждает владелец командой `hermes pipeline plan --accept N`, а страж лишь
читает её и для уже идущих планов сам пишет унаследованную запись (см. `gate.py`).
Сама сверка (запись плюс привязка вердикта ревью плана к версии плана) живёт в
`approval.py`: функций в реестре — тонкие обёртки, чтобы пути проекта собирались в
одном месте. Реестр больше не единственный читатель записи утверждения.

Модуль только ЧИТАЕТ файлы планов и ничего не меняет.

Здесь же живёт закрытый словарь кодов находок шага (`FINDING_CODES` и названия, якорь
`ANCHOR:коды_находок`) — единственный источник кодов для движка: второй список разошёлся
бы с первым молча.
"""
from __future__ import annotations

import json
import re
import sys
import threading
from dataclasses import dataclass
from pathlib import Path

# Плоский импорт: скрипт запускают файлом (`python .pipeline/gate.py`), пакетом — реже.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import approval  # noqa: E402 - модуль рядом: сверка утверждения и ревью плана
import config as config_mod  # noqa: E402 - модуль рядом

_PLAN_FILE_RE = re.compile(r"^(?P<id>\d{1,2})-")
_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>\S.*?)\s*$")
# Строка журнала: `Дата | Шаг | Коммиты | Прогоны и доказательства | Статус`.
JOURNAL_COLUMNS = 5

# ANCHOR:коды_находок — закрытый словарь кодов находок шага (план 9, S4).
# Код живёт в тексте колонки «Находка», а не в новой колонке: формат реестра шага не
# меняется, его читает тот же парсер, что у реестра плана (D2). Второго списка кодов в
# движке нет: `gate.py` берёт словарь отсюда.
FINDING_CODES = ("F01", "F02", "F03", "F04", "F05", "F06", "F07", "F08", "F09")
FINDING_CODE_TITLES = {
    "F01": "правка вне объявленных файлов",
    "F02": "нет прогона на шаг",
    "F03": "прогон красный",
    "F04": "нарушение инварианта движка",
    "F05": "падение линтера или статики",
    "F06": "документация и журнал изменений не обновлены",
    "F07": "расхождение спеки и кода (якорь не резолвится)",
    "F08": "журнал или провенанс неполный",
    "F09": "шаг не влезает в пакет контекста (делить)",
}
# ANCHOR:статусы_находок — закрытый словарь статусов строки реестра (план 23, S2, Д1).
# Одно место на все три реестра (шага, постановки, плана): `gate.py` берёт словарь отсюда,
# второго списка статусов в движке нет. `не блокирует` в снимающие не входит: так строка
# помечается автоматически по классу находки, и правило 9-S3 («находка с кодом держит шаг
# при любом риске и вердикте») остаётся в силе. Держание снимает решение человека:
# `закрыто` — утверждение о факте правки, `принято` — находка сознательно оставлена, с
# причиной и автором (иначе `закрыто` было бы ложью, а круг правок тратился зря).
# У класса `блокирующая` из этого подмножества выпадает `принято`: блокирующую не
# принимают (допущение 3 плана 23), а `закрыто` снимает и её код — как снимало до шага.
FINDING_STATUSES = ("открыто", "закрыто", "принято", "не блокирует")
FINDING_RELEASING_STATUSES = ("закрыто", "принято")
# Широкий вид кода для поиска в тексте: `F10`, `F00`, `F0X` находятся (их называет линтер
# отчёта), `FIX` и `F1` — нет; словарь фильтрует найденное, поэтому шаблон шире словаря (D4).
FINDING_CODE_RE = re.compile(r"(?<![0-9A-Za-z])F[0-9][0-9A-Za-z](?![0-9A-Za-z])", re.IGNORECASE)
# Ведущий код строки реестра: только он делает строку находкой с кодом (D2, D3).
_LEADING_CODE_RE = re.compile(r"\s*(?P<code>" + "|".join(FINDING_CODES) + r")(?![0-9A-Za-z])",
                              re.IGNORECASE)
# ID строки реестра как второй источник кода (план 23, S1, Д4): `F3`, `F-3`, `F03`.
_ROW_ID_RE = re.compile(r"F-?(\d+)")


def finding_code(text, row_id="") -> str:
    """Ведущий код находки из словаря; кода в тексте нет — код по ID строки.

    Второй источник (план 23, S1, Д4): ревьюер закрывает строку `| F3 | … | закрыто |`,
    не повторяя код в тексте, и без него код F03 не снимал бы находку с держания шага.
    ID — порядковый номер строки, а не авторский код, поэтому печать карточки
    (`gate._step_registry_line`) и статус новой строки (`gate.step_finding_rows`) зовут
    функцию с одним аргументом, как раньше. Пары нет (`F10` — за словарём, `F0X` — не ID,
    пустой ID) — прежнее пустое значение.
    """
    match = _LEADING_CODE_RE.match(str(text or ""))
    if match:
        return match.group("code").upper()
    row = _ROW_ID_RE.fullmatch(str(row_id or "").strip())
    if not row:
        return ""
    code = f"F{int(row.group(1)):02d}"
    return code if code in FINDING_CODES else ""


def finding_text(text) -> str:
    """Текст находки без ведущего кода (`F04 — текст` → `текст`); кода нет — текст как есть."""
    raw = str(text or "")
    match = _LEADING_CODE_RE.match(raw)
    if not match:
        return raw
    return raw[match.end():].lstrip().lstrip("—–-:").strip()


def finding_code_title(code) -> str:
    """Название кода словаря; код вне словаря — пустая строка."""
    return FINDING_CODE_TITLES.get(str(code or "").strip().upper(), "")



class PlanNotFound(LookupError):
    """Запрошенный номер плана не найден среди планов с распознанным журналом."""


@dataclass(frozen=True)
class PlanSpec:
    """Один план: чем он является для конвейера и где лежит его состояние."""

    id: str
    file: Path
    journal_heading: str
    state_file: Path
    stop_file: Path
    review_prefix: str

    def review_name(self, step_id: str) -> str:
        return f"{self.review_prefix}-{step_id}.md"


def normalize(plan_id: object) -> str:
    """Номер плана в каноническом виде: `01`→`1`, ` 31 `→`31`."""
    text = str(plan_id).strip()
    if not text.isdecimal():
        raise PlanNotFound(f"номер плана должен быть числом, получено: {plan_id!r}")
    return str(int(text))


def default_plan_id(cfg: config_mod.Config) -> str:
    """Номер плана, который открывают, чтобы прочитать состояние.

    Берётся `default_plan` из конфига, иначе — наименьший номер среди планов с
    распознанным журналом. Эту функцию зовут `--status`, `--stop`, `--resume`,
    `resolve_paths` и обход панели: вопрос «какой план показать» — не то же самое, что
    «какому плану служит тик». Тик ходит через `driven_default_id`: «план для чтения» и
    «первый ведомый план» — разные ответы, и подменять один другим нельзя.
    """
    if cfg.default_plan:
        return normalize(cfg.default_plan)
    found = sorted(discover(cfg), key=lambda s: int(s.id))
    if not found:
        raise PlanNotFound(f"в {cfg.plans_dir} нет планов с распознанным журналом")
    return found[0].id


def state_file_for(cfg: config_mod.Config, plan_id: str) -> Path:
    return cfg.state_dir / f"plan_{normalize(plan_id)}_state.json"


def stop_file_for(cfg: config_mod.Config, plan_id: str) -> Path:
    return cfg.state_dir / f"plan_{normalize(plan_id)}_stop.json"


# ───────────────────────────── утверждение плана ─────────────────────────────
# Сверка записи утверждения и привязки вердикта ревью к версии плана живёт в
# `approval.py`: страж и `plan --accept` обязаны отвечать на вопрос «можно ли начинать
# шаги» одинаково. Здесь — только имена путей проекта (номер плана приводится к
# каноническому виду) и тонкие обёртки, чтобы вызывающий код не собирал пути сам.

APPROVAL_TEMPLATE = approval.APPROVAL_TEMPLATE
# Отметка стража «владельцу уже сказали, что план не ведётся» — в состоянии плана.
APPROVAL_NOTICE_KEY = "approval_notice"


def approval_file_for(cfg: config_mod.Config, plan_id: str) -> Path:
    """Путь записи утверждения плана в каталоге состояния проекта."""
    return approval.approval_file_for(cfg, normalize(plan_id))


def sha256_file(path) -> str:
    """sha256 сырых байтов файла плана (без перекодирования: CRLF не мешает)."""
    return approval.sha256_file(path)


def read_approval(cfg: config_mod.Config, plan_id: str) -> dict | None:
    """Прочитать запись утверждения; нет файла, он битый или не словарь — `None`."""
    return approval.read_approval(cfg, normalize(plan_id))


def approval_status(cfg: config_mod.Config, spec: PlanSpec) -> dict:
    """Сверить запись утверждения и вердикт ревью с файлом плана (`approval.evaluate`).

    `state`: `approved` | `missing` (записи нет или она не читается) | `changed`
    (запись есть, но sha256 в ней отсутствует или не совпал с фактическим).
    `ok` — можно начинать шаги, `block_kind` — чего не хватает (`approval` | `review`).
    """
    return approval.evaluate(cfg, spec)


def plan_started(cfg: config_mod.Config, spec: PlanSpec) -> bool:
    """План уже идёт: есть файл состояния ИЛИ закрытые шаги в журнале.

    Файл состояния, в котором лежит ТОЛЬКО отметка о пропуске по утверждению
    (`approval_notice`), работой по плану не считается: её пишет сам страж, и без этой
    оговорки неутверждённый план «становился идущим» через тик после первого пропуска.
    """
    state_path = Path(spec.state_file)
    if state_path.is_file():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return True          # битое состояние — план уже трогали, разбираться не нам
        if not isinstance(data, dict) or set(data) - {APPROVAL_NOTICE_KEY}:
            return True
    return bool(closed_steps(spec, cfg))


# ───────────────────────────── разбор журнала ─────────────────────────────

def headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(индекс строки, уровень, заголовок) по всем заголовкам файла."""
    found: list[tuple[int, int, str]] = []
    for i, line in enumerate(lines):
        m = _HEADING_RE.match(line)
        if m:
            found.append((i, len(m.group("hashes")), m.group("title")))
    return found


def section_end(found: list[tuple[int, int, str]], pos: int, limit: int) -> int:
    """Первый заголовок того же или более высокого уровня — граница раздела."""
    level = found[pos][1]
    for idx in range(pos + 1, len(found)):
        if found[idx][1] <= level:
            return found[idx][0]
    return limit


def journal_section(lines: list[str], marker: str,
                    step_re: re.Pattern) -> tuple[str, list[int]] | None:
    """Заголовок первого раздела-журнала со строками шагов и индексы его таблицы.

    Разделом может быть только заголовок уровня не ниже 2 (H1 — заголовок документа),
    а строка шага распознаётся выражением `step_id_regex` из `pipeline.json`.
    """
    found = headings(lines)
    for pos, (_idx, level, title) in enumerate(found):
        if level < 2 or marker not in title.lower():
            continue
        start = found[pos][0]
        end = section_end(found, pos, len(lines))
        rows = [i for i in range(start + 1, end) if lines[i].strip().startswith("|")]
        if any(step_of_row(lines[i], step_re) for i in rows):
            return lines[start].strip(), rows
    return None


def step_of_row(line: str, step_re: re.Pattern) -> str | None:
    """Идентификатор шага из строки журнала (вторая колонка) или None."""
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    if len(cells) < JOURNAL_COLUMNS:
        return None
    m = step_re.match(cells[1])
    return m.group("id").upper() if m else None


def status_of_row(line: str) -> str:
    """Статус шага — последняя колонка строки журнала (в верхнем регистре)."""
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return cells[-1].upper() if len(cells) >= JOURNAL_COLUMNS else ""


def closed_steps(spec: PlanSpec, cfg: config_mod.Config) -> list[str]:
    """Закрытые шаги плана по его журналу (статус начинается с «ЗАКРЫТ»)."""
    path = Path(spec.file)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    found = journal_section(lines, cfg.journal_marker, cfg.step_regex)
    if not found:
        return []
    closed: set[str] = set()
    for i in found[1]:
        step = step_of_row(lines[i], cfg.step_regex)
        if step and status_of_row(lines[i]).startswith("ЗАКРЫТ"):
            closed.add(step)
    return sorted(closed)


def journal_steps(spec: PlanSpec, cfg: config_mod.Config) -> list[str]:
    """Все шаги, которые названы строками журнала (закрытые и открытые).

    Нужен сверке «раздел шагов ↔ журнал»: журнал — единственное место, где шаг
    существует независимо от заголовка. Пропавший заголовок (`###S2.` без пробела)
    не видит ни один разбор разделов, и без этой сверки план читался закрытым.
    Файла или журнала нет — пустой список, а не исключение.
    """
    path = Path(spec.file)
    if not path.is_file():
        return []
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    found = journal_section(lines, cfg.journal_marker, cfg.step_regex)
    if not found:
        return []
    steps: set[str] = set()
    for i in found[1]:
        step = step_of_row(lines[i], cfg.step_regex)
        if step:
            steps.add(step)
    return sorted(steps)


# ───────────────────────────── реестр ─────────────────────────────

def _make_spec(cfg: config_mod.Config, plan_id: str, path: Path, heading: str) -> PlanSpec:
    return PlanSpec(
        id=plan_id,
        file=path,
        journal_heading=heading,
        state_file=state_file_for(cfg, plan_id),
        stop_file=stop_file_for(cfg, plan_id),
        review_prefix=plan_id,
    )


def _plans_stamp(plans_dir: Path) -> tuple:
    """Отпечаток каталога планов: имя, mtime и размер каждого файла `.md`.

    Стоимость — `stat` на файл (десятки файлов), а взамен `discover` перестаёт читать
    содержимое планов больше одного раза за вызов движка.
    """
    stamp = []
    try:
        for path in sorted(plans_dir.glob("*.md")):
            try:
                st = path.stat()
            except OSError:
                continue
            stamp.append((path.name, st.st_mtime_ns, st.st_size))
    except OSError:
        return ()
    return tuple(stamp)


#: Кэш `discover`: за один вызов движка реестр собирается десятки раз (`specs`, `get`,
#: `driven_ids`, `closed_steps`), а сборка читает каждый файл плана целиком. Ключ —
#: настройки разбора плюс отпечаток каталога, поэтому дописанный журнал виден сразу:
#: mtime файла плана меняется в том же тике, который его дописал.
_DISCOVER_CACHE: dict[tuple, tuple[tuple, list["PlanSpec"]]] = {}
_DISCOVER_LOCK = threading.Lock()


def discover(cfg: config_mod.Config) -> list[PlanSpec]:
    """Все планы проекта с распознанным журналом (порядок — по имени файла)."""
    plans_dir = Path(cfg.plans_dir)
    if not plans_dir.is_dir():
        return []
    key = (str(plans_dir), str(cfg.journal_marker), str(cfg.step_regex))
    stamp = _plans_stamp(plans_dir)
    with _DISCOVER_LOCK:
        hit = _DISCOVER_CACHE.get(key)
        if hit is not None and hit[0] == stamp:
            return list(hit[1])
    found: list[PlanSpec] = []
    for path in sorted(plans_dir.glob("*.md")):
        m = _PLAN_FILE_RE.match(path.name)
        if not m:
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        section = journal_section(lines, cfg.journal_marker, cfg.step_regex)
        if not section:
            continue
        found.append(_make_spec(cfg, normalize(m.group("id")), path, section[0]))
    with _DISCOVER_LOCK:
        _DISCOVER_CACHE[key] = (stamp, list(found))
    return found


def specs(cfg: config_mod.Config) -> list[PlanSpec]:
    """Планы по возрастанию номера; план по умолчанию — первым."""
    found = discover(cfg)
    try:
        want = default_plan_id(cfg)
    except PlanNotFound:
        return found
    found.sort(key=lambda s: s.id)
    return sorted(found, key=lambda s: (s.id != want, int(s.id)))


def driven_ids(cfg: config_mod.Config) -> tuple[str, ...]:
    """Номера планов, которые `--run` без `--plan` обслуживает сам.

    Появление нового файла плана НЕ включает его автоматически: иначе любой
    черновик начинал бы исполняться на следующем тике cron. Список берётся из
    `driven_plans` (`["*"]` — все распознанные) или переменной `PIPELINE_PLANS`.
    """
    if "*" in cfg.driven:
        return tuple(spec.id for spec in discover(cfg))
    return tuple(normalize(pid) for pid in cfg.driven)


def driven_specs(cfg: config_mod.Config) -> list[PlanSpec]:
    allowed = set(driven_ids(cfg))
    return [spec for spec in specs(cfg) if spec.id in allowed]


def driven_default_id(cfg: config_mod.Config) -> str:
    """Первый по номеру план, который конвейер ведёт: `--run` и инцидентный стоп идут сюда.

    Фолбэк берётся из `driven_specs`, а не из `cfg.driven`: номер в списке ведения без
    файла плана с журналом (опечатка, удалённый черновик) ведомым не становится, и стоп
    не ушёл бы в несуществующий план. `default_plan` здесь не участвует — это «план для
    чтения» (см. `default_plan_id`), а не «план, которому служит тик».
    """
    driven = sorted(driven_specs(cfg), key=lambda spec: int(spec.id))
    if not driven:
        raise PlanNotFound("ни один план не ведётся: driven_plans пуст или не совпал")
    return driven[0].id


def get(cfg: config_mod.Config, plan_id: object) -> PlanSpec:
    """Спек одного плана; неизвестный номер — ошибка со списком доступных."""
    available = specs(cfg)
    want = normalize(plan_id)
    for spec in available:
        if spec.id == want:
            return spec
    names = ", ".join(s.id for s in available) or "нет ни одного"
    raise PlanNotFound(f"план {want} не найден в {cfg.plans_dir} "
                       f"(планы с журналом: {names})")
