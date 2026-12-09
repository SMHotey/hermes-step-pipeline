"""Сторож не пишет ключи владельца: утверждение плана и `driven_plans`.

`step_pipeline/watchdog.py` на причине стража «план изменён после утверждения» раньше сам
звал утверждение плана, а эта команда пишет запись утверждения и через ведение плана может
дописать `driven_plans` в `pipeline.json` — оба ключа принадлежат владельцу (`AGENTS.md`).
Файл доказывает три свойства прохода `watchdog.handle`: вызова утверждения нет, строка
уведомления владельцу есть (полная причина стража с готовой командой), файлы проекта
остаются байт в байт. Окружение подменяется целиком: `watchdog.run` (ни одного настоящего
процесса), `watchdog.LOG` (живой лог установки не трогаем), борда не нужна: ключа `board`
в `pipeline.json` нет и `extend_running_cards` сразу выходит.
"""

from __future__ import annotations

import json
from pathlib import Path

from step_pipeline import plan_accept
from step_pipeline import watchdog as wd

# Причина стража целиком, как её отдаёт движок (`gate.py::_plan_review_decision`): вместе
# с готовой командой для человека. Сторож обязан донести её до отчёта без обрезки.
REASON = ("план 7 изменён после утверждения — переутверди: "
          "hermes pipeline plan --accept 7")

# Вывод `gate.py --plans`: шапка и один ведомый план с ОТКРЫТЫМ следующим шагом. Закрытый
# шаг (`—`) выкинул бы план, и проверяемая ветвь просто не выполнилась бы.
PLANS_TABLE = "ПЛАН  ВЕДЁТСЯ  СЛЕДУЮЩИЙ ШАГ  ЗАКРЫТО  СТОП-ФЛАГ\n7  да  S1  0  —\n"

APPROVAL_BODY = b'{"plan": "7", "accepted_at": "2026-12-09T00:00:00"}\n'


def _make_project(root: Path) -> Path:
    """Проект-фикстура: конфиг без ключа `board` и пустой файл движка."""
    (root / "pipeline.json").write_text(
        json.dumps({"project": "demo", "driven_plans": ["7"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    gate = root / ".pipeline" / "gate.py"
    gate.parent.mkdir(parents=True, exist_ok=True)
    gate.write_text("", encoding="utf-8")
    return root


def _fake_run(calls: list[list[str]]):
    """Подмена `wd.run`: пишет каждую команду в `calls` и отвечает по образцу движка."""

    def run(cmd, cwd=None, timeout=240):
        argv = [str(part) for part in cmd]
        calls.append(argv)
        if "--plans" in argv:
            return 0, PLANS_TABLE, ""
        if "--status" in argv:
            payload = {"decision": {"action": "idle", "reason": REASON}}
            return 0, json.dumps(payload, ensure_ascii=False), ""
        if argv[1:3] == ["pipeline", "run"]:
            return 0, "Выполнено: тик шага", ""
        return 0, "", ""

    return run


def _pass(root: Path, monkeypatch, calls: list[list[str]]) -> tuple[list[str], list[str]]:
    """Один проход сторожа с подменёнными `run` и `LOG`; возвращает (report, fixes)."""
    monkeypatch.setattr(wd, "run", _fake_run(calls))
    monkeypatch.setattr(wd, "LOG", root / "watchdog.log")
    report: list[str] = []
    fixes: list[str] = []
    wd.handle("demo", str(root), report, fixes)
    return report, fixes


def test_reapprove_notifies_owner_without_accept(tmp_path, monkeypatch):
    """Решение «переутверди» даёт строку владельцу, а утверждение не вызывается."""
    root = _make_project(tmp_path)
    approval = plan_accept.approval_file(root, "7")
    approval.parent.mkdir(parents=True, exist_ok=True)
    approval.write_bytes(APPROVAL_BODY)
    cfg = root / "pipeline.json"
    cfg_before = cfg.read_bytes()
    approval_before = approval.read_bytes()

    # Фикстура не пустая: причина несёт готовую команду, иначе тест был бы зелёным зря.
    assert "hermes pipeline plan --accept 7" in REASON

    calls: list[list[str]] = []
    report, fixes = _pass(root, monkeypatch, calls)

    assert calls, "проход не выполнил ни одной команды — проверять нечего"
    assert not any("--accept" in part for cmd in calls for part in cmd), \
        "сторож утвердил план за владельца"
    assert sum(1 for cmd in calls if cmd[1:3] == ["pipeline", "run"]) == 1, \
        "после решения «переутверди» сторож повторил тик"
    assert len(report) == 1
    line = report[0]
    assert "план 7" in line, line
    assert "НУЖНО РЕШЕНИЕ" in line, line
    assert REASON in line, line
    assert fixes == [], "сторож записал починку, хотя ничего не чинил"
    assert cfg.read_bytes() == cfg_before, "pipeline.json изменён проходом сторожа"
    assert json.loads(cfg.read_text(encoding="utf-8"))["driven_plans"] == ["7"]
    assert approval.read_bytes() == approval_before, "запись утверждения изменена проходом"


def test_reapprove_does_not_create_approval_file(tmp_path, monkeypatch):
    """Записи утверждения не было — сторож её и не создаёт."""
    root = _make_project(tmp_path)
    approval = plan_accept.approval_file(root, "7")
    cfg = root / "pipeline.json"
    cfg_before = cfg.read_bytes()
    assert not approval.exists()

    calls: list[list[str]] = []
    report, fixes = _pass(root, monkeypatch, calls)

    assert calls
    assert not approval.exists(), "сторож создал запись утверждения"
    assert cfg.read_bytes() == cfg_before
    assert len(report) == 1 and REASON in report[0]
    assert fixes == []


def test_watchdog_source_has_no_accept_call():
    """Гейт плана `grep -c "plan --accept"` перенесён в прогон.

    До шага он был ложно-зелёным: шаблон не складывался из разбитых кавычками аргументов
    (`"plan", "--accept"`), поэтому `0` получался и при живом вызове. Здесь проверяется
    исходник, и зелёный по ошибке невозможен.
    """
    source = Path(wd.__file__).read_text(encoding="utf-8")
    assert "plan --accept" not in source, "в исходнике сторожа остался литерал команды утверждения"
    assert '"--accept"' not in source, "в исходнике сторожа остался аргумент утверждения"
