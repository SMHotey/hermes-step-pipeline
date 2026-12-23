# -*- coding: utf-8 -*-
"""Единый guard панели: Host, Origin, Sec-Fetch-Site и отказ стартовать вне петли (план 25, S5).

Семь случаев договора плана 25 §S5:
T1 — чужой `Host` на `/api/snapshot`, `/api/file`, `/` и `/api/health` даёт 403 и ни данных
     проекта, ни страницы;
T2 — три разрешённые формы `Host` (`127.0.0.1:порт`, `localhost:порт`, `[::1]:порт`) — 200;
T3 — GET с чужим `Origin` или cross-site `Sec-Fetch-Site` — 403, свой — 200;
T4 — POST сохраняет прежние проверки: метка панели, чужой `Host`, успешный путь с меткой;
T5 — `make_server`/`serve` отказываются поднимать сервер вне петли (`ValueError`,
     `busy_version` не зван);
T6 — `cmd_ui` (`hermes pipeline ui --host 0.0.0.0`) печатает ошибку и возвращает код 2
     в обоих режимах (`--detach` и без него);
T7 — запросы на петлю (urllib ставит `Host: 127.0.0.1:порт`) работают как раньше.

Стенд — свой по образцу `tests/test_ui_metrics.py`: `install_project`, `make_server(port=0)`,
поток `serve_forever` до запросов, `close_server` в `finally`; `hermes_stub` обязателен —
без него борда читается из профиля, а не из временной sqlite теста.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
from step_pipeline import dispatcher, plan_mode  # noqa: E402
import cli  # noqa: E402
import panel_pause  # noqa: E402
import snapshot  # noqa: E402
import ui_control  # noqa: E402
import ui_server  # noqa: E402

REQUEST_TIMEOUT = 120.0


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка, строк планов и диспетчера — состояние процесса: между тестами обнуляем."""
    snapshot.clear_cache()
    panel_pause.clear_cache()
    dispatcher.clear_cache()
    yield
    snapshot.clear_cache()
    panel_pause.clear_cache()
    dispatcher.clear_cache()


@pytest.fixture()
def server(tmp_path: Path, hermes_stub: Path):
    """Сервер панели на свободном порту петли: своя копия образца `test_ui_metrics.py`."""
    root = install_project(tmp_path / "ui-guard-project", board="guardboard")
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    port = httpd.server_address[1]
    try:
        yield {"url": f"http://127.0.0.1:{port}", "port": port, "root": root}
    finally:
        ui_server.close_server(httpd)


def get_raw(url: str, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """GET с заголовками: коды ошибок приходят HTTPError'ом. Заголовки — в нижнем регистре."""
    request = urllib.request.Request(url, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return (response.status, {k.lower(): v for k, v in response.headers.items()},
                    response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def post_raw(url: str, payload: dict, headers: dict | None = None) -> tuple[int, dict, bytes]:
    """POST с JSON-телом: переданные заголовки перекрывают умолчание `Content-Type`."""
    merged = {"Content-Type": "application/json"}
    merged.update(headers or {})
    request = urllib.request.Request(url, data=json.dumps(payload).encode("utf-8"),
                                     headers=merged)
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
            return (response.status, {k.lower(): v for k, v in response.headers.items()},
                    response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def as_json(body: bytes) -> dict:
    return json.loads(body.decode("utf-8") or "{}")


def test_foreign_host_gets_no_project_data_on_get_routes(server):
    """T1: чужой Host на четырёх маршрутах — 403, короткое тело без данных проекта."""
    url, port, root = server["url"], server["port"], server["root"]
    headers = {"Host": f"evil.example:{port}"}
    for path in ("/api/snapshot", "/api/file?path=pipeline.json", "/", "/api/health"):
        code, _, body = get_raw(url + path, headers)
        assert code == 403, path
        assert len(body) < 300, path
        payload = as_json(body)
        assert payload.get("ok") is False, path
        assert "чужой Host" in str(payload.get("error") or ""), path
        for key in ("plans", "ui_sha", "text", "version", "root"):
            assert key not in payload, (path, key)
        text = body.decode("utf-8", errors="replace")
        assert str(root) not in text, path
        assert "<html" not in text.lower() and "doctype" not in text.lower(), path


def test_three_allowed_host_forms_get_200(server):
    """T2: три формы петли в Host — 200 и версия плагина в теле."""
    url, port = server["url"], server["port"]
    for host in (f"127.0.0.1:{port}", f"localhost:{port}", f"[::1]:{port}"):
        code, _, body = get_raw(url + "/api/health", {"Host": host})
        assert code == 200, host
        payload = as_json(body)
        assert payload.get("ok") is True, host
        assert str(payload.get("version") or "").strip(), host


def test_get_from_foreign_origin_or_cross_site_is_403(server):
    """T3: GET с чужим Origin или cross-site Sec-Fetch-Site — 403; свой Origin — 200."""
    url, port = server["url"], server["port"]
    host = f"127.0.0.1:{port}"
    code, _, body = get_raw(url + "/api/health", {"Host": host, "Origin": "http://evil.example"})
    assert code == 403
    assert "чужой Origin" in str(as_json(body).get("error") or "")
    for origin in (f"http://127.0.0.1:{port}", f"http://localhost:{port}"):
        code, _, _ = get_raw(url + "/api/health", {"Host": host, "Origin": origin})
        assert code == 200, origin
    code, _, body = get_raw(url + "/api/health", {"Host": host, "Sec-Fetch-Site": "cross-site"})
    assert code == 403
    assert "Sec-Fetch-Site" in str(as_json(body).get("error") or "")
    code, _, _ = get_raw(url + "/api/health", {"Host": host, "Sec-Fetch-Site": "same-origin"})
    assert code == 200


def test_post_guard_is_one_and_keeps_panel_checks(server):
    """T4: POST — прежние 403 без метки панели, чужой Host и успешный путь с меткой."""
    url, port, root = server["url"], server["port"], server["root"]
    mode_file = plan_mode.state_file(root)
    host = f"127.0.0.1:{port}"
    payload = {"on": False}
    code, _, body = post_raw(url + "/api/plan-mode", payload, {"Host": host})
    assert code == 403
    assert "X-Pipeline-Panel" in str(as_json(body).get("error") or "")
    assert not mode_file.exists()
    code, _, body = post_raw(url + "/api/plan-mode", payload,
                             {"Host": f"evil.example:{port}", "Origin": "http://evil.example",
                              "X-Pipeline-Panel": "1"})
    assert code == 403
    assert "чужой Host" in str(as_json(body).get("error") or "")
    assert not mode_file.exists()
    code, _, body = post_raw(url + "/api/plan-mode", payload,
                             {"Host": host, "Origin": f"http://127.0.0.1:{port}",
                              "Sec-Fetch-Site": "same-origin", "X-Pipeline-Panel": "1"})
    assert code == 200
    assert as_json(body).get("ok") is True
    assert mode_file.exists()


def test_make_server_and_serve_refuse_non_loopback_host(tmp_path: Path, hermes_stub: Path,
                                                       monkeypatch):
    """T5: сервер вне петли не поднимается; busy_version не зван; петля работает."""
    root = install_project(tmp_path / "ui-guard-loopback", board="guardboard")
    busy_calls: list[tuple] = []

    def fake_busy(host, port):
        busy_calls.append((host, port))
        return None

    monkeypatch.setattr(ui_server, "busy_version", fake_busy)
    with pytest.raises(ValueError) as make_exc:
        ui_server.make_server(root, host="0.0.0.0", port=0)
    assert "UI слушает только петлю" in str(make_exc.value)
    assert "прокси/Tailscale" in str(make_exc.value)
    with pytest.raises(ValueError) as serve_exc:
        ui_server.serve(root, host="0.0.0.0", port=0, open_browser=False)
    assert "UI слушает только петлю" in str(serve_exc.value)
    assert "прокси/Tailscale" in str(serve_exc.value)
    assert busy_calls == []
    httpd = ui_server.make_server(root, host="127.0.0.1", port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        assert httpd.server_address[0] == "127.0.0.1"
        assert httpd.server_address[1] != 0
    finally:
        ui_server.close_server(httpd)


def test_cli_ui_refuses_non_loopback_host_with_code_2(tmp_path: Path, hermes_stub: Path,
                                                       monkeypatch, capsys):
    """T6: `hermes pipeline ui --host 0.0.0.0` — код 2, текст в stderr, старт не зван."""
    root = install_project(tmp_path / "ui-guard-cli", board="guardboard")
    calls: list[str] = []

    def refuse(*args, **kwargs):
        calls.append("called")
        raise AssertionError("ui_control.start и ui_server.serve вне петли не вызываются")

    monkeypatch.setattr(ui_control, "start", refuse)
    monkeypatch.setattr(ui_server, "serve", refuse)
    for detach in (True, False):
        args = argparse.Namespace(project=str(root), port=0, host="0.0.0.0",
                                  no_open=True, detach=detach, stop=False)
        assert cli.cmd_ui(args) == 2
        err = capsys.readouterr().err
        assert "ошибка:" in err
        assert "UI слушает только петлю" in err
        assert "прокси/Tailscale" in err
    assert calls == []


def test_localhost_requests_still_work(server):
    """T7: запросы на петлю (Host по умолчанию от urllib) отвечают как раньше."""
    url, port = server["url"], server["port"]
    code, _, body = get_raw(url + "/api/health")
    assert code == 200 and as_json(body).get("ok") is True
    code, headers, _ = get_raw(url + "/")
    assert code == 200
    assert headers.get("content-type", "").startswith("text/html")
    code, _, body = get_raw(url + "/api/snapshot?plan=1")
    assert code == 200
    payload = as_json(body)
    assert payload.get("ok") is True and "plans" in payload
    code, _, body = get_raw(url + "/api/file?path=pipeline.json")
    assert code == 200
    payload = as_json(body)
    assert payload.get("ok") is True and "text" in payload
    code, _, _ = get_raw(url + "/api/health", {"Host": f"localhost:{port}"})
    assert code == 200
    code, _, body = post_raw(url + "/api/action", {"action": "stop", "reason": "guard"})
    assert code == 200 and as_json(body).get("ok") is True
