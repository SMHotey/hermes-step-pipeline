# -*- coding: utf-8 -*-
"""Внешний разбор конвейера: карточка аудитору и её вход (бриф).

Идея: раз в сутки отдельный профиль ИИ получает снимок работы конвейера и пишет
отчёт «что улучшить» — без права править план, конфиг или код. Это не страж и не
ревьюер: страж решает детерминированно, аудитор только предлагает.

Механика — та же, что у конвейера: карточка в канбане. Панель и cron не вызывают
модель сами; карточку берёт канбан-диспетчер шлюза, как любую другую работу.
Поэтому аудит не создаёт второго пути исполнения и не зависит от открытой панели.

Бриф собирается из того же снимка, что вкладка «Диспетчер»: профили и роли,
процессы, проблемы, токены. Плюс список прошлых отчётов — чтобы аудитор не
повторял вчерашние находки, а проверял, что с ними стало.
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import dispatcher
from . import project as proj

#: Ключ идемпотентности карточки: одна на проект и сутки.
AUDIT_KEY = "audit:{project}:{date}"
#: Файл брифа в каталоге состояния: вход карточки, переживает перезапуск панели.
BRIEF_NAME = "audit-brief-{date}.md"
#: Сколько прошлых отчётов называть в брифе.
HISTORY = 3
#: Имя скилла аудитора (роль едет вместе с плагином).
AUDIT_SKILL = "pipeline-auditor"
#: Умолчание лимита карточки аудитора, если ключа `runtimes.audit` нет.
AUDIT_RUNTIME = "45m"
REPORT_RE = re.compile(r"^audit-(\d{4}-\d{2}-\d{2})\.md$")


def _date(now: float | None = None) -> str:
    return time.strftime("%Y-%m-%d", time.localtime(now if now is not None else time.time()))


def auditor_profile(cfg: dict) -> str:
    """Профиль аудитора: `profiles.auditor` → `profiles.reviewer` → `reviewer`.

    Отдельный профиль предпочтителен (внешний взгляд), но отсутствие ключа не
    должно останавливать аудит: ревьюер проекта — приемлемый запасной путь.
    """
    profiles = cfg.get("profiles") or {}
    for key in ("auditor", "reviewer"):
        name = str(profiles.get(key) or "").strip()
        if name:
            return name
    return "reviewer"


def _past_reports(root: Path) -> list[str]:
    reviews = Path(root) / "docs" / "reports"
    try:
        names = sorted(path.name for path in reviews.glob("audit-*.md")
                       if REPORT_RE.match(path.name))
    except OSError:
        return []
    return names[-HISTORY:]


def compose_brief(root: Path, now: float | None = None) -> str:
    """Текст брифа: снимок диспетчера плюс границы работы аудитора."""
    root = Path(root).resolve()
    date = _date(now)
    data = dispatcher.build([{"id": root.name, "name": root.name, "root": str(root)}], now=now)
    lines = [f"ВНЕШНИЙ РАЗБОР КОНВЕЙЕРА — {date}", "",
             f"Проект: {root}", "",
             "ТЫ АУДИТОР, А НЕ ИСПОЛНИТЕЛЬ.",
             "Ничего не правишь: ни план, ни pipeline.json, ни код, ни карточки. Твой результат —",
             "один отчёт. Находки без доказательства не считаются: путь:строка или команда.",
             "", "СНИМОК РАБОТЫ", ""]
    totals = data.get("totals") or {}
    lines.append(f"Токены за {data.get('window_hours')} ч: вход {totals.get('input', 0)}, "
                 f"выход {totals.get('output', 0)}, кэш {totals.get('cached', 0)}, "
                 f"сессий {totals.get('sessions', 0)}.")
    lines += ["", "Профили и роли:"]
    for row in data.get("profiles") or []:
        cards = row.get("cards") or {}
        tokens = row.get("tokens") or {}
        lines.append(f"- {row['role']} ({row['what']}): профиль {row['profile']}"
                     f"{' (умолчание)' if not row.get('declared') else ''},"
                     f" карточек {cards.get('running', 0)} в работе /"
                     f" {cards.get('waiting', 0)} в очереди / {cards.get('blocked', 0)} блок,"
                     f" токены: вход {tokens.get('input', 0)}, выход {tokens.get('output', 0)},"
                     f" кэш {tokens.get('cached', 0)}")
    problems = data.get("problems") or []
    lines += ["", f"Проблемы ({len(problems)}):"]
    lines += [f"- [{row.get('code')}] {row.get('text')}" for row in problems] or ["- нет"]
    processes = data.get("processes") or []
    lines += ["", f"Процессы ({len(processes)}):"]
    lines += [f"- {row.get('id')} {row.get('status')} · {row.get('assignee')} ·"
              f" {row.get('plan') or '—'}/{row.get('step') or '—'} · возраст {row.get('age')} ·"
              f" {row.get('problem') or 'без проблемы'}" for row in processes] or ["- нет"]
    past = _past_reports(root)
    lines += ["", "Прошлые отчёты аудита:"]
    lines += [f"- docs/reports/{name}" for name in past] or ["- нет"]
    lines += ["", "ЧТО СДЕЛАТЬ", "",
              "1. Прочитай docs/CONTEXT.md (§6 состояние, §9 что осталось, §11 метрики цикла)",
              "   и последние отчёты выше: что уже сделано, что повторяется.",
              "2. Найди 3–5 улучшений с доказательством: где конвейер стоит, где тратит",
              "   лишние токены, какие проверки дублируются, что падает чаще других.",
              "   Смотри факты, а не советы: стоп-коды, возраст карточек, токены по ролям,",
              "   число кругов правок, доля кэша.",
              f"3. Запиши отчёт `docs/reports/audit-{date}.md` по форме:",
              "   Заголовок, «Что сломано/тормозит» (3–5 пунктов), для каждого —",
              "   «Доказательство» (путь:строка или команда и её вывод), «Предложение»",
              "   (одно изменение), «Приоритет» (P0/P1/P2), «Что проверить после».",
              "4. В конце — строка `## ИТОГ: N находок` и одна фраза о главном риске.",
              "",
              "ГРАНИЦЫ: только чтение проекта и запись своего отчёта. План, конфиг, код,",
              "карточки и стоп-флаги не менять. Если находка требует правки движка —",
              "она уходит в отчёт, а не в код."]
    return "\n".join(lines)


def ensure_card(root: Path, profile: str | None = None, now: float | None = None,
                *, quiet: bool = False) -> dict:
    """Положить бриф и заказать карточку аудитору на сегодня (идемпотентно).

    Возврат — `{ok, card, profile, brief, date, error}`. Карточку создаёт CLI борды;
    занятый ключ идемпотентности возвращает вчерашнюю карточку того же дня, поэтому
    повторный вызов ничего не дублирует.
    """
    root = Path(root).resolve()
    cfg = proj.read_config(root)
    date = _date(now)
    profile = str(profile or auditor_profile(cfg)).strip() or "reviewer"
    state = proj.state_dir(root)
    brief_path = state / BRIEF_NAME.format(date=date)
    try:
        brief_path.parent.mkdir(parents=True, exist_ok=True)
        brief_path.write_text(compose_brief(root, now), encoding="utf-8")
    except OSError as exc:
        return {"ok": False, "error": f"бриф не записан: {exc}", "date": date,
                "profile": profile, "brief": str(brief_path), "card": ""}
    board = str(cfg.get("board") or "")
    tenant = str(((cfg.get("kanban") or {}).get("tenant")) or "plan")
    runtime = str(((cfg.get("runtimes") or {}).get("audit")) or AUDIT_RUNTIME)
    key = AUDIT_KEY.format(project=root.name, date=date)
    argv = ["kanban"]
    if board:
        argv += ["--board", board]
    argv += ["create", f"[аудит {date}] Внешний разбор конвейера {root.name}",
             "--body-file", str(brief_path), "--assignee", profile,
             "--workspace", f"dir:{root}", "--skill", AUDIT_SKILL,
             "--idempotency-key", key, "--tenant", tenant,
             "--max-runtime", runtime, "--json"]
    try:
        res = proj.run_hermes(*argv, timeout=180)
    except (OSError, ValueError) as exc:
        return {"ok": False, "error": f"борда недоступна: {exc}", "date": date,
                "profile": profile, "brief": str(brief_path), "card": ""}
    text = (res.stdout or "").strip()
    card = ""
    try:
        payload = json.loads(text)
        if isinstance(payload, dict):
            card = str(payload.get("id") or payload.get("task_id") or "")
    except ValueError:
        found = re.search(r"t_[0-9a-f]{6,}", text)
        card = found.group(0) if found else ""
    ok = res.returncode == 0
    out = {"ok": ok, "card": card, "profile": profile, "brief": str(brief_path),
           "date": date, "key": key,
           "error": "" if ok else ((res.stderr or text or "").strip()[:300])}
    if not quiet and not ok:
        print(f"[аудит] карточка не заказана: {out['error']}")
    return out
