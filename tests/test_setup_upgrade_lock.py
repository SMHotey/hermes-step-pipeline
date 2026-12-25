# -*- coding: utf-8 -*-
"""Ожидание живого `tick.lock` и атомарная подмена движка в `setup --upgrade` (план 27 S6).

Четыре случая договора шага:

L1 — живой замок (свой PID, свежий `at_ts`) → ожидание до бюджета и отказ кодом 2 с
     PID и «начат HH:MM», движок не тронут, `contract.json` не появился;
L2 — протухший замок (мёртвый PID или старый `at_ts`) не ждёт: обновление идёт, `sleep`
     не зовётся, движок и контракт обновлены;
L3 — замка нет → обновление идёт сразу;
L4 — `copy_engine` кладёт файлы во временный каталог и подменяет `os.replace`: во время
     staging цель ещё цела (старые байты), после — целые новые; сбой staging оставляет все
     цели прежними, временный каталог удалён.

Стенд — `tmp_path`, `install_project` и `hermes_stub`; настоящие 60 с не ждутся: `sleep`
подменяется копилкой запрошенных секунд.
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import time
from pathlib import Path

import pytest

import helpers  # noqa: E402
from step_pipeline import setup_flow
from step_pipeline import project as proj


class FakeSleep:
    """Подмена `time.sleep`: копит запрошенные секунды и не спит."""

    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(float(seconds))


def write_lock(root: Path, *, pid: int, at_ts: float) -> Path:
    """Положить замок тика в `<проект>/.pipeline/state/tick.lock` как движок."""
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    payload = {"pid": pid, "host": socket.gethostname(),
               "at": time.strftime("%d.%m.%Y %H:%M:%S", time.localtime(at_ts)),
               "at_ts": at_ts, "what": "tick"}
    path = state / "tick.lock"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_live_tick_lock_waits_and_refuses_with_pid(tmp_path: Path, hermes_stub: Path,
                                                   capsys) -> None:
    """L1: живой замок ждут до бюджета и отказывают с PID и кодом 2."""
    root = helpers.install_project(tmp_path / "live")
    gate = root / ".pipeline" / "gate.py"
    gate.write_bytes(b"# old gate\n")
    write_lock(root, pid=os.getpid(), at_ts=time.time())
    fake = FakeSleep()

    code = setup_flow.upgrade(root, setup_flow.Log(quiet=True), trust=False,
                              upgrade_wait_seconds=0.05, upgrade_poll_seconds=0.02,
                              sleep=fake)
    err = capsys.readouterr().err

    assert code == 2, err
    assert f"идёт тик (PID {os.getpid()}, начат " in err, err
    assert "повторите позже" in err, err
    assert len(fake.calls) >= 1
    assert sum(fake.calls) <= 0.05 + 0.02
    assert gate.read_bytes() == b"# old gate\n"
    assert not (root / ".pipeline" / "contract.json").exists()


def test_stale_tick_lock_does_not_wait(tmp_path: Path, hermes_stub: Path) -> None:
    """L2: протухший замок (мёртвый PID или старый) обновление не задерживает."""
    engine_gate = (proj.ENGINE_SRC / "gate.py").read_bytes()
    plugin_contract = (proj.PLUGIN_DIR / "contract.json").read_bytes()
    cases = (
        ("dead-pid", tmp_path / "dead-pid", 999999, time.time()),
        ("old-ts", tmp_path / "old-ts", os.getpid(), time.time() - 3600),
    )
    for name, root_path, pid, at_ts in cases:
        root = helpers.install_project(root_path)
        gate = root / ".pipeline" / "gate.py"
        gate.write_bytes(b"# old gate\n")
        write_lock(root, pid=pid, at_ts=at_ts)
        fake = FakeSleep()

        code = setup_flow.upgrade(root, setup_flow.Log(quiet=True), trust=False,
                                  upgrade_wait_seconds=5.0, upgrade_poll_seconds=1.0,
                                  sleep=fake)

        assert code == 0, name
        assert fake.calls == [], name
        assert gate.read_bytes() == engine_gate, name
        assert (root / ".pipeline" / "contract.json").read_bytes() == plugin_contract, name


def test_no_lock_upgrade_runs(tmp_path: Path, hermes_stub: Path) -> None:
    """L3: замка нет — обновление идёт сразу, движок и контракт восстановлены."""
    root = helpers.install_project(tmp_path / "free")
    gate = root / ".pipeline" / "gate.py"
    gate.write_bytes(b"# old gate\n")
    fake = FakeSleep()

    code = setup_flow.upgrade(root, setup_flow.Log(quiet=True), trust=False, sleep=fake)

    assert code == 0
    assert fake.calls == []
    assert gate.read_bytes() == (proj.ENGINE_SRC / "gate.py").read_bytes()
    assert (root / ".pipeline" / "contract.json").read_bytes() == \
        (proj.PLUGIN_DIR / "contract.json").read_bytes()


def test_engine_files_replaced_atomically(tmp_path: Path, monkeypatch) -> None:
    """L4: staging целиком, потом `os.replace`; во время staging цель цела."""
    root = helpers.install_project(tmp_path / "atomic")
    base = root / ".pipeline"
    gate = base / "gate.py"
    gate.write_bytes(b"# old gate\n")
    seen: list[bytes] = []
    real_copy2 = shutil.copy2

    def spy(src, dst, *args, **kwargs):
        if Path(dst).name == "gate.py":
            seen.append(gate.read_bytes())
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(setup_flow.shutil, "copy2", spy)
    copied = setup_flow.copy_engine(root, force=False)

    assert seen == [b"# old gate\n"], seen
    assert ".pipeline/gate.py" in copied, copied
    assert gate.read_bytes() == (proj.ENGINE_SRC / "gate.py").read_bytes()
    assert (base / "contract.json").read_bytes() == \
        (proj.PLUGIN_DIR / "contract.json").read_bytes()
    assert list(base.glob(".upgrade-tmp*")) == []

    fail_root = helpers.install_project(tmp_path / "atomic-fail")
    fail_base = fail_root / ".pipeline"
    (fail_base / "gate.py").write_bytes(b"# old gate\n")
    (fail_base / "config.py").write_bytes(b"# old config\n")
    before = {path.name: path.read_bytes() for path in fail_base.glob("*.py")}
    calls = 0

    def boom(src, dst, *args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise OSError("сбой staging")
        return real_copy2(src, dst, *args, **kwargs)

    monkeypatch.setattr(setup_flow.shutil, "copy2", boom)
    with pytest.raises(OSError):
        setup_flow.copy_engine(fail_root, force=False)

    assert {path.name: path.read_bytes() for path in fail_base.glob("*.py")} == before
    assert list(fail_base.glob(".upgrade-tmp*")) == []
    assert not (fail_base / "contract.json").exists()
