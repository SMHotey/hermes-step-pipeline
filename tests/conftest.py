# -*- coding: utf-8 -*-
"""Фикстуры плагина: проект, поддельный `hermes`, борда в sqlite."""
from __future__ import annotations

import os
import shutil
import stat
import sys
import tempfile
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
#: Сколько секунд сессия вправе тратить на уборку каталогов стендов — своей и брошенных.
#: Уборка — не работа тестов: прогон шага (таймаут 240 с) не должен краснеть из-за неё.
CLEANUP_BUDGET_SECONDS = 30
#: Корень стендов ЭТОГО репозитория. Он свой, а не общий `<temp>/pytest-of-<user>`:
#: в общем лежат стенды других проектов, и pytest снимает их на финише БЕЗ срока
#: (`_exit_stack.close` → `make_numbered_dir_with_cleanup`). Замер 04.12.2026: чужой
#: стенд на 3000 файлов (диск под антивирусом, ~14 мс на файл) добавлял к прогону
#: 16 тестов минуту сверх их 31 с; на дереве в 2 ГБ прогон шага 21-S4 упёрся в таймаут
#: 240 с именно на уборке чужого каталога — красным стал прогон, а не тесты.
#: Свой корень режет и эту уборку pytest (numbered-каталогов у нас больше нет), и наш
#: обход брошенных: в нём только сессии этого репозитория.
BASETEMP_ROOT_NAME = "pytest-step-pipeline"


def basetemp_root() -> Path:
    """Корень стендов репозитория в системном temp (`TMPDIR`/`TEMP`)."""
    return Path(tempfile.gettempdir()) / BASETEMP_ROOT_NAME


def pytest_configure(config) -> None:
    """Отдать прогону СВОЙ каталог стендов и запомнить, что он наш.

    `--basetemp` от человека уважаем: его каталог не подменяем и не убираем. Иначе у
    каждого прогона свой `run-<pid>-<мс>` внутри `basetemp_root()`, поэтому pytest не
    заводит numbered-каталоги в общем temp и на финише ничего не снимает без срока:
    уборкой владеет хук ниже, у неё бюджет.

    Без этого прогон шага 21-S4 (16 тестов, 31 с работы) убивался таймаутом 240 с:
    dots печатались, а финиш висел на удалении чужого стенда из общего `pytest-of-*`.
    """
    if getattr(config.option, "basetemp", None):
        config._pipeline_own_basetemp = None       # каталог задал человек
        return
    base = basetemp_root() / f"run-{os.getpid()}-{int(time.time() * 1000)}"
    base.parent.mkdir(parents=True, exist_ok=True)   # pytest создаёт только сам basetemp
    config.option.basetemp = str(base)
    config._pipeline_own_basetemp = base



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
    """Убрать каталоги стендов прогона: свою сессию — сразу, брошенные — в бюджете.

    Стенды живут в СВОЁМ корне (`basetemp_root()`), а не в общем `pytest-of-<user>`:
    в общем лежат деревья других проектов, которые pytest снимает на финише без срока.
    Замер 04.12.2026: прогон шага 21-S4 (16 тестов, 31 с работы) печатал все точки и
    умирал таймаутом 240 с на чужой уборке — красным становился прогон, а тесты были
    зелёными. `pytest.ini` (`tmp_path_retention_policy = all`) снимает вторую половину
    той же беды: pytest больше не удаляет basetemp сам, это делает хук — со сроком.

    Каталог упавшей сессии остаётся: по нему идёт разбор падения; его доберёт обход
    брошенных в следующем прогоне. Каталог, заданный человеком (`--basetemp`), не
    трогаем вовсе.
    """
    base = getattr(session.config, "_pipeline_own_basetemp", None)
    if base is None:
        return                              # каталог задал человек или хук не звали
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
        try:
            if old.stat().st_mtime > stale:
                continue                    # возможно, живой параллельный прогон
        except OSError:
            continue
        left = _left(deadline)
        if left <= 0:
            break                           # остальное доберёт следующая сессия
        _rm_tree(old, left)

