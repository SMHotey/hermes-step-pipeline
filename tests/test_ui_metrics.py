# -*- coding: utf-8 -*-
"""Витрина `/api/metrics` и предупреждения о медленных запросах (план 27, шаг S1).

Пять случаев договора шага: состав полей и рост счётчика маршрута (T1), попадания
TTL-кэша `/api/step` (T2), рост `engine_runs` после тика (T3), медленный запрос
считается и пишется в журнал (T4), чужой `Host` у витрины получает 403 (T5).

Стенд — `install_project` из `tests/helpers.py`: проект с копией движка, планом и
бордой-заглушкой. Счётчики кэшей `snapshot` и `dispatcher` модульные и живут с начала
процесса: проверяются приращения, не абсолютные числа. Запись метрики запроса идёт
после отправки ответа, поэтому эффект ожидается коротким циклом с пределом.
"""
from __future__ import annotations

import json
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
from step_pipeline import dispatcher  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_server  # noqa: E402

REQUEST_TIMEOUT = 120.0
WAIT_SECONDS = 2.0
WAIT_STEP = 0.01


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка, строк планов и диспетчера — состояние процесса: между тестами их обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    dispatcher.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()
    dispatcher.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    """Сервер панели на свободном порту петли: своя копия образца `tests/test_ui_server.py`."""
    root = install_project(tmp_path / "ui-metrics-project", board="metricsboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    try:
        yield {"url": f"http://127.0.0.1:{port}", "port": port, "root": root,
               "db": hermes_stub, "httpd": httpd,
               "state": httpd.RequestHandlerClass.state}
    finally:
        ui_server.close_server(httpd)


def get(url: str, headers: dict | None = None) -> tuple[int, dict]:
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def get_raw(url: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """GET с заголовками: коды ошибок приходят HTTPError'ом. Заголовки — в нижнем регистре."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return (response.status, {k.lower(): v for k, v in response.headers.items()},
                    response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def post(url: str, payload: dict) -> tuple[int, dict]:
    """POST действия панели: JSON и Content-Type, как страница панели."""
    data = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(url, data=data,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def nonneg_int(value: object) -> bool:
    """Целое неотрицательное число (bool — не число метрики)."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def wait_metrics(url: str, predicate) -> dict | None:
    """Дождаться метрики после ответа: запись идёт после отправки, поэтому с пределом."""
    deadline = time.monotonic() + WAIT_SECONDS
    while True:
        _, data = get(url + "/api/metrics")
        if predicate(data):
            return data
        if time.monotonic() >= deadline:
            return None
        time.sleep(WAIT_STEP)


def test_metrics_payload_and_route_count_grows(server):
    url = server["url"]
    code, data = get(url + "/api/metrics")
    assert code == 200
    assert data["ok"] is True
    assert data["slow_threshold_ms"] == ui_server.METRICS_SLOW_MS == 500
    assert isinstance(data["routes"], dict)
    assert set(data["caches"]) == {"snapshot", "step", "projects", "dispatcher"}
    for name in ("snapshot", "step", "projects", "dispatcher"):
        row = data["caches"][name]
        assert nonneg_int(row["hits"]) and nonneg_int(row["misses"])
    for field in ("cache_hits", "cache_misses", "engine_runs", "sse_clients",
                  "sse_clients_peak", "jobs_active", "jobs_total", "slow_requests"):
        assert nonneg_int(data[field]), field
    assert data["cache_hits"] == sum(row["hits"] for row in data["caches"].values())
    assert data["cache_misses"] == sum(row["misses"] for row in data["caches"].values())
    before = int((data["routes"].get("GET /api/health") or {}).get("count") or 0)
    code, health = get(url + "/api/health")
    assert code == 200 and health["ok"] is True

    def grown(changed: dict) -> bool:
        row = (changed.get("routes") or {}).get("GET /api/health") or {}
        return row.get("count") == before + 1

    after = wait_metrics(url, grown)
    assert after is not None
    row = after["routes"]["GET /api/health"]
    assert set(row) == {"count", "total_ms", "max_ms", "last_ms"}
    assert all(nonneg_int(row[key]) for key in row)
    assert row["count"] >= 1
    assert row["total_ms"] >= row["max_ms"] >= row["last_ms"]


def test_cache_hits_grow_on_repeated_step_request(server):
    url = server["url"]
    code, before = get(url + "/api/metrics")
    assert code == 200
    start = before["caches"]["step"]
    code, first = get(url + "/api/step?plan=1&id=S1")
    assert code == 200 and first["ok"] is True
    mid = wait_metrics(url, lambda m: m["caches"]["step"]["misses"] == start["misses"] + 1)
    assert mid is not None
    code, second = get(url + "/api/step?plan=1&id=S1")
    assert code == 200 and second["ok"] is True
    after = wait_metrics(
        url, lambda m: m["caches"]["step"]["hits"] == mid["caches"]["step"]["hits"] + 1)
    assert after is not None
    assert after["cache_hits"] > mid["cache_hits"]


def test_engine_runs_grow_on_tick(server):
    url = server["url"]
    code, before = get(url + "/api/metrics")
    assert code == 200
    code, result = post(url + "/api/action", {"action": "tick"})
    assert code == 200 and result["ok"] is True
    after = wait_metrics(url, lambda m: m["engine_runs"] > before["engine_runs"])
    assert after is not None


def test_slow_request_counted_and_logged(server, monkeypatch):
    url = server["url"]
    code, before = get(url + "/api/metrics")
    assert code == 200
    real = time.perf_counter
    clock = iter([100.0, 100.64])
    monkeypatch.setattr(ui_server, "perf_counter", lambda: next(clock, real))
    code, step = get(url + "/api/step?plan=1&id=S1")
    monkeypatch.setattr(ui_server, "perf_counter", real)
    assert code == 200 and step["ok"] is True

    def logged() -> bool:
        return any("медленный запрос: GET /api/step 640 мс" in line
                   for line in server["state"].tail())

    deadline = time.monotonic() + WAIT_SECONDS
    while not logged() and time.monotonic() < deadline:
        time.sleep(WAIT_STEP)
    assert logged()

    def slow(changed: dict) -> bool:
        row = (changed.get("routes") or {}).get("GET /api/step") or {}
        return (changed.get("slow_requests") == before["slow_requests"] + 1
                and row.get("last_ms") == 640)

    after = wait_metrics(url, slow)
    assert after is not None
    assert after["routes"]["GET /api/step"]["last_ms"] == 640


def test_metrics_rejects_foreign_host(server):
    url = server["url"]
    port = server["port"]
    code, _, body = get_raw(url + "/api/metrics", {"Host": f"evil.example:{port}"})
    assert code == 403
    payload = json.loads(body.decode("utf-8") or "{}")
    assert payload.get("ok") is False
    assert "чужой Host" in str(payload.get("error") or "")
    assert "routes" not in payload and "engine_runs" not in payload
    code, _, body = get_raw(url + "/api/metrics", {"Host": f"localhost:{port}"})
    assert code == 200
    payload = json.loads(body.decode("utf-8") or "{}")
    assert payload.get("ok") is True
