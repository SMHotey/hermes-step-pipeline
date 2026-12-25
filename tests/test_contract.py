# -*- coding: utf-8 -*-
"""Машинный контракт плагин↔движок (план 27, шаг S6): один файл, три источника.

Четыре случая договора шага:

T1 — контракт плагина совпадает со словарями движка и панели, `protocol == 1`,
     копия `.pipeline/contract.json` равна контракту плагина, повтор ничего не копирует;
T2 — изменение словаря в одном месте (копия контракта в `tmp_path`) ловится одним
     сравнивателем `contract_mismatches` и называет ключ;
T3 — чужой или битый протокол проекта: движок не стартует (`ConfigError`, код 2, без
     трейсбека), панель держит проект только на чтение (409 на действия и планы, строка
     в журнале и поле в снимке);
T4 — проект без `contract.json`: движок и панель работают как прежде.

Стенд — `tmp_path` и `helpers`; настоящий файл контракта в репозитории тест не пишет.
"""
from __future__ import annotations

import copy
import gzip
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import helpers  # noqa: E402  (загружает плагин и алиасы модулей)
from step_pipeline import dispatcher, setup_flow, ui_server
from step_pipeline import project as proj
from step_pipeline.engine import config as engine_config
from step_pipeline.engine import gate as engine_gate

#: Порядок десяти ключей контракта — как в плане шага.
CONTRACT_KEYS = ["protocol", "roles", "runtimes_defaults", "risk_gate_modes",
                 "prompt_review_modes", "budget_roles", "budget_fields", "config_keys",
                 "role_defaults", "status_labels"]
#: Поля словаря `state_contract`.
CONTRACT_FIELDS = {"plugin_protocol", "project_protocol", "status", "read_only", "message"}
TIMEOUT = 120.0


def contract_mismatches(contract: dict, project_contract: dict | None = None) -> list[str]:
    """Один сравнитель контракта с движком, панелью и (если передан) копией проекта."""
    out: list[str] = []
    data = contract if isinstance(contract, dict) else {}

    def same(name: str, got: object, expected: object) -> None:
        if got != expected:
            out.append(f"{name}: {got!r} != {expected!r}")

    same("protocol", data.get("protocol"), engine_config.PROTOCOL)
    same("roles", data.get("roles"), engine_config.DEFAULTS["profiles"])
    same("runtimes_defaults", data.get("runtimes_defaults"),
         engine_config.DEFAULTS["runtimes"])
    same("risk_gate_modes", tuple(data.get("risk_gate_modes") or ()),
         engine_config.RISK_GATE_MODES)
    same("prompt_review_modes", tuple(data.get("prompt_review_modes") or ()),
         engine_config.PROMPT_REVIEW_MODES)
    same("budget_roles", tuple(data.get("budget_roles") or ()),
         engine_config.BUDGET_ROLES)
    same("budget_fields", tuple(data.get("budget_fields") or ()),
         engine_config.BUDGET_FIELDS)
    same("config_keys", tuple(data.get("config_keys") or ()), ui_server.CONFIG_KEYS)
    same("runtimes_keys", tuple(data.get("runtimes_defaults") or ()),
         ui_server.RUNTIME_KEYS)
    same("role_defaults", data.get("role_defaults"), dispatcher.ROLE_DEFAULTS)
    same("status_labels", data.get("status_labels"), engine_gate.STATE_LABELS)
    same("risk_gate_modes (plugin)", tuple(data.get("risk_gate_modes") or ()),
         ui_server.RISK_GATE_MODES)
    same("prompt_review_modes (plugin)", tuple(data.get("prompt_review_modes") or ()),
         ui_server.PROMPT_REVIEW_MODES)
    same("budget_roles (plugin)", tuple(data.get("budget_roles") or ()),
         ui_server.BUDGET_ROLES)
    same("budget_fields (plugin)", tuple(data.get("budget_fields") or ()),
         ui_server.BUDGET_FIELDS)
    if project_contract is not None:
        for key in CONTRACT_KEYS:
            same(f"project.{key}", project_contract.get(key), data.get(key))
    return out


def _plugin_contract() -> dict:
    return json.loads((proj.PLUGIN_DIR / "contract.json").read_text(encoding="utf-8"))


def _start_server(root: Path):
    httpd = ui_server.make_server(root, port=0)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}"


def _get(url: str) -> tuple[int, dict]:
    try:
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            raw = response.read()
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if (exc.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, json.loads(raw.decode("utf-8") or "{}")


def _post(url: str, route: str, payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"{url}{route}", data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 ui_server.PANEL_HEADER: ui_server.PANEL_HEADER_VALUE})
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            raw = response.read()
            if (response.headers.get("Content-Encoding") or "").lower() == "gzip":
                raw = gzip.decompress(raw)
            return response.status, json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        if (exc.headers.get("Content-Encoding") or "").lower() == "gzip":
            raw = gzip.decompress(raw)
        return exc.code, json.loads(raw.decode("utf-8") or "{}")


def test_contract_matches_engine_plugin_and_project(tmp_path: Path) -> None:
    """T1: контракт плагина согласован с движком и панелью, копия — та же."""
    data = _plugin_contract()

    assert list(data) == CONTRACT_KEYS, list(data)
    assert data["protocol"] == 1 == engine_config.PROTOCOL
    assert contract_mismatches(data) == []

    root = tmp_path / "copy"
    (root / ".pipeline").mkdir(parents=True)
    copied = setup_flow.copy_engine(root, force=False)

    assert ".pipeline/contract.json" in copied, copied
    target = root / ".pipeline" / "contract.json"
    assert target.read_bytes() == (proj.PLUGIN_DIR / "contract.json").read_bytes()
    project_contract = json.loads(target.read_text(encoding="utf-8"))
    assert contract_mismatches(data, project_contract=project_contract) == []
    assert setup_flow.copy_engine(root, force=False) == []


def test_dict_drift_in_one_place_is_caught() -> None:
    """T2: правка одного словаря в копии контракта ловится и называет ключ."""
    data = _plugin_contract()
    bad = copy.deepcopy(data)
    bad["risk_gate_modes"].append("strict")

    found = contract_mismatches(bad)

    assert found, "расхождение словаря не найдено"
    assert any("risk_gate_modes" in line for line in found), found
    assert contract_mismatches(data) == []


def test_foreign_protocol_stops_engine_and_locks_panel(tmp_path: Path, hermes_stub: Path
                                                        ) -> None:
    """T3: чужой или битый протокол проекта — движок кодом 2 без трейсбека, панель только читает."""
    root = helpers.install_project(tmp_path / "proto")
    (root / ".pipeline" / "contract.json").write_text(
        json.dumps({"protocol": 2}), encoding="utf-8")

    res = helpers.run_gate(root, "--status")
    assert res.returncode == 2, res
    assert "протокол 2, ожидался 1" in res.stderr, res.stderr

    httpd, url = _start_server(root)
    try:
        status, data = _get(url + "/api/snapshot")
        assert status == 200, data
        contract = data["contract"]
        assert set(contract) == CONTRACT_FIELDS, contract
        assert contract["status"] == "mismatch", contract
        assert contract["read_only"] is True
        assert contract["plugin_protocol"] == 1
        assert contract["project_protocol"] == 2
        assert "протокол 2, ожидался 1" in contract["message"]
        assert any("контракт" in line and "протокол 2" in line for line in data["log"])

        config_path = root / "pipeline.json"
        before = config_path.read_bytes()
        status, refused = _post(url, "/api/action",
                                {"action": "save_config", "config": {"max_fix_rounds": 4}})
        assert status == 409, refused
        assert refused["ok"] is False
        assert "протокол 2" in refused["error"]
        assert config_path.read_bytes() == before

        status, mode = _post(url, "/api/plan-mode", {"on": True})
        assert status == 409, mode

        status, view = _get(url + "/api/config")
        assert status == 200 and view["ok"] is True, view
    finally:
        ui_server.close_server(httpd)

    # Битый контракт проекта — тот же чистый отказ движка (`ошибка: …`, код 2), что и чужой
    # протокол: ошибка разбора не вылезает трейсбеком из импорта `engine/config.py`.
    contract_path = root / ".pipeline" / "contract.json"
    for broken_text in ("{not json", '{"protocol": "1"}'):
        contract_path.write_text(broken_text, encoding="utf-8")
        res = helpers.run_gate(root, "--status")
        assert res.returncode == 2, res
        assert "ошибка:" in res.stderr, res.stderr
        assert "Traceback" not in res.stderr, res.stderr
        state = ui_server.state_contract(root)
        assert state["status"] == "invalid" and state["read_only"] is True, state
        assert ".pipeline/contract.json" in state["message"], state


def test_project_without_contract_works_as_before(tmp_path: Path, hermes_stub: Path
                                                  ) -> None:
    """T4: проект без `contract.json` — движок и панель как прежде."""
    root = helpers.install_project(tmp_path / "legacy")
    assert not (root / ".pipeline" / "contract.json").exists()

    res = helpers.run_gate(root, "--status")
    assert res.returncode == 0, res
    assert "протокол" not in res.stderr, res.stderr

    httpd, url = _start_server(root)
    try:
        contract = ui_server.state_contract(root)
        assert contract["status"] == "absent", contract
        assert contract["read_only"] is False
        assert contract["project_protocol"] is None

        status, data = _post(url, "/api/action",
                             {"action": "save_config", "config": {"max_fix_rounds": 3}})
        assert status == 200 and data["ok"] is True, data
        saved = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
        assert saved["max_fix_rounds"] == 3
    finally:
        ui_server.close_server(httpd)
