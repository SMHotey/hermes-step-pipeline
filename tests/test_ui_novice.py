# -*- coding: utf-8 -*-
"""Наставник в панели: четыре строки шага, прогон, журнал авто-приёмов и отмена.

Стенд — установленный проект с движком (`helpers.install_project`), поддельный `hermes`
и поддельная борда. Шаги берутся тем же движком, что у стража (`next_step.py`), поэтому
план стенда — настоящий файл плана, а не словарь: проверяется сквозной путь
`/api/novice` → `engine_json` → строки объяснения.

Отмена — жест панели `novice_undo`, а не второй маршрут (Д8): тест Т6 проверяет тот же
`novice.undo`, что у CLI, и следы на диске (черновик, ведение, запись утверждения,
строка журнала).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: E402,F401  (загружает плагин и алиасы модулей)
from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402
from step_pipeline import brief, novice, plan_accept  # noqa: E402

HELPERS = Path(__file__).resolve().parent

PAGE = Path(__file__).resolve().parents[1] / "step_pipeline" / "ui" / "index.html"

#: Линтер-независимый план стенда: два шага, первый открыт. Разбор — движка.
PLAN21 = """# 21. Демо-план конвейера

Цель: проверить наставника и отмену приёма.

## Шаги

### S1. Таблица счетов (1 дн) `pipeline`

- Файл: `app/models/invoice.py`, `tests/test_invoice.py`
- Тесты/гейты: `python -m pytest tests/test_invoice.py` → 3 passed
- Готово = таблица `invoice` создана, 3 теста зелёные

### S2. Эндпоинт списка (2 дн) `pipeline`

- Файл: `app/api/invoices.py`
- Тесты/гейты: `python -m pytest tests/test_api_invoice.py` → 5 passed
- Готово = `GET /invoices` отдаёт 200 и список

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
| — | S2 | — | — | открыт |
"""

#: Черновик 21 для приёма: тот же план плюс строка конституции и «Разведка».
DRAFT21 = PLAN21.replace(
    "# 21. Демо-план конвейера\n",
    "# 21. Демо-план конвейера\n\nКонституция: docs/CONSTITUTION.md\n", 1,
).replace(
    "## Шаги",
    "## Разведка\n\nАртефакт: `docs/research/21-prior-art.md`. Лицензии: MIT.\n"
    "Кандидаты: demo/spec-kit.\n"
    "Решение: go — берём практики demo/spec-kit.\n\nПравки по разведке: 0\n\n## Шаги", 1,
)

SHA = "a" * 40

#: Время прогона в стенде: фиксированный mtime файла доказательства (07.12.2026 09:15 по
#: часам машины прогона). Отметка считается из того же текста через `time.mktime`, поэтому
#: в любом часовом поясе `when` в ответе обязан совпасть с этой строкой: он приходит из
#: mtime файла, а не из часов панели. «Сейчас» в этом месте давало мигание на границе
#: минуты — проверка «когда» переставала быть проверкой.
RUN_WHEN_TEXT = "07.12.2026 09:15"


def _stamp(text: str) -> float:
    """Отметка времени из текста «ДД.ММ.ГГГГ ЧЧ:ММ» по часам машины прогона.

    Текст и отметка — одно и то же время: `_proof_when` печатает mtime через
    `time.localtime`, поэтому круговой переход текст → отметка → текст точен в любом
    часовом поясе, а проверка «когда» перестаёт зависеть от часов в момент прогона.
    """
    return time.mktime(time.strptime(text, "%d.%m.%Y %H:%M"))

SCRIPT_RE = re.compile(r"<script(?![^>]*\bsrc=)[^>]*>(?P<body>.*?)</script>", re.S)


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка и планов — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()


@pytest.fixture()
def panel(tmp_path: Path, hermes_stub):
    """Фабрика серверов на заданном корне: тесты сами собирают стенд проекта."""
    servers = []

    def start(root: Path) -> dict:
        httpd = ui_server.make_server(Path(root), port=0)
        thread = threading.Thread(target=httpd.serve_forever, daemon=True)
        thread.start()
        servers.append(httpd)
        return {"url": f"http://127.0.0.1:{httpd.server_address[1]}", "root": Path(root)}

    yield start
    for httpd in servers:
        ui_server.close_server(httpd)


def _write_plan(root: Path, text: str = PLAN21, name: str = "21-demo.md") -> Path:
    folder = plan_accept.plans_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text, encoding="utf-8")
    return path


def _write_brief(root: Path) -> Path:
    answers = json.loads((HELPERS / "fixtures" / "brief.json").read_text(encoding="utf-8"))
    return brief.save_brief(root, answers)


def _configure(root: Path, *, auto_accept: bool = True,
               driven: list[str] | None = None, undo_hours: int | None = None) -> None:
    """Ключи `novice` и ведение в `pipeline.json` стенда."""
    path = root / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    novice_cfg: dict[str, object] = {"auto_accept": auto_accept}
    if undo_hours is not None:
        novice_cfg["undo_hours"] = undo_hours
    data["novice"] = novice_cfg
    if driven is not None:
        data["driven_plans"] = driven
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_draft(root: Path) -> Path:
    folder = plan_accept.drafts_dir(root)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "21-demo.md"
    path.write_text(DRAFT21, encoding="utf-8")
    return path


def _write_proof(root: Path, step: str = "S1", *, sha: str = SHA, total: int = 1,
                 green: int = 1, seconds: float = 3.2,
                 when: str = RUN_WHEN_TEXT) -> Path:
    """Доказательство прогона стража: имя `plan-21-<шаг>-<sha>.json`.

    mtime файла ставится на `when`: строка «когда» в ответе панели читается из mtime
    файла, и вписанная отметка делает её проверяемой, а не «непустой».
    """
    folder = root / ".pipeline" / "state" / "runs"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"plan-21-{step}-{sha}.json"
    path.write_text(json.dumps({
        "sha": sha, "total": total, "green": green, "seconds": seconds,
        "runs": [{"command": "python -m pytest", "outcome": "green", "seconds": seconds}],
    }, ensure_ascii=False), encoding="utf-8")
    os.utime(path, (_stamp(when), _stamp(when)))
    return path


def _decisions(root: Path) -> Path:
    path = novice.decisions_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _journal(root: Path, rows: int) -> Path:
    """Журнал решений с `rows` настоящими строками (шелл у `append_decision`)."""
    for number in range(rows):
        novice.append_decision(root, {
            "Дата": f"06.12.2026 12:4{number}", "План": "21", "Решение": "приём",
            "Причина": novice.ACCEPT_REASON, "Что проверено": novice.CHECKS,
            "Как отменить": "hermes pipeline start --undo 21",
        })
    return _decisions(root)


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=120) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def _post(url: str, payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"{url}/api/action", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=120) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def _driven(root: Path) -> list[str]:
    data = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    return [str(item) for item in data.get("driven_plans") or []]


def _approvals(root: Path) -> list[str]:
    folder = root / ".pipeline" / "state"
    return sorted(path.name for path in folder.glob("plan_*_approval.json"))


# ───────────────────────── четыре строки шага (Т1–Т2) ─────────────────────────

def test_explain_four_lines_from_step_fields():
    """Т1: четыре строки собираются из полей шага, вызов повторяем."""
    plan = {"plan_id": "21", "steps_total": 6, "closed": ["S1", "S2", "S3", "S4", "S5"]}
    step = {
        "id": "S6", "title": "Наставник в панели и приёмка на демо-проекте",
        "goal": "новичок видит текущий шаг простым языком",
        "files": ["step_pipeline/ui/index.html", "step_pipeline/novice.py",
                  "tests/test_ui_novice.py", "docs/demo/README.md"],
        "gates": ["python -m pytest tests/test_ui_novice.py → 0 failed"],
        "dod": "вкладка показывает шаг, проверку и отмену",
        "risk": "normal",
        "runs": [{"command": "python -m pytest tests/test_ui_novice.py",
                  "expect": "exit", "value": "0"}],
    }
    text = novice.explain(plan, step)
    assert tuple(text) == novice.EXPLAIN_KEYS
    assert all(isinstance(value, str) and value.strip() for value in text.values())
    assert "S6" in text["what"] and "Наставник в панели" in text["what"]
    assert "step_pipeline/ui/index.html" in text["what"]
    assert "новичок видит текущий шаг" in text["why"]
    assert "python -m pytest tests/test_ui_novice.py" in text["check"]
    assert "код 0" in text["check"]
    assert "вкладка показывает шаг" in text["skip"]
    assert novice.explain(plan, step) == text
    assert "\n" not in "".join(text.values())


def test_explain_survives_empty_fields():
    """Т2: пустые словари дают четыре непустые честные строки, без исключений."""
    text = novice.explain({}, {})
    assert tuple(text) == novice.EXPLAIN_KEYS
    assert all(value.strip() for value in text.values())
    assert "проверок в плане не объявлено" in text["check"]
    assert "\n" not in "".join(text.values())


# ───────────────────────── маршрут /api/novice (Т3–Т5) ─────────────────────────

def test_api_novice_returns_step_explain_build_and_journal(tmp_path, panel):
    """Т3: шаг, объяснение, свежий прогон и журнал — одним ответом."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _write_brief(root)
    _write_plan(root)
    _write_proof(root)
    _journal(root, 2)
    server = panel(root)

    code, data = _get(server["url"] + "/api/novice?plan=21")
    assert code == 200
    assert data["ok"] is True and data["empty"] is False and data["preview"] is False
    assert data["plan"]["id"] == "21"
    assert data["plan"]["steps_total"] == 2
    assert data["step"]["id"] == "S1"
    assert data["step"]["owner"] == "pipeline"
    assert tuple(data["explain"]) == novice.EXPLAIN_KEYS
    assert all(value.strip() for value in data["explain"].values())
    # Подписи строк — часть ответа, которым вкладка подписывает четыре строки: без них
    # `renderNovice` печатал бы сырые ключи вместо «что делаем» и «чем проверим».
    assert set(data["labels"]) >= set(novice.EXPLAIN_KEYS)
    assert all(str(value).strip() for value in data["labels"].values())
    assert data["build"]["green"] == 1 and data["build"]["total"] == 1
    assert data["build"]["text"].startswith("Прогоны: 1/1")
    # «Когда» приходит из mtime файла доказательства — сверим с тем, что сами поставили.
    assert data["build"]["when"] == RUN_WHEN_TEXT
    assert len(data["journal"]["rows"]) == 2
    assert data["journal"]["columns"] == list(novice.DECISION_COLUMNS)
    assert data["undo"]["plan"] == "21"


def test_api_novice_empty_without_brief(tmp_path, panel):
    """Т4: без брифа — пустое состояние с причиной, а не ошибка.

    F1 реестра шага: план УТВЕРЖДЁН, а брифа нет — отмена в пустом состоянии обязана быть
    недоступной (`undo.available is False`, причина непустая, команды нет). Прежняя проверка
    шла на непринятом плане, где `available` ложно само собой, и этот край не держала.
    """
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _configure(root, auto_accept=True, driven=["1"])
    _write_draft(root)
    accepted = novice.accept(root, "21")
    assert accepted["ok"] is True and accepted["status"] == "approved"
    server = panel(root)

    code, data = _get(server["url"] + "/api/novice?plan=21")
    assert code == 200
    assert data["ok"] is True and data["empty"] is True
    assert "BRIEF" in data["reason"]
    assert data["step"] is None and data["plan"] is None and data["explain"] is None
    assert data["build"]["found"] is False
    assert data["undo"]["available"] is False
    assert data["undo"]["reason"]
    assert data["undo"]["command"] == ""


def test_build_status_takes_newest_proof(tmp_path, panel):
    """Статус сборки: числа и время — из свежайшего доказательства, порядок файлов не влияет.

    Два прогона шага S1 (старый 1/1 и свежий 2/2) с ВПИСАННЫМИ отметками: ответ обязан взять
    числа свежего файла и время ЕГО файла. Проверка не смотрит на часы машины и на порядок
    обхода каталога — обе отметки заданы заранее.
    """
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _write_brief(root)
    _write_plan(root)
    _write_proof(root, sha="b" * 40, total=1, green=1, seconds=3.2, when="01.12.2026 09:30")
    _write_proof(root, sha="a" * 40, total=2, green=2, seconds=4.5, when="01.12.2026 10:30")
    server = panel(root)

    code, data = _get(server["url"] + "/api/novice?plan=21")
    assert code == 200 and data["ok"] is True and data["empty"] is False
    assert data["build"]["sha"] == "a" * 40
    assert data["build"]["total"] == 2 and data["build"]["green"] == 2
    assert data["build"]["when"] == "01.12.2026 10:30"
    assert data["build"]["text"].startswith("Прогоны: 2/2")


def test_journal_reads_and_tolerates_garbage(tmp_path, panel):
    """Т5: шапка и валидные строки читаются, строка-мусор пропускается."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    path = _journal(root, 2)
    with path.open("a", encoding="utf-8") as fh:
        fh.write("| мусор | без | нужного | числа | ячеек |\n")
    _write_brief(root)
    _write_plan(root)
    server = panel(root)

    read = novice.read_decisions(root)
    assert read["exists"] is True
    assert read["path"] == novice.DECISIONS_REL
    assert read["columns"] == list(novice.DECISION_COLUMNS)
    assert len(read["rows"]) == 2

    code, data = _get(server["url"] + "/api/novice?plan=21")
    assert code == 200
    assert data["journal"]["exists"] is True
    assert len(data["journal"]["rows"]) == 2


# ───────────────────────── отмена приёма (Т6–Т7) ─────────────────────────

def test_undo_action_calls_novice_undo(tmp_path, panel):
    """Т6: кнопка отмены делает то же, что `start --undo`: план снова черновик."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _configure(root, auto_accept=True, driven=["1"])
    _write_draft(root)
    accepted = novice.accept(root, "21")
    assert accepted["ok"] is True and accepted["status"] == "approved"
    assert "21" in _driven(root)
    server = panel(root)

    code, data = _post(server["url"], {"action": "novice_undo", "plan": "21"})
    assert code == 200
    assert data["ok"] is True and data["status"] == "undone"
    assert (plan_accept.drafts_dir(root) / "21-demo.md").is_file()
    assert not (plan_accept.plans_dir(root) / "21-demo.md").exists()
    assert "21" not in _driven(root)
    assert plan_accept.approval_file(root, "21").is_file() is False
    rows = novice.read_decisions(root)["rows"]
    assert rows[-1][2] == "отмена"


def test_undo_refuses_honestly(tmp_path, panel):
    """Т7: отказ отмены честный: нет номера — 400, неутверждённый план — not-accepted."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _configure(root, auto_accept=True, driven=["1"])
    shutil.copy2(plan_accept.plans_dir(root) / "1-demo.md",
                 plan_accept.plans_dir(root) / "2-demo.md")
    server = panel(root)
    before = (_approvals(root), sorted(path.name for path in
                                       plan_accept.drafts_dir(root).glob("*.md"))
              if plan_accept.drafts_dir(root).is_dir() else [], _driven(root))

    code, data = _post(server["url"], {"action": "novice_undo"})
    assert code == 400 and data["ok"] is False
    assert "нужно поле plan" in data["error"]

    code, data = _post(server["url"], {"action": "novice_undo", "plan": "2"})
    assert code == 400 and data["ok"] is False
    assert data["status"] == "not-accepted"

    after = (_approvals(root), sorted(path.name for path in
                                      plan_accept.drafts_dir(root).glob("*.md"))
             if plan_accept.drafts_dir(root).is_dir() else [], _driven(root))
    assert after == before


def test_undo_button_and_command_share_one_window(tmp_path):
    """F2 реестра шага: кнопка (`undo_status`) и команда (`undo`) считают окно одинаково.

    Окно — 1 ч, запись утверждения состарена на 2 ч: и кнопка, и команда говорят «истекло»,
    и команды у кнопки нет. Второй расчёт окна рядом с `undo` дал бы «кнопка разрешает,
    команда отказывает» — правка одного места молча расходилась бы с другим.
    """
    root = install_project(tmp_path / "ui-project", board="uiboard")
    _configure(root, auto_accept=True, driven=["1"], undo_hours=1)
    _write_draft(root)
    assert novice.accept(root, "21")["status"] == "approved"
    approval = Path(plan_accept.approval_file(root, "21"))
    record = json.loads(approval.read_text(encoding="utf-8"))
    record["review_reset_at"] = int(time.time()) - 2 * 3600
    approval.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")

    status = novice.undo_status(root, "21")
    assert status["available"] is False
    assert "окно отмены" in status["reason"] and status["command"] == ""
    refused = novice.undo(root, "21")
    assert refused["ok"] is False and refused["status"] == "expired"


# ───────────────────────── вкладка и встроенный JS (Т8–Т9) ─────────────────────────

def test_novice_tab_is_in_place():
    """Т8: вкладка «Наставник» стоит второй, разметка и вызовы на месте."""
    page = PAGE.read_text(encoding="utf-8")
    assert 'data-tab="novice"' in page
    assert 'id="tab-btn-novice"' in page
    assert 'id="tab-novice"' in page
    assert 'id="novice-undo"' in page
    assert 'id="novice-explain"' in page
    assert "/api/novice" in page
    body = page.split("function showTab(name)", 1)[1].split("\n}", 1)[0]
    assert "loadNovice()" in body
    labels = page.split("function actionLabel(action)", 1)[1].split("\n}", 1)[0]
    assert "novice_undo" in labels
    # Кнопка отмены — не картинка: она привязана к обработчику, а обработчик зовёт то же
    # действие панели (`novice_undo`), что Т6 дёргает по HTTP. Номер плана берётся из
    # `dataset.plan`, который заполняет `renderNovice` из ответа `/api/novice`.
    undo = page.split("function undoNovice()", 1)[1].split("\n}", 1)[0]
    assert 'act("novice_undo"' in undo
    assert "dataset.plan" in undo
    assert '$("novice-undo").addEventListener("click", undoNovice)' in page
    overview = page.index('data-tab="overview"')
    mentor = page.index('data-tab="novice"')
    plans = page.index('data-tab="plans"')
    assert overview < mentor < plans


@pytest.mark.skipif(shutil.which("node") is None, reason="нет node в PATH")
def test_embedded_scripts_parse(tmp_path):
    """Т9: оба блока скрипта страницы проходят `node --check`."""
    page = PAGE.read_text(encoding="utf-8")
    blocks = [match.group("body") for match in SCRIPT_RE.finditer(page)]
    assert len(blocks) == 2
    for number, body in enumerate(blocks):
        path = tmp_path / f"page-{number}.js"
        path.write_text(body, encoding="utf-8")
        done = subprocess.run(["node", "--check", str(path)], capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        assert done.returncode == 0, done.stderr
