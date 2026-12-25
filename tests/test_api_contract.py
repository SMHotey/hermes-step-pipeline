# -*- coding: utf-8 -*-
"""Контрактные тесты HTTP API панели (план 27, шаг S7).

Десять GET-маршрутов обязаны отдавать JSON-объект с ровно тем набором ключей верхнего
уровня, что записан в `SCHEMAS`: лишний или пропавший ключ — падение с готовым диффом
(`missing=… extra=…`). Наборы сняты фактическими ответами на этом дереве (шаг 27-S7);
ключ `update` в `/api/snapshot` появляется только при непустом `state.update_info`, у
тестового сервера его нет.
"""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

REQUEST_TIMEOUT = 120.0

#: Маршрут → ожидаемый набор ключей верхнего уровня (снято фактическими ответами
#: на этом дереве, шаг 27-S7).
SCHEMAS: dict[str, frozenset[str]] = {
    "/api/snapshot": frozenset({
        "answer_timeout", "attention", "autostart", "board", "cards", "contract", "cycle",
        "decision", "drafts", "driven", "errors", "events", "git", "health", "installed",
        "jobs", "journal", "last_build_at", "load", "log", "metrics", "notify", "ok",
        "overview", "package", "pause", "plan", "plan_mode", "plans", "preview", "profiles",
        "progress", "project", "project_id", "questions", "quiet_hours", "require_prompt",
        "roles", "rollout", "root", "runtimes", "stage", "status", "stop", "telegram",
        "ui_sha", "version",
    }),
    "/api/step": frozenset({
        "cards", "commit", "contract", "hold", "limit", "ok", "plan", "plan_findings",
        "plan_review", "progress", "prompt", "review", "roles", "runs", "stages", "step",
        "step_findings", "step_roles", "times", "title",
    }),
    "/api/projects": frozenset({"default", "ok", "preview", "projects"}),
    "/api/dispatcher": frozenset({
        "generated_at", "ok", "problems", "processes", "profiles", "totals", "window_hours",
    }),
    "/api/metrics": frozenset({
        "cache_hits", "cache_misses", "caches", "engine_runs", "jobs_active", "jobs_total",
        "ok", "routes", "slow_requests", "slow_threshold_ms", "sse_clients",
        "sse_clients_peak",
    }),
    "/api/health": frozenset({"ok", "root", "version", "ui_sha"}),
    "/api/notify": frozenset({
        "deliveries", "error", "global", "kinds", "note", "ok", "projects",
    }),
    "/api/config": frozenset({
        "backup", "config", "errors", "ok", "path", "preview", "project", "sha256",
    }),
    "/api/checks": frozenset({
        "busy", "checked_at", "critical", "lint", "notes", "ok", "problems",
    }),
    "/api/setup": frozenset({
        "enabled", "next", "ok", "preview", "project", "steps", "values",
    }),
}

#: Параметры запроса к маршруту (пусто — без параметров).
QUERIES = {
    "/api/step": "?plan=1&id=S1",
}


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка и планов — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "api-contract", board="uiboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        yield {"url": url, "root": root, "db": hermes_stub, "httpd": httpd,
               "state": httpd.RequestHandlerClass.state}
    finally:
        ui_server.close_server(httpd)


def get(url: str) -> tuple[int, dict]:
    """GET без gzip: тело разбирается как JSON, ошибки — тоже JSON."""
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8") or "{}"
        return exc.code, json.loads(body)


def test_schema_lists_ten_routes():
    """Схема покрывает ровно десять маршрутов, у каждого непустой набор ключей."""
    assert len(SCHEMAS) == 10, sorted(SCHEMAS)
    for route, keys in SCHEMAS.items():
        assert keys, f"{route}: набор ключей пуст — снять ответ и вписать"


def test_top_level_keys_match_schema(server):
    """Каждый маршрут — 200 и JSON-объект с ровно набором ключей схемы."""
    for route, expected in SCHEMAS.items():
        status, body = get(server["url"] + route + QUERIES.get(route, ""))
        assert status == 200, f"{route}: статус {status}, тело {body}"
        assert isinstance(body, dict), f"{route}: тело не объект JSON"
        missing = expected - set(body)
        extra = set(body) - expected
        assert not missing and not extra, f"{route}: missing={sorted(missing)} extra={sorted(extra)}"


def test_step_route_requires_plan_and_id(server):
    """Граница: `/api/step` без `plan` и `id` — 400 с ключом `ok: false`."""
    status, body = get(server["url"] + "/api/step")
    assert status == 400, body
    assert body.get("ok") is False


def test_unknown_route_gives_404_json(server):
    """Граница: неизвестный маршрут — 404 и JSON-объект, а не HTML."""
    status, body = get(server["url"] + "/api/no-such-route")
    assert status == 404, body
    assert body.get("ok") is False
