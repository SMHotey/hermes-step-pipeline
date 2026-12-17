# -*- coding: utf-8 -*-
"""Управление конвейером из панели (план 26, шаг S4): семь случаев T1–T7.

Проверяется то, что раньше требовало правки файла или CLI: остальные ключи `pipeline.json`
(валидация движка и owner-подтверждение), закрытие находки шага фактом, «Требует внимания»
по всем проектам реестра, дифф коммита классами `diff-add`/`diff-del`, ссылки на карточки
и сортировка планов. Сервер поднимается местный на 127.0.0.1 с `port=0`, живые кэши
(`snapshot`, `panel_pause`, `dispatcher`) очищаются вокруг каждого теста — состояние
процесса не протекает между случаями. Страница проверяется статически: JS-движка в проекте
нет (так же, как в соседних UI-тестах).
"""
from __future__ import annotations

import contextlib
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: E402,F401  (загружает плагин и алиасы модулей)
from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

PAGE = PLUGIN / "step_pipeline" / "ui" / "index.html"
ENGINE_CONFIG = PLUGIN / "step_pipeline" / "engine" / "config.py"

# Реестр находок шага 1-S1: три строки в трёх статусах и классах (образец — test_findings_cli).
REGISTRY = (
    "# Реестр находок шага 1-S1\n"
    "\n"
    "Находки ревью шага 1-S1. Закрывает владелец командой `hermes pipeline plan --finding`.\n"
    "\n"
    "| ID | Класс | Находка | Что сделать | Статус |\n"
    "|---|---|---|---|---|\n"
    "| F1 | значимая       | F01 «правка вне объявленных файлов» — `a.py` | назвать объём шага"
    " | не блокирует |\n"
    "| F2 | блокирующая    | F03 «гейт красный» — `t.py`                  | починить гейт"
    "      | открыто      |\n"
    "| F3 | стилистическая | лишняя пустая строка в отчёте                | убрать строку"
    "      | закрыто      |\n"
)


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка, планов и диспетчера — состояние процесса: обнуляем вокруг теста."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    ui_server.disp.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()
    ui_server.disp.clear_cache()


@contextlib.contextmanager
def running(root: Path, **kwargs):
    """Сервер панели в потоке: свой стенд и свой реестр у каждого теста."""
    httpd = ui_server.make_server(root, port=0, **kwargs)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}", httpd
    finally:
        ui_server.close_server(httpd)


def get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def post(url: str, payload: dict) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(f"{url}/api/action", data=data,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def write_registry(home: Path, entries: list[dict]) -> Path:
    """Реестр проектов в home профиля: панель читает его, но не пишет."""
    path = home / "projects.json"
    path.write_text(json.dumps({"projects": entries}, ensure_ascii=False, indent=2),
                    encoding="utf-8")
    return path


def page() -> str:
    return PAGE.read_text(encoding="utf-8")


def block(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    return text[begin:text.index(end, begin + len(start))]


def test_preview_config_accepts_new_keys_and_rejects_garbage(tmp_path: Path,
                                                             isolated_hermes_home: Path):
    """T1: остальные ключи валидируются правилами движка; мусор отклоняется с именем ключа."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    path = root / "pipeline.json"
    with running(root) as (url, _httpd):
        before = path.read_bytes()
        status, data = post(url, {"action": "preview_config", "config": {
            "routing": {"frontend": "pipeline"},
            "tools": {"stall_seconds": 120, "stall_repeats": 1},
            "step_runs": {"timeout": 300, "budget": 900, "path": "off"},
        }})
        assert status == 200 and data["ok"] is True, data
        content = json.loads(data["content"])
        assert content["routing"] == {"frontend": "pipeline"}
        assert content["tools"] == {"stall_seconds": 120, "stall_repeats": 1}
        assert content["step_runs"] == {"timeout": 300, "budget": 900, "path": "off"}
        assert data["diff"] and "+" in data["diff"]
        assert path.read_bytes() == before

        cases = [
            ({"routing": {"Frontend!": "x"}}, "routing"),
            ({"routing": {"front": ""}}, "routing.front"),
            ({"routing": ["front"]}, "routing"),
            ({"tools": {"stall_seconds": 0}}, "tools.stall_seconds"),
            ({"tools": {"stall_repeats": "два"}}, "tools.stall_repeats"),
            ({"tools": {"unknown": 1}}, "tools"),
            ({"step_runs": {"timeout": "abc"}}, "step_runs.timeout"),
            ({"step_runs": {"path": "tmp"}}, "step_runs.path"),
            ({"step_runs": {"unknown": 1}}, "step_runs"),
            ({"skills": {"trust_check": "телепатия"}}, "skills.trust_check"),
            ({"max_plan_growth": {"percent": -1}}, "max_plan_growth.percent"),
            ({"max_plan_growth": {"enforce": "да"}}, "max_plan_growth.enforce"),
            ({"runtime_guard": {"factor": 1}}, "runtime_guard.factor"),
            ({"plans": {"legacy": "1,2"}}, "plans.legacy"),
            ({"notify": {"digest_at": "25:00"}}, "notify.digest_at"),
            ({"notify": {"dialog": {"max_turns": 0}}}, "notify.dialog.max_turns"),
            ({"notify": {"commands": {"wait": -1}}}, "notify.commands.wait"),
            ({"notify": {"чужое": 1}}, "notify"),
        ]
        for patch, needle in cases:
            status, data = post(url, {"action": "preview_config", "config": patch})
            assert status == 400 and data["ok"] is False, (patch, data)
            assert needle in data["error"], (patch, data["error"])
            assert path.read_bytes() == before, patch

    # Паритет констант с движком и статика формы.
    assert ui_server.ROUTING_KEY_RE.pattern == "[a-z][a-z0-9_-]{1,30}"
    assert ui_server.TRUST_CHECK_MODES == ("warn", "enforce")
    assert ui_server.OWNER_KEYS == ("driven_plans", "profiles")
    engine = ENGINE_CONFIG.read_text(encoding="utf-8")
    assert 'ROUTING_KEY_RE = re.compile(r"[a-z][a-z0-9_-]{1,30}")' in engine
    assert 'TRUST_CHECK_MODES = ("warn", "enforce")' in engine
    html = page()
    for needle in ('id="cfg-extra"', 'name="routing"', 'name="skills"', 'name="profiles"',
                   'name="tools"', 'name="runtime_guard"', 'name="max_plan_growth_percent"',
                   'name="step_runs_timeout"', 'name="step_runs_budget"',
                   'name="step_runs_path"', 'name="plans_legacy"',
                   'name="notify_dialog_max_turns"', 'name="notify_commands_wait"',
                   "function parseJsonField(", 'id="config-owner"', "confirm_required",
                   "window.confirm"):
        assert needle in html, needle
    patch_body = block(html, "function configPatch()", "function configAction")
    for needle in ("parseJsonField(", "configLoaded.max_plan_growth_percent",
                   "configLoaded.step_runs_timeout", "configLoaded.plans_legacy",
                   "configLoaded.notify_enabled"):
        assert needle in patch_body, needle
    loader = block(html, "async function loadConfigForm()", "// ── тема, плотность")
    for needle in ("routing: form.routing.value", "notify_dialog_toolsets: form.notify_dialog_toolsets.value"):
        assert needle in loader, needle
    save = block(html, '$("save-config").onclick', '$("config-revert").onclick')
    assert "confirm_required" in save and "window.confirm" in save and "confirm: true" in save


def test_save_config_owner_key_needs_confirm(tmp_path: Path, isolated_hermes_home: Path):
    """T2: owner-ключ без confirm → 409 и дифф без записи; с confirm: true → 200 и файл записан."""
    root = install_project(tmp_path / "ui-project", board="uiboard")
    path = root / "pipeline.json"
    with running(root) as (url, _httpd):
        before = path.read_bytes()
        status, data = post(url, {"action": "save_config", "config": {"driven_plans": ["1"]}})
        assert status == 409 and data["ok"] is False
        assert data.get("confirm_required") is True
        assert "решение владельца: подтвердите изменение" in data["error"]
        assert "driven_plans" in data["error"]
        assert data.get("diff") and "driven_plans" in data["diff"]
        assert path.read_bytes() == before

        status, data = post(url, {"action": "save_config", "config": {"driven_plans": ["1"]},
                                  "confirm": True})
        assert status == 200 and data["ok"] is True, data
        assert json.loads(path.read_text(encoding="utf-8"))["driven_plans"] == ["1"]

        # Подтверждение — только булев True: строка `"true"` не годится.
        status, data = post(url, {"action": "save_config", "config": {"driven_plans": ["2"]},
                                  "confirm": "true"})
        assert status == 409 and data["ok"] is False

        status, data = post(url, {"action": "save_config", "config": {
            "profiles": {"driver": "новый"}}, "confirm": True})
        assert status == 200 and data["ok"] is True, data
        cfg = json.loads(path.read_text(encoding="utf-8"))
        assert cfg["profiles"]["driver"] == "новый"
        assert cfg["profiles"]["prompter"] == helpers.CONFIG["profiles"]["prompter"]
        assert cfg["profiles"]["reviewer"] == helpers.CONFIG["profiles"]["reviewer"]

        # Неизменённый owner-ключ, присланный формой, подтверждения не требует.
        status, data = post(url, {"action": "save_config", "config": {
            "profiles": cfg["profiles"], "board": "board2"}})
        assert status == 200 and data["ok"] is True, data
        cfg = json.loads(path.read_text(encoding="utf-8"))
        assert cfg["board"] == "board2"

        status, data = post(url, {"action": "preview_config", "config": {
            "profiles": {"driver": "x"}}})
        assert status == 200 and data["ok"] is True and data["owner"] == ["profiles"]
        assert "profiles" in data["diff"]
        status, data = post(url, {"action": "preview_config", "config": {
            "board": cfg["board"]}})
        assert status == 200 and data["ok"] is True and data["owner"] == []


def test_close_finding_requires_fact_and_closes_row(tmp_path: Path, isolated_hermes_home: Path,
                                                    hermes_stub: Path, monkeypatch):
    """T3: пустой факт → 400; с фактом → строка `закрыто` в реестре, `/api/step` её отдаёт."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    root = install_project(tmp_path / "ui-project", board="uiboard")
    registry = root / "docs" / "reviews" / "step-1-S1-findings.md"
    registry.write_bytes(REGISTRY.encode("utf-8"))
    before = registry.read_bytes()
    with running(root) as (url, _httpd):
        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F2", "fact": "   "})
        assert status == 400 and data["ok"] is False
        assert "факт" in data["error"].lower()
        assert registry.read_bytes() == before

        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F2"})
        assert status == 400 and data["ok"] is False
        assert "факт" in data["error"].lower()
        assert registry.read_bytes() == before

        # Поле `status` запроса вне словаря `закрыто | принято` — отказ, реестр цел.
        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F1", "fact": "текст", "status": "не блокирует"})
        assert status == 400 and data["ok"] is False
        assert "статус" in data["error"]
        assert registry.read_bytes() == before

        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F2", "fact": "правка в gate.py, гейт зелёный",
                                  "status": "закрыто"})
        assert status == 200 and data["ok"] is True, data
        rows = data["findings"]["rows"]
        closed = next(row for row in rows if row["id"] == "F2")
        assert closed["status"] == "закрыто"
        text = registry.read_text(encoding="utf-8")
        f2_line = next(line for line in text.splitlines() if line.startswith("| F2"))
        assert "закрыто" in f2_line and "правка в gate.py, гейт зелёный" in f2_line
        f1_line = next(line for line in text.splitlines() if line.startswith("| F1"))
        assert "не блокирует" in f1_line

        status, data = get(url + "/api/step?plan=1&id=S1")
        assert status == 200 and data["ok"] is True, data
        step_findings = data["step_findings"]
        assert step_findings["exists"] is True and isinstance(step_findings["rows"], list)
        shown = next(row for row in step_findings["rows"] if row["id"] == "F2")
        assert shown["status"] == "закрыто"

        # Строка `не блокирует` закрывается фактом: движок отказывает только `закрыто`/`принято`.
        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F1", "fact": "решено владельцем",
                                  "status": "закрыто"})
        assert status == 200 and data["ok"] is True, data
        text = registry.read_text(encoding="utf-8")
        f1_line = next(line for line in text.splitlines() if line.startswith("| F1"))
        assert "закрыто" in f1_line and "решено владельцем" in f1_line

    html = page()
    for needle in ('id="step-findings-registry"', 'id="finding-dialog"', 'id="finding-fact"',
                   'id="finding-status"', "Закрыть фактом", 'data-action="finding-close"',
                   'action: "close_finding"', "stepFindingsHtml(", "step_findings",
                   "window.__preview"):
        assert needle in html, needle


def test_close_finding_in_preview_is_403(tmp_path: Path, isolated_hermes_home: Path,
                                         hermes_stub: Path, monkeypatch):
    """T4: в предпросмотре закрытие находки — 403, прочие действия — прежний 400."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    root = install_project(tmp_path / "ui-project", board="uiboard")
    registry = root / "docs" / "reviews" / "step-1-S1-findings.md"
    registry.write_bytes(REGISTRY.encode("utf-8"))
    before = registry.read_bytes()
    with running(root, preview=True) as (url, _httpd):
        status, data = post(url, {"action": "close_finding", "plan": "1", "step": "S1",
                                  "finding": "F2", "fact": "текст"})
        assert status == 403 and data["ok"] is False
        assert "предпросмотр" in data["error"]
        assert registry.read_bytes() == before

        status, data = post(url, {"action": "answer", "plan": "1", "step": "S1",
                                  "question": "Q1", "choice": "A"})
        assert status == 400 and data["ok"] is False
        assert "предпросмотр" in data["error"]


def test_attention_lists_problems_from_all_projects(tmp_path: Path,
                                                    isolated_hermes_home: Path,
                                                    hermes_stub: Path, monkeypatch):
    """T5: «Требует внимания» — строки всех проектов реестра; отказ диспетчера не роняет снимок."""
    alpha = install_project(tmp_path / "alpha", board="uiboard")
    beta = install_project(tmp_path / "beta", board="otherboard")
    write_registry(isolated_hermes_home, [
        {"id": "alpha", "name": "Альфа", "root": str(alpha)},
        {"id": "beta", "name": "Бета", "root": str(beta)},
    ])

    def stop_flag(root: Path, plan_id: str, reason: str) -> Path:
        path = root / ".pipeline" / "state" / f"plan_{plan_id}_stop.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"plan": plan_id, "kind": "incident", "code": "gate_stop",
                                    "reason": reason, "at": "17.12.2026 10:00:00"},
                                   ensure_ascii=False), encoding="utf-8")
        return path

    stop_flag(alpha, "1", "стоп альфы")
    stop_flag(beta, "2", "стоп беты")
    health = beta / ".pipeline" / "state" / "health.json"
    health.write_text(json.dumps({"stops": [
        {"plan": "3", "step": "S1", "code": "health_stop", "kind": "incident",
         "reason": "стоп плана 3 из health", "at": "17.12.2026 10:00:00", "owner": False},
        {"plan": "2", "step": "S1", "code": "dup", "kind": "owner",
         "reason": "дубль стопа беты", "at": "17.12.2026 10:00:00", "owner": True},
    ]}, ensure_ascii=False), encoding="utf-8")
    snapshot.clear_cache()
    panel_pause.clear_cache()
    ui_server.disp.clear_cache()
    with running(alpha) as (url, _httpd):
        status, data = get(url + "/api/snapshot")
        assert status == 200
        attention = data["attention"]
        assert attention["available"] is True
        items = attention["items"]
        assert isinstance(items, list) and items
        assert {item["project"] for item in items} == {"alpha", "beta"}
        for item in items:
            assert isinstance(item.get("text"), str) and item["text"]
            assert isinstance(item.get("code"), str)
        assert attention["total"] == len(items)
        assert "2" in attention["note"]
        beta_health = [item for item in items
                       if item["project"] == "beta" and item["kind"] == "health"]
        assert any(item["address"] == "3" for item in beta_health)
        assert not any(item["address"] == "2" for item in beta_health)

        def boom(_rows):
            raise RuntimeError("сломан тест")

        monkeypatch.setattr(ui_server.disp, "build", boom)
        ui_server.disp.clear_cache()
        snapshot.clear_cache()
        status, data = get(url + "/api/snapshot")
        assert status == 200
        attention = data["attention"]
        assert attention["available"] is False
        assert "нет данных" in attention["note"] and "сломан" in attention["note"]
        assert isinstance(attention["items"], list)

    html = page()
    for needle in ('id="attention"', "function renderAttention(", "renderAttention(data)",
                   "data.attention", 'paintSection("attention-rows"'):
        assert needle in html, needle
    body = block(html, "function renderAttention(", "\n}\n")
    assert ".innerHTML =" not in body


def test_commit_diff_markup_has_add_and_del_classes():
    """T6: дифф коммита разбирается построчно и подсвечивается классами diff-add/diff-del."""
    html = page()
    assert html.count("diff-add") >= 2
    assert html.count("diff-del") >= 2
    assert html.count("function diffHtml(") == 1
    body = block(html, "function diffHtml(", "\n}\n")
    for needle in ("diff-add", "diff-del", "diff-hunk", "diff-plain", "esc("):
        assert needle in body, needle
    step = block(html, "function renderStep(", "\n}\n")
    assert "diffHtml(" in step and "commit.diff" in step
    assert '$("step-commit-diff").textContent' not in step
    assert 'id="step-commit-diff"' in html


def test_ui_has_card_link_and_plans_sort():
    """T7: ссылка на карточку из строки роли (#dispatcher?card=…) и сортировка планов."""
    html = page()
    for needle in ('href="#dispatcher?card=', 'data-action="card-open"', "data-card-open=",
                   "function showCard(", "hashchange", "dispCardFilter", 'id="disp-card-note"',
                   'id="disp-card-clear"', 'id="plans-sort"', "function sortPlansTab("):
        assert needle in html, needle
    assert html.count("function showCard(") == 1
    assert html.count("function sortPlansTab(") == 1
    options = block(html, 'id="plans-sort"', "</select>")
    for value in ("number", "closed-desc", "state", "project"):
        assert f'value="{value}"' in options, value
    dispatcher = block(html, "function renderDispatcher(", "async function dispAction(")
    for needle in ("row.current", "dispCardLinks(", "dispCardFilter", "disp-card-current"):
        assert needle in dispatcher, needle
    attention = block(html, "function renderAttention(", "\n}\n")
    assert "card-open" in attention
    filter_block = block(html, "function filterPlansTab(", "function renderPlansTab(")
    assert "classList" not in filter_block
    plans_tab = block(html, "function renderPlansTab(", "function sortPlansTab(")
    assert "sortPlansTab()" in plans_tab
    card = block(html, "function planCard(", "function planActions(")
    assert "data-closed=" in card
