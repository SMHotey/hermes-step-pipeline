# -*- coding: utf-8 -*-
"""Контракт шага 23-S2: статус «принято» снимает держание находки без ложного «закрыто».

Шесть случаев постановки (`docs/prompts/2026-12-11_23-S2_prompt.md`, §5) и два случая
круга правок ревью (`docs/reviews/step-23-S2-findings.md`, F3/F4):

1. T1 — сознательно оставленную находку (`принято` + факт) шаг не держит и закрывается;
2. T2 — `не блокирует` держание НЕ снимает (регресс 17-S10) и словарь статусов на месте;
3. T3 — `принято` без факта: отказ `fact_required`, файл не тронут;
4. T4 — блокирующую не принимают: команда отказывает, движок код такой строки не снимает,
   а ручное `закрыто` снимает, как снимало до шага;
5. T5 — команда `--status принято` пишет `Принято (кто, дата): причина`;
6. T6 — прежнее `закрыто` работает как раньше;
7. F4 — статус вне словаря (`решено`): отказ 2 с названием допустимых, файл не тронут;
8. F3 — `finding_author` без имени пользователя даёт «владелец» (`OSError`, `ImportError`,
   `KeyError`), а не трассировку.

Фикстуры — по образцу `tests/engine/test_finding_codes.py` (`make_project`,
`gate.resolve_paths`, `config.load`), состояние для `gate.decide` — по образцу
`tests/engine/test_close_policy.py::ctx`.
"""
from __future__ import annotations

import time
from argparse import Namespace
from pathlib import Path

import config as config_mod
import gate
import registry

from step_pipeline import cli, plan_accept

SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"

#: Шаг без пункта «Прогон» и с риском low: закрытие не упирается в прогоны (Т15 соседей).
STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": "",
        "risk": "low", "runs": []}

REPORT_REL = "docs/reviews/1-S1.md"

#: Реестр стенда в CRLF: запись строки не имеет права менять переводы строк файла.
REGISTRY_CRLF = (
    "# Реестр находок шага 1-S1\r\n"
    "\r\n"
    "| ID | Класс | Находка | Что сделать | Статус |\r\n"
    "|---|---|---|---|---|\r\n"
    "| F1 | стилистическая | лишний пробел в шапке отчёта | убрать пробел | не блокирует |\r\n"
    "| F2 | значимая | нет ссылки на тест | дописать ссылку | открыто |\r\n"
)


def paths(project: Path):
    """Пути плана 1 проекта фикстуры: `gate.Paths` для вызовов движка."""
    return gate.resolve_paths(config_mod.load(project), "1")


def write_report(project: Path, text: str, rel: str = REPORT_REL) -> Path:
    """Положить отчёт ревью шага в проект и вернуть его путь."""
    path = Path(project) / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def add_registry(p, kind: str = "стилистическая", status: str = "не блокирует",
                 text: str = "F09 `docs/PLAN-FORMAT.md` — норма не названа") -> Path:
    """Положить в реестр шага одну строку руками, как её пишет ревьюер."""
    path = gate.step_findings_path(p, "S1")
    gate.add_findings(path, [{"kind": kind, "text": text, "action": "решить", "status": status}],
                      gate.STEP_FINDINGS_HEADER, gate.STEP_FINDINGS_KEYS, "шага", "step-",
                      kinds=gate.STEP_FINDING_KINDS)
    return path


def row(status: str, kind: str = "стилистическая",
        text: str = "F09 `docs/PLAN-FORMAT.md` — норма не названа") -> dict:
    """Строка реестра шага в том виде, в каком её читает решение стража."""
    return {"id": "F1", "kind": kind, "status": status, "text": text, "action": "решить"}


def card(kind: str, status: str = "done", n: str = "") -> dict:
    """Карточка борды для состояния решения: ключ тот же, что у боевого стража."""
    key = f"planloop:1:S1:{kind}" + (f":{n}" if n else "")
    return {"id": f"t_{kind}{n or ''}", "status": status, "key": key, "result": "",
            "error": ""}


def ctx(step_dict: dict, verdict=None, **kw) -> dict:
    """Состояние «шаг done + ревью done»: ровно та точка, где решается закрытие."""
    base = {"next": step_dict, "cards": [card("step"), card("review", n="1")],
            "prev_cards": [], "closed": [], "prev_closed": None, "prev_verdict": None,
            "stop": None, "hold": [], "verdict": verdict, "journal_closed": False,
            "plan_id": "1", "step_runs": None, "fixes": [], "step_findings": [],
            "max_fix_rounds": 2, "max_fix_rounds_high": 3, "prefetch": False,
            "require_prompt": True, "next_step": None, "next_prompt": None,
            "next_cards": []}
    base.update(kw)
    return base


def report(tmp_path: Path, lines: list[str], verdict: str = "APPROVE") -> Path:
    """Отчёт ревью с разделом находок и строкой вердикта."""
    path = tmp_path / "1-S1.md"
    path.write_text("\n".join([f"## ВЕРДИКТ: {verdict}", "", "## Находки", ""] + lines) + "\n",
                    encoding="utf-8")
    return path


def plan_args(project: Path, fact: str, **extra) -> Namespace:
    """`Namespace` вызова `hermes pipeline plan --finding 1-S1 F1 --fact …` без лишних полей."""
    base = {"list": False, "check": "", "accept": "", "list_findings": "",
            "finding": ["1-S1", "F1"], "fact": fact, "json": False,
            "project": str(project)}
    base.update(extra)
    return Namespace(**base)


# ───────────────────── T1: `принято` с фактом снимает держание ─────────────────────

def test_waived_row_releases_step_and_closes_it(tmp_path):
    """Строка `принято` с кодом F09: держание снято, круга правок нет, шаг закрывается."""
    path = report(tmp_path, ["- [стилистическая] F09 `docs/PLAN-FORMAT.md` — норма не названа"])
    waived = row("принято")
    verdict = {"verdict": "APPROVE", "path": str(path), "commit": SHA}

    assert gate.closed_step_finding_codes({"step_findings": [waived]}) == {"F09"}
    assert gate._code_findings_decision({"step_findings": [waived], "max_fix_rounds": 2},
                                        "S1", STEP, verdict, [], "t_review") is None

    decision = gate.decide(ctx(STEP, verdict=verdict, step_findings=[waived]))
    assert decision["action"] == "close_step", decision


# ──────────────── T2: `не блокирует` не снимает, словарь статусов (Д1) ────────────────

def test_not_blocking_row_keeps_step_and_statuses_dictionary(tmp_path):
    """Регресс 17-S10: авто-статус `не блокирует` держание не снимает; словарь на месте."""
    assert registry.FINDING_STATUSES == ("открыто", "закрыто", "принято", "не блокирует"), \
        registry.FINDING_STATUSES
    assert registry.FINDING_RELEASING_STATUSES == ("закрыто", "принято"), \
        registry.FINDING_RELEASING_STATUSES
    assert gate.FINDING_STATUSES is registry.FINDING_STATUSES, "второй список статусов в движке"

    path = report(tmp_path, ["- [стилистическая] F09 `docs/PLAN-FORMAT.md` — норма не названа"])
    kept = row("не блокирует")
    verdict = {"verdict": "APPROVE", "path": str(path), "commit": SHA}

    assert gate.closed_step_finding_codes({"step_findings": [kept]}) == set()
    decision = gate._code_findings_decision({"step_findings": [kept], "max_fix_rounds": 2},
                                           "S1", STEP, verdict, [], "t_review")
    assert decision and decision["action"] == "create_fix", decision

    assert gate.open_step_findings({"step_findings": [kept]}) == [], \
        "строка `не блокирует` открыла круг правок по реестру"


# ───────────────────── T3: `принято` без факта — отказ ─────────────────────

def test_waived_without_fact_is_rejected(project, capsys):
    """Пустой факт: код 2, файл байт в байт прежний, в stderr и смысл, и токен `fact_required`."""
    path = add_registry(paths(project))
    before = path.read_bytes()

    code = plan_accept.close_step_finding(str(project), "1-S1", "F1", "", status="принято")
    err = capsys.readouterr().err

    assert code == 2, code
    assert path.read_bytes() == before, "файл реестра изменён отказом"
    assert "закрытие без факта запрещено" in err, err
    assert "fact_required" in err, err


# ──────────────── T4: блокирующую не принимают (команда и движок) ────────────────

def test_blocking_row_cannot_be_waived(tmp_path, project, capsys):
    """(а) команда отказывает словом `blocking_waived`; (б) движок код блокирующей не снимает."""
    # (а) команда: строка класса «блокирующая» с фактом — отказ, файл не тронут.
    path = add_registry(paths(project), kind="блокирующая", status="открыто",
                        text="F04 `step_pipeline/engine/gate.py` — нарушение инварианта")
    before = path.read_bytes()
    code = plan_accept.close_step_finding(str(project), "1-S1", "F1",
                                          "принять нельзя, дефект настоящий", status="принято")
    err = capsys.readouterr().err
    assert code == 2, code
    assert path.read_bytes() == before, "файл реестра изменён отказом"
    assert "blocking_waived" in err, err

    # (б) движок: ручное `принято` на блокирующей строке код не снимает, `закрыто` — снимает.
    report_path = report(tmp_path, ["- [блокирующая] F04 `step_pipeline/engine/gate.py` — "
                                   "нарушение инварианта"])
    verdict = {"verdict": "APPROVE", "path": str(report_path), "commit": SHA}
    blocking = row("принято", kind="блокирующая",
                   text="F04 `step_pipeline/engine/gate.py` — нарушение инварианта")

    assert gate.closed_step_finding_codes({"step_findings": [blocking]}) == set()
    decision = gate._code_findings_decision({"step_findings": [blocking], "max_fix_rounds": 2},
                                            "S1", STEP, verdict, [], "t_review")
    assert decision and decision["action"] == "create_fix", decision

    closed = dict(blocking, status="закрыто")
    assert gate.closed_step_finding_codes({"step_findings": [closed]}) == {"F04"}
    assert gate._code_findings_decision({"step_findings": [closed], "max_fix_rounds": 2},
                                        "S1", STEP, verdict, [], "t_review") is None


# ──────────────── T5: команда `--status принято` пишет автора и дату ────────────────

def test_cli_status_waived_writes_author_and_date(project, monkeypatch):
    """Ячейка статуса — слово `принято`, в «Что сделать» — `Принято (кто, дата): причина`."""
    path = gate.step_findings_path(paths(project), "S1")
    path.write_text(REGISTRY_CRLF, encoding="utf-8", newline="")
    monkeypatch.setattr(plan_accept, "finding_author", lambda: "ревьюер-проверка")
    today = time.strftime("%d.%m.%Y")
    fact = "стиль принят: правка не нужна"

    code = cli.cmd_plan(plan_args(project, fact, status="принято"))

    assert code == 0, code
    with open(path, encoding="utf-8", newline="") as handle:
        after = handle.read()
    line = f"убрать пробел — Принято (ревьюер-проверка, {today}): {fact} | принято |"
    expected = REGISTRY_CRLF.replace("убрать пробел | не блокирует |", line)
    assert after == expected, after

    rows = gate.load_findings(path, gate.STEP_FINDINGS_HEADER, gate.STEP_FINDINGS_KEYS,
                              kinds=gate.STEP_FINDING_KINDS)
    assert [item["status"] for item in rows] == ["принято", "открыто"], rows


# ──────────────── T6: прежнее `закрыто` работает как раньше ────────────────

def test_closed_status_still_works_as_before(project, capsys):
    """Без `--status` (и без поля в `Namespace`) — `закрыто`, повторный вызов отказывает."""
    path = gate.step_findings_path(paths(project), "S1")
    path.write_text(REGISTRY_CRLF, encoding="utf-8", newline="")
    fact = "правка сделана"

    code = cli.cmd_plan(plan_args(project, fact))

    assert code == 0, code
    with open(path, encoding="utf-8", newline="") as handle:
        after = handle.read()
    line = f"убрать пробел — закрыто: {fact} | закрыто |"
    assert after == REGISTRY_CRLF.replace("убрать пробел | не блокирует |", line), after

    repeated = cli.cmd_plan(plan_args(project, fact))
    err = capsys.readouterr().err
    assert repeated == 2, repeated
    assert "уже закрыто и повторно не переписывается" in err, err


# ──────────────── F4: статус вне словаря — отказ, файл не тронут ────────────────

def test_status_outside_dictionary_is_rejected(project, capsys):
    """`решено` — не слово словаря: код 2, в stderr оба допустимых слова, файл байт в байт."""
    path = add_registry(paths(project))
    before = path.read_bytes()

    code = plan_accept.close_step_finding(str(project), "1-S1", "F1", "правка не нужна",
                                          status="решено")
    err = capsys.readouterr().err

    assert code == 2, code
    assert path.read_bytes() == before, "файл реестра изменён отказом"
    assert "закрыто" in err and "принято" in err, err


# ──────────────── F3: подпись без имени пользователя не трассировка ────────────────

def test_finding_author_falls_back_to_owner_without_user(monkeypatch):
    """Кроме `OSError` `getpass.getuser()` бросает `ModuleNotFoundError` и `KeyError`."""
    def no_module(*_args, **_kwargs):
        raise ModuleNotFoundError("No module named 'pwd'")

    monkeypatch.setattr(plan_accept.getpass, "getuser", no_module)
    assert plan_accept.finding_author() == "владелец"

    def no_key(*_args, **_kwargs):
        raise KeyError("USER")

    monkeypatch.setattr(plan_accept.getpass, "getuser", no_key)
    assert plan_accept.finding_author() == "владелец"
