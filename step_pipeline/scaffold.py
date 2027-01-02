# -*- coding: utf-8 -*-
"""Генератор каркаса проекта: пустой каталог -> запускаемый проект (план 21, шаг S2).

Каркас — это шаблон `step_pipeline/templates/scaffold/<стек>/`: набор файлов, в которых
единственный плейсхолдер `{{name}}` заменяется именем проекта. Ни сети, ни внешних
пакетов генератор не требует: только stdlib.

Правила, которые держат гейты шага:
- в непустой каталог каркас не ставится ни с каким ключом (пустота не отменяется);
- после записи каждый созданный `.py` проверяется `py_compile` (кэш байткода пишется
  во временный каталог, поэтому `__pycache__` в созданном проекте не остаётся);
- переводы строк нормализуются в `\\n`, даже если файл шаблона лежит в дереве с CRLF;
- `dry_run` возвращает те же пути, но ничего не пишет и каталога назначения не создаёт.
"""
from __future__ import annotations

import json
import py_compile
import re
import tempfile
from pathlib import Path

try:
    from . import update
except ImportError:  # pragma: no cover - отладка файлом
    import update  # type: ignore

DEFAULT_STACK = "python-web"
#: имя стека -> каталог шаблона внутри `step_pipeline/templates/scaffold`
STACKS: dict[str, str] = {DEFAULT_STACK: "python-web", "seo-affiliate": "seo-affiliate"}

PLACEHOLDER = "{{name}}"
#: маркер каркаса в корне проекта: признак для чек-листа (страж на него не опирается)
MARKER_NAME = ".pipeline-scaffold.json"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates" / "scaffold"
#: ключ контекста каркаса: строчная латиница/цифры/подчёркивание, с буквы
CONTEXT_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*$")


class ScaffoldError(Exception):
    """Отказ генератора: сообщение для человека, без трейсбека."""


def stack_dir(stack: str) -> Path:
    """Каталог шаблона стека; неизвестный стек — `ScaffoldError`."""
    folder = STACKS.get(stack)
    if folder is None:
        raise ScaffoldError(
            f"неизвестный стек {stack!r}: доступны {', '.join(sorted(STACKS))}")
    root = TEMPLATES_DIR / folder
    if not root.is_dir():
        raise ScaffoldError(f"каталог шаблона не найден: {root}")
    return root


SKIP_PARTS = ("__pycache__", ".ruff_cache", ".pytest_cache")


def template_files(stack: str = DEFAULT_STACK) -> list[Path]:
    """Относительные пути всех файлов шаблона, включая dot-файлы и dot-каталоги.

    Кэши инструментов (`__pycache__`, `.ruff_cache`, `.pytest_cache`) и `*.pyc`
    пропускаются: это не часть каркаса, а следы прогонов линтера и тестов.
    """
    root = stack_dir(stack)
    files: list[Path] = []
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if not path.is_file():
            continue
        if relative.suffix == ".pyc" or any(part in SKIP_PARTS for part in relative.parts):
            continue
        files.append(relative)
    return sorted(files, key=lambda item: item.as_posix())


def _normalize(text: str) -> str:
    """Переводы строк -> `\\n` (CRLF в рабочем дереве Windows не должен уехать в проект)."""
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _check_destination(project: Path) -> None:
    """Каталог назначения: нет — создадим, файл — отказ, непустой — отказ с числом записей."""
    if not project.exists():
        return
    if not project.is_dir():
        raise ScaffoldError(f"каталог назначения — файл, а не каталог: {project}")
    try:
        entries = list(project.iterdir())
    except OSError as exc:
        raise ScaffoldError(f"не читается каталог назначения {project}: {exc}") from exc
    if entries:
        raise ScaffoldError(
            f"каталог не пуст: {project} (найдено записей: {len(entries)}); "
            "каркас ставится только в пустой или несуществующий каталог — "
            "ключ --force пустоту не отменяет")


def _compile_written(project: Path, files: list[Path]) -> None:
    """Каждый созданный `.py` компилируется; кэш байткода — во временном каталоге."""
    py_files = [relative for relative in files if relative.suffix == ".py"]
    if not py_files:
        return
    with tempfile.TemporaryDirectory(prefix="scaffold-pycompile-") as tmp:
        cfile = Path(tmp) / "check.pyc"
        for relative in py_files:
            source = project / relative
            try:
                py_compile.compile(str(source), cfile=str(cfile), doraise=True)
            except py_compile.PyCompileError as exc:
                raise ScaffoldError(
                    f"синтаксическая ошибка в созданном файле "
                    f"{relative.as_posix()}: {exc.msg}") from exc


def _marker_text(name: str, stack: str) -> str:
    """Текст маркера каркаса: `name`, `stack`, `version` (версия плагина из `update.local_version`)."""
    payload = {"name": name, "stack": stack, "version": update.local_version()}
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def _render_template(text: str, clean_name: str, context: dict[str, str]) -> str:
    """Подставить имя проекта и ключи контекста; остаток `{{` — отказ."""
    result = text.replace(PLACEHOLDER, clean_name)
    for key, value in context.items():
        if key == "name":
            continue
        result = result.replace("{{" + key + "}}", str(value))
    return result


def scaffold(project: Path | str, name: str, stack: str = DEFAULT_STACK,
             dry_run: bool = False, context: dict[str, str] | None = None) -> list[str]:
    """Записать каркас в `project`; вернуть пути файлов относительно него (posix).

    `context` — дополнительные подстановки `{{ключ}}` (ключ — `^[a-z][a-z0-9_]*$`);
    ключ `name` в контексте игнорируется: имя проекта главнее. После подстановки текст
    каждого файла проверяется на остаток `{{` — до записи первого файла.
    `dry_run` возвращает те же пути, ничего не пишет и каталог не создаёт.
    """
    root = stack_dir(stack)
    project = Path(project).expanduser()
    clean_name = (name or "").strip()
    if not clean_name:
        raise ScaffoldError("пустое имя проекта: передай --name или назови каталог назначения")
    extra = dict(context or {})
    for key in extra:
        if not isinstance(key, str) or not CONTEXT_KEY_RE.fullmatch(key):
            raise ScaffoldError(
                f"недопустимый ключ контекста {key!r}: ожидается ^[a-z][a-z0-9_]*$")
    files = template_files(stack)
    _check_destination(project)
    rendered: list[tuple[Path, str]] = []
    for relative in files:
        text = _render_template(
            _normalize((root / relative).read_text(encoding="utf-8")), clean_name, extra)
        leftover = text.find("{{")
        if leftover != -1:
            end = text.find("}}", leftover)
            fragment = text[leftover:end + 2] if end != -1 else text[leftover:leftover + 40]
            raise ScaffoldError(
                f"в файле {relative.as_posix()} остался плейсхолдер: {fragment}")
        rendered.append((relative, text))
    rendered.append((Path(MARKER_NAME), _marker_text(clean_name, stack)))
    if dry_run:
        return sorted(relative.as_posix() for relative, _ in rendered)

    project.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for relative, text in rendered:
        target = project / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        written.append(relative.as_posix())
    _compile_written(project, files)
    return sorted(written)
