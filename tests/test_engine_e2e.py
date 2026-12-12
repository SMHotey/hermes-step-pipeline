# -*- coding: utf-8 -*-
"""End-to-end: движок, который плагин ставит в проект, ведёт шаг до журнала."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

from helpers import complete_card, install_project, stub_cards
import project as proj                          # noqa: E402  (алиас заведён в helpers)
import setup_flow                               # noqa: E402

#: Модуль, которого нет в каталоге движка репозитория: его кладёт тест в источник установки.
NEW_MODULE = "new_module.py"

#: Проба «что видит страж в проекте»: печатает список файлов движка из `config.py` копии.
PROBE_LIST = r"""
import config
print("\n".join(sorted(config.ENGINE_FILES)))
"""

#: Та же проба для легаси-копии (маркер есть, перечня нет) плюс вердикт стража.
PROBE_LEGACY = r"""
import config
import gate
from pathlib import Path

print("FILES:" + ",".join(sorted(config.ENGINE_FILES)))
ok, why = gate.verify_engine_integrity(Path("."))
print("VERDICT:" + why)
"""


def sh(cmd: list[str], cwd: Path,
       env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", env=env)


def engine_probe(tmp_path: Path, base: Path, body: str) -> str:
    """Выполнить код в каталоге движка стенда — отдельным процессом, `PYTHONPATH` на него.

    Импорт движка в сам тест не делается: проверяется то, что увидит страж в проекте,
    то есть `config.py`, лежащий рядом с копией движка.
    """
    script = tmp_path / "probe_engine.py"
    script.write_text(textwrap.dedent(body).lstrip("\n"), encoding="utf-8")
    env = dict(os.environ)
    env["PYTHONPATH"] = str(base)
    res = sh([sys.executable, str(script)], base, env=env)
    assert res.returncode == 0, res.stderr
    return res.stdout


def git(root: Path, *args: str) -> str:
    res = sh(["git", *args], root)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def gate(root: Path, *args: str) -> subprocess.CompletedProcess:
    return sh([sys.executable, str(root / ".pipeline" / "gate.py"), *args], root)


def test_full_cycle_close_step_and_move_on(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "e2e", board="e2eboard")
    cfg = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    cfg["git"] = {"commit": True, "push": False}
    (root / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    git(root, "init", "-b", "main")
    git(root, "config", "user.email", "test@example.com")
    git(root, "config", "user.name", "Test")
    git(root, "add", "-A")
    git(root, "commit", "-m", "init")

    # 1. нет постановки → карточка промптеру + инцидентный стоп
    assert gate(root, "--run").returncode == 0
    cards = stub_cards(hermes_stub)
    assert [c["key"] for c in cards] == ["planloop:1:S1:prompt"]
    assert cards[0]["assignee"] == "prompter"

    # 2. постановка появилась → карточка шага, инцидент снят
    (root / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text("# промт\n", encoding="utf-8")
    assert gate(root, "--run").returncode == 0
    keys = {c["key"] for c in stub_cards(hermes_stub)}
    assert "planloop:1:S1:step" in keys
    assert not (root / ".pipeline" / "state" / "plan_1_stop.json").exists()

    # 3. шаг выполнен → карточка ревью
    complete_card(hermes_stub, ":step")
    assert gate(root, "--run").returncode == 0
    review = [c for c in stub_cards(hermes_stub) if c["key"].endswith(":review:1")]
    assert review and review[0]["assignee"] == "reviewer"

    # 4. APPROVE со ссылкой на реальный коммит → журнал + commit
    sha = git(root, "rev-parse", "HEAD")
    (root / "docs" / "reviews" / "1-S1.md").write_text(
        f"## ВЕРДИКТ: APPROVE\n\nОбъект ревью: коммит `{sha}`\n", encoding="utf-8")
    complete_card(hermes_stub, ":review:1")
    assert gate(root, "--run").returncode == 0
    plan = (root / "docs" / "plans" / "1-demo.md").read_text(encoding="utf-8")
    assert "| ЗАКРЫТ |" in plan
    assert "закрыт шаг S1" in git(root, "log", "-1", "--pretty=%s")

    # 5. следующий тик берёт S2 и снова ждёт постановку
    assert gate(root, "--run").returncode == 0
    keys = {c["key"] for c in stub_cards(hermes_stub)}
    assert "planloop:1:S2:prompt" in keys


def test_status_json_has_steps(tmp_path: Path, hermes_stub: Path):
    root = install_project(tmp_path / "e2e2")
    res = gate(root, "--status", "--json")
    payload = json.loads(res.stdout)
    assert payload["decision"]["action"] == "create_step"
    assert "S1" in payload["status"]


# ─────────────── S12: список файлов движка вычисляется, а не задан кортежем ───────────────

def test_new_engine_module_arrives_with_install(tmp_path: Path, monkeypatch):
    """Новый модуль источника доезжает установкой и входит в хеш (C5, C6, Д1).

    Источник установки подменяется каталогом-копией движка плюс лишним модулем: каталог
    движка репозитория тест не трогает, а `copy_engine` читает `proj.ENGINE_SRC` при
    вызове — поэтому подмена видна и копированию, и хешу, и перечню.
    """
    root = install_project(tmp_path / "newmod")
    base = root / ".pipeline"
    # Стенд поставлен без нового модуля: этот хеш и есть «до».
    before = setup_flow.engine_digest(base)

    source = tmp_path / "engine-source"
    source.mkdir()
    for src in proj.ENGINE_SRC.glob("*.py"):
        shutil.copy2(src, source / src.name)
    (source / NEW_MODULE).write_text("# новый модуль движка\n", encoding="utf-8")

    monkeypatch.setattr(proj, "ENGINE_SRC", source)
    copied = setup_flow.copy_engine(root, force=True)
    digest = setup_flow.write_engine_marker(root)

    assert f".pipeline/{NEW_MODULE}" in copied, "нового модуля нет в списке скопированного"
    assert (base / NEW_MODULE).is_file(), "модуль не доехал до .pipeline/"
    assert digest != before, "новый модуль обязан изменить хеш движка"
    assert NEW_MODULE in (base / setup_flow.ENGINE_LIST).read_text(encoding="utf-8").split()
    assert setup_flow.engine_marker_problem(root) == ""
    assert setup_flow.engine_drift(root) == [], "копия обязана совпасть с источником"


def test_project_config_lists_installed_files(tmp_path: Path):
    """`config` из каталога проекта перечисляет ровно установленное (критерии 2 и 3).

    Стенд ставится мастером: перечень `ENGINE.files` пишет только он (`install_project`
    его не пишет). Список снимается подпроцессом — так его увидит страж в проекте.
    """
    root = tmp_path / "master"
    (root / ".pipeline").mkdir(parents=True)
    setup_flow.copy_engine(root, force=True)
    setup_flow.write_engine_marker(root)
    base = root / ".pipeline"

    installed = sorted(path.name for path in base.glob("*.py"))
    listed = (base / setup_flow.ENGINE_LIST).read_text(encoding="utf-8").split()

    assert listed == installed, "перечень обязан совпасть с установленными файлами"
    assert listed == sorted(setup_flow.engine_source_files())

    seen = engine_probe(tmp_path, base, PROBE_LIST).split()

    assert seen == installed, "config из .pipeline/ обязан перечислить установленное"


def test_extra_python_file_is_named_not_hashed(tmp_path: Path, hermes_stub: Path):
    """Сторонний `.py` назван, но не посчитан (критерий 4, Д5).

    Прецедент раскатки 07.11.2026: скрипты проверок в `.pipeline/` не должны ни менять
    маркер, ни удаляться обновлением — но и молчать о них установке больше нельзя.
    """
    root = install_project(tmp_path / "extra")
    base = root / ".pipeline"
    digest = setup_flow.write_engine_marker(root)
    (base / "s3_proof.py").write_text("print(1)\n", encoding="utf-8")

    assert setup_flow.engine_digest(base) == digest, "сторонний .py не входит в хеш"
    assert setup_flow.engine_marker_problem(root) == ""
    assert setup_flow.engine_drift(root) == []
    assert setup_flow.engine_extra(root) == ["s3_proof.py"]

    log = setup_flow.Log(quiet=True)
    assert setup_flow.upgrade(root, log, trust=False) == 0

    named = [line for line in log.lines if "s3_proof.py" in line]
    assert named, log.lines
    assert "не из движка" in named[0], named
    assert (base / "s3_proof.py").is_file(), "чужие .py обновление не удаляет"
    assert setup_flow.engine_marker_problem(root) == ""


def test_second_upgrade_is_idempotent(tmp_path: Path):
    """Повторное обновление ничего не копирует и не меняет маркер (критерий 5).

    `.pipeline/` создан пустым: после `install_project` файлы уже лежали бы, и первый
    `copy_engine(force=False)` вернул бы пустой список — проверка ничего бы не измерила.
    """
    root = tmp_path / "idem"
    (root / ".pipeline").mkdir(parents=True)

    first = setup_flow.copy_engine(root, force=False)
    assert first, "первая установка обязана скопировать движок"
    setup_flow.write_engine_marker(root)
    base = root / ".pipeline"
    marker = (base / setup_flow.ENGINE_MARKER).read_bytes()
    listing = (base / setup_flow.ENGINE_LIST).read_bytes()

    second = setup_flow.copy_engine(root, force=False)
    setup_flow.write_engine_marker(root)

    assert second == [], "повторное обновление не копирует ничего"
    assert (base / setup_flow.ENGINE_MARKER).read_bytes() == marker
    assert (base / setup_flow.ENGINE_LIST).read_bytes() == listing


def test_legacy_copy_with_marker_reads_fallback(tmp_path: Path):
    """Маркер есть, перечня нет — читается запасной кортеж, а не каталог (критерий 6).

    Так выглядит каждая установка до S12 и копия этого репозитория. `glob` по такому
    каталогу втянул бы сторонний `s3_proof.py` в список и хеш — вернулся бы прецедент
    07.11.2026, и страж отказался бы работать (код 3).
    """
    root = install_project(tmp_path / "legacy")
    base = root / ".pipeline"
    setup_flow.copy_engine(root, force=True)
    digest = setup_flow.write_engine_marker(root)
    installed = sorted(path.name for path in base.glob("*.py"))

    (base / setup_flow.ENGINE_LIST).unlink()        # легаси-копия: маркер без перечня
    (base / "s3_proof.py").write_text("print(1)\n", encoding="utf-8")
    marker = (base / setup_flow.ENGINE_MARKER).read_bytes()

    assert setup_flow.engine_digest(base) == digest, "сторонний .py не входит в хеш"

    out = engine_probe(tmp_path, base, PROBE_LEGACY)
    lines = out.splitlines()
    files = next(line for line in lines if line.startswith("FILES:"))[len("FILES:"):].split(",")
    verdict = next(line for line in lines if line.startswith("VERDICT:"))[len("VERDICT:"):]

    assert files == installed, "легаси-копия обязана читать запасной кортеж"
    assert "s3_proof.py" not in files
    assert verdict == "движок соответствует маркеру", verdict
    assert (base / setup_flow.ENGINE_MARKER).read_bytes() == marker
    assert setup_flow.engine_marker_problem(root) == ""
