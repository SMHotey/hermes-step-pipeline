# -*- coding: utf-8 -*-
"""Режим «бриф → план»: карточка автору плана и её вход (бриф).

Идея: новичок заполняет бриф (`hermes pipeline start`), а черновик плана по нему
пишет отдельная роль — без интервью и без ручного копирования формата. Механика
та же, что у аудита: карточка в канбане со скиллом `pipeline-plan-authoring`,
её берёт канбан-диспетчер шлюза. Второго пути исполнения нет.

Границы режима жёсткие и записаны в теле карточки: код не писать, конфиг проекта
не менять, план не утверждать. Автор плана только пишет черновик в каталог
черновиков и гоняет по нему `hermes pipeline plan --check` до «ошибок нет».
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from pathlib import Path

from . import project as proj

#: Ключ идемпотентности карточки: одна на проект и сутки.
ORDER_KEY = "architect:{project}:{date}"
#: Имя скилла автора плана (роль едет вместе с плагином).
ROLE_SKILL = "pipeline-plan-authoring"
#: Умолчание лимита карточки, если ключа `runtimes.architect` нет.
DEFAULT_RUNTIME = "3h"
#: Путь брифа в проекте относительно корня.
BRIEF_REL = "docs/BRIEF.md"
#: Умолчание каталога планов, если ключа `paths.plans` нет.
PLANS_REL = "docs/plans"


def _date(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


def _project_name(project: str | os.PathLike) -> str:
    """Имя проекта из пути или строки — как `root.name` в аудите."""
    name = Path(project).name
    return name or str(project)


def card_key(project: str | os.PathLike, now: float | None = None) -> str:
    """Ключ идемпотентности: `architect:<проект>:<дата>`.

    Один ключ на сутки означает, что повторный заказ возвращает прежнюю карточку,
    а не плодит вторую: борда на занятый ключ отдаёт существующую.
    """
    return ORDER_KEY.format(project=_project_name(project), date=_date(now))


def driver_profile(cfg: dict) -> str:
    """Профиль автора плана: `profiles.driver` → `default`.

    Отсутствие ключа не останавливает заказ: карточку получит профиль по умолчанию,
    а `pipeline.json` по-прежнему принадлежит владельцу.
    """
    profiles = cfg.get("profiles") or {}
    name = str(profiles.get("driver") or "").strip()
    return name or "default"


def _drafts_rel(cfg: dict) -> str:
    """Каталог черновиков относительно корня проекта (`docs/plans/drafts/`)."""
    plans = str(((cfg.get("paths") or {}).get("plans")) or PLANS_REL).strip().strip("/")
    return f"{plans}/drafts/"


def compose_body(project: Path, brief_text: str, baseline: str | None = None,
                 cfg: dict | None = None) -> str:
    """Тело карточки: бриф, нормативный формат, конституция, запреты и критерий готово.

    Раздел «Baseline (adopt)» появляется только при непустом `baseline` — это задел
    шага §S5, и пустой раздел там сбивал бы автора плана.
    """
    root = Path(project)
    cfg = proj.read_config(root) if cfg is None else cfg
    drafts = _drafts_rel(cfg)
    lines = [f"# Ты — автор плана проекта {_project_name(root)}", "",
             "Твоя работа — превратить бриф в черновик плана, который пройдёт проверку",
             "без правок человека. Код проекта ты не пишешь.", "",
             "## Бриф", "", (brief_text or "").strip(), "",
             "## Читать до первой строки", "",
             "- `docs/BRIEF.md` — бриф проекта (вход этой задачи);",
             "- `docs/PLAN-FORMAT.md` — нормативный формат плана: разделы, шаги, журнал;",
             "- `docs/CONSTITUTION.md` — конституция проекта: чего делать нельзя;",
             "- `docs/research/` — разведка, если артефакт по номеру плана уже есть.",
             ""]
    if baseline and str(baseline).strip():
        lines += ["## Baseline (adopt)", "", str(baseline).strip(), ""]
    lines += ["## Куда писать", "",
              f"- Черновик кладётся в `{drafts}` файлом по правилу «номер-слаг.md»;",
              f"- номер — следующий свободный в каталоге планов (`{PLANS_REL}`).", "",
              "## Что сделать", "",
              "Режим «бриф → план» по скиллу `pipeline-plan-authoring`:",
              "",
              "1. Прочитать бриф, формат и конституцию — до первой строки плана.",
              "2. Собрать шаги: у каждого «Файл:», «Тесты/гейты:», «Прогон:»",
              "   (команда со стрелкой и ожиданием), «Готово =», «Риск:», «Стоп, если».",
              "3. Спорное — в раздел «Допущения», а не в молчаливый выбор.",
              "4. В конце прогнать `hermes pipeline plan --check <путь>` до PASS.",
              "",
              "## Запреты", "",
              "- код не писать: режим готовит план, а исполняют его шаги конвейера;",
              "- конфиг проекта не менять: какие планы ведёт страж и какими профилями —",
              "  решение владельца, а не автора плана;",
              "- план не утверждать, не переносить из черновиков и не коммитить.",
              "",
              "## Готово =", "",
              f"`hermes pipeline plan --check {drafts}<номер-слаг>.md` печатает",
              "«ИТОГ: ошибок нет»; шаги плана не пустые по «Файл:», «Тесты/гейты:»",
              "и «Готово =», а P1–P4 стража пройдены.", "",
              "## Формат отчёта", "",
              "- путь черновика;",
              "- вывод `plan --check` (итоговая строка и P1–P4);",
              "- что осталось не проверено и почему."]
    return "\n".join(lines)


def _read_brief(root: Path, brief: str | os.PathLike | None) -> tuple[str, str, str]:
    """Текст брифа, его путь и текст ошибки (пустой, если бриф есть)."""
    if brief is not None and str(brief).strip():
        text = str(brief)
        return text, BRIEF_REL, ""
    path = root / BRIEF_REL
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return "", str(path), (f"бриф не найден: {path} — заполни его командой "
                               "`hermes pipeline start` или передай `--brief <файл>`")
    if not text.strip():
        return "", str(path), (f"бриф пуст: {path} — заполни его командой "
                               "`hermes pipeline start` или передай `--brief <файл>`")
    return text, str(path), ""


def order(project: str | os.PathLike, brief: str | None = None,
          baseline: str | None = None, now: float | None = None,
          body_dir: str | os.PathLike | None = None) -> dict:
    """Заказать карточку автору плана (идемпотентно на сутки).

    `body_dir` — куда положить тело карточки на время заказа. По умолчанию его
    даёт `proj.state_dir(root)`; `adopt` передаёт каталог ВНЕ проекта, иначе в
    чужом репозитории появился бы `.pipeline/` (решение Д2 шага 21-S5).

    Возврат — `{ok, card, profile, key, brief, date, error}`. Ожидаемые отказы
    (нет брифа, борда недоступна) не бросают исключений, как `audit.ensure_card`:
    вызывающий печатает текст и возвращает код.
    """
    root = Path(project).expanduser().resolve()
    cfg = proj.read_config(root)
    date = _date(now)
    profile = driver_profile(cfg)
    key = card_key(root, now)
    text, brief_path, error = _read_brief(root, brief)
    base = {"ok": False, "card": "", "profile": profile, "key": key,
            "brief": brief_path, "date": date}
    if error:
        return {**base, "error": error}

    body = compose_body(root, text, baseline=baseline, cfg=cfg)
    state = Path(body_dir).expanduser() if body_dir is not None else proj.state_dir(root)
    body_file: Path
    try:
        state.mkdir(parents=True, exist_ok=True)
        handle = tempfile.NamedTemporaryFile("w", suffix=".md", prefix="architect-body-",
                                             dir=str(state), delete=False, encoding="utf-8")
        with handle:
            handle.write(body)
        body_file = Path(handle.name)
    except OSError as exc:
        return {**base, "error": f"тело карточки не записано: {exc}"}

    board = str(cfg.get("board") or "")
    tenant = str(((cfg.get("kanban") or {}).get("tenant")) or "plan")
    runtimes = cfg.get("runtimes") or {}
    runtime = str(runtimes.get("architect") or runtimes.get("step") or DEFAULT_RUNTIME)
    argv = ["kanban"]
    if board:
        argv += ["--board", board]
    argv += ["create", f"[план по брифу] {_project_name(root)} {date}",
             "--body-file", str(body_file), "--assignee", profile,
             "--workspace", f"dir:{root}", "--skill", ROLE_SKILL,
             "--idempotency-key", key, "--tenant", tenant,
             "--max-runtime", runtime, "--json"]
    try:
        res = proj.run_hermes(*argv, timeout=180)
    except (OSError, ValueError) as exc:
        return {**base, "error": f"борда недоступна: {exc}"}
    finally:
        try:
            body_file.unlink()
        except OSError:
            pass
    out_text = (res.stdout or "").strip()
    card = ""
    try:
        payload = json.loads(out_text)
        if isinstance(payload, dict):
            card = str(payload.get("id") or payload.get("task_id") or "")
    except ValueError:
        found = re.search(r"t_[0-9a-f]{6,}", out_text)
        card = found.group(0) if found else ""
    ok = res.returncode == 0
    return {**base, "ok": ok, "card": card,
            "error": "" if ok else ((res.stderr or out_text or "").strip()[:300])}
