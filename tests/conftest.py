# -*- coding: utf-8 -*-
"""Фикстуры плагина: проект, поддельный `hermes`, борда в sqlite."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import threading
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
#: Сколько секунд сессия вправе тратить на уборку каталогов стендов — своей и чужих.
#: Уборка — не работа тестов: прогон шага (таймаут 240 с) не должен краснеть из-за неё.
#: Бюджет жёсткий — он режет и общий цикл, И каждое удаление, а не только переход между
#: каталогами (9-S6, круг 3: одно удаление прожило все 240 с прогона).
CLEANUP_BUDGET_SECONDS = 30


def _left(deadline: float) -> float:
    """Сколько секунд бюджета уборки осталось до `deadline` (монотонные часы)."""
    return max(0.0, deadline - time.monotonic())


def _rm_tree(path: Path, timeout: float = CLEANUP_BUDGET_SECONDS) -> bool:
    """Снести дерево стенда не дольше `timeout`; не успели — `False`, дерево осталось.

    Почему не голый `shutil.rmtree`: на Windows он вязнет на read-only объектах git
    (`git init` в стендах ставит атрибут) — на отказе `on_error` снимает атрибут и
    повторяет удаление.

    Почему НЕ `robocopy /MIR` (стоял здесь до 04.12.2026): замер на 2000 read-only
    файлах — `rmtree` 1,20 с против robocopy 2,45 с (быстрее вдвое, а не «на порядок»);
    и robocopy идёт по junction — `/MIR` из пустого каталога в дерево с junction снёс
    содержимое его ЦЕЛИ (замер: 2 файла цели исчезли; `/XJ` не спасает). Стенды
    `setup_flow` создают junction на установленный пакет, то есть уборка могла снести
    боевой `step_pipeline/`. `shutil.rmtree` точку разбора не разыменовывает и удаляет
    саму ссылку (замер: цель цела).

    Почему со сроком: дерево стенда бывает большим (venv проекта из e2e), а прогон шага
    живёт 240 с — уборка не вправе съесть этот срок. Удаление идёт в потоке-демоне и
    бросается по сроку; неудалённое дерево доберёт следующая сессия — `mtime` у него
    старый, он попадает в обход брошенных.
    """
    if timeout <= 0:
        return False

    def on_error(func, target, _exc):      # noqa: ANN001 - форма обработчика rmtree
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    # `onerror` объявлен устаревшим с 3.12 и заменён на `onexc`; форма вызова та же (3 аргумента).
    extra = {"onexc": on_error} if sys.version_info >= (3, 12) else {"onerror": on_error}

    def purge() -> None:
        try:
            cast(Any, shutil.rmtree)(path, **extra)
        except OSError:
            pass

    worker = threading.Thread(target=purge, name="pytest-purge", daemon=True)
    worker.start()
    worker.join(timeout)
    return not path.exists()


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

    Бюджет ЖЁСТКИЙ и общий на весь хук (`CLEANUP_BUDGET_SECONDS`): раньше он проверялся
    только между каталогами, и одно удаление съедало весь прогон — 04.12.2026 прогон
    9-S6 (7 тестов, 3 с работы) убивался таймаутом 240 с на своей же уборке (F03 круга 3).
    Срок передаётся в каждое удаление; что не успели — остаётся до следующей сессии.
    """
    factory = getattr(session.config, "_tmp_path_factory", None)
    base = Path(str(getattr(factory, "_basetemp", "") or ""))
    if not base.name or getattr(factory, "_given_basetemp", None):
        return                              # `--basetemp` задал человек: его каталог не трогаем
    root = base.parent
    if not root.is_dir():
        return
    deadline = time.monotonic() + CLEANUP_BUDGET_SECONDS
    if exitstatus == 0:
        _rm_tree(base, _left(deadline))      # зелёный прогон: смотреть нечего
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
        left = _left(deadline)
        if left <= 0:
            break                           # остальное доберёт следующая сессия
        _rm_tree(old, left)
