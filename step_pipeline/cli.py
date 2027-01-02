# -*- coding: utf-8 -*-
"""CLI плагина: `hermes pipeline setup|new|status|run|ui|doctor|notify-test|config|plan|plan-mode`."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

try:
    from . import adopt
    from . import affiliate as affiliate_mod
    from . import architect
    from . import brief as brief_mod
    from . import doctor
    from . import new_project
    from . import novice
    from . import partners as partners_mod
    from . import plan_accept
    from . import plan_mode
    from . import project as proj
    from . import rollout
    from . import scaffold as scaffold_mod
    from . import setup_flow, snapshot as snap, telegram
    from . import stats
    from . import update
except ImportError:  # pragma: no cover - отладка файлом
    import adopt  # type: ignore
    import affiliate as affiliate_mod  # type: ignore
    import architect  # type: ignore
    import brief as brief_mod  # type: ignore
    import doctor  # type: ignore
    import new_project  # type: ignore
    import novice  # type: ignore
    import partners as partners_mod  # type: ignore
    import plan_accept  # type: ignore
    import plan_mode  # type: ignore
    import project as proj  # type: ignore
    import rollout  # type: ignore
    import scaffold as scaffold_mod  # type: ignore
    import setup_flow  # type: ignore
    import snapshot as snap  # type: ignore
    import telegram  # type: ignore
    import stats  # type: ignore
    import update  # type: ignore


def build_parser(sp: argparse.ArgumentParser) -> None:
    """Вызывается загрузчиком плагинов с уже созданным subparser'ом `pipeline`."""
    sub = sp.add_subparsers(dest="cmd")

    setup = sub.add_parser("setup", help="установить конвейер в проект (спросит токен бота)")
    setup.add_argument("--project", default=".", help="каталог проекта")
    setup.add_argument("--board", default="", help="борда канбана")
    setup.add_argument("--driver", default="", help="профиль исполнителя")
    setup.add_argument("--prompter", default="", help="профиль постановщика")
    setup.add_argument("--reviewer", default="", help="профиль ревьюера")
    setup.add_argument("--scout", default="", help="профиль разведки (готовые решения)")
    setup.add_argument("--telegram-token", default="", help="токен бота (без вопроса)")
    setup.add_argument("--telegram-chat", default="", help="chat id (без вопроса)")
    setup.add_argument("--no-telegram", action="store_true", help="не настраивать уведомления")
    setup.add_argument("--no-test", action="store_true", help="не слать тестовое сообщение")
    setup.add_argument("--no-profiles", action="store_true", help="не создавать профили ролей")
    setup.add_argument("--no-cron", action="store_true", help="не заводить cron-джобу")
    setup.add_argument("--no-trust", action="store_true",
                       help="не оформлять доверие проекту у профилей ролей")
    setup.add_argument("--no-smoke", action="store_true",
                       help="не проверять старт ролей пробной карточкой")
    setup.add_argument("--smoke-timeout", type=int, default=0,
                       help="сколько секунд ждать смоук ролей (0 — умолчание)")
    setup.add_argument("--yes", action="store_true", help="без вопросов, значения по умолчанию")
    setup.add_argument("--force", action="store_true", help="перезаписать движок и pipeline.json")
    setup.add_argument("--upgrade", action="store_true",
                       help="обновить только движок в уже поставленном проекте")
    setup.set_defaults(handler=cmd_setup)

    new = sub.add_parser("new", help="новый проект одной командой: каркас, git, setup, "
                                     "бриф, карточка плана")
    new.add_argument("path", nargs="?", default="", metavar="ПУТЬ", help="каталог проекта")
    new.add_argument("--project", default="", help="каталог проекта (то же, что ПУТЬ)")
    new.add_argument("--stack", default="", help="стек: python-web|seo-affiliate")
    new.add_argument("--name", default=None, help="имя проекта (по умолчанию — имя каталога)")
    new.add_argument("--answers", default="", help="JSON-файл ответов брифа")
    new.add_argument("--brief", default="", help="готовый файл docs/BRIEF.md")
    new.add_argument("--plan", action="store_true", help="заказать карточку автору плана")
    new.add_argument("--no-git", action="store_true", help="не выполнять git init и коммит")
    new.add_argument("--dry-run", action="store_true",
                     help="показать пять шагов и ничего не записать")
    new.add_argument("--yes", action="store_true", help="без вопросов установки")
    new.add_argument("--partner", action="append", default=[], metavar="ID[,ID]",
                     help="id партнёрской программы (seo-affiliate)")
    new.add_argument("--url", default="", help="адрес сайта (seo-affiliate)")
    new.add_argument("--email", default="", help="почта владельца (seo-affiliate)")
    new.add_argument("--owner", default="", help="владелец в подвале (seo-affiliate)")
    new.add_argument("--referral-link", action="append", default=[], metavar="ID=URL",
                     help="реферальная ссылка партнёра (seo-affiliate)")
    new.set_defaults(handler=cmd_new)

    status = sub.add_parser("status", help="состояние конвейера и решение стража")
    status.add_argument("--project", default="")
    status.add_argument("--plan", default="")
    status.add_argument("--preview", action="store_true",
                        help="читать проект без установки (движок плагина, только чтение)")
    status.add_argument("--board", default="", help="борда для предпросмотра")
    status.add_argument("--json", action="store_true")
    status.set_defaults(handler=cmd_status)

    run = sub.add_parser("run", help="один тик стража (создать карточку/закрыть шаг)")
    run.add_argument("--project", default="")
    run.add_argument("--plan", default="")
    run.add_argument("--max-actions", type=int, default=None,
                     help="сколько действий за тик (по умолчанию — из pipeline.json)")
    run.add_argument("--pause", action="store_true",
                     help="показать паузу по расписанию: окна и действует ли сейчас")
    run.set_defaults(handler=cmd_run)

    keeper = sub.add_parser("keeper", help="смотритель: --scan — симптомы простоя (план 10)")
    keeper.add_argument("--project", default="")
    keeper.add_argument("--scan", action="store_true", help="собрать симптомы (по умолчанию)")
    keeper.add_argument("--heal", action="store_true", help="выполнить починки белого списка")
    keeper.add_argument("--dry-run", action="store_true",
                        help="только показать, что было бы сделано")
    # План 17, S9: третий режим — наблюдение за всеми конвейерами списка. Флаги несутся
    # в `keeper_heal.py`, у которого `--observe` есть; у `keeper_scan.py` его нет.
    keeper.add_argument("--observe", action="store_true",
                        help="наблюдение: разбор всех конвейеров списка")
    keeper.add_argument("--now", action="store_true",
                        help="разбор наблюдения немедленно, не дожидаясь интервала")
    keeper.add_argument("--json", action="store_true", help="машинный вывод")
    keeper.set_defaults(handler=cmd_keeper)

    health = sub.add_parser("health", help="витрина состояния: планы, стопы, карточки, доставка, смотритель")
    health.add_argument("--project", default="")
    health.add_argument("--json", action="store_true", help="машинный вывод")
    health.add_argument("--brief", action="store_true", help="одна строка для владельца")
    health.add_argument("--notify", action="store_true",
                        help="проверить канал без отправки сообщения: getMe")
    health.add_argument("--escalate", action="store_true",
                        help="пробный разбор докладов о стопах (правило срока — шаг S2 плана 24)")
    health.add_argument("--dry-run", action="store_true", help="ничего не отправлять")
    health.set_defaults(handler=cmd_health)

    audit = sub.add_parser("audit", help="внешний разбор: карточка аудитору на сегодня")
    audit.add_argument("--project", default="")
    audit.add_argument("--profile", default="", help="профиль аудитора (иначе из конфига)")
    audit.add_argument("--json", action="store_true", help="машинный вывод")
    audit.add_argument("--quiet", action="store_true", help="не печатать ошибку заказа")
    audit.set_defaults(handler=cmd_audit)

    watchdog = sub.add_parser(
        "watchdog", help="сторож: один проход по всем конвейерам реестра (тик + починки)")
    watchdog.add_argument("--json", action="store_true", help="машинный вывод")
    watchdog.set_defaults(handler=cmd_watchdog)

    ui = sub.add_parser("ui", help="локальный UI с визуализацией конвейера")
    ui.add_argument("--project", default="")
    ui.add_argument("--port", type=int, default=0)
    ui.add_argument("--host", default="127.0.0.1")
    ui.add_argument("--no-open", action="store_true", help="не открывать браузер")
    ui.add_argument("--detach", action="store_true",
                    help="запустить в фоне и выйти (живёт после закрытия терминала)")
    ui.add_argument("--stop", action="store_true", help="остановить фоновый UI")
    ui.add_argument("--preview", action="store_true",
                    help="показать проект без установки конвейера (только чтение)")
    ui.add_argument("--board", default="", help="борда для предпросмотра")
    ui.add_argument("--extra-project", action="append", default=[], metavar="PATH",
                    help="разовый проект в реестре панели (можно несколько раз)")
    ui.set_defaults(handler=cmd_ui)

    doctor = sub.add_parser("doctor", help="проверить установку и окружение")
    doctor.add_argument("--project", default="")
    doctor.add_argument("--plan", default="",
                        help="проверить только один план: номер или путь "
                             "(пусто — все планы проекта)")
    doctor.set_defaults(handler=cmd_doctor)

    notify = sub.add_parser("notify-test", help="отправить тестовое сообщение в Telegram")
    notify.add_argument("--project", default="")
    notify.set_defaults(handler=cmd_notify_test)

    config = sub.add_parser("config", help="прочитать/изменить pipeline.json")
    config.add_argument("--project", default="")
    config.add_argument("--get", default="", help="ключ через точку: paths.plans")
    config.add_argument("--set", nargs=2, metavar=("КЛЮЧ", "ЗНАЧЕНИЕ"), default=None)
    config.set_defaults(handler=cmd_config)

    plan = sub.add_parser("plan", help="черновики, утверждение планов и реестр находок шага: "
                                       "--list | --check | --accept | --list-findings | --finding")
    plan.add_argument("--project", default="")
    plan.add_argument("--list", action="store_true", help="черновики и утверждённые планы")
    plan.add_argument("--check", default="", metavar="N|ПУТЬ", help="проверить черновик")
    plan.add_argument("--accept", default="", metavar="N", help="утвердить план по номеру")
    plan.add_argument("--list-findings", default="", metavar="ПЛАН-ШАГ",
                      help="строки реестра находок шага: docs/reviews/step-ПЛАН-ШАГ-findings.md")
    plan.add_argument("--finding", default=None, nargs=2, metavar=("ПЛАН-ШАГ", "ID"),
                      help="закрыть находку шага фактом: --finding 19-S1 F1 --fact \"…\"")
    plan.add_argument("--fact", default="", metavar="ТЕКСТ",
                      help="факт закрытия: без него --finding отказывает")
    plan.add_argument("--status", default="", metavar="СЛОВО",
                      help="статус строки при --finding: закрыто (умолчание) | принято")
    plan.add_argument("--json", action="store_true", help="машинный вывод для --list-findings")
    plan.set_defaults(handler=cmd_plan)

    planmode = sub.add_parser("plan-mode", help="режим планировщика: status | on | off")
    planmode.add_argument("action", nargs="?", default="", help="status | on | off")
    planmode.add_argument("--project", default="")
    planmode.add_argument("--json", action="store_true")
    planmode.set_defaults(handler=cmd_plan_mode)

    start = sub.add_parser("start", help="бриф проекта: интервью и docs/BRIEF.md")
    start.add_argument("--project", default="", help="каталог проекта")
    start.add_argument("--answers", default="", help="JSON с ответами (без вопросов)")
    start.add_argument("--brief", default="", help="готовый файл брифа: проверить и скопировать")
    start.add_argument("--scaffold", default="", metavar="ПУТЬ",
                       help="каталог каркаса: пустой проект с тестами, линтером и CI")
    start.add_argument("--stack", default="",
                       help="стек каркаса: python-web (по умолчанию) | seo-affiliate")
    start.add_argument("--partner", action="append", default=[], metavar="ID[,ID]",
                       help="партнёрские программы для seo-affiliate (через запятую или несколько раз)")
    start.add_argument("--url", default="",
                       help="адрес сайта для seo-affiliate (http/https, без завершающего /)")
    start.add_argument("--email", default="", help="контактный адрес владельца для seo-affiliate")
    start.add_argument("--owner", default="",
                       help="владелец сайта (legal.operator) для seo-affiliate; умолчание — имя")
    start.add_argument("--referral-link", action="append", default=[], metavar="ID=URL",
                       help="партнёрская ссылка для seo-affiliate (можно несколько раз)")
    start.add_argument("--name", default=None,
                       help="имя проекта каркаса (по умолчанию — имя каталога назначения)")
    start.add_argument("--yes", action="store_true", help="без подтверждения")
    start.add_argument("--dry-run", action="store_true", help="только показать путь, ничего не писать")
    start.add_argument("--force", action="store_true", help="перезаписать существующий бриф")
    start.add_argument("--plan", action="store_true",
                       help="заказать карточку автора плана по готовому брифу")
    start.add_argument("--auto-accept", default="", metavar="N",
                       help="принять линтер-чистый черновик одной кнопкой: перенос, "
                            "утверждение, ведение и строка в журнале решений")
    start.add_argument("--undo", default="", metavar="N",
                       help="отменить авто-приём: план вернётся в черновики, ведение "
                            "снимется (пока не истекло novice.undo_hours)")
    start.set_defaults(handler=cmd_start)

    adopt_parser = sub.add_parser(
        "adopt", help="baseline существующего репозитория и карточка автору плана")
    adopt_parser.add_argument("--project", default="", help="каталог чужого репозитория")
    adopt_parser.add_argument("--allow-install", action="store_true",
                              help="разрешить install-команду манифеста (по умолчанию не выполняется)")
    adopt_parser.add_argument("--timeout", type=float, default=60,
                              help="секунды на одну безопасную пробу (по умолчанию 60)")
    adopt_parser.add_argument("--json", action="store_true", help="ответ одним объектом JSON")
    adopt_parser.set_defaults(handler=cmd_adopt)

    upd = sub.add_parser("update", help="проверить GitHub-релиз и обновить плагин")
    upd.add_argument("--check", action="store_true",
                     help="только проверить, ничего не устанавливать")
    upd.add_argument("--json", action="store_true", help="ответ одним объектом JSON")
    upd.add_argument("--timeout", type=float, default=0,
                     help="секунды на запрос к GitHub (0 — умолчание)")
    upd.set_defaults(handler=cmd_update)

    partners = sub.add_parser("partners", help="каталог партнёрских программ: "
                                               "list | show | check | add | remove")
    partners.add_argument("action", nargs="?", default="",
                          help="list | show ID | check [ФАЙЛ] | add ФАЙЛ | remove ID")
    partners.add_argument("target", nargs="?", default="",
                          help="id записи или путь к JSON-файлу")
    partners.add_argument("--json", action="store_true",
                          help="машинный вывод (list, show)")
    partners.set_defaults(handler=cmd_partners)


def _project(raw: str) -> Path:
    """Проект команды: `--project`, затем проект по умолчанию, затем поиск вверх от cwd.

    Проект по умолчанию — ключ `project_root` из схемы плагина (`config.yaml` Hermes)
    или env `PIPELINE_PROJECT_ROOT`: так `hermes pipeline status` работает из любого
    каталога, а не только из корня репозитория.
    """
    if raw:
        return Path(raw).expanduser().resolve()
    configured = proj.configured_project_root()
    if configured is not None:
        return configured
    return proj.find_project()


def _dump(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


# Допустимые действия проверяются в обработчике, а не через `choices`: иначе argparse
# печатает свою ошибку и свой код 2, а голый `plan-mode` (без действия) вообще не дошёл бы
# до нашей подсказки. Один список — одно место, откуда берутся и проверка, и `usage`.
PLAN_MODE_ACTIONS = ("status", "on", "off")
PLAN_MODE_USAGE = ("usage: hermes pipeline plan-mode status|on|off "
                   "[--project PATH] [--json]")
PLAN_USAGE = ("usage: hermes pipeline plan --list | --check N|ПУТЬ | --accept N "
              "| --list-findings ПЛАН-ШАГ [--json] "
              "| --finding ПЛАН-ШАГ ID --fact ТЕКСТ "
              "[--project PATH]")
PARTNERS_ACTIONS = ("list", "show", "check", "add", "remove")
PARTNERS_USAGE = ("usage: hermes pipeline partners list [--json] | show ID [--json] "
                  "| check [ФАЙЛ] | add ФАЙЛ | remove ID")


def cmd_setup(args) -> int:
    return setup_flow.run_setup(args)


def cmd_new(args) -> int:
    """`hermes pipeline new ПУТЬ`: новый проект одной командой (план 30, S1).

    Путь берётся из позиционного `ПУТЬ` или `--project`; оба пусты или заданы
    по-разному — ошибка использования (код 2). Остальное решает `new_project.run_new`.
    """
    raw = str(getattr(args, "path", "") or "")
    other = str(getattr(args, "project", "") or "")
    if not raw and not other:
        print("ошибка: укажи путь проекта: hermes pipeline new ПУТЬ --stack "
              "python-web|seo-affiliate", file=sys.stderr)
        return 2
    if raw and other and (Path(raw).expanduser().resolve()
                          != Path(other).expanduser().resolve()):
        print("ошибка: путь указан дважды и по-разному", file=sys.stderr)
        return 2
    target = raw or other
    return new_project.run_new(
        Path(target).expanduser(), stack=getattr(args, "stack", ""),
        name=getattr(args, "name", None), answers=getattr(args, "answers", ""),
        brief=getattr(args, "brief", ""), plan=bool(getattr(args, "plan", False)),
        no_git=bool(getattr(args, "no_git", False)),
        dry_run=bool(getattr(args, "dry_run", False)),
        yes=bool(getattr(args, "yes", False)),
        partner=list(getattr(args, "partner", []) or []), url=getattr(args, "url", ""),
        email=getattr(args, "email", ""), owner=getattr(args, "owner", ""),
        referral_link=list(getattr(args, "referral_link", []) or []))


def cmd_status(args) -> int:
    project = _project(args.project)
    data = snap.snapshot(project, args.plan or None,
                         preview=bool(getattr(args, "preview", False)),
                         board=getattr(args, "board", "") or None)
    if args.json:
        print(_dump(data))
        return 0
    print(render_status(data))
    return 0


def render_status(data: dict) -> str:
    """Человеческий отчёт для терминала."""
    lines = [f"Проект: {data.get('project')}  (борда {data.get('board')})"]
    if data.get("preview"):
        lines.append("Режим: ПРЕДПРОСМОТР — конвейер в проект не установлен, только чтение")
    git = data.get("git") or {}
    if git.get("head") and git.get("head") != "?":
        dirty = git.get("dirty_count") or 0
        lines.append(f"Git: {git.get('branch')} @ {git.get('head')} | "
                     f"{'чисто' if not dirty else f'грязно файлов: {dirty}'}")
    elif git.get("branch") == "HEAD":
        # `rev-parse --abbrev-ref HEAD` в репозитории без коммитов печатает «HEAD»,
        # а в каталоге вне git — пусто (сюда доходит «?»). Разные состояния — разные слова.
        lines.append("Git: репозиторий без коммитов (HEAD пуст)")
    else:
        lines.append("Git: не репозиторий (коммиты страж не делает)")
    for plan in data.get("plans") or []:
        stop = plan.get("stop") or {}
        mark = f"  ⛔ {stop.get('kind')}: {stop.get('reason', '')}" if stop else ""
        lines.append(f"План {plan.get('id')}: закрыто {plan.get('closed')}, "
                     f"следующий {plan.get('next')}{mark}")
    if not data.get("plans"):
        lines.append("Планов нет: скопируй docs/templates/plan-template.md → "
                     "docs/plans/1-<слаг>.md и заполни шаги с журналом.")
    plan = data.get("plan") or {}
    if plan.get("steps"):
        closed = set(plan.get("closed") or [])
        lines.append("")
        lines.append(f"Шаги плана {plan.get('id')}:")
        for step in plan["steps"]:
            state = "ЗАКРЫТ" if step["id"] in closed else (
                "→" if (plan.get("next") or {}).get("id") == step["id"] else "открыт")
            lines.append(f"  {step['id']:<6} {state:<7} {step.get('days') or 0:>4} дн  "
                         f"{step.get('owner') or '':<12} {step.get('title')}")
    decision = data.get("decision") or {}
    reason = decision.get("reason") or decision.get("step") or ""
    lines.append("")
    lines.append(f"Решение: {decision.get('action')} — {reason}")
    cycle = data.get("cycle") or {}
    if cycle:
        lines.append("")
        lines.append(stats.render_cycle(cycle))
    if data.get("status"):
        lines.append("")
        lines.append(data["status"])
    cards = data.get("cards") or []
    if cards:
        lines.append("")
        lines.append("Карточки (последние):")
        for card in cards[:8]:
            lines.append(f"  {card.get('id'):<12} {card.get('status'):<10} "
                         f"{(card.get('assignee') or ''):<12} {str(card.get('title'))[:70]}")
    tg = data.get("telegram") or {}
    lines.append("")
    lines.append(f"Telegram: {'ВКЛ' if tg.get('enabled') else 'выкл'}"
                 f"{'' if tg.get('token_set') else ' (токен не задан)'}"
                 f"  чат: {tg.get('chat') or '—'}")
    for error in data.get("errors") or []:
        lines.append(f"! {error}")
    return "\n".join(lines)


def cmd_run(args) -> int:
    project = _project(args.project)
    if getattr(args, "pause", False):
        # Пауза по расписанию считается движком проекта, а не плагином: у копии движка
        # и у репозитория один и тот же ответ, и `--pause` не притворяется тиком.
        res = proj.run_engine(project, "gate.py", "--pause", timeout=60)
        print((res.stdout or "").strip() or (res.stderr or "").strip())
        return res.returncode
    extra = ["--plan", args.plan] if args.plan else []
    # Флаг не задан — движок берёт предел из pipeline.json проекта (D2).
    if args.max_actions is not None:
        extra += ["--max-actions", str(args.max_actions)]
    res = proj.run_engine(project, "gate.py", "--run", *extra, timeout=600)
    out = (res.stdout or "").strip()
    print(out or "тик выполнен: конвейер ждёт (шаг в работе, ревью идёт или стоп-флаг)")
    if res.returncode != 0:
        print((res.stderr or "").strip(), file=sys.stderr)
    return res.returncode


def cmd_watchdog(args) -> int:
    """Один проход сторожа по всем конвейерам реестра: тик, починки, отчёт.

    Живёт в плагине, а не в профиле: один и тот же код запускают крон (`--script` на
    `step_pipeline/watchdog.py`) и человек из CLI. `--json` печатает состояние без эмодзи,
    чтобы его можно было разбирать машинно.
    """
    from . import watchdog as wd

    if getattr(args, "json", False):
        import json as _json

        pairs = []
        for name, path in wd.projects():
            pairs.append({"project": name, "root": path})
        print(_json.dumps({"projects": pairs}, ensure_ascii=False))
        return 0
    return wd.main()


def cmd_keeper(args) -> int:
    """Скан симптомов и починки смотрителя: запускает модуль движка проекта, не решает сам.

    Без `--heal` работает сканер (пишет только отметку обхода и ничего не чинит,
    `keeper_scan.py --scan`); с `--heal` —
    модуль починок, у которого скан уже встроен, поэтому `--scan` туда не передаётся:
    режим (dry-run или apply) решает движок по маркерам `state/keeper.on/off`, а не CLI.
    """
    project = _project(args.project)
    heal = bool(getattr(args, "heal", False))
    observe = bool(getattr(args, "observe", False))
    if heal and observe:
        print("--heal и --observe взаимоисключающие: выбери один режим", file=sys.stderr)
        return 2
    if observe:
        # Третий режим живёт в `keeper_heal.py`: у сканера `--observe` нет, а у модуля
        # починок `--scan` не нужен — флаг выбирает сам режим, а не второй модуль.
        extra = ["--observe"] + (["--now"] if getattr(args, "now", False) else [])
    else:
        extra = ["--heal"] if heal else ["--scan"]
    if getattr(args, "json", False):
        extra.append("--json")
    # Каталог пакета передаётся строкой: движок в .pipeline/ пакета не видит, а
    # импортировать плагин из движка нельзя — движок обязан работать без установки.
    extra += ["--plugin-dir", str(proj.PLUGIN_DIR)]
    if heal and getattr(args, "dry_run", False):
        extra.append("--dry-run")
    name = "keeper_scan.py" if not (heal or observe) else "keeper_heal.py"
    res = proj.run_engine(project, name, *extra, timeout=180)
    print((res.stdout or "").strip())
    if res.returncode != 0:
        print((res.stderr or "").strip(), file=sys.stderr)
    return res.returncode


def cmd_health(args) -> int:
    """Витрина состояния: запускает витрину движка проекта, а не собирает её сам.

    Образец — `cmd_keeper`: движок проекта (`gate.py --health`) читает свои файлы и борду,
    CLI только несёт флаги и печатает ответ. `--escalate` без `--dry-run` отправляет
    доклады владельцу тем же каналом, что тик, и ставит метки `notify_marks.json`: второй
    раз за час ручная команда не шлёт (план 24, шаг S2). С `--dry-run` — только расчёт
    (`stop_owner_action`, «к докладу: N») и ни одного сообщения. `--notify` — проверка
    канала без отправки: движок зовёт `getMe` и кладёт исход в `notify.check` (шаг S3).
    """
    project = _project(args.project)
    extra = ["--health"]
    if getattr(args, "json", False):
        extra.append("--json")
    if getattr(args, "brief", False):
        extra.append("--brief")
    if getattr(args, "notify", False):
        extra.append("--notify")
    if getattr(args, "escalate", False):
        extra.append("--escalate")
        if getattr(args, "dry_run", False):
            extra.append("--dry-run")
    res = proj.run_engine(project, "gate.py", *extra, timeout=120)
    print((res.stdout or "").strip())
    if res.returncode != 0:
        print((res.stderr or "").strip(), file=sys.stderr)
    return res.returncode


def cmd_audit(args) -> int:
    """Заказать карточку внешнего разбора: бриф в state, карточка в борду.

    Модель здесь не вызывается: карточку берёт канбан-диспетчер, как любую работу
    конвейера. Команда идемпотентна по ключу `audit:<проект>:<дата>`.
    """
    from . import audit
    project = _project(args.project)
    result = audit.ensure_card(project,
                               profile=(getattr(args, "profile", "") or "").strip() or None,
                               quiet=bool(getattr(args, "quiet", False)))
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        if result.get("ok"):
            print(f"аудит {result['date']}: карточка {result['card'] or '—'} "
                  f"профилю {result['profile']}, бриф {result['brief']}")
        else:
            print(f"ошибка аудита: {result.get('error') or 'карточка не заказана'}",
                  file=sys.stderr)
    return 0 if result.get("ok") else 1


def cmd_ui(args) -> int:
    from . import ui_control, ui_server
    project = _project(args.project)
    port = args.port or int(proj.read_config(project).get("ui_port") or 8770)
    preview = bool(getattr(args, "preview", False))
    board = getattr(args, "board", "") or None
    extra = list(getattr(args, "extra_project", []) or [])
    if getattr(args, "stop", False):
        result = ui_control.stop(project)
        print(result.get("detail") or result.get("error"), file=sys.stdout if result["ok"] else sys.stderr)
        return 0 if result["ok"] else 1
    if not ui_server._is_loopback_host(args.host):
        # Панель слушает только петлю (план 25 S5): вне петли сервер не поднимается
        # ни в `--detach`, ни в переднем режиме — иначе DNS-rebinding и чужие страницы.
        print(f"ошибка: UI слушает только петлю; удалённый доступ — через прокси/Tailscale "
              f"(получено: {args.host})", file=sys.stderr)
        return 2
    if getattr(args, "detach", False):
        result = ui_control.start(project, port, args.host, preview=preview, board=board,
                                  extra_projects=extra)
        if not result.get("ok"):
            print(f"ошибка: {result.get('error')}", file=sys.stderr)
            return 1
        extra_note = " (уже был запущен)" if result.get("already") else ""
        print(f"UI конвейера: {result['url']}{extra_note}")
        print(f"остановить:  hermes pipeline ui --project \"{project}\" --stop")
        return 0
    try:
        url = ui_server.serve(project, host=args.host, port=port,
                              open_browser=not args.no_open, preview=preview,
                              board=board, extra_projects=extra)
    except RuntimeError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    print(f"UI конвейера: {url}  (Ctrl+C — остановить)")
    try:
        while True:
            import time
            time.sleep(3600)
    except KeyboardInterrupt:
        print("\nUI остановлен")
    return 0


def cmd_doctor(args) -> int:
    project = _project(args.project)
    report = doctor.collect(project, getattr(args, "plan", "") or "")
    print(doctor.format_report(report))
    return 0 if not report.problems else 1


def cmd_notify_test(args) -> int:
    project = _project(args.project)
    state = snap.telegram_state(project)
    # Канал проекта, а не профиля оболочки: `hermes -p pipeline pipeline notify-test` для
    # проекта другого профиля иначе возьмёт чужой токен и чужой прокси (0.20.1).
    env = proj.engine_env(project)
    token = env.get(state["token_env"], "")
    if not token or not state["chat"]:
        print("Telegram не настроен: нет токена или chat id", file=sys.stderr)
        return 2
    try:
        telegram.send_message(token, state["chat"],
                              telegram.test_message(str(state.get("prefix") or "")), env=env)
    except telegram.TelegramError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    print("тестовое сообщение отправлено")
    return 0


def _get_path(data: dict, key: str) -> Any:
    node: Any = data
    for part in key.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _set_path(data: dict, key: str, value: str) -> None:
    parts = key.split(".")
    node = data
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        parsed = value
    node[parts[-1]] = parsed


def cmd_config(args) -> int:
    project = _project(args.project)
    cfg = proj.read_config(project)
    if args.set:
        _set_path(cfg, args.set[0], args.set[1])
        proj.write_config(project, cfg)
        print(f"{args.set[0]} = {_get_path(cfg, args.set[0])}")
        return 0
    if args.get:
        print(_dump(_get_path(cfg, args.get)))
        return 0
    print(_dump(cfg))
    return 0


def cmd_plan(args) -> int:
    """Черновики планов и реестр находок шага: ровно одно действие из пяти.

    Проверка действий — здесь, а не через `choices`: у действий разные значения, и
    argparse с `choices` напечатал бы свою ошибку вместо подсказки с примером (так же
    сделано для `plan-mode`). Новые поля читаются через `getattr`: соседние тесты строят
    `Namespace` без них, и это не повод их править.
    """
    list_findings = getattr(args, "list_findings", "") or ""
    finding = tuple(getattr(args, "finding", None) or ())
    fact = getattr(args, "fact", "") or ""
    status = getattr(args, "status", "") or ""
    as_json = bool(getattr(args, "json", False))
    chosen = sum(1 for value in (getattr(args, "list", False), getattr(args, "check", ""),
                                getattr(args, "accept", ""), list_findings, finding) if value)
    if chosen != 1:
        print(PLAN_USAGE, file=sys.stderr)
        return 2
    # `--json` и `--fact` — не самостоятельные действия: у первого адресат — список строк,
    # у второго — закрытие находки. Молча их проглотить значило бы соврать о выводе.
    if as_json and not list_findings:
        print("ошибка: --json относится только к --list-findings", file=sys.stderr)
        return 2
    if fact and not finding:
        print("ошибка: --fact относится только к --finding", file=sys.stderr)
        return 2
    if status and not finding:
        print("ошибка: --status относится только к --finding", file=sys.stderr)
        return 2
    if finding and len(finding) != 2:
        print(PLAN_USAGE, file=sys.stderr)
        return 2

    project = _project(args.project)
    if list_findings:
        return plan_accept.list_step_findings(project, list_findings, as_json=as_json)
    if finding:
        return plan_accept.close_step_finding(project, finding[0], finding[1], fact,
                                              status=status or "закрыто")
    if getattr(args, "list", False):
        _print_plan_list(project)
        return 0

    target = getattr(args, "check", "")
    if target:
        try:
            draft = plan_accept.find_draft(project, target)
        except ValueError as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            return 1
        errors = plan_accept.check_draft(project, draft)
        for problem in errors:
            print(f"  ✗ {problem}")
        warnings = plan_accept.check_warnings(project, draft)
        for warning in warnings:
            print(f"  ! {warning}")
        # Требования стража P1-P4: план с проваленным требованием до ревью не дойдёт
        # (gate.plan_checks), поэтому для автора это ошибка черновика, а не заметка.
        rows = doctor.plan_cycle_rows(project, draft)
        if rows is None:
            print("  ! P1–P4 не проверены: модуль plan_cycle не найден")
        else:
            print("Требования стража (P1–P4):")
            for level, code, message in rows:
                print(f"  {'✓' if level == 'PASS' else '✗'} {code}: {message}")
            errors = errors + [f"{code}: {message}"
                               for level, code, message in rows if level == "FAIL"]
        # A6-A8: гейт, который не выполнится (план 7, S5). Предупреждение, не ошибка.
        findings = doctor.analyze_rows(project, draft)
        if findings is None:
            print(f"  ! {doctor.ANALYZE_UNAVAILABLE}")
        else:
            for finding in findings:
                print(f"  ! {finding}")
            warnings = warnings + findings
        if errors:
            print(f"ИТОГ: ошибок {len(errors)}"
                  + (f", предупреждений {len(warnings)}" if warnings else ""))
            return 1
        print("ИТОГ: ошибок нет"
              + (f", предупреждений {len(warnings)}" if warnings else ""))
        return 0

    return plan_accept.accept(project, getattr(args, "accept", ""))


def _rel(path: Path, project: Path) -> str:
    """Путь относительно проекта в posix-виде (для заголовков каталогов)."""
    try:
        return Path(path).resolve().relative_to(Path(project).resolve()).as_posix()
    except (ValueError, OSError):
        return Path(path).as_posix()


def _plan_rows(folder: Path) -> list[tuple[str, str]]:
    """(номер, имя файла) по файлам каталога: номер из имени, файлы без номера — в конце."""
    rows = [(plan_accept.plan_number(path.name) or "—", path.name)
            for path in folder.glob("*.md")]
    rows.sort(key=lambda row: (row[0] == "—", int(row[0]) if row[0].isdecimal() else 0, row[1]))
    return rows


def _print_plan_list(project: Path) -> None:
    """Два раздела: черновики из `drafts/` и утверждённые планы каталога планов."""
    drafts = plan_accept.drafts_dir(project)
    if not drafts.is_dir():
        print(f"Черновики: нет (нет каталога {_rel(drafts, project)})")
    else:
        rows = _plan_rows(drafts)
        if not rows:
            print("Черновики: нет")
        else:
            print(f"Черновики ({_rel(drafts, project)}):")
            for number, name in rows:
                print(f"  {number}  {name}")

    approved = plan_accept.plans_dir(project)
    rows = _plan_rows(approved) if approved.is_dir() else []
    if not rows:
        print("Утверждённые планы: нет")
    else:
        print(f"Утверждённые планы ({_rel(approved, project)}):")
        for number, name in rows:
            print(f"  {number}  {name}")


def _print_brief_errors(errors: list[str]) -> None:
    for error in errors:
        print(f"ошибка: {error}", file=sys.stderr)


def _ask_confirm(question: str) -> bool:
    """Подтверждение записи: Enter/Y/да — писать; нет терминала — отказ."""
    try:
        answer = input(question).strip().lower()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in ("", "y", "yes", "д", "да")


SCAFFOLD_CONFLICTS = (("answers", "--answers"), ("brief", "--brief"), ("force", "--force"))
#: ключи `start`, которые принимает только стек `seo-affiliate`: на `python-web` — код 2
AFFILIATE_ONLY_KEYS = ("partner", "url", "email", "owner", "referral_link")


def _cmd_start_scaffold(args) -> int:
    """Ветка `start --scaffold`: каркас ставится ДО поиска проекта (план 21, S2; план 28, S2).

    Проект не ищется вовсе — ни `--project`, ни `configured_project_root`, ни `find_project`:
    иначе в каталоге без `pipeline.json` команда кончалась бы `ProjectNotFound` и кодом 2
    «Установи конвейер: `hermes pipeline setup`» вместо каркаса. Стек `seo-affiliate`
    генерируется модулем `affiliate`; новые ключи на `python-web` — ошибка использования (2).
    """
    conflicts = [flag for attr, flag in SCAFFOLD_CONFLICTS if getattr(args, attr, None)]
    if conflicts:
        print(f"ошибка: каркас и бриф — разные запуски; {' и '.join(conflicts)} с --scaffold "
              "несовместимы, а --force пустоту не отменяет", file=sys.stderr)
        return 1
    raw_name = getattr(args, "name", None)
    project = Path(args.scaffold).expanduser()
    name = project.resolve().name if raw_name is None else raw_name.strip()
    if not name:
        print("ошибка: пустое имя проекта: передай --name или назови каталог назначения",
              file=sys.stderr)
        return 1
    dry_run = bool(getattr(args, "dry_run", False))
    stack = (getattr(args, "stack", "") or "").strip() or scaffold_mod.DEFAULT_STACK
    try:
        if stack == affiliate_mod.STACK:
            partner_ids = affiliate_mod.parse_partners(getattr(args, "partner", []))
            referral_links = affiliate_mod.parse_referral_links(
                getattr(args, "referral_link", []))
            paths = affiliate_mod.generate(
                project, name, partner_ids,
                str(getattr(args, "url", "") or ""),
                str(getattr(args, "email", "") or ""),
                owner=str(getattr(args, "owner", "") or ""),
                referral_links=referral_links, dry_run=dry_run)
        elif stack == scaffold_mod.DEFAULT_STACK:
            extra = ["--" + attr.replace("_", "-") for attr in AFFILIATE_ONLY_KEYS
                     if getattr(args, attr, None)]
            if extra:
                print(f"ошибка: ключи {', '.join(extra)} относятся к стеку "
                      f"{affiliate_mod.STACK}, а стек {scaffold_mod.DEFAULT_STACK} их не "
                      "принимает", file=sys.stderr)
                return 2
            paths = scaffold_mod.scaffold(project, name, dry_run=dry_run)
        else:
            paths = scaffold_mod.scaffold(project, name, stack=stack, dry_run=dry_run)
    except scaffold_mod.ScaffoldError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    if dry_run:
        print("dry-run: файлы не записаны")
    print(f"Каркас {stack}: {len(paths)} файлов")
    for path in paths:
        print(path)
    return 0


def _cmd_start_auto(args, value: str) -> int:
    """Ветка `start --auto-accept N`: приём линтер-чистого черновика одной кнопкой.

    Решение и журнал — работа `novice.accept`; CLI только печатает исход и путь журнала,
    чтобы новичок видел, где лежит след решения.
    """
    return _print_novice(novice.accept(_project(args.project), value))


def _cmd_start_undo(args, value: str) -> int:
    """Ветка `start --undo N`: отмена приёма одной командой (окно `novice.undo_hours`)."""
    return _print_novice(novice.undo(_project(args.project), value))


def _print_novice(result: dict) -> int:
    """Печать исхода приёма/отмены: отказ в stderr, успех — с путём журнала решений."""
    message = str(result.get("message") or "")
    if message:
        stream = sys.stdout if result.get("ok") else sys.stderr
        print(message, file=stream)
    if result.get("ok"):
        print(f"Журнал решений: {novice.DECISIONS_REL}")
    return int(result.get("code") or 0)


def _cmd_start_plan(args, project: Path) -> int:
    """Ветка `--plan`: заказать карточку автора плана по готовому брифу (план 21, S3).

    Бриф здесь только читается: `--plan` не пишет и не перезаписывает `docs/BRIEF.md`.
    `--answers` с `--plan` — ошибка использования (код 2): интервью и заказ карточки
    это две разные команды, и смешивать их значило бы молча игнорировать ответы.
    `--dry-run` печатает путь брифа, ключ и профиль, ничего не заказывая — и без брифа
    тоже код 0, потому что ничего не пишется и не заказывается.
    """
    if getattr(args, "answers", ""):
        print("ошибка: --answers не сочетается с --plan — сначала запиши бриф "
              "(`hermes pipeline start --answers <json>`), потом закажи карточку "
              "(`hermes pipeline start --plan`)", file=sys.stderr)
        return 2
    brief_file = ""
    if getattr(args, "brief", ""):
        source = Path(args.brief).expanduser()
        if not source.is_file():
            print(f"ошибка: файл брифа не найден: {source}", file=sys.stderr)
            return 1
        try:
            brief_file = source.read_text(encoding="utf-8")
        except OSError as exc:
            print(f"ошибка: файл брифа не прочитан: {exc}", file=sys.stderr)
            return 1
    if getattr(args, "dry_run", False):
        cfg = proj.read_config(project)
        brief_path = Path(args.brief).expanduser() if getattr(args, "brief", "") \
            else brief_mod.brief_path(project)
        print(f"Бриф: {brief_path}")
        print(f"Ключ: {architect.card_key(project)}")
        print(f"Профиль: {architect.driver_profile(cfg)}")
        return 0
    result = architect.order(project, brief=brief_file or None)
    if not result.get("ok"):
        print(f"ошибка: {result.get('error')}", file=sys.stderr)
        return 1
    print(f"Карточка плана: {result.get('card')}")
    print(f"Ключ: {result.get('key')}")
    return 0


def cmd_adopt(args) -> int:
    """`hermes pipeline adopt`: baseline чужого репозитория и карточка автору плана.

    `--project` разрешается напрямую: чужой репозиторий ещё не проект конвейера,
    `pipeline.json` от него не требуется (решение Д1). Без `--project` работает
    `proj.find_project`, и его отказ — подсказка про `--project`, а не трассировка.
    """
    raw = str(getattr(args, "project", "") or "")
    if raw:
        root = Path(raw).expanduser().resolve()
        if not root.exists() or not root.is_dir():
            print(f"ошибка: каталог не найден: {root}", file=sys.stderr)
            return 2
    else:
        try:
            root = proj.find_project()
        except proj.ProjectNotFound as exc:
            print(f"ошибка: {exc}", file=sys.stderr)
            print("подсказка: передай --project <путь к репозиторию>", file=sys.stderr)
            return 2
    result = adopt.adopt(root, allow_install=bool(getattr(args, "allow_install", False)),
                         timeout=float(getattr(args, "timeout", 60) or 60))
    if getattr(args, "json", False):
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0 if result.get("ok") else 1
    if not result.get("ok"):
        print(f"ошибка: {result.get('error')}", file=sys.stderr)
        if result.get("report"):
            print(f"Отчёт: {result.get('report')}", file=sys.stderr)
        return 1
    print(f"Отчёт: {result.get('report')}")
    print(f"Стек: {result.get('stack') or 'стек не распознан'}")
    print(f"Карточка: {result.get('card')}")
    return 0


def cmd_start(args) -> int:
    """Бриф проекта: интервью или `--answers`/`--brief` -> `docs/BRIEF.md` (план 21, S1).

    Бриф детерминирован: модуль `brief` ничего не спрашивает у модели и не ходит в сеть.
    `--dry-run` только печатает путь; существующий бриф перезаписывается лишь с `--force`.
    Ветка `--scaffold` идёт первой: каркас ставится в пустой каталог, проекта не требуя.
    Ветка `--plan` идёт до записи брифа: она бриф только читает (план 21, S3).
    """
    if getattr(args, "plan", False):
        return _cmd_start_plan(args, _project(args.project))
    undo_value = getattr(args, "undo", "")
    auto_value = getattr(args, "auto_accept", "")
    if undo_value and auto_value:
        print("ошибка: --undo не сочетается с --auto-accept — это два разных жеста",
              file=sys.stderr)
        return 2
    if (undo_value or auto_value) and getattr(args, "scaffold", ""):
        flag = "--undo" if undo_value else "--auto-accept"
        print(f"ошибка: {flag} не сочетается с --scaffold: каркас ставится в пустой "
              f"каталог, а приём и отмена работают с планом проекта", file=sys.stderr)
        return 2
    if undo_value:
        return _cmd_start_undo(args, undo_value)
    if auto_value:
        return _cmd_start_auto(args, auto_value)
    if getattr(args, "scaffold", ""):
        return _cmd_start_scaffold(args)
    project = _project(args.project)
    target = brief_mod.brief_path(project)
    if args.dry_run:
        print(f"Бриф был бы записан: {target}")
        if target.exists() and not args.force:
            print("файл уже есть: без --force команда откажет")
        return 0
    if target.exists() and not getattr(args, "force", False):
        _print_brief_errors([f"Бриф уже есть: {target}. Перезапись — только с --force"])
        return 1
    try:
        if args.answers:
            answers = brief_mod.load_answers(args.answers)
            text = brief_mod.render_brief(answers)
            errors = brief_mod.validate_brief(answers)
        elif args.brief:
            source = Path(args.brief).expanduser()
            if not source.is_file():
                print(f"ошибка: файл брифа не найден: {source}", file=sys.stderr)
                return 1
            text = source.read_text(encoding="utf-8")
            errors = brief_mod.validate_text(text)
        else:
            answers = brief_mod.interview()
            text = brief_mod.render_brief(answers)
            errors = brief_mod.validate_brief(answers)
    except brief_mod.BriefError as exc:
        _print_brief_errors(exc.errors)
        return 1
    except OSError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    if errors:
        _print_brief_errors(errors)
        return 1
    if not args.yes and not _ask_confirm(f"Записать бриф в {target}? [Y/n] "):
        print("отменено: бриф не записан (для неинтерактивного прогона нужен --yes)")
        return 1
    try:
        path = brief_mod.write_brief(project, text, force=args.force)
    except brief_mod.BriefError as exc:
        _print_brief_errors(exc.errors)
        return 1
    print(f"Бриф записан: {path}")
    return 0


def _rollout_after_update(as_json: bool) -> dict:
    """Раскатать движок по реестру после замены плагина и напечатать итог по проектам.

    Печать здесь, а не в `rollout`: JSON-режиму нужен только результат, иначе ответ
    `update --json` перестал бы разбираться. Отказ одного проекта раскатку остальных не
    отменяет (`run_engine`), а код возврата считает вызывающий.
    """
    report = rollout.after_update()
    if not as_json:
        for line in report.get("lines") or []:
            print(line)
    return report


def cmd_update(args) -> int:
    """Проверить GitHub-релиз и обновить плагин.

    `--check` — только отчёт (код 0 и когда обновление есть: это не ошибка). Сбой сети
    или архива — код 1 и текст причины: «обновлений нет» при недоступном GitHub было бы
    ложью, из-за которой обновление не приезжало бы никогда.

    Плагин заменён — сразу раскатываем движок по реестру: копии в проектах берутся из
    установленного плагина, и без этого шага они остаются от прежней версии, а `doctor`
    краснеет при равной версии.
    """
    timeout = float(getattr(args, "timeout", 0) or 0) or update.DEFAULT_TIMEOUT
    as_json = bool(getattr(args, "json", False))
    info = update.check(timeout=timeout)
    if info["error"]:
        if as_json:
            print(_dump(info))
        print(f"ошибка проверки обновлений: {info['error']}", file=sys.stderr)
        return 1
    current, latest = info["current"], info["latest"]
    if not info["update_available"]:
        if as_json:
            print(_dump(info))
        elif latest:
            print(f"обновлений нет: установлена v{current}, на GitHub v{latest}")
        else:
            # Пустой latest — не «равные версии»: у репозитория нет выпусков, либо он
            # приватный и проверка без токена получила 404. Второй случай молчанием
            # выглядел бы как «всё актуально».
            print(f"обновлений нет: установлена v{current}; выпусков на GitHub не видно "
                  f"(приватный репозиторий? нужен GITHUB_TOKEN)")
        return 0
    if getattr(args, "check", False):
        if as_json:
            print(_dump(info))
        else:
            print(f"доступно обновление: v{current} → v{latest} ({info['source']})")
            print("поставить: hermes pipeline update")
        return 0
    if not as_json:
        print(f"обновляю плагин: v{current} → v{latest}…")
    try:
        result = update.install(tag=info["tag"], timeout=timeout)
    except update.UpdateError as exc:
        print(f"ошибка обновления: {exc}", file=sys.stderr)
        return 1
    # Раскатка нужна только после настоящей замены пакета: «уже актуально» ничего не
    # сдвинуло, и раскатывать по реестру нечего.
    report = _rollout_after_update(as_json) if result.get("updated") else None
    if as_json:
        payload = dict(result)
        if report is not None:
            payload["rollout"] = report
        print(_dump(payload))
        return 0 if (report or {}).get("ok", True) else 1
    print(result.get("message") or "готово")
    if result.get("backup"):
        print(f"прежняя копия: {result['backup']}")
    if result.get("restart"):
        print(result["restart"])
    return 0 if (report or {}).get("ok", True) else 1


def cmd_partners(args) -> int:
    """Каталог партнёрских программ: list | show | check | add | remove.

    Сеть не используется: `check` проверяет только схему и даты файла или каталога.
    Действие приходит позиционным аргументом без `choices` — проверка и `usage` живут
    здесь, в одном месте (как у `plan-mode`): неизвестное действие — код 2.
    """
    action = (getattr(args, "action", "") or "").strip().lower()
    target = (getattr(args, "target", "") or "").strip()
    as_json = bool(getattr(args, "json", False))
    if action not in PARTNERS_ACTIONS:
        print(PARTNERS_USAGE, file=sys.stderr)
        return 2
    if action in ("show", "add", "remove") and not target:
        print(PARTNERS_USAGE, file=sys.stderr)
        return 2
    try:
        if action == "list":
            catalog = partners_mod.load_catalog()
            if as_json:
                print(_dump(list(catalog.values())))
                return 0
            columns = ("id", "name", "program", "category", "model", "status", "checked_at")
            print("  ".join(columns))
            for entry in catalog.values():
                print("  ".join(str(entry.get(key, "")) for key in columns))
            return 0
        if action == "show":
            catalog = partners_mod.load_catalog()
            entry = catalog.get(target)
            if entry is None:
                print(f"ошибка: запись не найдена: {target}", file=sys.stderr)
                return 1
            if as_json:
                print(_dump(entry))
                return 0
            for key, value in entry.items():
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False)
                print(f"{key}: {value}")
            return 0
        if action == "check":
            if target:
                path = Path(target).expanduser()
                if not path.is_file():
                    print(f"ошибка: файл не найден: {path}", file=sys.stderr)
                    return 1
                findings = partners_mod.check_file(path)
                if findings:
                    for exc in findings:
                        print(f"{path}: {exc.field or 'каталог'}: {exc.detail}")
                    return 1
                print(f"{path}: ошибок нет")
                return 0
            catalog = partners_mod.load_catalog()
            print(f"каталог партнёрских программ: записей {len(catalog)}, ошибок нет")
            return 0
        if action == "add":
            path = Path(target).expanduser()
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except OSError as exc:
                print(f"ошибка: файл не прочитан: {path}: {exc}", file=sys.stderr)
                return 1
            except json.JSONDecodeError as exc:
                print(f"ошибка: битый JSON в {path}: {exc}", file=sys.stderr)
                return 1
            if isinstance(data, dict):
                record_data = data
            elif isinstance(data, list) and len(data) == 1 and isinstance(data[0], dict):
                # Файлы фикстур и штатный каталог — JSON-массивы; `add` принимает и
                # массив ровно из одной записи, и одиночный объект (Д8).
                record_data = data[0]
            else:
                print("ошибка: запись: ожидается JSON-объект одной записи "
                      "(или массив из одной записи)", file=sys.stderr)
                return 1
            record = partners_mod.add_entry(record_data)
            print(f"добавлено: {record['id']}")
            return 0
        partners_mod.remove_entry(target)
        print(f"удалено: {target}")
        return 0
    except partners_mod.CatalogError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1


def cmd_plan_mode(args) -> int:
    """Прочитать или переключить режим планировщика проекта.

    Действие приходит позиционным аргументом без `choices`, поэтому проверка и подсказка
    живут здесь, в одном месте: неизвестное действие — код 2, а не исключение. Исключение
    `run()` превратил бы в `ошибка: ...` с кодом 1, смешав опечатку в команде со сбоем
    записи состояния.
    """
    action = (getattr(args, "action", "") or "").strip().lower()
    if action not in PLAN_MODE_ACTIONS:
        print(PLAN_MODE_USAGE, file=sys.stderr)
        return 2

    project = _project(args.project)
    path = plan_mode.state_file(project)
    as_json = bool(getattr(args, "json", False))

    if action == "status":
        label = "on" if plan_mode.read_mode(project) else "off"
        if as_json:
            print(_dump({"mode": label, "file": str(path)}))
        else:
            print(f"Режим планировщика: {label}")
            print(f"Файл состояния: {path}")
        return 0

    on = action == "on"
    label = "on" if on else "off"
    before = plan_mode.read_mode(project)
    if before == on:
        # Файл не трогаем: повторный вызов не должен перезаписывать `changed_at`, иначе
        # дата последнего настоящего переключения теряется, а «изменилось» становится ложью.
        if as_json:
            print(_dump({"mode": label, "file": str(path), "changed": False}))
        else:
            state = "уже включён" if on else "уже выключен"
            print(f"Режим планировщика: {label} (без изменений: {state})")
            print(f"Файл состояния: {path}")
        return 0

    payload = plan_mode.write_mode(project, on)
    if as_json:
        print(_dump({"mode": label, "file": str(path), "changed": True,
                     "changed_at": payload["changed_at"]}))
    else:
        was = "on" if before else "off"
        print(f"Режим планировщика: {label} (было {was})")
        print(f"Файл состояния: {path}")
    return 0


def run(args) -> int:
    """Обработчик, который вызывает `hermes pipeline ...`."""
    proj.setup_stdio()
    handler = getattr(args, "handler", None)
    if handler is None:
        print("команды: setup | new | start | adopt | status | run | ui | doctor | notify-test | "
              "config | plan | plan-mode | partners | audit | update")
        return 0
    try:
        return handler(args)
    except proj.ProjectNotFound as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    except Exception as exc:                                     # noqa: BLE001
        print(f"ошибка: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


def main(argv: list[str] | None = None) -> int:
    """Точка входа модуля: `python -m step_pipeline.cli start ...` (тот же разбор CLI).

    Нужна, чтобы команды из постановок (`python -m step_pipeline.cli ...`) реально
    запускались: без неё модуль импортировался и молча завершался с кодом 0.
    """
    parser = argparse.ArgumentParser(
        prog="python -m step_pipeline.cli",
        description="конвейер шагов — те же подкоманды, что у `hermes pipeline`")
    build_parser(parser)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    raise SystemExit(main())
