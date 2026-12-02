# -*- coding: utf-8 -*-
"""Фикстуры плагина: проект, поддельный `hermes`, борда в sqlite."""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, cast

import pytest

TESTS = Path(__file__).resolve().parent
for path in (str(TESTS), str(TESTS.parent)):
    if path not in sys.path:
        sys.path.insert(0, path)

from helpers import install_project  # noqa: E402
from step_pipeline import project as project_mod  # noqa: E402


@pytest.fixture()
def project(tmp_path: Path) -> Path:
    return install_project(tmp_path / "project")


@pytest.fixture(autouse=True)
def isolated_hermes_home(tmp_path: Path, monkeypatch) -> Path:
    """Тесты не трогают настоящий HERMES_HOME.

    Причина: `setup --upgrade` убирает из `plugins/` копии плагина с прежним именем
    (`quarantine_stale_plugins`), а `ensure_plugin_enabled` зовёт `hermes plugins enable`.
    Без изоляции прогон тестов переставлял бы плагины разработчика.
    """
    home = tmp_path / "hermes-home"
    (home / "plugins").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    # `profile_dir` читает `LOCALAPPDATA`, а не `HERMES_HOME`: без подмены тесты писали бы
    # скрипты автообновления в ЖИВЫЕ `profiles/<имя>/scripts/` (найдено 17.11.2026 —
    # в профилях остались скрипты с путём реестра из pytest-tmp).
    profiles = tmp_path / "profiles"
    monkeypatch.setattr(project_mod, "profile_dir", lambda profile: profiles / profile)
    return home


@pytest.fixture()
def hermes_stub(tmp_path: Path, monkeypatch) -> Path:
    """Поддельный `hermes` в PATH: карточки пишутся в sqlite, борда не трогается."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    stub = TESTS / "stub_hermes.py"
    if os.name == "nt":
        wrapper = bin_dir / "hermes.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{stub}" %*\n', encoding="utf-8")
    else:
        wrapper = bin_dir / "hermes"
        wrapper.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{stub}" "$@"\n')
        wrapper.chmod(0o755)
    monkeypatch.setenv("PATH", str(bin_dir) + os.pathsep + os.environ.get("PATH", ""))
    db = tmp_path / "kanban.db"
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
    return db


#: Каталоги прогонов старше этого считаем брошенными. Порог — минуты, а не часы: живая
#: сессия пишет в свой каталог непрерывно (стенды создаются по ходу), её mtime свежий,
#: а брошенная молчит. Параллельный прогон этим и защищён.
STALE_SESSION_MINUTES = 30
#: Сколько секунд сессия вправе тратить на уборку ЧУЖИХ каталогов. Уборка — не работа тестов:
#: прогон шага (таймаут 240 с) не должен краснеть из-за неё.
CLEANUP_BUDGET_SECONDS = 30


def _rm_tree(path: Path) -> None:
    """Снести дерево стенда быстро и с read-only, а не «как получится».

    Почему не голый `shutil.rmtree`: на Windows он вязнет на read-only объектах git
    (`git init` в e2e-стендах ставит атрибут) и на сотнях тысяч файлов — отказы копились
    сессиями, а каждая новая сессия снова пыталась их удалить. `robocopy /MIR` из пустого
    каталога сносит то же дерево на порядок быстрее и атрибуты не жалеет.
    """
    if os.name == "nt" and shutil.which("robocopy"):
        empty = Path(tempfile.mkdtemp(prefix="pytest-purge-"))
        try:
            res = subprocess.run(
                ["robocopy", str(empty), str(path), "/MIR", "/R:1", "/W:1", "/NFL", "/NDL",
                 "/NJH", "/NJS", "/NP", "/NC", "/NS"],
                capture_output=True, text=True, encoding="utf-8", errors="replace")
            done = res.returncode < 8      # robocopy: 0–7 — успех (лишнее удалено), 8+ — ошибка
        finally:
            try:
                empty.rmdir()
            except OSError:
                pass
        if done:
            try:
                path.rmdir()
            except OSError:
                pass
            return

    def on_error(func, target, _exc):      # noqa: ANN001 - форма обработчика rmtree
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    # `onerror` объявлен устаревшим с 3.12 и заменён на `onexc`; форма вызова та же (3 аргумента).
    extra = {"onexc": on_error} if sys.version_info >= (3, 12) else {"onerror": on_error}
    cast(Any, shutil.rmtree)(path, **extra)


@pytest.hookimpl(tryfirst=True)
def pytest_sessionfinish(session, exitstatus) -> None:      # noqa: ARG001 - хук pytest
    """Убрать каталоги стендов прогона: свою сессию — сразу, чужие брошенные — в бюджете.

    Зачем: на финише pytest удаляет numbered-каталоги прошлых сессий, и на Windows это
    не укладывается в таймаут прогона шага. Замер 02.12.2026: 45 неразобранных сессий по
    848 подкаталогов и 2,1 ГБ — прогон из 16 тестов (1,6 с работы) убивался таймаутом
    240 с на чужой уборке и краснел как прогон, хотя тесты зелёные (план 20, шаг S1).
    Каталог упавшей сессии остаётся: по нему идёт разбор падения. `garbage-*` — каталоги,
    которые pytest переименовал и не смог снести: в numbered-обход они уже не попадают,
    поэтому копятся навсегда (на 02.12.2026 таких было два).
    """
    factory = getattr(session.config, "_tmp_path_factory", None)
    base = Path(str(getattr(factory, "_basetemp", "") or ""))
    if not base.name or getattr(factory, "_given_basetemp", None):
        return                              # `--basetemp` задал человек: его каталог не трогаем
    root = base.parent
    if not root.is_dir():
        return
    if exitstatus == 0:
        _rm_tree(base)                      # зелёный прогон: смотреть нечего
    started = time.monotonic()
    stale = time.time() - STALE_SESSION_MINUTES * 60
    for old in sorted(root.iterdir()):
        if old == base or not old.is_dir():
            continue
        if not old.name.startswith(("pytest-", "garbage-")):
            continue                        # чужое в каталоге pytest не наше дело
        try:
            if old.stat().st_mtime > stale:
                continue                    # возможно, живой параллельный прогон
        except OSError:
            continue
        if time.monotonic() - started > CLEANUP_BUDGET_SECONDS:
            break                           # остальное доберёт следующая сессия
        _rm_tree(old)
