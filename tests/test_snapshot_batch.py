# -*- coding: utf-8 -*-
"""Батч-снимок панели: один запуск движка и откат на старую копию (план 27, шаг S2).

Случаи B1–B4: новый движок — один вызов `gate.py --snapshot --json` и тот же снимок;
старая копия движка — три прежних вызова без пробы; сбойная проба с литералом флага —
откат и признак «старый движок» в кэше процесса; `clear_cache()` снимает признак, но
счётчики S1 не обнуляет.
"""
from __future__ import annotations

import copy
import sys
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

from helpers import install_project  # noqa: E402
import panel_pause  # noqa: E402
import project as proj  # noqa: E402
import snapshot  # noqa: E402

STUB_NO_LITERAL = '''# -*- coding: utf-8 -*-
"""Заглушка старой копии движка: флага батча не знает, остальное — в gate_full."""
import sys
import gate_full

if __name__ == "__main__":
    if any(arg.startswith("--snap") for arg in sys.argv[1:]):
        print("error: unrecognized arguments", file=sys.stderr)
        sys.exit(2)
    sys.exit(gate_full.main(sys.argv[1:]))
'''

STUB_BROKEN = '''# -*- coding: utf-8 -*-
"""Заглушка: литерал --snapshot в комментарии, сам флаг отвергается кодом 2."""
import sys
import gate_full

if __name__ == "__main__":
    if "--snapshot" in sys.argv[1:]:
        print("error: snapshot not supported", file=sys.stderr)
        sys.exit(2)
    sys.exit(gate_full.main(sys.argv[1:]))
'''


@pytest.fixture(autouse=True)
def clean_caches():
    """Кэши планов и снимка — состояние процесса: между тестами их обнуляем."""
    panel_pause.clear_cache()
    snapshot.clear_cache()
    yield
    panel_pause.clear_cache()
    snapshot.clear_cache()


@pytest.fixture()
def stand(tmp_path: Path, hermes_stub: Path, monkeypatch):
    """Стенд плагина и счётчик запусков движка поверх `project.run_engine`."""
    root = install_project(tmp_path / "batch-project")
    calls: list[tuple[str, tuple[str, ...]]] = []
    real = proj.run_engine

    def counting(project, name, *args, **kwargs):
        calls.append((name, tuple(str(a) for a in args)))
        return real(project, name, *args, **kwargs)

    monkeypatch.setattr(proj, "run_engine", counting)
    return root, calls


def use_old_stub(root: Path, comment_has_flag: bool = False) -> None:
    """Заменить `.pipeline/gate.py` стенда заглушкой (полная копия — `gate_full.py`)."""
    gate_py = root / ".pipeline" / "gate.py"
    full = root / ".pipeline" / "gate_full.py"
    gate_py.replace(full)
    gate_py.write_text(STUB_BROKEN if comment_has_flag else STUB_NO_LITERAL, encoding="utf-8")


def snapshot_call_args(calls: list[tuple[str, tuple[str, ...]]]) -> list[tuple[str, ...]]:
    return [args for name, args in calls if name == "gate.py" and "--snapshot" in args]


def strip_times(data: dict) -> dict:
    """Копия снимка без часовых полей для сравнения двух путей сборки."""
    out = copy.deepcopy(data)
    if isinstance(out.get("package"), dict):
        out["package"].pop("date", None)
    if isinstance(out.get("metrics"), dict):
        out["metrics"].pop("generated_at", None)
    if isinstance(out.get("status"), dict):
        if isinstance(out["status"].get("metrics"), dict):
            out["status"]["metrics"].pop("generated_at", None)
    if isinstance(out.get("quiet_hours"), dict):
        out["quiet_hours"].pop("at", None)
    if isinstance(out.get("next"), dict):
        out["next"].pop("date", None)
    return out


def test_b1_new_engine_one_call(stand):
    """B1: новый движок — ровно один вызов `gate.py --snapshot --json` и полный снимок."""
    root, calls = stand
    data = snapshot.snapshot(root, max_age=0)

    assert len(calls) == 1
    assert calls[0][0] == "gate.py"
    assert "--snapshot" in calls[0][1] and "--json" in calls[0][1]
    assert proj.calls() == 1
    assert data["load"]["engine_calls"] == 1
    assert data["plans"]
    assert data["plan"]["id"] == "1"
    assert data["package"]["plan_id"] == "1"
    assert data["status"]
    assert isinstance(data["decision"], dict)
    assert isinstance(data["quiet_hours"], dict)
    assert data["errors"] == []


def test_b2_old_copy_three_calls_same_snapshot(stand):
    """B2: старая копия движка — три прежних вызова без пробы и тот же снимок."""
    root, calls = stand
    reference = snapshot.snapshot(root, max_age=0)
    assert len(calls) == 1

    use_old_stub(root, comment_has_flag=False)
    panel_pause.clear_cache()
    snapshot.clear_cache()
    calls.clear()

    fallback = snapshot.snapshot(root, max_age=0)

    assert len(calls) == 3
    names = [name for name, _args in calls]
    assert names.count("gate.py") == 2
    assert names.count("next_step.py") == 1
    assert [args for name, args in calls if name == "gate.py" and "--plans" in args]
    assert not snapshot_call_args(calls)
    assert proj.calls() == 3
    assert fallback["load"]["engine_calls"] == 3

    a, b = strip_times(reference), strip_times(fallback)
    assert a["plans"] == b["plans"]
    assert a["decision"] == b["decision"]
    assert a["questions"] == b["questions"]
    assert a["errors"] == b["errors"]
    assert a["plan"] == b["plan"]
    assert a["package"] == b["package"]
    assert a["status"] == b["status"]
    assert a["quiet_hours"] == b["quiet_hours"]
    assert a["metrics"] == b["metrics"]


def test_b3_broken_probe_falls_back_and_remembers(stand):
    """B3: движок с литералом флага, но сбойный — откат, признак и нет пробы во второй раз."""
    root, calls = stand
    use_old_stub(root, comment_has_flag=True)

    first = snapshot._build_snapshot(root, None, False, None)
    assert len(calls) == 4
    assert len(snapshot_call_args(calls)) == 1
    assert first["plans"]
    assert first["plan"]["id"] == "1"
    assert first["status"]
    assert first["errors"] == []

    calls.clear()
    second = snapshot._build_snapshot(root, None, False, None)
    assert not snapshot_call_args(calls)
    assert any(name == "next_step.py" for name, _args in calls)
    assert any(name == "gate.py" and "--status" in args for name, args in calls)
    assert 2 <= len(calls) <= 3, f"вызовов движка: {len(calls)}"
    assert second["plan"]["id"] == "1"
    assert second["plans"]


def test_b4_clear_cache_resets_flag_keeps_counters(stand):
    """B4: `clear_cache()` снимает признак, счётчики S1 не обнуляет, проба снова идёт."""
    root, calls = stand
    use_old_stub(root, comment_has_flag=True)

    snapshot._build_snapshot(root, None, False, None)
    assert len(calls) == 4

    stats = snapshot.cache_stats()
    snapshot.clear_cache()
    assert snapshot.cache_stats() == stats

    calls.clear()
    snapshot._build_snapshot(root, None, False, None)
    assert len(calls) == 4
    assert len(snapshot_call_args(calls)) == 1
