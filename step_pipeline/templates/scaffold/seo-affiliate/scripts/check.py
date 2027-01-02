# -*- coding: utf-8 -*-
"""Единый гейт каркаса `seo-affiliate`: unittest, сборка сайта и пять гейтов.

Шаги идут в порядке CI шаблона: `unittest`, `sitegen` (сборка `dist/`), затем
`seo_audit`, `check_links`, `check_partner`, `check_content`, `check_legal`. Пропусков
нет — стек на stdlib. Вывод подпроцессов не перехватывается. Успех — последняя строка
`check: ok` и код 0; любая находка — код 1 и строка `check: провал: <шаги>`.
Только stdlib, без сети и pip. Запуск из корня проекта: `python scripts/check.py`.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEPS = ("unittest", "sitegen", "seo_audit", "check_links", "check_partner",
         "check_content", "check_legal")


def _setup_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _argv(name: str) -> list[str]:
    if name == "unittest":
        return [sys.executable, "-m", "unittest", "discover", "-s", "tests"]
    if name == "sitegen":
        return [sys.executable, "-m", "sitegen", "--out", "dist"]
    return [sys.executable, f"scripts/{name}.py"]


def _run_step(name: str) -> bool:
    """Выполнить шаг; вернуть `True`, если находок нет, и напечатать строку шага."""
    code = subprocess.run(_argv(name), cwd=str(ROOT), check=False).returncode
    if code == 0:
        print(f"шаг {name}: ok")
        return True
    print(f"шаг {name}: находки (код {code})")
    return False


def main() -> int:
    _setup_stdio()
    failed = [name for name in STEPS if not _run_step(name)]
    if failed:
        print(f"check: провал: {', '.join(failed)}")
        return 1
    print("check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
