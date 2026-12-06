# -*- coding: utf-8 -*-
"""`adopt`: baseline существующего репозитория и карточка режиму «бриф → план».

Шаг 21-S5. Модуль смотрит на чужой репозиторий глазами новичка: какой стек,
какие команды в нём настоящие (из манифестов, а не из README), что с тестами,
git, линтером и CI. Единственное, что adopt пишет в целевой репозиторий, —
`docs/reports/baseline.md`: пробы идут с `-p no:cacheprovider` и
`PYTHONDONTWRITEBYTECODE=1`, поэтому кэшей (`__pycache__`, `.pytest_cache`) в
чужом дереве не остаётся.

Отчёт становится брифом для карточки автора плана (`architect.order`): тело
карточки пишется во временный каталог ВНЕ проекта, иначе в чужом репозитории
появился бы `.pipeline/` (решение Д2 постановки).
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from . import architect
from . import project as proj

#: Путь отчёта относительно корня целевого репозитория.
BASELINE_REL = "docs/reports/baseline.md"
#: Манифесты в порядке приоритета: при нескольких стеках в отчёт идёт первый.
MANIFESTS = (("python", "pyproject.toml"), ("node", "package.json"),
             ("go", "go.mod"), ("rust", "Cargo.toml"))
#: Умолчание таймаута одной пробы, секунды.
DEFAULT_TIMEOUT = 60
#: Шаблоны файлов с тестами: по ним считается раздел «Тесты».
TEST_PATTERNS = ("test_*.py", "*_test.py", "*.test.js", "*.spec.js", "*_test.go")
#: Человеческие названия статусов проб.
STATUS_TEXT = {"ok": "ok", "failed": "ошибка", "timeout": "по таймауту",
               "missing": "не проверено"}
#: Названия стеков для отчёта.
STACK_TITLES = {"python": "Python", "node": "Node.js", "go": "Go", "rust": "Rust"}


def _date(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


# --------------------------------------------------------------------------
# 4.1 Распознавание стека
# --------------------------------------------------------------------------

def detect_stack(root: str | os.PathLike) -> dict:
    """Стек по манифестам: `{name, manifest, ok}`; приоритет — python, node, go, rust."""
    base = Path(root)
    for name, manifest in MANIFESTS:
        if (base / manifest).is_file():
            return {"name": name, "manifest": manifest, "ok": True}
    return {"name": "", "manifest": "", "ok": False}


# --------------------------------------------------------------------------
# 4.2 Команды — из манифестов, а не из README
# --------------------------------------------------------------------------

def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError:
        return ""


def _project_scripts(text: str) -> list[tuple[str, str]]:
    """Записи `[project.scripts]` как пары (имя, модуль)."""
    rows: list[tuple[str, str]] = []
    inside = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            inside = stripped == "[project.scripts]"
            continue
        if not inside or not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        target = value.strip().strip("\"'")
        module = target.split(":", 1)[0].strip()
        if key.strip() and module:
            rows.append((key.strip().strip("\"'"), module))
    return rows


def _package_dirs(root: Path) -> list[Path]:
    """Каталоги пакетов верхнего уровня: `__init__.py` плюс `__main__.py`."""
    found: list[Path] = []
    try:
        entries = sorted(root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.is_dir() or entry.name.startswith((".", "_")):
            continue
        if entry.name in ("tests", "test", "docs", "venv", "node_modules"):
            continue
        if (entry / "__init__.py").is_file() and (entry / "__main__.py").is_file():
            found.append(entry)
    return found


def _python_commands(root: Path) -> list[dict]:
    """Команды python-проекта: тест, запуск, линтер, установка."""
    manifest = root / "pyproject.toml"
    text = _read_text(manifest)
    commands: list[dict] = []
    if "[tool.pytest.ini_options]" in text:
        commands.append({"kind": "test", "argv": ["python", "-m", "pytest"],
                         "source": "pyproject.toml: [tool.pytest.ini_options]",
                         "safe": False})
    elif (root / "tests").is_dir():
        commands.append({"kind": "test", "argv": ["python", "-m", "pytest"],
                         "source": "каталог tests/", "safe": False})
    packages = _package_dirs(root)
    if packages:
        package = packages[0].name
        commands.append({"kind": "run", "argv": ["python", "-m", package],
                         "source": f"{package}/__main__.py", "safe": False})
    else:
        scripts = _project_scripts(text)
        if scripts:
            module = scripts[0][1]
            commands.append({"kind": "run", "argv": ["python", "-m", module],
                             "source": "pyproject.toml: [project.scripts]",
                             "safe": False})
    if "ruff" in text.lower():
        commands.append({"kind": "lint", "argv": ["ruff", "check", "."],
                         "source": "pyproject.toml: зависимости (ruff)",
                         "safe": False})
    commands.append({"kind": "install", "argv": ["python", "-m", "pip", "install", "-e", "."],
                     "source": "pyproject.toml", "safe": False})
    return commands


def _node_commands(root: Path) -> list[dict]:
    """Команды node-проекта по ключам `scripts` в `package.json`."""
    try:
        data = json.loads(_read_text(root / "package.json") or "{}")
    except ValueError:
        data = {}
    scripts = data.get("scripts") if isinstance(data, dict) else None
    scripts = scripts if isinstance(scripts, dict) else {}
    commands: list[dict] = []
    for key, argv in (("test", ["npm", "test"]), ("start", ["npm", "start"]),
                      ("lint", ["npm", "run", "lint"])):
        if key in scripts:
            commands.append({"kind": "run" if key == "start" else key, "argv": argv,
                             "source": f"package.json: scripts.{key}", "safe": False})
    if (root / "package-lock.json").is_file():
        commands.append({"kind": "install", "argv": ["npm", "ci"],
                         "source": "package-lock.json", "safe": False})
    else:
        commands.append({"kind": "install", "argv": ["npm", "install"],
                         "source": "package.json", "safe": False})
    return commands


def collect_commands(root: str | os.PathLike, stack: dict | None = None) -> list[dict]:
    """Рабочие команды из манифестов: `{kind, argv, source, safe}`.

    `kind` здесь — `test`, `run`, `lint` или `install`; пробы версий рождает
    `probe_commands`, у них своя природа и свой `source`.
    """
    base = Path(root)
    name = (stack or detect_stack(base)).get("name") or ""
    if name == "python":
        return _python_commands(base)
    if name == "node":
        return _node_commands(base)
    if name == "go":
        return [{"kind": "test", "argv": ["go", "test", "./..."], "source": "go.mod",
                 "safe": False},
                {"kind": "lint", "argv": ["go", "vet", "./..."], "source": "go.mod",
                 "safe": False}]
    if name == "rust":
        return [{"kind": "test", "argv": ["cargo", "test"], "source": "Cargo.toml",
                 "safe": False},
                {"kind": "lint", "argv": ["cargo", "clippy"], "source": "Cargo.toml",
                 "safe": False}]
    return []


# --------------------------------------------------------------------------
# 4.3 Безопасный прогон и таймаут
# --------------------------------------------------------------------------

def probe_commands(root: str | os.PathLike, stack: dict | None = None) -> list[dict]:
    """Безопасные пробы: версии по стеку и сбор тестов python.

    Тестовая проба — это argv тестовой команды из `collect_commands`, дополненный
    `--collect-only -q -p no:cacheprovider`; сама `collect_commands` такого
    варианта не отдаёт (он исполняемый, а не рекомендация).
    """
    base = Path(root)
    name = (stack or detect_stack(base)).get("name") or ""
    probes: list[dict] = []
    if name == "python":
        probes.append({"kind": "version", "argv": ["python", "--version"],
                       "source": "интерпретатор", "safe": True})
        for command in collect_commands(base, stack):
            if command["kind"] == "test":
                probes.append({"kind": "test",
                               "argv": list(command["argv"]) + [
                                   "--collect-only", "-q", "-p", "no:cacheprovider"],
                               "source": "argv теста из §4.2", "safe": True})
                break
    elif name == "node":
        probes.append({"kind": "version", "argv": ["node", "--version"],
                       "source": "PATH", "safe": True})
        probes.append({"kind": "version", "argv": ["npm", "ls", "--depth=0"],
                       "source": "package.json", "safe": True})
    elif name == "go":
        probes.append({"kind": "version", "argv": ["go", "version"],
                       "source": "PATH", "safe": True})
    elif name == "rust":
        probes.append({"kind": "version", "argv": ["cargo", "--version"],
                       "source": "PATH", "safe": True})
    return probes


def _text_of(value: object) -> str:
    """Вывод процесса как текст: `TimeoutExpired` приносит и байты."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    return str(value)


def run_command(argv: list[str], cwd: str | os.PathLike,
                timeout: float = DEFAULT_TIMEOUT) -> dict:
    """Запустить внешнюю команду и вернуть `{status, exit, out, err}`.

    Единственное место, где исключение становится статусом: `ok`, `failed`,
    `timeout` (процесс убит `project.py::run`), `missing` (нет файла/интерпретатора).
    Первый токен `python` заменяется на интерпретатор целевого проекта, а окружение
    собирается копией с `PYTHONDONTWRITEBYTECODE=1`: без переменной проба
    `--collect-only` оставила бы в чужом дереве `__pycache__`.
    """
    root = Path(cwd)
    args = list(argv)
    if args and args[0] == "python":
        args[0] = proj.python_exe(root)
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    try:
        result = proj.run(args, cwd=root, timeout=timeout, env=env)
    except subprocess.TimeoutExpired as exc:
        return {"status": "timeout", "exit": None, "out": _text_of(exc.stdout),
                "err": _text_of(exc.stderr)}
    except OSError as exc:
        return {"status": "missing", "exit": None, "out": "", "err": str(exc)}
    status = "ok" if result.returncode == 0 else "failed"
    return {"status": status, "exit": result.returncode,
            "out": _text_of(result.stdout), "err": _text_of(result.stderr)}


# --------------------------------------------------------------------------
# 4.4 Отчёт ровно из шести разделов
# --------------------------------------------------------------------------

def _git_info(root: Path, timeout: float) -> dict:
    """Ветка, последний коммит, число изменённых файлов и remote."""
    empty = {"is_repo": False, "branch": "", "sha": "", "date": "", "subject": "",
             "changed": 0, "remote": False}
    head = run_command(["git", "rev-parse", "--abbrev-ref", "HEAD"], root, timeout)
    if head["status"] != "ok":
        return empty
    info = dict(empty, is_repo=True, branch=(head["out"] or "").strip())
    log = run_command(["git", "log", "-1", "--format=%H%n%cs%n%s"], root, timeout)
    if log["status"] == "ok":
        parts = (log["out"] or "").splitlines()
        if len(parts) >= 3:
            info.update(sha=parts[0].strip(), date=parts[1].strip(),
                        subject=" ".join(parts[2:]).strip())
    status = run_command(["git", "status", "--porcelain", "-uall"], root, timeout)
    if status["status"] == "ok":
        info["changed"] = sum(1 for line in (status["out"] or "").splitlines() if line.strip())
    remote = run_command(["git", "remote"], root, timeout)
    if remote["status"] == "ok":
        info["remote"] = bool((remote["out"] or "").strip())
    return info


def count_test_files(root: str | os.PathLike) -> int:
    """Число файлов, похожих на тесты, по шаблонам `TEST_PATTERNS`."""
    base = Path(root)
    found = 0
    try:
        entries = base.rglob("*")
    except OSError:
        return 0
    for path in entries:
        if not path.is_file():
            continue
        parts = path.parts
        if ".git" in parts or "node_modules" in parts:
            continue
        if any(fnmatch.fnmatch(path.name, pattern) for pattern in TEST_PATTERNS):
            found += 1
    return found


def _count_cases(out: str, status: str) -> int | None:
    """Сколько тестов собрал `pytest --collect-only -q`; None — не проверено."""
    if status in ("missing", "timeout"):
        return None
    lines = [line for line in (out or "").splitlines() if "::" in line]
    return len(lines)


def _gaps(root: Path, commands: list[dict], test_files: int) -> list[str]:
    """Пробелы: CI, линтер, тесты, README, `.gitignore`."""
    gaps: list[str] = []
    workflows = root / ".github" / "workflows"
    has_ci = workflows.is_dir() and any(workflows.glob("*.yml"))
    if not has_ci and not (root / ".gitlab-ci.yml").is_file():
        gaps.append("нет CI")
    if not any(command["kind"] == "lint" for command in commands):
        gaps.append("линтер не настроен")
    if not any(command["kind"] == "test" for command in commands) or test_files == 0:
        gaps.append("нет тестов")
    if not any((root / name).is_file() for name in ("README.md", "README.rst", "README")):
        gaps.append("нет README")
    if not (root / ".gitignore").is_file():
        gaps.append("нет `.gitignore`")
    return gaps


def _risks(stack: dict, commands: list[dict], git: dict, probes: list[dict]) -> list[str]:
    """Риски: грязное дерево, нет манифеста, нет запуска, непроверенные команды."""
    risks: list[str] = []
    if not stack.get("ok"):
        risks.append("манифест не найден — стек не распознан, команды не собраны")
    if git.get("is_repo") and int(git.get("changed") or 0) > 0:
        risks.append(f"грязное дерево: изменённых файлов — {git['changed']}")
    if not any(command["kind"] == "run" for command in commands):
        risks.append("нет команды запуска — как стартовать проект, неизвестно")
    unverified = [probe for probe in probes
                  if (probe.get("result") or {}).get("status") != "ok"]
    if unverified:
        names = ", ".join(" ".join(probe["argv"]) for probe in unverified)
        risks.append(f"непроверенные команды: {names}")
    return risks


def _status_line(result: dict) -> str:
    status = str(result.get("status") or "missing")
    text = STATUS_TEXT.get(status, status)
    if status == "failed" and result.get("exit") is not None:
        text = f"ошибка (код {result.get('exit')})"
    return text


def _first_output(result: dict) -> str:
    """Первая содержательная строка вывода — для раздела «Команды»."""
    for line in (result.get("out") or "").splitlines():
        if line.strip():
            return line.strip()[:120]
    return ""


def render_baseline(root: str | os.PathLike, data: dict) -> str:
    """Отчёт: ровно шесть разделов второго уровня в порядке плана."""
    base = Path(root)
    lines = [f"# Baseline: {base.name}", "", f"Дата: {data.get('date', '')}", ""]
    stack = data.get("stack") or {}
    lines += ["## Стек", ""]
    if stack.get("ok"):
        lines.append(f"- {STACK_TITLES.get(stack.get('name'), stack.get('name'))} "
                     f"(`{stack.get('manifest')}`)")
    else:
        lines.append("- стек не распознан: манифест (pyproject.toml, package.json, "
                     "go.mod, Cargo.toml) не найден")
    lines += ["", "## Команды", ""]
    for command in data.get("commands") or []:
        argv = " ".join(command.get("argv") or [])
        source = command.get("source") or ""
        result = command.get("result")
        if result is not None:
            tail = _status_line(result)
            output = _first_output(result)
            if output and result.get("status") == "ok":
                tail += f" — {output}"
        elif command.get("kind") == "install":
            tail = "не выполнялись (нужен --allow-install)"
        else:
            tail = "рекомендуется, не выполнялось"
        lines.append(f"- `{argv}` — {tail} (источник: {source})")
    for probe in data.get("probes") or []:
        argv = " ".join(probe.get("argv") or [])
        result = probe.get("result") or {}
        tail = _status_line(result)
        output = _first_output(result)
        if output and result.get("status") == "ok":
            tail += f" — {output}"
        lines.append(f"- `{argv}` — {tail} (источник: {probe.get('source')})")
    if not (data.get("commands") or data.get("probes")):
        lines.append("- команд не найдено")
    lines += ["", "## Git", ""]
    git = data.get("git") or {}
    if git.get("is_repo"):
        lines.append(f"- ветка: {git.get('branch') or 'неизвестна'}")
        if git.get("sha"):
            lines.append(f"- последний коммит: {git['sha'][:12]} — {git.get('date', '')} — "
                         f"{git.get('subject', '')}")
        lines.append(f"- изменённых файлов: {int(git.get('changed') or 0)}")
        lines.append(f"- remote: {'есть' if git.get('remote') else 'нет'}")
    else:
        lines.append("- не git-репозиторий")
    lines += ["", "## Тесты", ""]
    tests = data.get("tests") or {}
    lines.append(f"- файлов с тестами: {int(tests.get('files') or 0)}")
    cases = tests.get("cases")
    lines.append(f"- собрано тестов: {cases}" if cases is not None
                 else "- собрано тестов: не проверено")
    lines += ["", "## Риски", ""]
    risks = data.get("risks") or []
    lines += [f"- {risk}" for risk in risks] or ["- явных рисков не найдено"]
    lines += ["", "## Пробелы", ""]
    gaps = data.get("gaps") or []
    lines += [f"- {gap}" for gap in gaps] or ["- пробелов не найдено"]
    return "\n".join(lines).rstrip() + "\n"


def write_report(root: str | os.PathLike, text: str) -> Path:
    """Записать `docs/reports/baseline.md` (каталог создаётся)."""
    path = Path(root) / BASELINE_REL
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def count_sections(text: str) -> int:
    """Число заголовков второго уровня — их должно быть ровно шесть."""
    return sum(1 for line in text.splitlines() if line.startswith("## "))


# --------------------------------------------------------------------------
# 4.5 Заказ карточки с baseline
# --------------------------------------------------------------------------

def adopt(project: str | os.PathLike, allow_install: bool = False,
          timeout: float = DEFAULT_TIMEOUT, now: float | None = None) -> dict:
    """Собрать baseline, записать отчёт и заказать карточку автору плана.

    Возврат — `{ok, report, stack, sections, gaps, tests, card, key, error}`.
    Файлы целевого репозитория не меняются, кроме отчёта; каталог под тело
    карточки создаётся вне проекта (решение Д2).
    """
    root = Path(project).expanduser().resolve()
    date = _date(now)
    stack = detect_stack(root)
    commands = collect_commands(root, stack)
    if allow_install:
        for command in commands:
            if command["kind"] == "install":
                command["result"] = run_command(command["argv"], root, timeout)
                break
    probes = probe_commands(root, stack)
    for probe in probes:
        probe["result"] = run_command(probe["argv"], root, timeout)
    git = _git_info(root, timeout)
    test_files = count_test_files(root)
    cases: int | None = None
    for probe in probes:
        if probe.get("kind") == "test":
            cases = _count_cases((probe.get("result") or {}).get("out") or "",
                                 (probe.get("result") or {}).get("status") or "missing")
            break
    gaps = _gaps(root, commands, test_files)
    risks = _risks(stack, commands, git, probes)
    data = {"date": date, "stack": stack, "commands": commands, "probes": probes,
            "git": git, "tests": {"files": test_files, "cases": cases},
            "gaps": gaps, "risks": risks}
    text = render_baseline(root, data)
    base = {"ok": False, "report": "", "stack": stack["name"],
            "sections": count_sections(text), "gaps": gaps,
            "tests": {"files": test_files, "cases": cases},
            "card": "", "key": "", "error": ""}
    try:
        report = write_report(root, text)
    except OSError as exc:
        return {**base, "error": f"отчёт не записан: {exc}"}
    base["report"] = str(report)

    brief_path = root / architect.BRIEF_REL
    brief_text = _read_text(brief_path)
    body_dir = Path(tempfile.mkdtemp(prefix="adopt-body-"))
    try:
        if brief_text.strip():
            order = architect.order(root, baseline=text, now=now, body_dir=body_dir)
        else:
            order = architect.order(root, brief=text, now=now, body_dir=body_dir)
    finally:
        try:
            body_dir.rmdir()
        except OSError:
            pass
    ok = bool(order.get("ok"))
    return {**base, "ok": ok, "card": str(order.get("card") or ""),
            "key": str(order.get("key") or ""),
            "error": "" if ok else str(order.get("error") or "карточка не заказана")}
