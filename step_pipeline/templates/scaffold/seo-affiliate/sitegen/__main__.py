# -*- coding: utf-8 -*-
"""Точка входа `python -m sitegen`: сборка сайта в каталог вывода (по умолчанию dist)."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

try:
    from .build import BuildError, build
except ImportError:  # pragma: no cover - запуск файлом
    from build import BuildError, build  # type: ignore


def main(argv: list[str] | None = None) -> int:
    """Разобрать `--out` и собрать сайт; ошибка сборки — строка `ошибка:` и код 1."""
    parser = argparse.ArgumentParser(
        prog="python -m sitegen",
        description="собрать статический сайт из markdown в HTML (stdlib, без сети)")
    parser.add_argument("--out", default="dist", metavar="DIR",
                        help="каталог вывода (по умолчанию dist; пересобирается целиком)")
    args = parser.parse_args(argv)
    root = Path(__file__).resolve().parent.parent
    out = Path(args.out).expanduser()
    if not out.is_absolute():
        out = root / out
    try:
        result = build(root, out)
    except BuildError as exc:
        print(f"ошибка: {exc}", file=sys.stderr)
        return 1
    print(f"Собрано страниц: {result['pages']}, файлов: {result['files']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
