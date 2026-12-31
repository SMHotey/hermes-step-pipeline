# -*- coding: utf-8 -*-
"""Полная автономия (`autonomy: true`, PLAN-FORMAT §7b): решения владельца по умолчанию.

Ключ включается владельцем в `pipeline.json` и меняет только решения, которые сейчас
уходят человеку:
- вопросы шага закрываются сразу (рекомендация → первый вариант → «продолжать»);
- ручной допуск `--hold` и `risk_gate: hold` не держат шаг;
- исчерпанный бюджет кругов переписывания/правок постановки — «принять как есть» (шаг
  стартует), правило «0 закрытых» находок — тоже;
- исчерпанный потолок подъёмов лимита попытки — эскалация продолжается;
- вопросы плана `docs/research/N-questions.md` заполняются рекомендациями, и исход
  `needs-clarification` с полными ответами считается `go`;
- запись утверждения после правки плана обновляется сама.

Стоп ручной (`--stop`), инцидентные стопы и выключенный ключ оставляют поведение прежним.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import config as config_mod
import gate
from engine_kit import cards, complete, write_approval

QUESTION_LINE = ("Q1: поднять ли лимит карточек до трёх — A) да, три (цена: больше карточек "
                 "в работе) / B) нет, две (цена: простой) — рекомендация A")


def plan_body(count: int = 3) -> str:
    """План из `count` шагов с журналом (все строки «открыт»)."""
    parts = ["# 1. Демо-план конвейера", "", "Цель: проверить полную автономию.", "",
             "## Шаги", ""]
    for i in range(1, count + 1):
        parts += [f"### S{i}. Шаг номер {i} (1 дн)", "",
                  f"- Файл: `app/s{i}.py`",
                  f"- Тесты/гейты: `python -m pytest tests/test_s{i}.py -q` → 1 passed",
                  f"- Готово = шаг S{i} сделан", ""]
    parts += ["## Журнал выполнения", "",
              "| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |",
              "|---|---|---|---|---|"]
    parts += [f"| — | S{i} | — | — | открыт |" for i in range(1, count + 1)]
    return "\n".join(parts) + "\n"


def set_config(root: Path, **keys) -> None:
    """Записать ключи в `pipeline.json` проекта (как это сделал бы владелец)."""
    path = Path(root) / "pipeline.json"
    raw = json.loads(path.read_text(encoding="utf-8"))
    for key, value in keys.items():
        if value is None:
            raw.pop(key, None)
        else:
            raw[key] = value
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")


def write_plan(root: Path, text: str) -> Path:
    """Переписать план проекта и переутвердить его."""
    path = Path(root) / "docs" / "plans" / "1-demo.md"
    path.write_text(text, encoding="utf-8")
    write_approval(root, path)
    return path


def write_prompt(root: Path, body: str | None = None, recon: str | None = None) -> Path:
    """Постановка шага S1: по умолчанию с отметкой `recon_commit: 1111111` (устарела)."""
    folder = Path(root) / "docs" / "prompts"
    folder.mkdir(parents=True, exist_ok=True)
    head = f"recon_commit: {recon}\n" if recon else ""
    text = body if body is not None else (
        f"# Постановка S1\n\n{head}\n## Ревью\n\nроль `reviewer`.\n")
    path = folder / "2026-11-04_1-S1_prompt.md"
    path.write_text(text, encoding="utf-8")
    return path


def write_report(root: Path, verdict: str, recon: str | None = "1111111") -> Path:
    """Отчёт ревью постановки: отметка версии + строка вердикта."""
    path = Path(root) / "docs" / "reviews" / "1-S1-prompt.md"
    head = f"recon_commit: {recon}\n" if recon else ""
    path.write_text(f"{head}\n## ВЕРДИКТ: {verdict}\n\nпроверено\n", encoding="utf-8")
    return path


def quiet(_text: str) -> None:
    """Заглушка уведомлений."""


def keys_of(db: Path) -> set[str]:
    """Ключи идемпотентности всех карточек поддельной борды."""
    return {c["key"] for c in cards(db)}


@pytest.fixture()
def stand(project: Path, hermes_stub: Path, monkeypatch):
    """Проект плана 1 с включённой автономией; `PIPELINE_REPO` смотрит в проект."""
    set_config(project, autonomy=True, max_fix_rounds=1)
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    return project, gate.resolve_paths(config_mod.load(project), "1"), hermes_stub


# ──────────────────────────── конфигурация ключа ────────────────────────────

def test_config_autonomy_is_strict(project: Path):
    """`autonomy`: умолчание false, true/false читаются, не-bool — `ConfigError`."""
    assert config_mod.DEFAULTS["autonomy"] is False
    assert config_mod.load(project).autonomy is False
    set_config(project, autonomy=True)
    assert config_mod.load(project).autonomy is True
    set_config(project, autonomy=False)
    assert config_mod.load(project).autonomy is False
    config_path = project / "pipeline.json"
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    for bad in ("true", 1, None, []):
        raw["autonomy"] = bad
        config_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(config_mod.ConfigError) as exc:
            config_mod.load(project)
        assert "autonomy" in str(exc.value)


# ─────────────────────────────── вопросы шага ───────────────────────────────

def test_question_closed_immediately_in_autonomy(stand):
    """Вопрос шага закрывается на том же тике: рекомендация, без ожидания таймаута."""
    root, p, db = stand
    write_plan(root, plan_body(2))
    write_prompt(root, body=f"# Постановка S1\n\n{QUESTION_LINE}\n")
    sent: list[str] = []

    res = gate.run_gate(p, execute=True, notify_fn=sent.append)
    assert res["applied"] is True, res
    rows = gate.load_questions(gate.plan_questions_path(p))
    assert [row["status"] for row in rows] == ["закрыт"]
    assert rows[0]["answer"] == "A — авто: полная автономия (рекомендация)"
    assert any("Q-1 принят автоматически: A (рекомендация)" in text for text in sent), sent

    again = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert again["decision"]["action"] == "create_step", again["decision"]
    assert "planloop:1:S1:step" in keys_of(db)


def test_autonomy_question_without_recommendation_and_zero_timeout(stand):
    """Без рекомендации — первый вариант, без вариантов — «продолжать»; таймаут 0 не мешает."""
    root, p, db = stand
    set_config(root, notify={"answer_timeout": 0})
    cfg = config_mod.load(root)
    p = gate.resolve_paths(cfg, "1")
    qp = gate.plan_questions_path(p)
    gate.write_questions(qp, [
        {"id": "Q-1", "step": "S1", "text": "первый?", "options": "A) да / B) нет",
         "recommend": "", "status": "открыт", "answer": ""},
        {"id": "Q-2", "step": "S1", "text": "свободный?", "options": "—",
         "recommend": "", "status": "открыт", "answer": ""},
    ], "1")
    sent: list[str] = []

    closed = gate.sweep_questions(cfg, p, {}, {}, sent.append)

    assert len(closed) == 2, closed
    rows = gate.load_questions(qp)
    assert rows[0]["answer"] == "A — авто: полная автономия (первый вариант)"
    assert rows[1]["answer"] == "продолжать — авто: полная автономия (вариантов нет)"
    assert all(row["status"] == "закрыт" for row in rows)


# ──────────────────────────────── ручной допуск ────────────────────────────────

def test_autonomy_ignores_manual_hold(stand):
    """`--hold` в автономии шаг не держит: решение не `idle` про ручной допуск."""
    root, p, db = stand
    write_plan(root, plan_body(2))
    write_prompt(root, recon="1111111")
    assert gate.hold_state_change(p.cfg, p, "S1", True)["ok"] is True

    res = gate.run_gate(p, execute=True, notify_fn=quiet)

    assert res["decision"]["action"] != "idle" or "ручного допуска" not in res["decision"].get(
        "reason", ""), res["decision"]
    assert res["decision"]["action"] != "idle", res["decision"]


def test_autonomy_ignores_risk_hold(project: Path, hermes_stub: Path, monkeypatch):
    """`risk_gate: hold` и риск high в автономии: `hold_risk` не выставляется."""
    plan = project / "docs" / "plans" / "1-demo.md"
    text = plan_body(2).replace("### S1. Шаг номер 1 (1 дн)\n\n- Файл:",
                                "### S1. Шаг номер 1 (1 дн)\n\n- Риск: high\n- Файл:")
    plan.write_text(text, encoding="utf-8")
    write_approval(project, plan)
    set_config(project, autonomy=True, risk_gate="hold")
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    p = gate.resolve_paths(config_mod.load(project), "1")
    write_prompt(project, recon="1111111")

    res = gate.run_gate(p, execute=True, notify_fn=quiet)

    assert res["decision"]["action"] != "hold_risk", res["decision"]
    assert res["decision"]["action"] != "idle" or "допуск" not in res["decision"].get(
        "reason", ""), res["decision"]


# ──────────────────────── постановка принимается как есть ────────────────────────

def test_autonomy_accepts_prompt_as_is_when_fix_budget_exhausted(stand):
    """Второй REQUEST_CHANGES при исчерпанном лимите не стоп владельцу: шаг стартует."""
    root, p, db = stand
    write_plan(root, plan_body(2))
    write_prompt(root, recon="1111111")
    first = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert first["decision"]["action"] == "create_prompt_review", first["decision"]
    complete(db, ":promptreview")
    write_report(root, "REQUEST_CHANGES")

    fix = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert fix["decision"]["action"] == "create_prompt_fix", fix["decision"]
    complete(db, ":promptfix:1")

    review = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert review["decision"]["action"] == "create_prompt_review", review["decision"]
    complete(db, ":promptreview:2")
    write_report(root, "REQUEST_CHANGES")

    started = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert started["decision"]["action"] == "create_step", started["decision"]
    assert "planloop:1:S1:step" in keys_of(db)
    assert gate.load_stop(p) is None


def test_autonomy_zero_fix_does_not_stop(stand):
    """Правка не закрыла находок: в автономии не owner-стоп, а старт шага как есть."""
    root, p, db = stand
    write_plan(root, plan_body(2))
    write_prompt(root, recon="1111111")
    findings = Path(root) / "docs" / "reviews" / "prompt-1-S1-findings.md"
    findings.write_text(
        "# Реестр находок постановки 1-S1\n\n"
        "| ID | Класс | Находка | Что сделать | Статус |\n"
        "|---|---|---|---|---|\n"
        "| F1 | гейт-исполнение | тест не изолирует профиль | выделить каталог профиля | открыто |\n",
        encoding="utf-8")
    gate.run_gate(p, execute=True, notify_fn=quiet)      # карточка ревью круга 1
    complete(db, ":promptreview")
    write_report(root, "REQUEST_CHANGES")
    fix = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert fix["decision"]["action"] == "create_prompt_fix", fix["decision"]
    complete(db, ":promptfix:1")
    review = gate.run_gate(p, execute=True, notify_fn=quiet)
    assert review["decision"]["action"] == "create_prompt_review", review["decision"]
    complete(db, ":promptreview:2")
    write_report(root, "REQUEST_CHANGES")

    res = gate.run_gate(p, execute=True, notify_fn=quiet)

    assert res["decision"]["action"] == "create_step", res["decision"]
    assert "planloop:1:S1:step" in keys_of(db)
    assert gate.load_stop(p) is None


# ──────────────────────────── защита от цикла ────────────────────────────

def test_autonomy_keeps_escalating_runtime_guard():
    """Потолок подъёмов лимита в автономии не стопит: эскалация продолжается."""
    def card(n: str = "") -> dict:
        key = "planloop:1:S1:step" + (f":{n}" if n else "")
        return {"id": f"t_{n or '1'}", "status": "blocked", "key": key,
                "result": "", "error": ""}

    def row(short: str, limit_s: int, model: str = "m-1", escalated: bool = True) -> dict:
        return {"plan": "1", "step": "S1", "card": f"t_{short}", "card_kind": "step",
                "run_id": short, "model": model, "limit_s": limit_s, "killed_by": "runtime",
                "escalated": escalated, "body_sha": "a" * 64, "method": False,
                "wall_ms": 4_100_000, "attempt": 1, "stall": False, "stall_tool": "",
                "stall_s": 0}

    ctx = {"next": {"id": "S1"}, "cards": [card("1"), card("2"), card("3")],
           "attempts": [row("1", 10800, escalated=False), row("2", 16200),
                        row("3", 24300, model="m-2")],
           "runtime_guard": {"enabled": True, "escalations": 2, "factor": 1.5},
           "autonomy": True, "stop": None, "hold": [], "attempts_all": []}
    d = gate.runtime_guard_decision(ctx)
    assert d is not None and d["action"] == "escalate_attempt", d
    assert d["attempt"] == 4

    same = {"next": {"id": "S1"}, "cards": [card("1"), card("2")],
            "attempts": [row("1", 10800, escalated=False), row("2", 16200)],
            "runtime_guard": {"enabled": True, "escalations": 2, "factor": 1.5},
            "autonomy": True}
    d2 = gate.runtime_guard_decision(same)
    assert d2 is not None and d2["action"] == "escalate_attempt", d2


# ──────────────────────────── вопросы плана ────────────────────────────

def test_plan_questions_autofilled_and_needs_clarification_goes(project: Path, hermes_stub: Path,
                                                                monkeypatch):
    """Вопросы плана заполняются рекомендациями; полные ответы = исход go."""
    set_config(project, autonomy=True)
    monkeypatch.setenv("PIPELINE_REPO", str(project))
    cfg = config_mod.load(project)
    p = gate.resolve_paths(cfg, "1")
    research = project / "docs" / "research"
    research.mkdir(parents=True, exist_ok=True)
    qpath = research / "1-questions.md"
    qpath.write_text(
        "# Уточнения: план 1\n\n## Вопросы\n\n"
        "| № | Вопрос | Варианты | Рекомендация | Ответ |\n"
        "|---|---|---|---|---|\n"
        "| 1 | нужен ли бриф? | A — да; B — нет | A, потому что так принято | — |\n"
        "| 2 | какой стек? | A — stdlib; B — node | — | — |\n",
        encoding="utf-8")
    sent: list[str] = []

    filled = gate.sweep_plan_questions(cfg, p, sent.append)

    assert len(filled) == 2, filled
    text = qpath.read_text(encoding="utf-8")
    assert "| A, потому что так принято |" in text
    assert "| A |" in text
    assert gate.analyze.open_questions(qpath) == (0, 2)
    assert any("вопрос плана 1 принят автоматически" in line for line in sent), sent
    base = {"plan_decision": "needs-clarification", "questions_open": (0, 2),
            "plan_id": "1", "questions_rel": "docs/research/1-questions.md"}
    assert gate._plan_decision(dict(base)) is not None          # без автономии — ждёт
    assert gate._plan_decision(dict(base, autonomy=True)) is None  # автономия — go


# ──────────────────────────── утверждение плана ────────────────────────────

def test_autonomy_reapproves_changed_plan(stand):
    """Правка плана после утверждения: в автономии запись утверждения обновляется сама."""
    root, p, db = stand
    write_plan(root, plan_body(2))
    ctx = gate.build_ctx(p)
    assert ctx["approval"]["state"] == "approved"

    # Правка плана карточкой/владельцем: версия изменилась, запись устарела.
    path = root / "docs" / "plans" / "1-demo.md"
    path.write_text(plan_body(2).replace("шаг S1 сделан", "шаг S1 точно сделан"),
                    encoding="utf-8")
    ctx = gate.build_ctx(p)
    assert ctx["approval"]["state"] == "changed"

    gate.ensure_approval(p, ctx)

    assert ctx["approval"]["state"] == "approved"
    fresh = gate.build_ctx(p)
    assert fresh["approval"]["state"] == "approved"
