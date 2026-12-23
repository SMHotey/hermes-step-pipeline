# -*- coding: utf-8 -*-
"""Замер панели `tools/panel_bench.py`: форма JSON, типы ключей и повторяемость.

Порогов по миллисекундам здесь нет: на нагруженной машине время плавает, а «до» и
«после» фиксируют отчёты S1/S6. Тест проверяет форму JSON и ключи и остаётся зелёным
после S2, когда `reconnect_builds` станет равен 1.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
from step_pipeline import dispatcher, panel_pause, snapshot  # noqa: E402

SCRIPT = PLUGIN / "tools" / "panel_bench.py"
KEYS = (
    "cold_snapshot_ms", "warm_snapshot_ms", "fingerprint_ms", "step_ms",
    "dispatcher_ms", "projects_ms", "stats_ms", "tick_ms", "step_http_ms",
    "html_bytes", "snapshot_bytes", "html_gzip_bytes", "snapshot_gzip_bytes",
    "idle_builds_per_min", "idle_engine_runs_per_min", "reconnect_builds", "idle_cpu_ms",
)
TIME_KEYS = (
    "cold_snapshot_ms", "warm_snapshot_ms", "fingerprint_ms", "step_ms",
    "dispatcher_ms", "projects_ms", "stats_ms", "tick_ms", "step_http_ms",
)
BENCH_TIMEOUT = 300


@pytest.fixture(autouse=True)
def clean_cache():
    """Кэши снимка, диспетчера и планов — состояние процесса: обнуляем до и после."""
    snapshot.clear_cache()
    dispatcher.clear_cache()
    panel_pause.clear_cache()
    yield
    snapshot.clear_cache()
    dispatcher.clear_cache()
    panel_pause.clear_cache()


def run_bench(root: Path, out: Path) -> dict:
    """Запустить скрипт процессом с короткими параметрами (Д9) и вернуть JSON."""
    res = subprocess.run(
        [sys.executable, str(SCRIPT), "--root", str(root), "--out", str(out),
         "--runs", "1", "--idle-seconds", "1", "--reconnect-pause", "0.1"],
        cwd=str(PLUGIN), capture_output=True, text=True, encoding="utf-8",
        errors="replace", timeout=BENCH_TIMEOUT,
    )
    assert res.returncode == 0, f"panel_bench exit {res.returncode}: {res.stderr[-800:]}"
    return json.loads(out.read_text(encoding="utf-8"))


def test_json_has_all_keys_and_numbers(tmp_path: Path, hermes_stub: Path) -> None:
    """T1: JSON читается, все 17 ключей — целые (не bool) и >= 0; meta, samples, typical на месте."""
    root = install_project(tmp_path / "bench-project")
    data = run_bench(root, tmp_path / "bench.json")
    for key in KEYS:
        assert key in data, f"нет ключа {key}"
        value = data[key]
        assert isinstance(value, int) and not isinstance(value, bool), f"{key}: {value!r}"
        assert value >= 0, f"{key} < 0: {value}"
    assert isinstance(data["meta"], dict), "нет meta"
    assert isinstance(data["samples"], list) and data["samples"], "нет samples"
    for sample in data["samples"]:
        assert set(sample) == set(KEYS), f"ключи прогона: {sorted(sample)}"
    typical = data["typical"]
    assert isinstance(typical, dict), f"typical не dict: {typical!r}"
    assert set(typical) == set(TIME_KEYS), f"ключи typical: {sorted(typical)}"
    for key in TIME_KEYS:
        value = typical[key]
        assert isinstance(value, int) and not isinstance(value, bool), f"typical[{key}]: {value!r}"
        assert value >= 0, f"typical[{key}] < 0: {value}"


def test_reconnect_builds_is_int_non_negative(tmp_path: Path, hermes_stub: Path) -> None:
    """T2: reconnect_builds — целое (не bool) >= 0; порогов по значению нет."""
    root = install_project(tmp_path / "bench-project")
    data = run_bench(root, tmp_path / "bench.json")
    value = data["reconnect_builds"]
    assert isinstance(value, int) and not isinstance(value, bool), f"тип: {type(value)}"
    assert value >= 0, f"reconnect_builds < 0: {value}"


def test_repeat_run_has_same_keys(tmp_path: Path, hermes_stub: Path) -> None:
    """T3: два запуска на одном проекте дают одинаковое множество ключей верхнего уровня."""
    root = install_project(tmp_path / "bench-project")
    first = run_bench(root, tmp_path / "bench-1.json")
    second = run_bench(root, tmp_path / "bench-2.json")
    assert set(first) == set(second), f"ключи разошлись: {sorted(first)} vs {sorted(second)}"
    assert set(KEYS) <= set(first) and "meta" in first and "samples" in first
    assert "typical" in first, "нет typical"
    assert isinstance(second["meta"], dict) and second["meta"]
