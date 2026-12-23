# -*- coding: utf-8 -*-
"""Метрики цикла плана: план → разведка → правка плана → ревью плана.

Модуль только читает файлы проекта и ничего не пишет на диск. Движок он не
импортирует (инвариант `docs/CONTEXT.md`: плагин общается с движком через
subprocess), поэтому правила разбора повторены здесь текстом; у каждого правила
назван источник в движке, чтобы при его правке расхождение нашлось сразу.

R1. План — файл вида `NN-имя.md` в каталоге планов, в тексте которого есть
    заголовок уровня 2-6 с маркером журнала `markers.journal` и хотя бы одна
    строка таблицы этого раздела (не меньше `JOURNAL_COLUMNS` ячеек, вторая
    ячейка распознаётся `step_id_regex`). Источник: `registry.journal_section`,
    `registry.step_of_row`, `registry.discover`.
R2. Разведка в плане — заголовок уровня 2-6 со словом «разведка», который не
    является заголовком шага и не лежит внутри раздела шагов. Источник:
    `plan_cycle.research_section`.
R3. Артефакт разведки — файл `N-prior-art.md` в каталоге разведки, где N — номер
    плана. Источник: `gate.scout_artifact`.
R4. Вердикты кандидатов — по разделу артефакта, в заголовке которого есть
    «кандидат»; вердикт — последняя ячейка строки таблицы. Источник:
    `scout_report.split_sections`, `scout_report._is_separator`. Отнесение
    «не берём» к «своим» — правило постановки шага S8, а не движка (движок
    помечает такую ячейку находкой R3).
R5. Правки по разведке — отметка `Правки по разведке: N`, только у планов с
    артефактом. Источник: `plan_cycle.EDIT_MARK_RE`, `plan_cycle.edits_count`.
R6. Ревью плана — отчёт `plan-N.md` в каталоге отчётов, вердикт собирается по
    ВСЕМ строкам `ВЕРДИКТ:` (две разные дают `invalid`), привязка к версии плана —
    метка `plan_sha256:` и sha256 версии плана (файл без содержимого журнала, 0.22.1;
    метка по сырым байтам принимается, пока файл не менялся). Источник:
    `approval.verdict_at`, `approval.plan_sha_of`, `approval.plan_version_sha`,
    `approval.has_constitution`, `approval.review_status`. Ссылка на пункт конституции
    (`approval.CONSTITUTION_REF_RE`, состояние `unreferenced`) — часть того же правила:
    вердикт без номера пункта не считается проверкой принципов.
R7. Круги ревью плана — записи `create_plan_review` из истории тиков
    (`state/history.jsonl`, по строке на действие). Источник:
    `gate.remember_action`.
R8. Нечитаемый файл попадает строкой в `errors`, его числа считаются нулём;
    отсутствие каталогов — не ошибка (механизм ещё не работал).
R9. `by_plan` — по записи на план, по возрастанию номера.
R10. Круги правок шага — записи истории `create_fix` (правка кода шага) и
    `create_prompt_fix` без `stale` (переписывание постановки): обе серии — круг
    правок шага, обе берут лимит по риску (`gate.step_fix_limit`), счёт идёт по паре
    «план + шаг». `create_prompt_fix` с `stale: true` — пересборка протухшей
    постановки, она идёт своим лимитом `max_stale_rebuilds` и в круги правок не
    входит (6-S8A израсходовал два круга из шести на сдвиг HEAD). `create_rereview` —
    повтор прогона ревью, не правка, и ни один бюджет не двигает. Источник
    классификации: `gate.rounds_classification`, `gate.remember_action`.
R11. Реестр находок постановки — файл `prompt-<план>-<шаг>-findings.md` в каталоге
    отчётов; статус находки — последняя ячейка строки таблицы, `закрыто` — закрытая
    находка. Из него берутся число находок, число закрытых и шаги, где круг правок
    не закрыл ни одной находки: `detail` истории для этого не годится — движок
    пишет в него только id карточки. Источник: `gate.prompt_findings_path`,
    `gate.load_findings` с шапкой `gate.PROMPT_FINDINGS_HEADER`. Нечитаемый реестр —
    строка в `errors`, шаг с ним считается «нет данных».
R12. Причина круга правок (13-S5) — поле `cause` записи истории: три класса находки
    (`блокирующая`, `значимая`, `стилистическая`), у `create_prompt_fix` без `stale` —
    `постановка` (поле не дублируется), у записи без причины (история до 13-S5) —
    `неизвестно`. Длительность круга — от `ts` открывшей записи до `ts` ближайшей следующей
    записи той же пары «план + шаг» с действием закрытия (`create_review`,
    `create_prompt_review`); записи других видов между ними пропускаются, ревью другого шага
    не засчитывается. Медиана — по минутам, целым числом. «С первой попытки» — шаг с записью
    `close_step` и без единого круга. Источник: `gate.remember_action`,
    `gate.round_cause_of` (ветки `gate._step_registry_decision`).

R13. Метрики автономии (план 9, шаг S6) — шесть чисел по готовой истории, без ручного
    ввода: закрытые шаги без карточек правок кода, круги на закрытый шаг, красные первые
    прогоны, медиана времени шага, правки вне объявленных файлов, доля пакетов, собранных
    целиком. Доказательство прогонов — файлы `state/runs/plan-<план>-<шаг>-<sha>.json`
    (поля `plan`, `step`, `runs[].outcome` из набора `green|red|timeout|skipped`); первое
    доказательство пары — то, у которого меньше `mtime`, поздние файлы первого прогона не
    исправляют; `skipped` (бюджет шага исчерпан) красным не считается. Источник:
    `gate.runs_dir`, `gate.run_proof_path`, `gate.runs_outcome`, `gate.remember_action`.
R14. Время шага — от `ts` первой записи пары «план + шаг» до `ts` записи `close_step`,
    медиана в целых минутах по закрытым парам (повтор правила движка текстом, а не
    импортом). Источник: `gate._plan_metrics`.
R15. Правки вне объявленных файлов — объявленные файлы берутся из пункта «Файл:» раздела
    шага плана (все обратные кавычки пункта и его продолжений); файл коммита закрытия
    разрешён, если он объявлен либо попадает в белый список F01. Источник:
    `gate.F01_ALLOWED_PREFIXES` (`docs/`, `tests/`), `gate.F01_ALLOWED_FILES`
    (`CHANGELOG.md`, `step_pipeline/plugin.yaml`), `next_step._digest_declared` (тот же
    разбор пункта «Файл:»).
R16. Пакет шага собран целиком — файл `state/package-plan-<план>-<шаг>.md`, у которого в
    строке чисел шапки `режим: целиком`; знаменатель — все файлы пакета. Файлов пакета нет —
    доля не определена (`None`), а не ноль. Источник: `next_step.DIGEST_COUNTS_RE`.
R17. Git вызывается один раз на проект: `git show --name-only --pretty=format:__C__%H`
    со всеми sha закрытий в одном argv (таймаут 30 с); история хранит сокращённый sha, а
    `git show` печатает полный `%H`, поэтому пара ищется по точному совпадению и по
    однозначному префиксу. Git недоступен, каталог не репозиторий или команда вернула
    ошибку — числа пятого пункта `None` и строка в `errors`, а не исключение (R8 действует
    и здесь).
R18. Индекс артефактов (`ArtifactIndex`, план 27 S5) — только ускорение повторного разбора:
    запись `Path → (mtime_ns, size, разобранное)`, ключ — файл. Источник истины — markdown
    и JSON на диске, а не индекс: запись сбрасывается по изменению `mtime_ns`/`size`,
    удалению файла (листинг каталога её не содержит) и `clear_cache()` панели. Каталоги
    обходятся `os.scandir`, всё чтение файлов модуля идёт через `_read_bytes`; расчёт с
    индексом и без него дают одинаковый словарь, включая `errors` и порядок строк.
"""
from __future__ import annotations

import fnmatch
import hashlib
import json
import os
import re
import stat as stat_mod
import subprocess
import sys
from pathlib import Path

#: Маркер раздела-якоря разведки в заголовке (без учёта регистра).
RESEARCH_MARKER = "разведка"
#: Строка шапки плана действующего формата (`approval.CONSTITUTION_MARK`).
CONSTITUTION_MARK = "Конституция:"
#: Отметка оформленной правки плана: `Правки по разведке: 2` (`plan_cycle.EDIT_MARK_RE`).
EDIT_MARK_RE = re.compile(r"прав\w*\s+по\s+разведке\s*:\s*(\d+)", re.IGNORECASE)
#: Строка вердикта — один шаблон на весь движок (`approval.VERDICT_RE`).
VERDICT_RE = re.compile(r"^#{0,4}\s*ВЕРДИКТ\s*:\s*(APPROVE|REQUEST_CHANGES)\s*$",
                        re.IGNORECASE | re.MULTILINE)
#: Метка привязки вердикта к версии плана (`approval.PLAN_SHA_RE`).
PLAN_SHA_RE = re.compile(r"plan_sha256\s*[:=]\s*`?([0-9a-f]{64})", re.IGNORECASE)
#: Ссылка вердикта на пункты конституции — как `approval.CONSTITUTION_REF_RE`, шаг 5-S9:
#: строка `Конституция: п.N — …` (допускается маркер списка), номер пункта обязателен.
CONSTITUTION_REF_RE = re.compile(r"^\s*(?:[-*+]\s*)?Конституция\s*:[^\n]*\d",
                                 re.IGNORECASE | re.MULTILINE)
#: Номер плана — начало имени файла (`registry._PLAN_FILE_RE`); группа 1 — номер.
PLAN_FILE_RE = re.compile(r"^(\d{1,2})-")
#: Заголовок шага (`plan_cycle.STEP_HEADING_RE`).
STEP_HEADING_RE = re.compile(r"^#{3,}\s+[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?\b")
#: Умолчание `step_id_regex` — дословно `config.DEFAULTS` (группа `id` именованная).
DEFAULT_STEP_ID_REGEX = r"(?P<id>[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?)"
#: Колонок в строке журнала (`registry.JOURNAL_COLUMNS`).
JOURNAL_COLUMNS = 5
#: Пути по умолчанию (`config.DEFAULTS["paths"]`).
DEFAULT_PATHS = {"plans": "docs/plans", "reviews": "docs/reviews",
                 "research": "docs/research", "state": ".pipeline/state"}
#: Маркер журнала по умолчанию (`config.DEFAULTS["markers"]["journal"]`).
DEFAULT_JOURNAL_MARKER = "журнал"
#: Действие истории, считающее круг ревью плана.
PLAN_REVIEW_ACTION = "create_plan_review"
#: Действия истории для кругов правок шага (R10): правка кода и переписывание постановки.
#: Пересборка протухшей постановки — та же запись `create_prompt_fix`, отличается полем
#: `stale`; `create_rereview` бюджетов не тратит и счётчиком не считается (`gate.py`,
#: якорь `ANCHOR:rounds_classification`).
FIX_ACTION = "create_fix"
PROMPT_FIX_ACTION = "create_prompt_fix"
#: Шапка таблицы реестра находок постановки — дословно `gate.PROMPT_FINDINGS_HEADER`:
#: без колонки «Шаг», постановка принадлежит одному шагу. Порядок ячеек важен: статус —
#: последняя (`gate.FINDING_STATUSES`), закрытая находка — `закрыто`.
PROMPT_FINDINGS_HEADER = ("ID", "Класс", "Находка", "Что сделать", "Статус")
CLOSED_STATUS = "закрыто"
#: Имя реестра находок постановки (`gate.prompt_findings_path`): `prompt-12-S3-findings.md`.
#: Группа 1 — номер плана, группа 2 — шаг; пара «план + шаг» — ключ метрик (R10, R11).
PROMPT_FINDINGS_FILE_RE = re.compile(r"^prompt-(\d{1,2})-(.+)-findings\.md$")
#: R12 (13-S5). Причина круга правок — три класса находки, переписывание постановки и
#: `неизвестно`. Это те же слова, что движок пишет в поле `cause` (`gate.FIX_CAUSE_ORDER`):
#: метрика и история говорят на одном языке, перевод — только в ключах цикла.
FIX_CAUSE_VALUES = ("блокирующая", "значимая", "стилистическая")
PROMPT_CAUSE = "постановка"
UNKNOWN_CAUSE = "неизвестно"
ROUND_CAUSES = FIX_CAUSE_VALUES + (PROMPT_CAUSE, UNKNOWN_CAUSE)
#: Действие, закрывающее круг (R12): ревью кода закрывает правку, ревью постановки —
#: переписывание. `create_rereview` круг не закрывает: это повтор прогона, а не новый круг.
ROUND_CLOSING = {FIX_ACTION: "create_review", PROMPT_FIX_ACTION: "create_prompt_review"}
#: Действие истории «шаг закрыт» — по нему считается «с первой попытки» (R12).
CLOSE_STEP_ACTION = "close_step"

#: База метрик автономии (план 9, S6, D3): доля шагов с командой-проверкой в критерии
#: «Готово» — замер 14.11.2026 при написании плана, 6 из 78 шагов. Это константа, а не
#: расчёт: пересчитать её по текущему дереву значит сравнить разные вещи.
AUTONOMY_BASE_DATE = "14.11.2026"
AUTONOMY_BASE_STEPS = 6
AUTONOMY_BASE_TOTAL = 78
AUTONOMY_BASE_SHARE = 7.7
#: Каталог доказательств прогонов (R13): `gate.RUNS_DIR_NAME`.
RUNS_DIR_NAME = "runs"
#: Исходы прогона, которые считаются красным первым прогоном (R13); `skipped` — бюджет.
FAILED_OUTCOMES = ("red", "timeout")
#: Белый список правок вне объявленных файлов (R15): `gate.F01_ALLOWED_PREFIXES`,
#: `gate.F01_ALLOWED_FILES`. Тесты и документация — служебные файлы шага.
F01_ALLOWED_PREFIXES = ("docs/", "tests/")
F01_ALLOWED_FILES = ("CHANGELOG.md", "step_pipeline/plugin.yaml")
#: Строка чисел файла пакета шага (R16): `next_step.DIGEST_COUNTS_RE`.
DIGEST_COUNTS_RE = re.compile(
    r"^Объём пакета: (\d+) символов; режим: ([^;]+); файлов целиком: (\d+), фрагментами: (\d+)$",
    re.MULTILINE)

_HEADING_RE = re.compile(r"^(?P<hashes>#{1,6})\s+(?P<title>\S.*?)\s*$")
_MAX_HASHES = 6


# ─────────────────────────────── разбор файлов ───────────────────────────────

def _settings(cfg: dict | None) -> tuple[dict, str, str]:
    """Пути, маркер журнала и `step_id_regex` из `pipeline.json` с умолчаниями."""
    raw = cfg if isinstance(cfg, dict) else {}
    paths = {key: str(value) for key, value in DEFAULT_PATHS.items()}
    for key, value in (raw.get("paths") or {}).items():
        if key in paths and str(value).strip():
            paths[key] = str(value)
    markers = raw.get("markers") or {}
    marker = str(markers.get("journal") or DEFAULT_JOURNAL_MARKER)
    regex = str(raw.get("step_id_regex") or DEFAULT_STEP_ID_REGEX)
    return paths, marker, regex


def _read_bytes(path: Path, errors: list[str] | None, kind: str) -> bytes | None:
    """Сырые байты файла — единственное место чтения в модуле (R18, Д2).

    `OSError` — строка `f"{kind} {path.name}: {exc}"` в `errors` (если список передан;
    `errors=None` — молча `None`, так `_review_state` читает отчёт ревью) и `None`.
    """
    try:
        return path.read_bytes()
    except OSError as exc:
        if errors is not None:
            errors.append(f"{kind} {path.name}: {exc}")
        return None


def _decode(data: bytes) -> str:
    """Текст из байтов: utf-8 с заменой и перевод строк как у `Path.read_text`."""
    return data.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")


def _read(path: Path, errors: list[str], kind: str) -> str | None:
    """Текст файла; нечитаемый — строка в `errors` и `None` (R8)."""
    data = _read_bytes(path, errors, kind)
    return None if data is None else _decode(data)


# ─────────────────────────── индекс артефактов (S5) ───────────────────────────

class ArtifactIndex:
    """Индекс разобранных артефактов проекта по `(mtime_ns, size)` (R18, план 27 S5).

    Запись — путь файла → `(mtime_ns, size, группа, разобранное, ошибки разбора)`.
    Группы (`plan`, `registry`, `artifact`, `proof`, `package`, `history`, `review`)
    разводят файлы одного каталога: синхронизация группы удаляет записи, которых больше
    нет в листинге её каталога. Источник истины — файл на диске, не запись индекса.
    """

    def __init__(self) -> None:
        self._entries: dict[Path, tuple[int, int, str, object, list[str]]] = {}

    def __len__(self) -> int:
        return len(self._entries)

    def __contains__(self, path) -> bool:
        return Path(path) in self._entries

    def lookup(self, path: Path, group: str):
        """Запись индекса `(mtime_ns, size, parsed, errors)` пути и группы, иначе `None`."""
        entry = self._entries.get(Path(path))
        if entry is None or entry[2] != group:
            return None
        return entry[0], entry[1], entry[3], entry[4]

    def store(self, path: Path, mtime_ns: int, size: int, group: str,
              parsed, errors: list[str]) -> None:
        """Положить разобранную запись; ошибки разбора хранятся рядом и повторяются."""
        self._entries[Path(path)] = (mtime_ns, size, group, parsed, list(errors))

    def drop(self, path: Path) -> None:
        """Убрать запись файла (файл удалён или больше не читается)."""
        self._entries.pop(Path(path), None)

    def sync(self, group: str, present: set[Path]) -> None:
        """Убрать записи группы, чьих путей нет в листинге каталога."""
        stale = [key for key, value in self._entries.items()
                 if value[2] == group and key not in present]
        for key in stale:
            del self._entries[key]


def _scan_dir(directory: Path, pattern: str) -> list[tuple[str, Path, os.stat_result | None]]:
    """Файлы каталога по шаблону имён через `os.scandir` (Д1, Д4).

    Возвращает `(имя, путь, stat|None)` по возрастанию имени; `stat=None` — запись была в
    листинге, но исчезла до `stat`: файл всё равно попадёт в разбор и даст строку в
    `errors`. Каталога нет — пустой список, не ошибка (R8). На Windows `entry.stat()`
    берёт `mtime_ns` и `size` из данных листинга, без отдельного syscall.
    """
    try:
        entries = list(os.scandir(directory))
    except OSError:
        return []
    selected: list[tuple[str, Path, os.stat_result | None]] = []
    for entry in entries:
        if not fnmatch.fnmatch(entry.name, pattern):
            continue
        try:
            st = entry.stat()
        except OSError:
            selected.append((entry.name, Path(entry.path), None))
            continue
        if not stat_mod.S_ISREG(st.st_mode):
            continue
        selected.append((entry.name, Path(entry.path), st))
    return sorted(selected, key=lambda item: item[0])


def _file_stat(path: Path) -> os.stat_result | None:
    """`stat` существующего regular-файла, иначе `None` (нет файла, каталог, сбой)."""
    try:
        st = path.stat()
    except OSError:
        return None
    return st if stat_mod.S_ISREG(st.st_mode) else None


def _indexed_load(index: ArtifactIndex | None, path: Path, st: os.stat_result | None,
                  group: str, loader):
    """Разобранная запись файла по `(mtime_ns, size)` или разбор заново (Д1, Д3).

    `loader()` возвращает `(parsed, errors, cacheable)`: `parsed=None` допустим (файл без
    шапки таблицы и т.п.), `cacheable=False` — файл не прочитался, запись не кэшируется.
    """
    cached = index.lookup(path, group) if index is not None and st is not None else None
    if cached is not None and cached[0] == st.st_mtime_ns and cached[1] == st.st_size:
        return cached[2], list(cached[3])
    parsed, errs, cacheable = loader()
    if index is not None and st is not None and cacheable:
        index.store(path, st.st_mtime_ns, st.st_size, group, parsed, errs)
    return parsed, errs


def _indexed_file(index: ArtifactIndex | None, path: Path, group: str, loader):
    """То же для файла по явному пути (история, отчёт ревью, артефакт разведки)."""
    st = _file_stat(path)
    if st is None:
        if index is not None:
            index.drop(path)
        return None, []
    return _indexed_load(index, path, st, group, loader)


def _step_regex(regex: str, errors: list[str]) -> re.Pattern:
    """Скомпилировать `step_id_regex`; битый — строка в `errors` и умолчание (R1)."""
    pattern = regex if regex.startswith("^") else "^" + regex
    try:
        compiled = re.compile(pattern)
    except re.error as exc:
        errors.append(f"step_id_regex не компилируется: {pattern}: {exc}")
        return re.compile("^" + DEFAULT_STEP_ID_REGEX)
    if "id" not in compiled.groupindex:
        errors.append(f"в step_id_regex нет именованной группы id: {pattern}")
        return re.compile("^" + DEFAULT_STEP_ID_REGEX)
    return compiled


def _headings(lines: list[str]) -> list[tuple[int, int, str]]:
    """(индекс строки, уровень, заголовок) по всем заголовкам файла."""
    found: list[tuple[int, int, str]] = []
    for idx, line in enumerate(lines):
        match = _HEADING_RE.match(line)
        if match:
            found.append((idx, len(match.group("hashes")), match.group("title")))
    return found


def _section_end(found: list[tuple[int, int, str]], pos: int, limit: int) -> int:
    """Первый заголовок того же или более высокого уровня — граница раздела."""
    level = found[pos][1]
    for idx in range(pos + 1, len(found)):
        if found[idx][1] <= level:
            return found[idx][0]
    return limit


def _cells(line: str) -> list[str]:
    """Ячейки строки таблицы: снять крайние `|`, обрезать каждую."""
    body = line.strip()
    if body.startswith("|"):
        body = body[1:]
    if body.endswith("|"):
        body = body[:-1]
    return [part.strip() for part in body.split("|")]


def _step_of_row(line: str, step_re: re.Pattern) -> str | None:
    """Идентификатор шага из второй ячейки строки журнала (`registry.step_of_row`)."""
    cells = _cells(line)
    if len(cells) < JOURNAL_COLUMNS:
        return None
    match = step_re.match(cells[1])
    return match.group("id").upper() if match else None


def _journal_section(lines: list[str], marker: str,
                     step_re: re.Pattern) -> bool:
    """Есть ли раздел-журнал с распознанной строкой шага (`registry.journal_section`)."""
    found = _headings(lines)
    for pos, (idx, level, title) in enumerate(found):
        if level < 2 or marker.lower() not in title.lower():
            continue
        end = _section_end(found, pos, len(lines))
        rows = [i for i in range(idx + 1, end) if lines[i].strip().startswith("|")]
        if any(_step_of_row(lines[i], step_re) for i in rows):
            return True
    return False


def _step_line(level: int, title: str) -> str:
    """Восстановить строку заголовка — `STEP_HEADING_RE` матчит её с `#`."""
    return "#" * level + " " + title


def _research_section(text: str) -> str | None:
    """Тело раздела разведки по якорю, иначе `None` (`plan_cycle.research_section`)."""
    lines = text.splitlines()
    found = _headings(lines)           # (индекс строки, уровень, заголовок)
    last_h2 = ""
    for idx, (lineno, level, title) in enumerate(found):
        candidate = (
            2 <= level <= _MAX_HASHES
            and RESEARCH_MARKER in title.lower()
            and not STEP_HEADING_RE.match(_step_line(level, title))
            and (level == 2 or "шаг" not in last_h2.lower())
        )
        if candidate:
            end = len(lines)
            for next_lineno, next_level, _ in found[idx + 1:]:
                if next_level <= level:
                    end = next_lineno
                    break
            return "\n".join(lines[lineno + 1:end]).strip()
        if level == 2:
            last_h2 = title
    return None


def _edits_count(text: str) -> int | None:
    """Число из отметки `Правки по разведке: N`, иначе `None`."""
    match = EDIT_MARK_RE.search(text)
    return int(match.group(1)) if match else None


def _split_sections(text: str) -> dict[str, str]:
    """`## <заголовок>` → тело раздела (`scout_report.split_sections`)."""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = line[3:].strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def _is_separator(row: list[str]) -> bool:
    """Строка-разделитель таблицы: непустые ячейки только из `-` и `:`."""
    return bool(row) and all(row) and all(all(ch in "-:" for ch in cell) for cell in row)


def _artifact_counts(text: str, rel: str, errors: list[str]) -> dict[str, int]:
    """Вердикты кандидатов артефакта (R4): всего, без готового решения, с решением."""
    counts = {"candidates": 0, "own": 0, "with_solution": 0, "unknown": 0}
    body = None
    for title, content in _split_sections(text).items():
        if "кандидат" in title.lower():
            body = content
            break
    if body is None:
        errors.append(f"{rel}: нет раздела «Кандидаты»")
        return counts
    rows = [line for line in body.splitlines() if line.strip().startswith("|")]
    for row in rows[1:]:                       # первая строка таблицы — шапка
        cells = _cells(row)
        if _is_separator(cells):
            continue
        verdict = (cells[-1] if cells else "").lower()
        counts["candidates"] += 1
        # «не берём» проверяется ДО «берём»: оно содержит «берём» внутри.
        if "своё" in verdict or "не берём" in verdict:
            counts["own"] += 1
        elif "берём" in verdict or "форкаем" in verdict:
            counts["with_solution"] += 1
        else:
            counts["unknown"] += 1
    return counts


def _has_constitution(text: str) -> bool:
    """Строка `Конституция:` в шапке плана до первого `## ` (`approval.has_constitution`)."""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("## "):
            return False
        if stripped.startswith(CONSTITUTION_MARK):
            return True
    return False


def _verdict(report: str) -> str:
    """Вердикт отчёта: APPROVE / REQUEST_CHANGES / NONE / AMBIGUOUS (`approval.verdict_at`)."""
    found = [match.group(1).upper() for match in VERDICT_RE.finditer(report)]
    unique = sorted(set(found))
    if not found:
        return "NONE"
    return unique[0] if len(unique) == 1 else "AMBIGUOUS"


def _sha256(path: Path) -> str | None:
    """sha256 сырых байтов файла (`approval.sha256_file`); не читается — `None`."""
    data = _read_bytes(path, None, "план")
    return hashlib.sha256(data).hexdigest() if data is not None else None


def _parse_review_report(report: Path):
    """Разбор отчёта ревью плана: вердикт, метка `plan_sha256`, ссылка на конституцию."""
    errs: list[str] = []
    raw = _read_bytes(report, None, "")
    if raw is None:
        return None, errs, False
    text = _decode(raw)
    match = PLAN_SHA_RE.search(text)
    parsed = {"verdict": _verdict(text),
              "label": match.group(1).lower() if match else None,
              "ref": bool(CONSTITUTION_REF_RE.search(text))}
    return parsed, errs, True


def _review_state_parts(plan_text: str, file_sha: str | None, version_sha: str | None,
                        report: dict | None) -> str:
    """Состояние ревью по уже разобранным плану и существующему отчёту (R6, Д3)."""
    if not _has_constitution(plan_text):
        return "skipped"
    if report is None:
        return "invalid"
    verdict = report["verdict"]
    if verdict not in ("APPROVE", "REQUEST_CHANGES"):
        return "invalid"
    if verdict == "REQUEST_CHANGES":
        return "pending"
    label = report["label"]
    if label is None:
        return "unbound"
    if not report["ref"]:
        return "unreferenced"
    # 0.22.1: метка пишется по версии плана (файл без содержимого журнала), поэтому
    # закрытие шага отчёт не старит; метка по сырому хэшу принимается, пока файл не менялся.
    return "fresh" if label in (version_sha, file_sha) else "stale"


def _review_state(plan_text: str, plan_file: Path, report: Path) -> str:
    """Состояние ревью плана (R6): одно из `skipped/missing/invalid/pending/unbound/unreferenced/stale/fresh`."""
    if not _has_constitution(plan_text):
        return "skipped"
    if _file_stat(report) is None:
        return "missing"
    parsed, _errs, _ok = _parse_review_report(report)
    return _review_state_parts(plan_text, _sha256(plan_file), _version_sha(plan_file), parsed)


def _review_state_indexed(index: ArtifactIndex | None, plan_parsed: dict,
                          report: Path) -> str:
    """Состояние ревью по разобранному плану и отчёту из индекса (R6, Д3, R18)."""
    if not _has_constitution(plan_parsed["text"]):
        return "skipped"
    if _file_stat(report) is None:
        if index is not None:
            index.drop(report)
        return "missing"
    parsed, _errs = _indexed_file(index, report, "review",
                                  lambda p=report: _parse_review_report(p))
    return _review_state_parts(plan_parsed["text"], plan_parsed["sha"],
                               plan_parsed["version_sha"], parsed)


def _version_sha(plan_file: Path) -> str | None:
    """sha256 версии плана — нормализация движка (`engine/approval.py`), не копия.

    Вторая реализация нормализации разошлась бы со стражем при первой же правке.
    Пакетного окружения нет (файл запущен отдельно) — `None`: состояние ревью тогда
    считается по сырому хэшу, как до 0.22.1.
    """
    try:
        from .engine import approval as engine_approval
    except ImportError:  # pragma: no cover - запуск файлом без пакета
        return None
    try:
        return engine_approval.plan_version_sha(plan_file, DEFAULT_JOURNAL_MARKER)
    except OSError:  # pragma: no cover - файл плана не читается
        return None


def _parse_history(path: Path):
    """Разбор `history.jsonl` (R7): валидные записи и число битых строк (R8)."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "история")
    if raw is None:
        return {"records": []}, errs, False
    records: list[dict] = []
    bad = 0
    for line in _decode(raw).splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            record = json.loads(line)
        except ValueError:
            bad += 1
            continue
        if not isinstance(record, dict):
            bad += 1
            continue
        records.append(record)
    if bad:
        errs.append(f"история: пропущено строк {bad}")
    return {"records": records}, errs, True


def _history(state_dir: Path, errors: list[str], index=None) -> list[dict]:
    """Записи истории тиков (`state/history.jsonl`); битые строки — в `errors` (R8)."""
    path = state_dir / "history.jsonl"
    parsed, errs = _indexed_file(index, path, "history", lambda: _parse_history(path))
    errors.extend(errs)
    return parsed["records"] if parsed is not None else []


def _rounds(records: list[dict]) -> dict[str, int]:
    """Круги ревью плана по истории тиков (R7): номер плана → число записей."""
    rounds: dict[str, int] = {}
    for record in records:
        if record.get("action") != PLAN_REVIEW_ACTION:
            continue
        plan = str(record.get("plan"))
        rounds[plan] = rounds.get(plan, 0) + 1
    return rounds


def _step_rounds(records: list[dict]) -> dict[tuple[str, str], dict]:
    """Круги правок и пересборки по паре «план + шаг» (R10).

    Возвращает `(номер плана, шаг)` → `{"fix", "promptfix", "stale"}`. Поле `stale`
    различает две серии одной записи `create_prompt_fix`: пересборка протухшей
    постановки (`stale: true`) бюджет правок не тратит, переписывание постановки
    тратит. `create_rereview` не считается: это повтор ревью, а не правка.
    """
    data: dict[tuple[str, str], dict] = {}

    def row(plan: str, step: str) -> dict:
        return data.setdefault((plan, step), {"fix": 0, "promptfix": 0, "stale": 0})

    for record in records:
        action = str(record.get("action") or "")
        if action not in (FIX_ACTION, PROMPT_FIX_ACTION):
            continue
        item = row(str(record.get("plan")), str(record.get("step") or ""))
        if action == FIX_ACTION:
            item["fix"] += 1
        elif record.get("stale"):
            item["stale"] += 1
        else:
            item["promptfix"] += 1
    return data


def _ts_value(value) -> float | None:
    """`ts` записи числом; всё остальное (bool, строка, `None`) — времени нет (R12)."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _sorted_records(records: list[dict]) -> list[dict]:
    """Записи истории по возрастанию `ts`; одинаковые `ts` — в порядке файла (R12).

    Записи без числового `ts` уходят в конец и между собой держат порядок файла: длительность
    круга по ним не считается, но сам круг в счёт входит — иначе старые записи истории
    исчезли бы из чисел.
    """
    def key(pair: tuple[int, dict]) -> tuple[int, float, int]:
        index, record = pair
        ts = _ts_value(record.get("ts"))
        return (1, 0.0, index) if ts is None else (0, ts, index)
    return [record for _index, record in sorted(enumerate(records), key=key)]


def _round_info(record: dict) -> tuple[str, str] | None:
    """Причина круга и действие, которым круг закрывается; не круг — `None` (R12).

    Круг — `create_fix` и `create_prompt_fix` без `stale` (R10). Причина `create_fix` — поле
    `cause` записи; пустое или чужое значение — `неизвестно`: история до 13-S5 поля не имела,
    и подставлять класс наугад нельзя. У `create_prompt_fix` причина всегда `постановка`:
    постановку переписывают не из-за класса находки (`gate.round_cause_counts`).
    """
    action = str(record.get("action") or "")
    if action == FIX_ACTION:
        cause = str(record.get("cause") or "")
        return (cause if cause in FIX_CAUSE_VALUES else UNKNOWN_CAUSE), ROUND_CLOSING[FIX_ACTION]
    if action == PROMPT_FIX_ACTION:
        if record.get("stale"):
            return None
        return PROMPT_CAUSE, ROUND_CLOSING[PROMPT_FIX_ACTION]
    return None


def _round_records(records: list[dict]) -> list[dict]:
    """Круги правок с причиной и длительностью (R12): `plan`, `step`, `cause`, `seconds`.

    `seconds` — от `ts` открывшей записи до `ts` ближайшей следующей записи ТОЙ ЖЕ пары
    «план + шаг» с действием закрытия (`ROUND_CLOSING`); записи других видов между ними
    пропускаются, ревью другого шага и другого плана не засчитывается. Нет закрытия, нет
    `ts` или закрытие не позже открытия — `None`: круг висит, и медиана его не видит.
    """
    ordered = _sorted_records([record for record in records if isinstance(record, dict)])
    rounds: list[dict] = []
    for index, record in enumerate(ordered):
        info = _round_info(record)
        if info is None:
            continue
        cause, closing = info
        plan = str(record.get("plan"))
        step = str(record.get("step") or "")
        opened = _ts_value(record.get("ts"))
        seconds = None
        for later in ordered[index + 1:]:
            if str(later.get("plan")) != plan or str(later.get("step") or "") != step:
                continue
            if str(later.get("action") or "") != closing:
                continue
            closed = _ts_value(later.get("ts"))
            if opened is not None and closed is not None and closed > opened:
                seconds = closed - opened
            break
        rounds.append({"plan": plan, "step": step, "cause": cause, "seconds": seconds})
    return rounds


def _median_min(seconds: list[float]) -> int | None:
    """Медиана длительности в целых минутах (R12); чётное число — среднее центральных."""
    minutes = sorted(value / 60.0 for value in seconds)
    if not minutes:
        return None
    mid = len(minutes) // 2
    value = minutes[mid] if len(minutes) % 2 else (minutes[mid - 1] + minutes[mid]) / 2
    return int(round(value))


def _round_report(rounds: list[dict]) -> dict:
    """Счёт группы кругов: `rounds`, `causes` (все пять ключей), `median_min`, `open` (R12)."""
    causes = {cause: 0 for cause in ROUND_CAUSES}
    for item in rounds:
        causes[item["cause"]] += 1
    measured = [item["seconds"] for item in rounds if item["seconds"] is not None]
    return {"rounds": len(rounds), "causes": causes,
            "median_min": _median_min(measured), "open": len(rounds) - len(measured)}


def _step_order(pair: tuple[str, str]) -> tuple[int, str, str]:
    """Порядок разбивки: номер плана числом, затем имя шага — «10» после «9»."""
    plan, step = pair
    return (int(plan) if plan.isdecimal() else 10 ** 6, plan, step)


def step_rounds_report(records: list[dict]) -> dict:
    """Круги правок плана: причина, медиана круга и разбивка на шаг (R12, шаг 13-S5).

    Ключи: `rounds`, `causes`, `median_min`, `open` — по всем кругам и `steps` — по паре
    «план + шаг» в порядке `(plan, step)`. Медианы нет (кругов не было или все висят) —
    `None`, а не ноль: «ноль минут» было бы числом, которого никто не измерял.
    """
    rounds = _round_records(records)
    report = _round_report(rounds)
    groups: dict[tuple[str, str], list[dict]] = {}
    for item in rounds:
        groups.setdefault((item["plan"], item["step"]), []).append(item)
    steps: list[dict] = []
    for plan, step in sorted(groups, key=_step_order):
        row = _round_report(groups[(plan, step)])
        # Разбивка на шаг — ровно четыре ключа постановки: «открытые» здесь не нужны,
        # их число живёт в общем счёте (`rounds_open`).
        steps.append({"plan": plan, "step": step, "rounds": row["rounds"],
                      "causes": row["causes"], "median_min": row["median_min"]})
    report["steps"] = steps
    return report


def step_round_causes(root, cfg: dict | None = None, plan_id="", step_id="") -> dict:
    """Круги одного шага для панели: причина, медиана, открытые (R12, шаг 13-S5).

    Шаг сравнивается без учёта регистра (`s1` и `S1` — один шаг). Нет истории, нет шага в
    параметрах или история не читается — нули и `None`: обзор панели не падает из-за метрики.
    """
    plan = str(plan_id or "")
    step = str(step_id or "").upper()
    if not plan or not step:
        return _round_report([])
    paths, _marker, _regex = _settings(cfg)
    records = _history(Path(root) / paths["state"], [])
    return _round_report([item for item in _round_records(records)
                          if item["plan"] == plan and item["step"].upper() == step])


def _registry_counts(text: str) -> tuple[int, int] | None:
    """Число находок реестра постановки и число закрытых (R11); нет шапки — `None`.

    Разбор повторяет `gate.parse_findings`: строки таблицы — только после шапки
    `PROMPT_FINDINGS_HEADER`, разделитель `|---|` пропускается, статус — последняя
    ячейка. Строка с другим числом ячеек в таблицу не попадает (движок на ней
    остановился бы), но и находкой не считается: файл читается, числа — по факту.
    """
    lines = str(text).splitlines()
    header = tuple(PROMPT_FINDINGS_HEADER)
    start = None
    for index, line in enumerate(lines):
        if tuple(_cells(line)) == header:
            start = index + 1
            break
    if start is None:
        return None
    rows = closed = 0
    for line in lines[start:]:
        if not line.strip().startswith("|"):
            continue
        cells = _cells(line)
        if _is_separator(cells) or len(cells) != len(header):
            continue
        rows += 1
        if cells[-1].strip().lower() == CLOSED_STATUS:
            closed += 1
    return rows, closed


def _parse_registry(path: Path):
    """Разбор реестра находок постановки (R11): числа строк или «нет шапки»."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "реестр находок постановки")
    if raw is None:
        return None, errs, False
    counts = _registry_counts(_decode(raw))
    if counts is None:
        errs.append(f"реестр находок постановки {path.name}: нет шапки таблицы")
        return None, errs, True
    return {"rows": counts[0], "closed": counts[1]}, errs, True


def _prompt_registries(reviews_dir: Path, errors: list[str],
                       index=None) -> dict[tuple[str, str], dict]:
    """Реестры находок постановок (R11): пара «план + шаг» → `{"rows", "closed"}`.

    Имя файла `prompt-<план>-<шаг>-findings.md` даёт ключ; файлов нет — пустой словарь
    (механизм ещё не работал, как у отсутствующих каталогов). Нечитаемый файл и файл
    без шапки таблицы — строка в `errors`: шаг остаётся «нет данных», а не «ноль
    закрытых» — иначе нечитанный реестр выглядел бы кругом без результата.
    """
    data: dict[tuple[str, str], dict] = {}
    if not reviews_dir.is_dir():
        if index is not None:
            index.sync("registry", set())
        return data
    present: set[Path] = set()
    for name, path, st in _scan_dir(reviews_dir, "prompt-*-findings.md"):
        match = PROMPT_FINDINGS_FILE_RE.match(name)
        if not match:
            continue
        present.add(path)
        parsed, errs = _indexed_load(index, path, st, "registry",
                                     lambda p=path: _parse_registry(p))
        errors.extend(errs)
        if parsed is None:
            continue
        data[(str(int(match.group(1))), match.group(2))] = {"rows": parsed["rows"],
                                                           "closed": parsed["closed"]}
    if index is not None:
        index.sync("registry", present)
    return data


def _rel(root: Path, path: Path) -> str:
    """Путь относительно корня проекта в форме `docs/...`."""
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return str(path)


# ─────────────────────────────── публичный API ───────────────────────────────

def _parse_plan_file(path: Path, marker: str, step_re: re.Pattern):
    """Разбор плана (R1, R2, R5, R6): текст, sha, версия, журнал, разведка, правки."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "план")
    if raw is None:
        return None, errs, False
    text = _decode(raw)
    parsed = {
        "text": text,
        "sha": hashlib.sha256(raw).hexdigest(),
        "journal": _journal_section(text.splitlines(), marker, step_re),
        "research": _research_section(text) is not None,
        "edits": _edits_count(text),
        "version_sha": _version_sha(path),
    }
    return parsed, errs, True


def _parse_artifact(path: Path, rel: str):
    """Разбор артефакта разведки (R4): вердикты кандидатов или строка в `errors`."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "артефакт разведки")
    if raw is None:
        return None, errs, False
    counts = _artifact_counts(_decode(raw), rel, errs)
    return {"counts": counts}, errs, True


def cycle_metrics(root, cfg: dict | None = None, index: ArtifactIndex | None = None) -> dict:
    """Все числа цикла по файлам проекта. Исключений наружу не бросает (R8).

    *root* — корень проекта (`Path` или строка), *cfg* — сырой словарь
    `pipeline.json` (`paths`, `markers`, `step_id_regex`); `None` — умолчания.
    *index* — `ArtifactIndex` (`snapshot._artifact_index`): разбираются только файлы,
    у которых изменились `mtime_ns`/`size`, удалённые уходят из индекса; без индекса —
    полный расчёт с тем же результатом (R18).
    """
    root = Path(root)
    paths, marker, regex = _settings(cfg)
    errors: list[str] = []
    step_re = _step_regex(regex, errors)
    plans_dir = root / paths["plans"]
    reviews_dir = root / paths["reviews"]
    research_dir = root / paths["research"]
    state_dir = root / paths["state"]

    plans: list[dict] = []
    present_plans: set[Path] = set()
    for name, path, st in _scan_dir(plans_dir, "*.md"):
        match = PLAN_FILE_RE.match(name)
        if not match:
            continue
        present_plans.add(path)
        parsed, errs = _indexed_load(
            index, path, st, "plan",
            lambda p=path: _parse_plan_file(p, marker, step_re))
        errors.extend(errs)
        if parsed is None or not parsed["journal"]:
            continue
        plans.append({"plan": str(int(match.group(1))), "file": path,
                      "text": parsed["text"], "parsed": parsed})
    if index is not None:
        index.sync("plan", present_plans)
    plans.sort(key=lambda item: int(item["plan"]))

    records = _history(state_dir, errors, index)
    rounds = _rounds(records)
    step_rounds = _step_rounds(records)
    round_report = step_rounds_report(records)
    registries = _prompt_registries(reviews_dir, errors, index)
    artifacts: dict[Path, tuple[dict | None, list[str]]] = {}
    by_plan: list[dict] = []
    plans_with_research = 0
    research_gap: list[str] = []
    edits_plans = 0
    edits_total = 0
    ready_total = 0
    unknown_total = 0
    for plan in plans:
        plan_id = plan["plan"]
        parsed_plan = plan["parsed"]
        research = parsed_plan["research"]
        artifact = research_dir / f"{plan_id}-prior-art.md"
        if artifact not in artifacts:
            artifacts[artifact] = _indexed_file(
                index, artifact, "artifact",
                lambda p=artifact: _parse_artifact(p, _rel(root, p)))
        artifact_entry, artifact_errs = artifacts[artifact]
        errors.extend(artifact_errs)
        has_artifact = artifact_entry is not None
        if research and has_artifact:
            plans_with_research += 1
        elif research:
            research_gap.append(plan_id)
        counts = {"candidates": 0, "own": 0, "with_solution": 0, "unknown": 0}
        if has_artifact:
            counts = artifact_entry["counts"]
            ready_total += counts["with_solution"]
            unknown_total += counts["unknown"]
        edits = parsed_plan["edits"] if has_artifact else None
        if edits is not None:
            edits_total += edits
            edits_plans += 1
        # Круги и находки плана — сумма по его парам «план + шаг» (R10, R11).
        plan_pairs = [item for key, item in step_rounds.items() if key[0] == plan_id]
        plan_closed = sum(item["closed"] for key, item in registries.items()
                          if key[0] == plan_id)
        by_plan.append({
            "plan": plan_id,
            "research": research,
            "artifact": _rel(root, artifact) if has_artifact else "",
            "candidates": counts["candidates"],
            "own": counts["own"],
            "edits": edits,
            "review": _review_state_indexed(index, parsed_plan,
                                            reviews_dir / f"plan-{plan_id}.md"),
            "rounds": rounds.get(plan_id, 0),
            "fix_rounds": sum(item["fix"] for item in plan_pairs),
            "stale_rebuilds": sum(item["stale"] for item in plan_pairs),
            "findings_closed": plan_closed,
        })

    states = [item["review"] for item in by_plan]
    fix_rounds = sum(item["fix"] for item in step_rounds.values())
    prompt_fix_rounds = sum(item["promptfix"] for item in step_rounds.values())
    stale_rebuilds = sum(item["stale"] for item in step_rounds.values())
    rounds_total = fix_rounds + prompt_fix_rounds
    steps_with_rounds = sum(1 for item in step_rounds.values()
                            if item["fix"] or item["promptfix"])
    findings_total = sum(item["rows"] for item in registries.values())
    findings_closed = sum(item["closed"] for item in registries.values())
    # «Ноль закрытых за круг» — по паре «план + шаг» (D9): снимков находок на каждый
    # круг история не хранит, поэтому круг без результата виден только на шаге целиком.
    zero_base = [key for key, item in step_rounds.items()
                 if (item["fix"] or item["promptfix"]) and key in registries]
    zero_steps = sum(1 for key in zero_base if registries[key]["closed"] == 0)
    # «С первой попытки» (R12): шаг закрыт (`close_step`) и ни одного круга любой серии у его
    # пары не было. База — все закрытые шаги, а не только с реестром: делить надо на то, что
    # измерено закрытием, иначе доля считалась бы по выжившим.
    closed_pairs = {(str(row.get("plan")), str(row.get("step") or "")) for row in records
                    if str(row.get("action") or "") == CLOSE_STEP_ACTION
                    and str(row.get("step") or "")}
    with_rounds = {(str(item["plan"]), str(item["step"])) for item in round_report["steps"]}
    first_try_steps = sum(1 for pair in closed_pairs if pair not in with_rounds)
    # Метрики автономии (план 9, S6, R13–R17): шесть чисел рядом с числами цикла.
    autonomy = _autonomy_metrics(root, state_dir, plans, records, step_rounds,
                                 step_re, errors, index)
    return {
        "plans_total": len(by_plan),
        "plans_with_research": plans_with_research,
        "research_gap": research_gap,
        "candidates_total": sum(item["candidates"] for item in by_plan),
        "candidates_with_solution": ready_total,
        "candidates_own": sum(item["own"] for item in by_plan),
        "candidates_unknown": unknown_total,
        "edits_total": edits_total,
        "edits_plans": edits_plans,
        "edits_per_plan": round(edits_total / edits_plans, 1) if edits_plans else None,
        "fix_rounds": fix_rounds,
        "prompt_fix_rounds": prompt_fix_rounds,
        "stale_rebuilds": stale_rebuilds,
        "steps_with_rounds": steps_with_rounds,
        "rounds_per_step": (round(rounds_total / steps_with_rounds, 1)
                            if steps_with_rounds else None),
        "findings_total": findings_total,
        "findings_closed": findings_closed,
        "closed_per_round": round(findings_closed / rounds_total, 1) if rounds_total else None,
        "zero_close_steps": zero_steps,
        "zero_close_base": len(zero_base),
        "zero_close_share": round(zero_steps / len(zero_base), 1) if zero_base else None,
        # R12, шаг 13-S5: причина круга, медиана круга в минутах, висящие круги и «с первой
        # попытки». Причина пустого отчёта — нули по всем классам, а не пропуск ключей.
        "round_causes": round_report["causes"],
        "round_minutes_median": round_report["median_min"],
        "rounds_open": round_report["open"],
        "rounds_by_step": round_report["steps"],
        "first_try_steps": first_try_steps,
        "first_try_base": len(closed_pairs),
        "first_try_share": (round(first_try_steps / len(closed_pairs), 1)
                            if closed_pairs else None),
        "plan_reviews": states.count("fresh"),
        "plan_reviews_stale": states.count("stale"),
        "plan_reviews_unbound": states.count("unbound"),
        "plan_reviews_unreferenced": states.count("unreferenced"),
        "plan_reviews_pending": states.count("pending"),
        "plan_reviews_skipped": states.count("skipped"),
        "plan_reviews_first": sum(1 for item in by_plan
                                  if item["review"] == "fresh" and item["rounds"] == 1),
        **autonomy,
        "by_plan": by_plan,
        "errors": errors,
    }


def _declared_by_step(text: str, step_re: re.Pattern) -> dict[str, list[str]]:
    """Объявленные файлы шага из пункта «Файл:» его раздела (R15).

    Раздел шага — от заголовка с id шага до следующего заголовка того же уровня и выше;
    внутри пункт «Файл:» может занимать несколько строк, поэтому продолжения (строки с
    отступом и обратными кавычками) склеиваются с ним. Ключ — id шага в верхнем регистре.
    """
    lines = text.splitlines()
    heads = _headings(lines)
    declared: dict[str, list[str]] = {}
    for pos, (line_no, level, title) in enumerate(heads):
        match = step_re.search(title)
        if match is None:
            continue
        end = _section_end(heads, pos, len(lines))
        section = lines[line_no:end]
        step_id = match.group("id").upper()
        files: list[str] = []
        for index, row in enumerate(section):
            body = row.strip()
            if not (body.startswith("- Файл:") or body.startswith("* Файл:")
                    or body.startswith("Файл:")):
                continue
            chunk = [body]
            for later in section[index + 1:]:
                if later.startswith((" ", "\t")) and "`" in later:
                    chunk.append(later)
                else:
                    break
            files += re.findall(r"`([^`]+)`", " ".join(chunk))
        if files and level > 2:
            declared[step_id] = files
    return declared


def _parse_proof(path: Path):
    """Разбор доказательства прогонов (R13): пара «план + шаг» и красный первый прогон."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "доказательство прогонов")
    if raw is None:
        return None, errs, False
    try:
        data = json.loads(_decode(raw))
    except ValueError:
        errs.append(f"доказательство {path.name}: битый JSON")
        return None, errs, True
    if not isinstance(data, dict):
        errs.append(f"доказательство {path.name}: не объект")
        return None, errs, True
    pair = (str(data.get("plan")), str(data.get("step") or ""))
    if not pair[1]:
        return {"pair": None, "red": False}, errs, True
    rows = data.get("runs")
    red = any(isinstance(row, dict) and str(row.get("outcome") or "") in FAILED_OUTCOMES
              for row in rows or [])
    return {"pair": pair, "red": red}, errs, True


def _autonomy_runs(runs_dir: Path, errors: list[str], index=None) -> tuple[int, int]:
    """Красные первые прогоны и их база по файлам доказательств (R13).

    Пара «план + шаг» даёт одно первое доказательство — файл с наименьшим `mtime`;
    красным он считается, если хоть один прогон этого файла кончился `red` или `timeout`.
    Файл без пары в записях истории всё равно участвует: доказательство измеряет прогон.
    """
    first: dict[tuple[str, str], tuple[int, bool]] = {}
    present: set[Path] = set()
    for path_name, path, st in _scan_dir(runs_dir, "plan-*-*.json"):
        present.add(path)
        parsed, errs = _indexed_load(index, path, st, "proof",
                                     lambda p=path: _parse_proof(p))
        errors.extend(errs)
        if parsed is None or parsed["pair"] is None:
            continue
        stamp = st.st_mtime_ns if st is not None else 0
        pair = parsed["pair"]
        known = first.get(pair)
        if known is None or stamp < known[0]:
            first[pair] = (stamp, parsed["red"])
    if index is not None:
        index.sync("proof", present)
    red = sum(1 for _stamp, is_red in first.values() if is_red)
    return red, len(first)


def _autonomy_git(root: Path, shas: list[str], errors: list[str]) -> dict[str, list[str]] | None:
    """Файлы коммитов закрытия одним вызовом git (R17); сбой — `None` и строка в `errors`.

    `git show --name-only --pretty=format:__C__%H` печатает маркер с полным sha и следом
    имена файлов — разбор по маркеру не зависит от порядка вывода и от разделителей.
    """
    if not shas:
        return None
    argv = ["git", "-C", str(root), "show", "--name-only",
            "--pretty=format:__C__%H", *shas]
    try:
        done = subprocess.run(argv, capture_output=True, text=True, timeout=30,
                              encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError) as exc:
        errors.append(f"git show: {exc}")
        return None
    if done.returncode != 0:
        reason = (done.stderr or "").strip().splitlines()
        errors.append(f"git show: {reason[0][:200] if reason else done.returncode}")
        return None
    files: dict[str, list[str]] = {}
    current: str | None = None
    for line in done.stdout.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("__C__"):
            current = line[len("__C__"):].strip()
            files.setdefault(current, [])
        elif current is not None:
            files[current].append(line.replace("\\", "/"))
    return files


def _commit_files(files: dict[str, list[str]], sha: str) -> list[str] | None:
    """Файлы коммита закрытия по sha из истории (R17).

    История тиков хранит сокращённый sha (`gate.remember_action`), а `git show` печатает
    полный `%H`: пара ищется по точному совпадению, затем по однозначному префиксу.
    """
    if not sha:
        return None
    exact = files.get(sha)
    if exact is not None:
        return exact
    matches = [full for full in files if full.startswith(sha)]
    return files[matches[0]] if len(matches) == 1 else None


def _f01_allowed(name: str, declared: set[str]) -> bool:
    """Файл разрешён правилом F01: объявлен шагом, служебный или из белого списка (R15)."""
    if name in declared or name in F01_ALLOWED_FILES:
        return True
    return any(name.startswith(prefix) for prefix in F01_ALLOWED_PREFIXES)


def _parse_package(path: Path):
    """Разбор файла пакета шага (R16): режим сборки из строки чисел шапки."""
    errs: list[str] = []
    raw = _read_bytes(path, errs, "пакет шага")
    if raw is None:
        return None, errs, False
    match = DIGEST_COUNTS_RE.search(_decode(raw))
    if match is None:
        errs.append(f"пакет {path.name}: без строки чисел")
        return None, errs, True
    return {"full": match.group(2).strip() == "целиком"}, errs, True


def _packages_counts(state_dir: Path, errors: list[str], index=None) -> tuple[int | None, int | None]:
    """Файлы пакетов шагов (R16): (всего с числами, из них целиком) или `None` без файлов."""
    package_files = _scan_dir(state_dir, "package-plan-*.md")
    package_steps: int | None = None
    package_full: int | None = None
    present: set[Path] = set()
    if package_files:
        package_steps = 0
        package_full = 0
        for _name, path, st in package_files:
            present.add(path)
            parsed, errs = _indexed_load(index, path, st, "package",
                                         lambda p=path: _parse_package(p))
            errors.extend(errs)
            if parsed is None:
                continue
            package_steps += 1
            if parsed["full"]:
                package_full += 1
        if not package_steps:
            package_steps = None
            package_full = None
    if index is not None:
        index.sync("package", present)
    return package_steps, package_full


def _autonomy_metrics(root: Path, state_dir: Path, plans: list[dict],
                      records: list[dict], step_rounds: dict[tuple[str, str], dict],
                      step_re: re.Pattern, errors: list[str], index=None) -> dict:
    """Шесть чисел автономии (R13–R17); нет данных — `None`, а не ноль (D4)."""
    closed: dict[tuple[str, str], dict] = {}
    first_ts: dict[tuple[str, str], float] = {}
    for record in records:
        if not isinstance(record, dict):
            continue
        step = str(record.get("step") or "")
        if not step:
            continue
        pair = (str(record.get("plan")), step)
        ts = _ts_value(record.get("ts"))
        if ts is not None and (pair not in first_ts or ts < first_ts[pair]):
            first_ts[pair] = ts
        if str(record.get("action") or "") == CLOSE_STEP_ACTION:
            closed[pair] = {"ts": ts, "commit": str(record.get("commit") or "").strip()}

    closed_steps = len(closed)
    without_fix = sum(1 for pair in closed
                      if not int((step_rounds.get(pair) or {}).get("fix") or 0))
    # Числитель второго числа — вся история, а не только закрытые пары (таблица §2):
    # круг по незакрытому шагу тоже стоил хода, и выкидывать его значило бы занижать долю.
    rounds = sum(1 for record in records
                 if isinstance(record, dict) and _round_info(record) is not None)
    per_step = round(rounds / closed_steps, 1) if closed_steps else None

    seconds = [closed[pair]["ts"] - first_ts[pair] for pair in closed
               if closed[pair]["ts"] is not None and pair in first_ts]
    step_median = _median_min(seconds)

    red_steps, first_base = _autonomy_runs(state_dir / RUNS_DIR_NAME, errors, index)

    # Пятое число (R15, R17): объявленные файлы по планам, файлы коммитов — одним git.
    shas = sorted({item["commit"] for item in closed.values() if item["commit"]})
    declared: dict[str, dict[str, list[str]]] = {}
    for plan in plans:
        declared[str(plan["plan"])] = _declared_by_step(plan["text"], step_re)
    git_files = _autonomy_git(root, shas, errors) if shas else None
    edits_outside: int | None = None
    edits_measured: int | None = None
    if git_files is not None:
        edits_outside = 0
        edits_measured = 0
        for (plan_id, step), item in closed.items():
            files = _commit_files(git_files, item["commit"])
            if not files:
                continue
            allowed = set(declared.get(plan_id, {}).get(step.upper(), []))
            edits_measured += 1
            if any(not _f01_allowed(name, allowed) for name in files):
                edits_outside += 1

    # Шестое число (R16): файлы пакета шага и режим сборки в их шапке чисел.
    package_steps, package_full = _packages_counts(state_dir, errors, index)

    return {
        "closed_steps": closed_steps,
        "closed_without_fix": without_fix,
        "rounds_per_closed_step": per_step,
        "first_run_red_steps": red_steps,
        "first_run_steps": first_base,
        "step_minutes_median": step_median,
        "step_minutes_measured": len(seconds),
        "edits_outside_declared": edits_outside,
        "edits_measured": edits_measured,
        "package_full_steps": package_full,
        "package_steps": package_steps,
    }


def _num_ru(value) -> str:
    """Число метрики строкой с запятой вместо точки и одним знаком после неё."""
    if value is None:
        return "—"
    return f"{float(value):.1f}".replace(".", ",")


def _pair(value, base) -> str:
    """Значение «N из M»; нет данных или пустая база — прочерк (D4)."""
    if value is None or not base:
        return "—"
    return f"{int(value)} из {int(base)}"


def autonomy_base_text() -> str:
    """Строка базы метрик автономии (D3): дата замера, доля и оговорка «точка отсчёта»."""
    return (f"база {AUTONOMY_BASE_DATE} — {AUTONOMY_BASE_STEPS} из {AUTONOMY_BASE_TOTAL} "
            f"шагов с командой-проверкой в «Готово» "
            f"({str(AUTONOMY_BASE_SHARE).replace('.', ',')} %); цель — рост, а не эта доля")


def autonomy_tiles(metrics: dict) -> list[dict]:
    """Шесть плиток блока «Автономия»; значения — готовые строки, как у `cycle_tiles`."""
    median = metrics.get("step_minutes_median")
    median_text = "—" if median is None else f"{int(median)} мин"
    base = autonomy_base_text()
    return [
        {"label": "Без карточек правок",
         "value": _pair(metrics.get("closed_without_fix"), metrics.get("closed_steps")),
         "hint": "закрытых шагов, у которых не было ни одной карточки правки кода "
                 "(create_fix); переписывания постановки сюда не входят"},
        {"label": "Кругов на шаг",
         "value": _num_ru(metrics.get("rounds_per_closed_step")),
         "hint": "правки кода и переписывания постановки на закрытый шаг; пересборка "
                 "протухшей постановки не считается"},
        {"label": "Красный первый прогон",
         "value": _pair(metrics.get("first_run_red_steps"), metrics.get("first_run_steps")),
         "hint": "первый по времени файл доказательства пары содержал red или timeout; "
                 "поздний зелёный прогон первый не исправляет, skipped красным не считается"},
        {"label": "Медиана времени шага",
         "value": median_text,
         "hint": "от первой записи пары «план + шаг» до close_step, как считает "
                 "gate._plan_metrics"},
        {"label": "Правки вне объявленных",
         "value": _pair(metrics.get("edits_outside_declared"), metrics.get("edits_measured")),
         "hint": "у коммита закрытия есть файл вне пункта «Файл:» шага и вне белого списка "
                 "F01 (docs/, tests/, CHANGELOG.md, step_pipeline/plugin.yaml)"},
        {"label": "Пакет целиком",
         "value": _pair(metrics.get("package_full_steps"), metrics.get("package_steps")),
         "hint": "файлы пакета шага с «режим: целиком»; " + base},
    ]


def render_autonomy(metrics: dict) -> str:
    """Одна строка «Автономия: …» с шестью числами и базой (D3, D5)."""
    tiles = autonomy_tiles(metrics)
    values = [tile["value"] for tile in tiles]
    return ("Автономия: без правок " + values[0] + " шагов, кругов на шаг " + values[1]
            + ", красных первых прогонов " + values[2] + ", медиана шага " + values[3]
            + ", правок вне объявленных " + values[4] + ", пакет целиком " + values[5]
            + f"; база {AUTONOMY_BASE_DATE} — {AUTONOMY_BASE_STEPS} из {AUTONOMY_BASE_TOTAL} "
              "шагов с командой-проверкой в «Готово», "
            + str(AUTONOMY_BASE_SHARE).replace(".", ",") + " %")


def _num(value) -> str:
    """Число метрики строкой без хвоста `.0` у целых."""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def _round_cause_hint(metrics: dict) -> str:
    """Хвост подсказки: круги по классу, медиана круга, «с первой попытки» (R12, 13-S5).

    Один и тот же текст идёт в подсказку пятой плитки и в строку «Цикл: …»: два разных
    пересказа одних чисел — это два места, где они разойдутся.
    """
    causes = metrics.get("round_causes") or {}
    median = metrics.get("round_minutes_median")
    median_text = "—" if median is None else _num(median)
    return (f"круги по классу: блокирующих {int(causes.get('блокирующая') or 0)}, "
            f"значимых {int(causes.get('значимая') or 0)}, "
            f"стилистических {int(causes.get('стилистическая') or 0)}, "
            f"постановка {int(causes.get('постановка') or 0)}, "
            f"неизвестно {int(causes.get('неизвестно') or 0)}; "
            f"медиана круга {median_text} мин; с первой попытки "
            f"{int(metrics.get('first_try_steps') or 0)} из {int(metrics.get('first_try_base') or 0)}")


def cycle_tiles(metrics: dict) -> list[dict]:
    """Пять плиток панели по числам цикла; значения — уже готовые строки."""
    total = int(metrics.get("plans_total") or 0)
    with_research = int(metrics.get("plans_with_research") or 0)
    gap = [str(item) for item in metrics.get("research_gap") or []]

    researched = [str(item.get("plan")) for item in metrics.get("by_plan") or []
                  if item.get("research") and item.get("artifact")]
    hint1 = ", ".join(researched) or "ни одного"
    if gap:
        hint1 += "; без артефакта: " + ", ".join(gap)

    candidates = int(metrics.get("candidates_total") or 0)
    own = int(metrics.get("candidates_own") or 0)
    ready = int(metrics.get("candidates_with_solution") or 0)
    unknown = int(metrics.get("candidates_unknown") or 0)

    per_plan = metrics.get("edits_per_plan")
    edits_total = int(metrics.get("edits_total") or 0)
    edits_plans = int(metrics.get("edits_plans") or 0)

    first = int(metrics.get("plan_reviews_first") or 0)
    stale = int(metrics.get("plan_reviews_stale") or 0)
    unbound = int(metrics.get("plan_reviews_unbound") or 0)
    unreferenced = int(metrics.get("plan_reviews_unreferenced") or 0)
    pending = int(metrics.get("plan_reviews_pending") or 0)
    skipped = int(metrics.get("plan_reviews_skipped") or 0)
    fresh = int(metrics.get("plan_reviews") or 0)

    # Круги правок шагов (12-S3): значение — кругов на шаг (обе серии, R10); у проекта
    # без кругов считать не на что — «—», как и у проекта без планов.
    per_step = metrics.get("rounds_per_step")
    rounds_value = "—" if per_step is None else _num(per_step)
    fix_rounds = int(metrics.get("fix_rounds") or 0)
    rebuilds = int(metrics.get("stale_rebuilds") or 0)
    closed = int(metrics.get("findings_closed") or 0)
    per_round = metrics.get("closed_per_round")
    per_round_text = "—" if per_round is None else _num(per_round)
    zero_steps = int(metrics.get("zero_close_steps") or 0)
    zero_base = int(metrics.get("zero_close_base") or 0)

    return [
        {"label": "планов с разведкой",
         "value": f"{with_research} из {total}",
         "hint": hint1},
        {"label": "вердиктов без готового решения",
         "value": f"{own} из {candidates}" if candidates else "—",
         "hint": f"готовых {ready}, своих {own}, нераспознанных {unknown}"},
        {"label": "правок по разведке на план",
         "value": "—" if per_plan is None else _num(per_plan),
         "hint": (f"{edits_total} правок в {edits_plans} планах" if edits_plans
                  else "отметок нет")},
        {"label": "ревью плана с первого раза",
         "value": f"{first} из {total}",
         "hint": (f"свежих вердиктов {fresh}, непригодных {stale + unbound + unreferenced} "
                  f"(не привязано к версии {stale + unbound}, без ссылки на конституцию "
                  f"{unreferenced}), ждут {pending}, без ревью {skipped}")},
        {"label": "кругов правок на шаг",
         "value": rounds_value,
         "hint": (f"правок {fix_rounds}, пересборок {rebuilds}; закрыто находок {closed} "
                  f"(по {per_round_text} за круг); ноль закрытых за круг у "
                  f"{zero_steps} из {zero_base} шагов; " + _round_cause_hint(metrics))},
    ]


def render_cycle(metrics: dict) -> str:
    """Одна строка «Цикл: …» для `hermes pipeline status`."""
    total = int(metrics.get("plans_total") or 0)
    candidates = int(metrics.get("candidates_total") or 0)
    ready = int(metrics.get("candidates_with_solution") or 0)
    without = int(metrics.get("candidates_own") or 0) + int(
        metrics.get("candidates_unknown") or 0)
    per_plan = metrics.get("edits_per_plan")
    edits = "—" if per_plan is None else _num(per_plan)
    per_step = metrics.get("rounds_per_step")
    rounds = "—" if per_step is None else _num(per_step)
    line = (f"Цикл: планов {total}, с разведкой {int(metrics.get('plans_with_research') or 0)}, "
            f"кандидатов {candidates} (готовых {ready}, без готового {without}), "
            f"правок по разведке {edits}, "
            f"ревью плана {int(metrics.get('plan_reviews') or 0)} из {total} "
            f"(с первого раза {int(metrics.get('plan_reviews_first') or 0)}), "
            f"кругов на шаг {rounds} (правок {int(metrics.get('fix_rounds') or 0)}, "
            f"пересборок {int(metrics.get('stale_rebuilds') or 0)}, "
            f"закрыто находок {int(metrics.get('findings_closed') or 0)}); "
            f"{_round_cause_hint(metrics)}")
    # Строка автономии второй строкой (план 9, S6, D5): её готовит снимок
    # (`snapshot.snapshot` → `cycle["autonomy_line"]`), а печатает статус ровно здесь.
    # Без готовой строки ответ остаётся одной строкой — формат первой строки держит
    # `tests/test_stats.py`, и вторая строка не должна появляться у голых метрик.
    extra = metrics.get("autonomy_line")
    if isinstance(extra, str) and extra:
        return line + "\n" + extra
    return line


if __name__ == "__main__":  # ручная проба владельца: `python -m step_pipeline.stats [путь]`
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if reconf is None:
            continue
        try:
            reconf(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    cycle = cycle_metrics(target)
    print(render_cycle(cycle))
    print(render_autonomy(cycle))
    raise SystemExit(0)
