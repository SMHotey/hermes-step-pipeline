# -*- coding: utf-8 -*-
"""Инфраструктурный сбой карточки — один повтор без инцидента (план 19, S4).

Шлюз перезапускается и борда теряет воркера: карточка падает с `Kanban owner refused`,
`managed worker lost`, `Gateway starting` или `owner silent …`. Раньше это выглядело как
провал работы — инцидентный стоп плана, круг правок и бюджет шага. Теперь первая такая
карточка возвращается в очередь (`hermes kanban unblock`), со счётчиком в состоянии
плана; второй сбой по той же карточке стопит план, потому что лежит уже платформа, а не
моргнул шлюз. Содержательный провал («тесты упали») идёт прежним путём.

Здесь — решения `decide` без процесса (Д1). Тиковые сценарии живут в
`tests/engine/test_crash.py`: это файл шага по плану, один сценарий — один дом.
"""
from __future__ import annotations

import gate
from test_crash import CONTENT_ERROR, INFRA_ERROR

STEP = {"id": "S1", "epoch": "", "title": "Таблица счетов", "days": 1.0, "owner": "",
        "goal": "g", "files": [], "gates": [], "dod": "d", "read": [], "notes": ""}


def ctx(**kw) -> dict:
    base = {"next": dict(STEP), "cards": [], "prev_cards": [], "closed": [],
            "prev_closed": None, "prev_verdict": None, "stop": None, "hold": [],
            "verdict": None, "journal_closed": False, "plan_id": "1",
            "infra_retries": {}}
    base.update(kw)
    return base


def card(kind: str, status: str, error: str = "", n: str = "") -> dict:
    key = f"planloop:1:S1:{kind}" + (f":{n}" if n else "")
    return {"id": f"t_{kind}", "status": status, "key": key, "result": "", "error": error}


def return_card(status: str, error: str) -> dict:
    """Карточка возврата правок круга 1: ключ `:fix:1:return`."""
    return {"id": "t_fixreturn", "status": status, "key": "planloop:1:S1:fix:1:return",
            "result": "", "error": error}


def prompt_review_card(status: str, error: str) -> dict:
    """Карточка ревью постановки первого круга: ключ `:promptreview`."""
    return {"id": "t_promptreview", "status": status, "key": "planloop:1:S1:promptreview",
            "result": "", "error": error}


def plan_fix_ctx(status: str, error: str) -> dict:
    """`ctx` планового уровня: ревью плана прошло, упала карточка правки плана.

    Вердикт без `path` — `_report_written_after` считает отчёт свежим (здесь решение
    смотрим, а не файлы).
    """
    review = {"id": "t_planreview", "status": "done", "key": "planloop:1:planreview:4",
              "result": "", "error": "", "created_at": 0}
    fix = {"id": "t_planfix", "status": status, "key": "planloop:1:planfix:1",
           "result": "", "error": error, "created_at": 0}
    return ctx(plan_review_format=True, plan_review_ok=True,
               plan_review_cards=[review], plan_fix_cards=[fix],
               plan_review_verdict={"verdict": "REQUEST_CHANGES"})


def new_kind_cases(status: str, error: str) -> list[tuple[str, dict, str]]:
    """Пять новых видов карточки: вид, синтетический `ctx`, ключ счётчика повторов."""
    prompt = "docs/prompts/2026-12-07_1-S1_prompt.md"
    return [
        ("fix", ctx(cards=[card("step", "done"), card("fix", status, error, n="1")]),
         "fix:t_fix"),
        ("fixreturn", ctx(cards=[card("step", "done"), card("fix", "done", n="1"),
                                 return_card(status, error)]),
         "fixreturn:t_fixreturn"),
        ("planfix", plan_fix_ctx(status, error), "planfix:t_planfix"),
        ("promptfix", ctx(prompt=prompt, cards=[card("promptfix", status, error, n="1")]),
         "promptfix:t_promptfix"),
        ("promptreview", ctx(prompt=prompt, cards=[prompt_review_card(status, error)]),
         "promptreview:t_promptreview"),
    ]


def test_infra_texts_are_classified() -> None:
    for text in ("Kanban owner refused: Kanban execution unknown",
                 "pid 1 exited with code 1 [managed worker lost: managed_worker_failed]",
                 "Kanban owner silent for 181s: Gateway starting",
                 "Kanban owner silent for 248s: Gateway connection failed"):
        assert gate.infra_failure(text), text
    for text in (CONTENT_ERROR, "", "нет ответа от сборщика шагов"):
        assert not gate.infra_failure(text), text


def test_infra_crash_retries_step_card() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", INFRA_ERROR)]))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "step"
    assert decision["card"] == "t_step"
    assert decision["step"] == "S1"


def test_content_crash_stops_as_before() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", CONTENT_ERROR)]))
    assert decision["action"] == "stop", decision
    assert "в статусе blocked" in decision["reason"]


def test_infra_crash_of_unrevivable_status_stops() -> None:
    """`unblock` берёт только `blocked`/`scheduled`: упавшую иначе карточку страж не трогает."""
    decision = gate.decide(ctx(cards=[card("step", "crashed", INFRA_ERROR)]))
    assert decision["action"] == "stop", decision


def test_second_infra_crash_stops() -> None:
    decision = gate.decide(ctx(cards=[card("step", "blocked", INFRA_ERROR)],
                               infra_retries={"step:t_step": 1}))
    assert decision["action"] == "stop", decision


def test_infra_crash_retries_review_card() -> None:
    cards = [card("step", "done"), card("review", "blocked", INFRA_ERROR, n="1")]
    decision = gate.decide(ctx(cards=cards))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "review"
    assert decision["card"] == "t_review"


def test_infra_crash_retries_plan_review_card() -> None:
    review_card = {"id": "t_planreview", "status": "blocked", "key": "planloop:1:planreview:4",
                   "result": "", "error": INFRA_ERROR}
    decision = gate.decide(ctx(plan_review_format=True, plan_review_ok=True,
                               plan_review_cards=[review_card], cards=[]))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "planreview"
    assert decision.get("plan_review") is True


def test_infra_crash_retries_fix_card() -> None:
    """Т2: упавшая карточка правок шага — повтор, а не стоп и не новый круг."""
    cards = [card("step", "done"), card("fix", "blocked", INFRA_ERROR, n="1")]
    decision = gate.decide(ctx(cards=cards))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "fix"
    assert decision["card"] == "t_fix"
    assert decision["step"] == "S1"


def test_infra_crash_retries_fix_return_card() -> None:
    """Т3: упавшая карточка возврата правок — повтор вида `fixreturn`."""
    cards = [card("step", "done"), card("fix", "done", n="1"),
             return_card("blocked", INFRA_ERROR)]
    decision = gate.decide(ctx(cards=cards))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "fixreturn"
    assert decision["card"] == "t_fixreturn"


def test_infra_crash_retries_plan_fix_card() -> None:
    """Т4: упавшая карточка правки плана — повтор с `plan_review: True`."""
    decision = gate.decide(plan_fix_ctx("blocked", INFRA_ERROR))
    assert decision["action"] == "retry_card", decision
    assert decision["kind"] == "planfix"
    assert decision["card"] == "t_planfix"
    assert decision.get("plan_review") is True


def test_infra_crash_retries_prompt_cards() -> None:
    """Т5: правка или пересборка постановки — `promptfix`, ревью постановки — `promptreview`."""
    prompt = "docs/prompts/2026-12-07_1-S1_prompt.md"
    fix = gate.decide(ctx(prompt=prompt,
                          cards=[card("promptfix", "blocked", INFRA_ERROR, n="1")]))
    assert fix["action"] == "retry_card", fix
    assert fix["kind"] == "promptfix"
    assert fix["card"] == "t_promptfix"
    review = gate.decide(ctx(prompt=prompt,
                             cards=[prompt_review_card("blocked", INFRA_ERROR)]))
    assert review["action"] == "retry_card", review
    assert review["kind"] == "promptreview"
    assert review["card"] == "t_promptreview"


def test_second_infra_crash_stops_for_new_kinds() -> None:
    """Т6: второй инфраструктурный сбой по той же карточке — стоп для каждого вида."""
    for kind, case, counter_key in new_kind_cases("blocked", INFRA_ERROR):
        case["infra_retries"] = {counter_key: 1}
        decision = gate.decide(case)
        assert decision["action"] == "stop", (kind, decision)


def test_content_crash_stops_for_new_kinds() -> None:
    """Т9: содержательный провал на каждом новом виде — прежний путь, то есть стоп."""
    for kind, case, _counter_key in new_kind_cases("blocked", CONTENT_ERROR):
        decision = gate.decide(case)
        assert decision["action"] == "stop", (kind, decision)
