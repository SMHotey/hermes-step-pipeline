# -*- coding: utf-8 -*-
"""Правило срока доклада о стопах (`health.due_reports`/`report_text`/`report`): план 24, шаг S2.

Стенд — фикстуры `tests/engine/conftest.py`: `project` (копия движка, демо-план,
`pipeline.json`, запись утверждения) и `hermes_stub` (поддельный `hermes` в PATH и
`PIPELINE_KANBAN_DB` во временном каталоге).

Ключевые свойства, которые здесь держатся:

- стоп с живой причиной старше получаса попадает в `due` и приходит владельцу текстом
  из трёх строк, где есть готовое предложение (§5, Д6);
- молодой стоп и стоп владельца молчат всегда (Д1, Д2);
- метка `notify_marks.json` держит один адрес час, смена кода — новый адрес (Д3);
- сбой доставки метку не ставит, и доклад не теряется (Д4);
- отчёт зовётся из общего тика стража и из часового обхода до раннего возврата (Д7).
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine_kit import make_project  # noqa: F401 - импорт ставит движок на sys.path

import config as config_mod  # noqa: E402
import health  # noqa: E402
import keeper_heal  # noqa: E402

#: Живая форма причины: шаг (`S4`) назван раньше кода находки (`F08`) — образец S1-теста.
STOP_REASON = "4 тика подряд без действия: находка с кодом шага S4 (F08) не закрыта"

#: Блок `notify` в `pipeline.json` заменяется целиком (engine_kit.make_project): нужны и
#: `enabled`, и оба имени переменных канала, иначе доставка выключена.
NOTIFY_ON = {"enabled": True,
             "token_env": "PIPELINE_TG_TOKEN",
             "chat_env": "PIPELINE_TG_CHAT"}


# ─────────────────────────────── стенд ───────────────────────────────


def write_stop(root: Path, plan: str = "1", *, code: str = "card_failed",
               kind: str = "incident", source: str = "gate",
               reason: str = STOP_REASON, age_minutes: float = 40.0,
               step: str | None = None, now: float | None = None) -> Path:
    """Записать стоп-флаг так, как это делает `gate.write_stop_at`: поле `at` строкой.

    `now` — те же часы, что получат `collect`/`due_reports`: возраст стопа считается по
    полю `at`, поэтому стенд и правило обязаны смотреть на одно число.
    """
    moment = time.time() if now is None else float(now)
    state = Path(root) / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%d.%m.%Y %H:%M:%S",
                          time.localtime(moment - age_minutes * 60))
    payload = {"reason": reason, "code": code, "source": source, "kind": kind, "at": stamp}
    if step is not None:
        payload["step"] = step
    path = state / f"plan_{plan}_stop.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def marks_file(root: Path) -> Path:
    """Путь файла меток отправки в каталоге состояния проекта."""
    return Path(root) / ".pipeline" / "state" / health.MARK_NAME


def gate(root: Path, *args: str) -> subprocess.CompletedProcess:
    """Запустить движок проекта процессом (как cron и CLI плагина)."""
    return subprocess.run([sys.executable, str(Path(root) / ".pipeline" / "gate.py"), *args],
                          cwd=str(root), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env={**os.environ})


def fake_run(*_args, **_kwargs) -> SimpleNamespace:
    """Заглушка запуска процесса: успех без вывода (образец — test_blocked_reason.FakeRun)."""
    return SimpleNamespace(returncode=0, stdout="", stderr="")


@pytest.fixture()
def delivery_project(tmp_path: Path, hermes_stub: Path) -> Path:
    """Проект с включённой доставкой: канал настроен, но переменных окружения нет.

    Такое сочетание — живой сбой канала (`gate.notify` вернёт ложь), а не выключенная
    доставка, и именно на нём проверяется «метки нет, доклад не потерян» (Д4).
    """
    return make_project(tmp_path / "proj_on", notify=dict(NOTIFY_ON))


# ─────────────────────────────── случаи ───────────────────────────────


def test_due_stop_forty_minutes_gets_proposal_text(project: Path) -> None:
    """T1: стоп 40 минут — один доклад, адрес и текст с предложением из `PROPOSALS`."""
    moment = time.time()
    write_stop(project, "1", age_minutes=40, now=moment)
    cfg = config_mod.load(project)
    data = health.collect(project, cfg, now=moment)

    due = health.due_reports(data["stops"], cfg, now=moment, marks={})

    assert len(due) == 1, due
    item = due[0]
    assert item["address"] == "1:-:card_failed"
    assert 39 <= item["age_minutes"] <= 41, item["age_minutes"]
    assert item["why"] == "нет метки"
    text = item["text"]
    assert text.startswith("конвейер demo"), text
    assert "предложение" in text, text
    assert "F08" in text, "предложение обязано брать код находки из причины"
    assert len(text.splitlines()) == 3, text
    assert len(text) <= health.TEXT_LIMIT, len(text)


def test_young_stop_is_silent(project: Path) -> None:
    """T2: стоп 20 минут — порог `notify.stop_age_minutes` не пройден, доклада нет."""
    moment = time.time()
    write_stop(project, "1", age_minutes=20, now=moment)
    cfg = config_mod.load(project)
    data = health.collect(project, cfg, now=moment)

    assert cfg.notify["stop_age_minutes"] == 30
    assert health.due_reports(data["stops"], cfg, now=moment, marks={}) == []


def test_owner_stop_never_reported(project: Path) -> None:
    """T3: владельческий стоп молчит всегда, и метка о нём не пишется (Д1)."""
    moment = time.time()
    write_stop(project, "1", code="owner", kind="owner", source="owner",
               reason="остановка владельца", age_minutes=200, now=moment)
    cfg = config_mod.load(project)
    data = health.collect(project, cfg, now=moment)

    assert health.reportable(data["stops"][0], cfg) is False
    assert health.due_reports(data["stops"], cfg, now=moment, marks={}) == []
    assert data["due"] == []
    assert not marks_file(project).exists()


def test_mark_blocks_repeat_and_lets_it_after_hour(delivery_project: Path) -> None:
    """T4: первый доклад ставит метку, повтор раньше часа молчит, позже — снова доклад."""
    moment = time.time()
    write_stop(delivery_project, "1", age_minutes=40, now=moment)
    cfg = config_mod.load(delivery_project)
    texts: list[str] = []

    def send(text: str) -> bool:
        texts.append(text)
        return True

    first = health.report(cfg, delivery_project, now=moment, send=send)
    assert len(texts) == 1, texts
    assert len(first["sent"]) == 1, first
    assert first["ok"] is True
    saved = health.load_marks(cfg)
    assert "1:-:card_failed" in saved, saved
    assert isinstance(saved["1:-:card_failed"].get("ts"), int)

    second = health.report(cfg, delivery_project, now=moment + 600, send=send)
    assert second["due"] == [], second["due"]
    assert len(texts) == 1, "метка обязана держать повтор десять минут"

    third = health.report(cfg, delivery_project, now=moment + 70 * 60, send=send)
    assert len(third["due"]) == 1, third["due"]
    assert len(texts) == 2, "через семьдесят минут доклад снова положен"


def test_code_change_reports_at_once(delivery_project: Path) -> None:
    """T5: смена кода — другой адрес, метка старого адреса его не держит (Д3)."""
    moment = time.time()
    write_stop(delivery_project, "1", code="card_failed", age_minutes=40, now=moment)
    cfg = config_mod.load(delivery_project)
    texts: list[str] = []

    def send(text: str) -> bool:
        texts.append(text)
        return True

    health.report(cfg, delivery_project, now=moment, send=send)
    assert len(texts) == 1

    write_stop(delivery_project, "1", code="runs_red", age_minutes=45, now=moment)
    res = health.report(cfg, delivery_project, now=moment + 5 * 60, send=send)

    assert len(res["due"]) == 1, res["due"]
    assert res["due"][0]["address"] == "1:-:runs_red"
    assert res["due"][0]["why"] == "нет метки"
    assert len(texts) == 2


def test_delivery_failure_leaves_no_mark(delivery_project: Path) -> None:
    """T6: сбой доставки — адрес в `failed`, метки нет, повтор возможен (Д4)."""
    moment = time.time()
    write_stop(delivery_project, "1", age_minutes=40, now=moment)
    cfg = config_mod.load(delivery_project)

    res = health.report(cfg, delivery_project, now=moment, send=lambda text: False)

    assert res["ok"] is False
    assert len(res["failed"]) == 1, res
    assert res["sent"] == []
    assert health.load_marks(cfg) == {}
    assert not marks_file(delivery_project).exists()

    again = health.report(cfg, delivery_project, now=moment + 60, send=lambda text: True)
    assert len(again["sent"]) == 1, again
    assert again["ok"] is True


def test_tick_reports_and_writes_pending_due(delivery_project: Path,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """T7: общий тик стража докладывает и пишет остаток в `health.json` (Д7, F10).

    Стоп поставлен плану, которого тик не ведёт (файла плана нет): страж такой шаг не
    адресует и инцидентный стоп не снимает, поэтому именно его видит правило срока.
    """
    monkeypatch.delenv("PIPELINE_TG_TOKEN", raising=False)
    monkeypatch.delenv("PIPELINE_TG_CHAT", raising=False)
    write_stop(delivery_project, "9", age_minutes=40)

    res = gate(delivery_project, "--run", "--json")

    assert res.returncode == 0, res.stderr
    path = delivery_project / ".pipeline" / "state" / health.HEALTH_FILE
    assert path.is_file(), "тик не записал витрину"
    data = json.loads(path.read_text(encoding="utf-8"))
    addresses = [item["address"] for item in data["due"]]
    assert "9:-:card_failed" in addresses, ("стоп 40 минут обязан остаться в докладе:"
                                            " доставки не было", addresses)
    assert not marks_file(delivery_project).exists(), "сбой доставки не ставит метку"
    # Тот же сбой глазами тика: строку печатает `gate.report_health`-ветвь тика, значит
    # вызов состоялся. Без неё случай не отличал «доложил и не смог» от «не докладывал» (F4).
    assert "[health] докладов: отправлено 0, сбоев 1" in res.stderr, (
        "тик обязан позвать report_health: след вызова — строка итога доклада", res.stderr)


def test_escalate_json_still_delivers(delivery_project: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """T9: `--escalate --json` без `--dry-run` шлёт доклад, а stdout остаётся JSON (F2).

    До правки отправка стояла ВНУТРИ охраны печати, и машинный режим молча отменял
    обещанное docstring'ом действие: попытки доставки не было вовсе.
    """
    monkeypatch.delenv("PIPELINE_TG_TOKEN", raising=False)
    monkeypatch.delenv("PIPELINE_TG_CHAT", raising=False)
    write_stop(delivery_project, "9", age_minutes=40)

    res = gate(delivery_project, "--health", "--escalate", "--json")

    assert res.returncode == 0, res.stderr
    data = json.loads(res.stdout)  # вывод — один JSON-документ, строки итога в нём нет
    assert [item["address"] for item in data["due"]] == ["9:-:card_failed"], data["due"]
    assert "[notify]" in res.stderr, ("попытка доставки обязана состояться и под JSON:",
                                      res.stderr)
    assert not marks_file(delivery_project).exists(), "сбой доставки не ставит метку"


def test_hourly_reports_before_idle(delivery_project: Path,
                                    monkeypatch: pytest.MonkeyPatch) -> None:
    """T8: часовой обход докладывает ДО раннего возврата «симптомов 0» (F11, Д7)."""
    monkeypatch.delenv("PIPELINE_TG_TOKEN", raising=False)
    monkeypatch.delenv("PIPELINE_TG_CHAT", raising=False)
    moment = time.time()
    write_stop(delivery_project, "1", age_minutes=40, now=moment)
    cfg = config_mod.load(delivery_project)

    result = keeper_heal.hourly(cfg, symptoms=[], now=moment, run=fake_run,
                                probe=lambda *a, **k: False, hermes="/fake/hermes")

    assert result["status"] == "idle", result
    reports = result["reports"]
    assert len(reports["due"]) == 1, reports
    assert len(reports["failed"]) == 1, reports
    assert reports["sent"] == []
    assert not marks_file(delivery_project).exists()


def test_hourly_survives_broken_pause(delivery_project: Path,
                                      monkeypatch: pytest.MonkeyPatch) -> None:
    """T10: сбой расчёта паузы не роняет обход — доклад отчитывается, обход идёт (F11).

    `config.pause_state` на мусорных `quiet_hours` бросает `KeyError`; до правки вызов
    стоял вне `try`, и обход умирал раньше обработчика — вопреки Д7 «сбой доклада не
    роняет обход».
    """
    moment = time.time()
    write_stop(delivery_project, "1", age_minutes=40, now=moment)
    cfg = config_mod.load(delivery_project)

    def boom(*_args, **_kwargs):
        raise KeyError("quiet_hours")

    monkeypatch.setattr(config_mod, "pause_state", boom)
    result = keeper_heal.hourly(cfg, symptoms=[], now=moment, run=fake_run,
                                probe=lambda *a, **k: False, hermes="/fake/hermes")

    assert result["status"] == "idle", result
    assert result["reports"]["skipped"] == "error", result["reports"]
    assert result["reports"]["ok"] is False
