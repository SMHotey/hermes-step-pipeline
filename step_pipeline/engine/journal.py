# -*- coding: utf-8 -*-
"""Журнал плана и git-хелперы шага: строка журнала, хвост объёма, чтение коммита и его файлов.

Что здесь: чтение и запись строки журнала плана (`_journal_rows`, `journal_closed`,
`journal_closed_with_remarks`, `append_journal_row`), хвост объёма шага по коммиту
(`journal_scope_tail`, `_declared_covers`, `commit_files`), git-хелперы коммита и чтения
HEAD (`_git_ignored`, `commit_and_push`, `head_commit`), константы `REMARKS_EVIDENCE` и
`JOURNAL_SCOPE_NAMES`.

Кто зовёт: `gate.py` — импортирует имена наверху (`commit_and_push` до `run_gate`) и в
блоке реэкспорта конца файла, так что старые вызовы и тесты остаются `gate.X`.
`step_card.py` и панель зовут через `gate`.

Чего здесь нет: решений стража (`decide`), карточек, проводки `Paths` и контекста шага.
`_run`, `_text_of`, `_f01_declared` остаются в `gate.py` и берутся у модуля `gate` в момент
вызова (`import gate` внутри функции, проводка по Д1): иначе подмены `gate._run` в тестах
не доедут до перенесённых функций. На уровне модуля `gate` не импортируется.

Файл лежит россыпью в `.pipeline/` проекта, поэтому импорт движка плоский (каталог
добавляется в `sys.path`), как у соседних модулей движка.
"""
from __future__ import annotations

import subprocess
import sys
import time

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только подписи: `from __future__` их не исполняет
    import gate  # noqa: F401 - проводка по Д1 (в функциях импортируется заново)
    from gate import Paths

sys.path.insert(0, str(Path(__file__).resolve().parent))
import registry  # noqa: E402 - реестр планов и разбор строк журнала
import state_io  # noqa: E402 - атомарная запись файла плана

# Признак закрытия «с замечаниями» — в тексте `_evidence` (четвёртая колонка журнала).
# Его же читает решение (`journal_closed_with_remarks`): закрытие с замечаниями при
# REQUEST_CHANGES — штатное состояние, а не расхождение.
REMARKS_EVIDENCE = "принято с замечаниями"

#: Предел имён файлов вне постановки в хвосте объёма журнала (план 22, S3, D3):
#: больше — первые пять и остаток числом.
JOURNAL_SCOPE_NAMES = 5


def _journal_rows(p: Paths) -> list[int]:
    """Индексы строк таблицы журнала: раздел ищет реестр планов, не страж."""
    lines = Path(p.plan_file).read_text(encoding="utf-8", errors="replace").splitlines()
    found = registry.journal_section(lines, p.cfg.journal_marker, p.step_re)
    return list(found[1]) if found else []


def journal_closed(p: Paths, step_id: str) -> bool:
    """Закрыт ли шаг в журнале своего плана (идентификатор — по выражению плана)."""
    path = Path(p.plan_file)
    if not path.is_file():
        return False
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    for i in _journal_rows(p):
        if registry.step_of_row(lines[i], p.step_re) != step_id.upper():
            continue
        if registry.status_of_row(lines[i]).startswith("ЗАКРЫТ"):
            return True
    return False


def journal_closed_with_remarks(p: Paths, step_id: str) -> bool:
    """Шаг закрыт строкой «принято с замечаниями» (13-S1).

    Признак берётся из журнала — того же текста `_evidence`, который видит владелец:
    с 13-S1 «журнал закрыт + отчёт REQUEST_CHANGES» стало штатным состоянием (шаг принят
    с замечаниями), и ветка повторного ревью не имеет права его задевать. Расхождением
    остаётся только закрытие НЕ по замечаниям — например, ручное «закрыт» при отчёте
    «нужны правки».

    Шага в журнале нет, строка не закрыта, колонок меньше четырёх или план не читается —
    `False`: ветка повторного ревью ведёт себя как прежде.
    """
    path = Path(p.plan_file)
    if not path.is_file():
        return False
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return False
    found = registry.journal_section(lines, p.cfg.journal_marker, p.step_re)
    if not found:
        return False
    for i in found[1]:
        if registry.step_of_row(lines[i], p.step_re) != step_id.upper():
            continue
        if not registry.status_of_row(lines[i]).startswith("ЗАКРЫТ"):
            continue
        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
        return len(cells) >= 4 and REMARKS_EVIDENCE in cells[3]
    return False


def append_journal_row(p: Paths, step_id: str, title: str, commit: str, evidence: str) -> bool:
    """Записать строку журнала. False — шаг уже закрыт (идемпотентно).

    Если строка шага уже есть (шаблон плана заводит их со статусом «открыт»), она
    ПЕРЕЗАПИСЫВАЕТСЯ, а не дублируется: два ряда на один шаг ломают чтение журнала.
    """
    path = Path(p.plan_file)
    if not path.is_file():
        raise SystemExit(f"нет файла плана: {path}")
    if journal_closed(p, step_id):
        return False
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    rows = _journal_rows(p)
    if not rows:
        raise SystemExit("в плане нет таблицы журнала — строка не добавлена")
    date = time.strftime("%d.%m.%Y")
    cells = [date, f"{step_id} ({title})", commit or "—", evidence or "ревью APPROVE", "ЗАКРЫТ"]
    row = "| " + " | ".join(c.replace("|", "/").replace("\n", " ") for c in cells) + " |"
    target = None
    for i in rows:
        if registry.step_of_row(lines[i], p.step_re) == step_id.upper():
            target = i
            break
    if target is not None:
        lines[target] = row
    else:
        lines.insert(rows[-1] + 1, row)
    state_io.atomic_write_text(path, "\n".join(lines) + ("\n" if text.endswith("\n") else ""))
    return True


def _git_ignored(p: Paths, rel: str) -> bool:
    """Путь не отслеживается git (`.gitignore`): `git check-ignore -q` вернул 0.

    Нужен коммиту шага: отчёт ревью лежит в `docs/reviews/`, а этот каталог проект держит
    вне репозитория. Раньше `git add` на такой путь возвращал 1, и коммит шага навсегда
    оставался в `pending_commit` — журнальная строка не попадала в git никогда.
    """
    import gate  # проводка по Д1: подмены gate.* доезжают до перенесённой функции
    result = gate._run(["git", "check-ignore", "-q", "--", rel], p.repo)
    return result.returncode == 0


def commit_and_push(p: Paths, files: list[str], message: str) -> tuple[bool, str]:
    """Закоммитить ТОЛЬКО перечисленные файлы; чужие правки в индексе остаются в индексе."""
    import gate  # проводка по Д1: подмены gate.* доезжают до перенесённой функции
    if not p.cfg.git_commit:
        return True, "(коммит выключен в pipeline.json)"
    status = gate._run(["git", "-c", "core.quotepath=off", "status", "--porcelain", "-z"], p.repo)
    entries = [e for e in status.stdout.split("\0") if e.strip()]
    dirty = [e[3:].strip() for e in entries]
    allowed = {f.replace("\\", "/") for f in files}
    strangers = [d for d in dirty if d.replace("\\", "/") not in allowed]
    if strangers:
        print("[commit] в дереве чужие правки — не трогаю: " + ", ".join(strangers[:5]))
    # Игнорируемые файлы (например `docs/reviews/` в `.gitignore`) не ошибка: `git add` на
    # такой путь возвращает 1, и раньше это навсегда вешало коммит шага в `pending_commit`.
    # Отчёт ревью живёт вне репозитория по решению проекта — коммитим только то, что git
    # действительно отслеживает.
    tracked = [f for f in files if not _git_ignored(p, f)]
    if not tracked:
        sha = gate._run(["git", "rev-parse", "--short", "HEAD"], p.repo).stdout.strip()
        return True, f"нечего коммитить: своих отслеживаемых изменений нет (HEAD {sha})"
    files = tracked
    add = gate._run(["git", "add", "--", *files], p.repo)
    if add.returncode != 0:
        return False, f"git add: {add.stderr.strip()[:200]}"
    diff = gate._run(["git", "diff", "--cached", "--name-only", "--", *files], p.repo)
    if diff.returncode != 0:
        return False, f"git diff: {diff.stderr.strip()[:200]}"
    changed = [ln.strip() for ln in diff.stdout.splitlines() if ln.strip()]
    if changed:
        commit = gate._run(["git", "commit", "-m", message, "--", *files], p.repo)
        if commit.returncode != 0:
            return False, f"git commit: {(commit.stderr or commit.stdout).strip()[:200]}"
    # sha читается один раз и уже ПОСЛЕ коммита: в ветке «нечего коммитить» HEAD не меняется,
    # поэтому одно чтение покрывает обе ветки, а detail всегда указывает на коммит шага.
    sha = gate._run(["git", "rev-parse", "--short", "HEAD"], p.repo).stdout.strip()
    detail = sha if changed else f"нечего коммитить: своих изменений нет (HEAD {sha})"
    if p.cfg.git_push:
        upstream = gate._run(["git", "rev-parse", "--abbrev-ref", "--symbolic-full-name",
                         "@{upstream}"], p.repo)
        if upstream.returncode != 0:
            detail += " · пуш пропущен: у ветки нет upstream"
        else:
            push = gate._run(["git", "push"], p.repo, timeout=180)
            if push.returncode != 0:
                return False, f"git push: {(push.stderr or push.stdout).strip()[:200]}"
            detail += " · пуш выполнен"
    return True, detail


def head_commit(p: Paths) -> str:
    """sha текущего HEAD; git недоступен или не репозиторий — пустая строка."""
    import gate  # проводка по Д1: подмены gate.* доезжают до перенесённой функции
    try:
        res = gate._run(["git", "rev-parse", "HEAD"], Path(p.repo), timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return res.stdout.strip().lower() if res.returncode == 0 else ""


def commit_files(p: Paths, sha: str) -> list[str]:
    """Файлы коммита шага: `git show --name-only --pretty=format:`, порядок git, без дублей.

    Пустой sha, сбой git и «не репозиторий» — пустой список, а не исключение: проверка кодов
    печатает «коммита нет» вместо того, чтобы ронять сборку карточки. Тело коммита в список
    не попадает: `--pretty=format:` без значения оставляет только имена файлов.
    """
    import gate  # проводка по Д1: подмены gate.* доезжают до перенесённой функции
    name = str(sha or "").strip()
    if not name:
        return []
    try:
        res = gate._run(["git", "show", "--name-only", "--pretty=format:", name],
                   Path(p.repo), timeout=60)
    except (OSError, subprocess.SubprocessError):
        return []
    if res.returncode != 0:
        return []
    files: list[str] = []
    for line in gate._text_of(res.stdout).splitlines():
        path = line.strip().replace("\\", "/")
        if path and path not in files:
            files.append(path)
    return files


def _declared_covers(path: str, declared: list[str]) -> bool:
    """Путь закрыт объявленным файлом шага: сам файл или вложенный в объявленный каталог.

    Строже правила F01 (`_f01_allowed`): белого списка D7 здесь нет — `docs/`, `tests/`,
    `CHANGELOG.md` и `step_pipeline/plugin.yaml` не закрывают ничего автоматически.
    """
    return any(path == item or path.startswith(item.rstrip("/") + "/") for item in declared)


def journal_scope_tail(p: Paths, step: dict, sha: str) -> str:
    """Хвост объёма для четвёртой колонки журнала: что шаг реально тронул (план 22, S3).

    Три вида при читаемом коммите (`N` — файлов коммита, `k` — вне пункта «Файл:»):

    - `k = 0`: `объём: 7 файлов (вне постановки: 0)`
    - `k` от 1 до `JOURNAL_SCOPE_NAMES`: `объём: 7 файлов (вне постановки: 2: a.py, b.py)`
    - `k` больше предела: первые пять имён и остаток числом — `…, ещё 2`

    `объём: неизвестен` — три случая, и закрытие от них не падает: пустой sha, пустой
    список файлов коммита (нечитаемый коммит, сбой git) и шаг без объявленных файлов.
    Исключений наружу не летит: `commit_files` уже возвращает пустой список вместо падения.
    """
    import gate  # проводка по Д1: подмены gate.* доезжают до перенесённой функции
    declared = gate._f01_declared(step)
    files = commit_files(p, sha)
    if not str(sha or "").strip() or not files or not declared:
        return "объём: неизвестен"
    outside = [path for path in files if not _declared_covers(path, declared)]
    if not outside:
        return f"объём: {len(files)} файлов (вне постановки: 0)"
    shown = outside[:JOURNAL_SCOPE_NAMES]
    rest = len(outside) - len(shown)
    names = ", ".join(shown) + (f", ещё {rest}" if rest else "")
    return f"объём: {len(files)} файлов (вне постановки: {len(outside)}: {names})"
