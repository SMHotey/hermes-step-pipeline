# -*- coding: utf-8 -*-
"""Уборка каталогов стендов (`tests/conftest.py`): свой корень, срок, безопасность ссылок.

История: прогон шага 9-S6 (круг 3) краснел таймаутом 240 с, хотя семь тестов проходили
за 3 с — уборка на финише pytest сносила дерево без срока, и одно удаление прожило весь
прогон. Там же выяснилось второе свойство: `robocopy /MIR` шёл по junction и удалял
содержимое его ЦЕЛИ, а стенды `setup_flow` создают junction на установленный пакет — то
есть уборка могла снести боевой `step_pipeline/`. Третье — 04.12.2026: прогон шага 21-S4
печатал все точки и умирал таймаутом 240 с на удалении ЧУЖОГО стенда из общего
`pytest-of-<user>`; лечится своим корнем стендов. Тесты держат четыре свойства:
дерево снимается вместе с read-only файлами; срок соблюдается; junction не
разыменовывается; чужой корень и `--basetemp` человека не трогаются.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import time
from pathlib import Path

import pytest


def _load_cleanup():
    """Модуль `tests/conftest.py` под своим именем.

    Импортировать `conftest` по имени нельзя: pytest поднимает его под именем, которое
    задаёт режим импорта (`--import-mode=importlib`), а тесту нужны сами функции уборки.
    """
    path = Path(__file__).with_name("conftest.py")
    spec = importlib.util.spec_from_file_location("_pipeline_cleanup", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cleanup = _load_cleanup()


def stand(root: Path, files: int = 5) -> Path:
    """Дерево стенда: файлы, один из них read-only (как объект git после `git init`)."""
    root.mkdir(parents=True, exist_ok=True)
    for index in range(files):
        (root / f"f{index}.py").write_text("x = 1\n", encoding="utf-8")
    os.chmod(root / "f0.py", 0o444)
    return root


def test_rm_tree_removes_stand_with_readonly_files(tmp_path: Path) -> None:
    """Обычный стенд снимается целиком, read-only атрибут — не препятствие."""
    tree = stand(tmp_path / "stand")

    assert cleanup._rm_tree(tree, timeout=30) is True
    assert not tree.exists()


def test_rm_tree_returns_when_timeout_is_exhausted(tmp_path: Path) -> None:
    """Срок кончился — уборка возвращается, не доудалив дерево, а не держит прогон.

    Порог в 50 мс выбран заведомо меньше времени удаления 1000 файлов (замер: 2000
    read-only файлов — 1,2 с), поэтому исход `False` детерминирован, а не случайность.
    """
    tree = stand(tmp_path / "stand", files=1000)
    started = time.monotonic()

    removed = cleanup._rm_tree(tree, timeout=0.05)

    spent = time.monotonic() - started
    assert removed is False
    assert spent < 5.0
    assert tree.exists()


@pytest.mark.skipif(os.name != "nt", reason="junction — только Windows")
def test_rm_tree_does_not_follow_junction(tmp_path: Path) -> None:
    """Junction внутри стенда не разыменовывается: цель (чужое дерево) остаётся целой."""
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep.txt").write_text("чужое", encoding="utf-8")
    tree = tmp_path / "stand"
    tree.mkdir()
    made = subprocess.run(["cmd", "/c", "mklink", "/J", str(tree / "link"), str(target)],
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    if made.returncode != 0:
        pytest.skip(f"junction не создался: код {made.returncode}")

    cleanup._rm_tree(tree, timeout=30)

    assert (target / "keep.txt").is_file()


# ─────────────────── свой корень стендов: чужое не трогаем ───────────────────

class _Options:
    """Аргументы командной строки pytest; уборке нужен только `--basetemp`."""

    def __init__(self, basetemp: str | None = None) -> None:
        self.basetemp = basetemp


class _Config:
    """Минимальный `Config` для хуков: опции и метка «каталог наш»."""

    def __init__(self, basetemp: str | None = None) -> None:
        self.option = _Options(basetemp)


class _Session:
    """Минимальная сессия pytest: хуку нужен только `config`."""

    def __init__(self, config: _Config) -> None:
        self.config = config


def _mark_stale(path: Path, hours: float = 2) -> None:
    """Состарить каталог: обход брошенных смотрит на mtime."""
    old = time.time() - hours * 3600
    os.utime(path, (old, old))


def test_configure_gives_own_root_instead_of_shared_temp(tmp_path: Path,
                                                        monkeypatch) -> None:
    """`pytest_configure` задаёт СВОЙ каталог стендов и помечает его своим.

    Именно из-за общего `pytest-of-<user>` прогон 21-S4 висел на чужой уборке: pytest
    снимает numbered-каталоги родителя на финише без срока.
    """
    monkeypatch.setattr(cleanup, "basetemp_root", lambda: tmp_path / "root")
    config = _Config()

    cleanup.pytest_configure(config)

    base = Path(config.option.basetemp)
    assert base.parent == tmp_path / "root"
    assert base.name.startswith("run-")
    assert config._pipeline_own_basetemp == base


def test_configure_keeps_basetemp_given_by_human(tmp_path: Path, monkeypatch) -> None:
    """`--basetemp` человека не переписывается: его каталог — его."""
    monkeypatch.setattr(cleanup, "basetemp_root", lambda: tmp_path / "root")
    mine = tmp_path / "mine"
    config = _Config(basetemp=str(mine))

    cleanup.pytest_configure(config)

    assert config.option.basetemp == str(mine)
    assert config._pipeline_own_basetemp is None


def test_sessionfinish_removes_green_and_stale_keeps_fresh(tmp_path: Path) -> None:
    """Зелёная сессия и брошенная снимаются, свежая соседняя (возможно, живая) — нет."""
    root = tmp_path / "root"
    own = stand(root / "run-1")
    stale = stand(root / "run-0")
    fresh = stand(root / "run-2")
    _mark_stale(stale)
    config = _Config()
    config._pipeline_own_basetemp = own

    cleanup.pytest_sessionfinish(_Session(config), 0)

    assert not own.exists()
    assert not stale.exists()
    assert fresh.exists()


def test_sessionfinish_keeps_red_session(tmp_path: Path) -> None:
    """Красная сессия остаётся: по её стендам идёт разбор падения."""
    own = stand(tmp_path / "root" / "run-1")
    config = _Config()
    config._pipeline_own_basetemp = own

    cleanup.pytest_sessionfinish(_Session(config), 1)

    assert own.exists()


def test_sessionfinish_does_not_touch_shared_temp(tmp_path: Path) -> None:
    """Чужой стенд в общем `pytest-of-*` не трогается даже брошенным.

    Его удаление — работа чужого прогона; наше дело — свой корень. Раньше именно этот
    обход и держал прогон шага 21-S4 до таймаута 240 с.
    """
    foreign = stand(tmp_path / "pytest-of-someone" / "pytest-1")
    _mark_stale(foreign)
    own = stand(tmp_path / "root" / "run-1")
    config = _Config()
    config._pipeline_own_basetemp = own

    cleanup.pytest_sessionfinish(_Session(config), 0)

    assert (foreign / "f0.py").is_file()
