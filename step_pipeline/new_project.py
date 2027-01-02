# -*- coding: utf-8 -*-
"""`hermes pipeline new`: новый проект одной командой (план 30, S1).

Пять шагов: каркас (`scaffold`/`affiliate`), git init и первый коммит, установка
конвейера (мастер установки в процессе, без смоука), бриф (`--answers`/`--brief`)
и карточка автору плана (`--plan`). `--dry-run` печатает шаги и ничего не пишет.
Отката нет: уже созданное остаётся, код возврата и имя упавшего шага — в stderr.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

try:
    from . import affiliate, architect, scaffold, setup_flow
    from . import brief as brief_mod
except ImportError:  # pragma: no cover - отладка файлом
    import affiliate  # type: ignore
    import architect  # type: ignore
    import brief as brief_mod  # type: ignore
    import scaffold  # type: ignore
    import setup_flow  # type: ignore

STEP_TOTAL = 5
GIT_COMMIT = "каркас {stack}: {name}"
STACK_SEO = affiliate.STACK
STACK_DEFAULT = scaffold.DEFAULT_STACK

AFFILIATE_ONLY_KEYS = ("partner", "url", "email", "owner", "referral_link")
GIT_TIMEOUT = 60


class _GitError(Exception):
    """Сбой шага git: сообщение для человека, без трейсбека."""


def _git_run(project: Path, *argv: str) -> subprocess.CompletedProcess[str]:
    """Одна команда git в каталоге проекта; ненулевой код — `_GitError`."""
    try:
        res = subprocess.run(["git", *argv], cwd=project, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=GIT_TIMEOUT)
    except subprocess.TimeoutExpired as exc:
        raise _GitError(f"git {argv[0]}: таймаут {GIT_TIMEOUT} с") from exc
    except OSError as exc:
        raise _GitError(f"git {argv[0]}: {exc}") from exc
    if res.returncode != 0:
        detail = (res.stderr or res.stdout or "").strip() or f"код {res.returncode}"
        raise _GitError(f"git {argv[0]}: {detail}")
    return res


def _fail(message: str) -> int:
    """Строка отказа в stderr и код 1 (общий вид ошибок шагов)."""
    print(message, file=sys.stderr)
    return 1


def _step_error(step: str, reason: str) -> int:
    return _fail(f"ошибка: шаг {step}: {reason}")


def run_new(project: Path | str, *, stack: str = "", name: str | None = None,
            answers: str = "", brief: str = "", plan: bool = False,
            no_git: bool = False, dry_run: bool = False, yes: bool = False,
            partner: list[str] | None = None, url: str = "", email: str = "",
            owner: str = "", referral_link: list[str] | None = None) -> int:
    """Довести пустой каталог до проекта с конвейером; вернуть код выхода."""
    root = Path(project).expanduser()
    answers = str(answers or "")
    brief_file = str(brief or "")
    partner_values = list(partner or [])
    link_values = list(referral_link or [])
    clean_url = str(url or "")
    clean_email = str(email or "")
    clean_owner = str(owner or "")

    # Проверки до первой записи.
    if answers and brief_file:
        print("ошибка: --answers и --brief — два источника брифа, выбери один",
              file=sys.stderr)
        return 2
    if name is None:
        clean_name = root.resolve().name
    else:
        clean_name = str(name).strip()
        if not clean_name:
            return _fail("ошибка: пустое имя проекта: передай --name или назови каталог "
                         "назначения")
    clean_stack = str(stack or "").strip() or STACK_DEFAULT
    if clean_stack not in scaffold.STACKS:
        try:
            scaffold.stack_dir(clean_stack)
        except scaffold.ScaffoldError as exc:
            return _fail(f"ошибка: {exc}")
        return _fail(f"ошибка: неизвестный стек {clean_stack!r}")
    passed = {"partner": bool(partner_values), "url": bool(clean_url),
              "email": bool(clean_email), "owner": bool(clean_owner),
              "referral_link": bool(link_values)}
    if clean_stack != STACK_SEO:
        extra = ["--" + attr.replace("_", "-") for attr in AFFILIATE_ONLY_KEYS
                 if passed[attr]]
        if extra:
            print(f"ошибка: ключи {', '.join(extra)} относятся к стеку {STACK_SEO}, а стек "
                  f"{clean_stack} их не принимает", file=sys.stderr)
            return 2
    partner_ids: list[str] = []
    links: dict[str, str] = {}
    if clean_stack == STACK_SEO:
        try:
            partner_ids = affiliate.parse_partners(partner_values)
            links = affiliate.parse_referral_links(link_values)
        except affiliate.AffiliateError as exc:
            return _step_error("каркас", str(exc))

    if dry_run:
        return _dry_run(root, clean_name, clean_stack, partner_ids, links,
                        clean_url, clean_email, clean_owner, answers, brief_file,
                        plan, no_git, yes)

    # Шаг 1: каркас.
    try:
        if clean_stack == STACK_SEO:
            paths = affiliate.generate(root, clean_name, partner_ids, clean_url, clean_email,
                                       owner=clean_owner, referral_links=links,
                                       dry_run=False)
        else:
            paths = scaffold.scaffold(root, clean_name, stack=clean_stack, dry_run=False)
    except (scaffold.ScaffoldError, OSError) as exc:
        return _step_error("каркас", str(exc))
    print(f"[1/{STEP_TOTAL}] каркас: {len(paths)} файлов")

    # Шаг 2: git init и первый коммит.
    if no_git:
        print(f"[2/{STEP_TOTAL}] git: пропущен (--no-git)")
    elif shutil.which("git") is None:
        print(f"[2/{STEP_TOTAL}] git: пропущен (git не найден)")
    else:
        try:
            _git_run(root, "init", "-b", "main")
            _git_run(root, "add", "-A")
            _git_run(root, "commit", "-m",
                     GIT_COMMIT.format(stack=clean_stack, name=clean_name))
            sha = _git_run(root, "rev-parse", "--short", "HEAD").stdout.strip()
        except (_GitError, OSError) as exc:
            return _step_error("git", str(exc))
        print(f"[2/{STEP_TOTAL}] git: коммит {sha}")

    # Шаг 3: установка конвейера (тот же мастер, без смоука).
    ns = argparse.Namespace(
        project=str(root), board="", driver="", prompter="", reviewer="", scout="",
        telegram_token="", telegram_chat="", no_telegram=False, no_test=False,
        no_profiles=False, no_cron=False, no_trust=False, no_smoke=True,
        smoke_timeout=0, yes=bool(yes), force=False, upgrade=False)
    try:
        rc = setup_flow.run_setup(ns)
    except (OSError, ValueError) as exc:
        return _step_error("setup", str(exc))
    if rc != 0:
        return _step_error("setup", f"код {rc}")
    print(f"[3/{STEP_TOTAL}] setup: конвейер установлен")

    # Шаг 4: бриф.
    if answers:
        try:
            data = brief_mod.load_answers(answers)
        except brief_mod.BriefError as exc:
            return _step_error("бриф", str(exc))
        errors = brief_mod.validate_brief(data)
        if errors:
            for line in errors:
                print(f"ошибка: шаг бриф: {line}", file=sys.stderr)
            return 1
        try:
            brief_mod.write_brief(root, brief_mod.render_brief(data), force=True)
        except (brief_mod.BriefError, OSError) as exc:
            return _step_error("бриф", str(exc))
        print(f"[4/{STEP_TOTAL}] бриф: записан docs/BRIEF.md")
    elif brief_file:
        source = Path(brief_file).expanduser()
        if not source.is_file():
            return _step_error("бриф", f"файл брифа не найден: {source}")
        try:
            text = source.read_text(encoding="utf-8")
        except OSError as exc:
            return _step_error("бриф", str(exc))
        errors = brief_mod.validate_text(text)
        if errors:
            for line in errors:
                print(f"ошибка: шаг бриф: {line}", file=sys.stderr)
            return 1
        try:
            brief_mod.write_brief(root, text, force=True)
        except (brief_mod.BriefError, OSError) as exc:
            return _step_error("бриф", str(exc))
        print(f"[4/{STEP_TOTAL}] бриф: записан docs/BRIEF.md")
    elif (root / brief_mod.BRIEF_REL).is_file():
        print(f"[4/{STEP_TOTAL}] бриф: оставлен готовый docs/BRIEF.md")
    else:
        print(f"[4/{STEP_TOTAL}] бриф: пропущен (docs/BRIEF.md нет)")

    # Шаг 5: карточка автору плана.
    if not plan:
        print(f"[5/{STEP_TOTAL}] план: пропущен (без --plan)")
        return 0
    try:
        result = architect.order(root)
    except (OSError, ValueError) as exc:
        return _step_error("план", str(exc))
    if not result.get("ok"):
        return _step_error("план", str(result.get("error") or "карточка не заказана"))
    print(f"[5/{STEP_TOTAL}] план: карточка {result.get('card')} "
          f"(ключ {result.get('key')})")
    return 0


def _dry_run(root: Path, clean_name: str, clean_stack: str, partner_ids: list[str],
             links: dict[str, str], clean_url: str, clean_email: str, clean_owner: str,
             answers: str, brief_file: str, plan: bool, no_git: bool, yes: bool) -> int:
    """Печать пяти шагов без записей; шаг 1 проверяет ключи и пустоту каталога."""
    print("dry-run: шаги не выполняются, файлы не пишутся")
    try:
        if clean_stack == STACK_SEO:
            paths = affiliate.generate(root, clean_name, partner_ids, clean_url, clean_email,
                                       owner=clean_owner, referral_links=links, dry_run=True)
        else:
            paths = scaffold.scaffold(root, clean_name, stack=clean_stack, dry_run=True)
    except (scaffold.ScaffoldError, OSError) as exc:
        return _step_error("каркас", str(exc))
    print(f"[1/{STEP_TOTAL}] каркас: {len(paths)} файлов")
    if no_git:
        print(f"[2/{STEP_TOTAL}] git: пропущен (--no-git)")
    elif shutil.which("git") is None:
        print(f"[2/{STEP_TOTAL}] git: пропущен (git не найден)")
    else:
        print(f"[2/{STEP_TOTAL}] git: будет коммит "
              f"{GIT_COMMIT.format(stack=clean_stack, name=clean_name)} (dry-run)")
    mode = "без вопросов" if yes else "с вопросами"
    print(f"[3/{STEP_TOTAL}] setup: будет выполнен ({mode}, dry-run)")
    if answers:
        print(f"[4/{STEP_TOTAL}] бриф: будет записан из --answers (dry-run)")
    elif brief_file:
        print(f"[4/{STEP_TOTAL}] бриф: будет записан из --brief (dry-run)")
    elif clean_stack == STACK_SEO or (root / brief_mod.BRIEF_REL).is_file():
        print(f"[4/{STEP_TOTAL}] бриф: оставлен готовый docs/BRIEF.md")
    else:
        print(f"[4/{STEP_TOTAL}] бриф: пропущен (docs/BRIEF.md нет)")
    if plan:
        print(f"[5/{STEP_TOTAL}] план: карточка (dry-run)")
    else:
        print(f"[5/{STEP_TOTAL}] план: пропущен (без --plan)")
    return 0
