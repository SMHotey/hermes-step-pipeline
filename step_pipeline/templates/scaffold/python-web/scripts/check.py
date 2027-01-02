"""Единый гейт каркаса `python-web`: pytest и ruff.

Шаги идут по порядку: `pytest` (пропускается, если нет fastapi или pytest) и `ruff`
(пропускается, если нет ruff). Вывод подпроцессов не перехватывается. Успех — последняя
строка `check: ok` и код 0; любая находка — код 1 и строка `check: провал: <шаги>`.
Только stdlib, без сети и pip. Запуск из корня проекта: `python scripts/check.py`.
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STEPS = ("pytest", "ruff")


def _setup_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass


def _need(module: str) -> bool:
    """Есть ли модуль в окружении (ложь и при запуске с `-S`)."""
    return importlib.util.find_spec(module) is not None


def _argv(name: str) -> list[str]:
    if name == "pytest":
        return [sys.executable, "-m", "pytest"]
    return [sys.executable, "-m", "ruff", "check", "."]


def _skip_reason(name: str) -> str | None:
    if name == "pytest":
        if not _need("fastapi"):
            return "нет fastapi"
        if not _need("pytest"):
            return "pytest: нет"
        return None
    if name == "ruff":
        if not _need("ruff"):
            return "ruff: нет"
        return None
    return None


def _run_step(name: str) -> str:
    """Выполнить шаг; вернуть `ok`, `skip` или `fail` и напечатать строку шага."""
    reason = _skip_reason(name)
    if reason is not None:
        print(f"шаг {name}: пропущен ({reason})")
        return "skip"
    code = subprocess.run(_argv(name), cwd=str(ROOT), check=False).returncode
    if code == 0:
        print(f"шаг {name}: ok")
        return "ok"
    print(f"шаг {name}: находки (код {code})")
    return "fail"


def main() -> int:
    _setup_stdio()
    failed = [name for name in STEPS if _run_step(name) == "fail"]
    if failed:
        print(f"check: провал: {', '.join(failed)}")
        return 1
    print("check: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
