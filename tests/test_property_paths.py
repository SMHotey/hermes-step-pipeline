# -*- coding: utf-8 -*-
"""Property-тесты `snapshot.safe_path` (план 27, шаг S7).

Случайные относительные пути с фиксированным seed: `safe_path` либо отказывает
(`UnsafePath`), либо возвращает путь строго внутри корня проекта — выхода наружу нет.
Без внешних пакетов: только `random` из stdlib.
"""
from __future__ import annotations

import os
import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

import helpers  # noqa: E402,F401  (загружает плагин и алиасы модулей)
import snapshot  # noqa: E402

SEED = 20261225
#: Сколько случайных путей генерирует основной случай.
CASES = 400

SEGMENT_POOL = (
    "a", "b", "ok", "файл", "путь с пробелом", "x1", "UPPER", "sub", "a.b",
    "..", ".", "", "a..b", "файл.md", "Mixed Case",
)
DIVIDERS = ("/", "\\")
ABS_PREFIXES = ("/", "~/", "C:", "c:\\", "file://", "\\\\server\\share")


def _random_path(rng: random.Random) -> str:
    """Случайный путь: необязательный «абсолютный» префикс + 0–6 сегментов."""
    prefix = rng.choice(ABS_PREFIXES) if rng.random() < 0.2 else ""
    count = rng.randint(0, 6)
    segments = [rng.choice(SEGMENT_POOL) for _ in range(count)]
    text = "".join(seg + (rng.choice(DIVIDERS) if i < count - 1 else "")
                   for i, seg in enumerate(segments))
    return prefix + text


def test_random_paths_never_escape_root(tmp_path: Path):
    """Случайный путь: отказ или результат строго внутри корня — третьего нет."""
    root = tmp_path / "root"
    root.mkdir()
    (root / "ok.md").write_text("x", encoding="utf-8")
    (root / "sub").mkdir()
    base = root.resolve()
    rng = random.Random(SEED)
    for _ in range(CASES):
        rel = _random_path(rng)
        try:
            result = snapshot.safe_path(root, rel)
        except snapshot.UnsafePath:
            continue
        resolved = result.resolve()
        assert resolved == base or base in resolved.parents, (
            f"safe_path выпустил наружу: вход={rel!r}, результат={result}")
        assert isinstance(result, Path)


def test_escape_classes_always_unsafe(tmp_path: Path):
    """Классы «точно наружу» — всегда `UnsafePath`."""
    root = tmp_path / "root"
    root.mkdir()
    base = root.resolve()
    outside = (
        "..", "../x", "a/../b", "a/..", "sub/../../x",
        "/etc/passwd", "~/x", "C:/Windows/x", "c:\\Windows\\x",
        "file:///C:/x", "\\\\server\\share\\x",
        "", "   ", "\t", ".env", ".git/config", ".pipeline/state/x.json",
        ".hidden/file.md",
    )
    for rel in outside:
        with pytest.raises(snapshot.UnsafePath):
            snapshot.safe_path(root, rel)
    # те же классы под существующим каталогом — отказ не зависит от префикса
    for rel in ("..", "../x", ".env", ".git/config"):
        with pytest.raises(snapshot.UnsafePath):
            snapshot.safe_path(root, "sub/" + rel)
    assert base == root.resolve()


def test_unicode_and_relative_inside_root(tmp_path: Path):
    """Юникод-имя и путь с пробелом внутри корня не бросают и остаются внутри."""
    root = tmp_path / "root"
    root.mkdir()
    (root / "файл.md").write_text("x", encoding="utf-8")
    (root / "путь с пробелом").mkdir()
    base = root.resolve()
    for rel, expected in (("файл.md", root / "файл.md"),
                          ("путь с пробелом", root / "путь с пробелом"),
                          ("a/./b", root / "a" / "b"),
                          (".", base), ("ok.md", root / "ok.md")):
        result = snapshot.safe_path(root, rel)
        assert result == expected.resolve(), rel
        assert base in result.resolve().parents or result.resolve() == base


def test_symlink_out_of_root_is_unsafe(tmp_path: Path):
    """Симлинк внутри корня, ведущий наружу, — отказ (если ОС даёт создать симлинк)."""
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("секрет", encoding="utf-8")
    link = root / "link"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:  # Windows без права на симлинки
        pytest.skip(f"симлинк не создаётся в этой ОС: {exc}")
    with pytest.raises(snapshot.UnsafePath):
        snapshot.safe_path(root, "link/secret.txt")


def test_read_text_safe_refuses_escape(tmp_path: Path):
    """Интеграционный случай: чтение файла по пути наружу — тот же отказ."""
    root = tmp_path / "root"
    root.mkdir()
    outside = tmp_path / "outside.txt"
    outside.write_text("секрет", encoding="utf-8")
    with pytest.raises(snapshot.UnsafePath):
        snapshot.read_text_safe(root, "../outside.txt")
