# -*- coding: utf-8 -*-
"""Уборка каталогов стендов (`tests/conftest.py`): срок удаления и безопасность ссылок.

История: прогон шага 9-S6 (круг 3) краснел таймаутом 240 с, хотя семь тестов проходили
за 3 с — уборка на финише pytest сносила дерево без срока, и одно удаление прожило весь
прогон. Там же выяснилось второе свойство: `robocopy /MIR` шёл по junction и удалял
содержимое его ЦЕЛИ, а стенды `setup_flow` создают junction на установленный пакет — то
есть уборка могла снести боевой `step_pipeline/`. Тесты держат три свойства `_rm_tree`:
дерево снимается вместе с read-only файлами, срок соблюдается, junction не разыменовывается.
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
