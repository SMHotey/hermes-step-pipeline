# -*- coding: utf-8 -*-
"""Режим наблюдения смотрителя (план 17, S9): разбор всех конвейеров списка.

Доказательства шага — одиннадцать случаев постановки: выключенный режим молчит, интервал
держит, разбор пишет отчёт и одну карточку, пауза уважается, отчёт не рождает действий,
три проекта дают один отчёт, новый файл доезжает движком, строка видна в ленте, CLI
пробрасывает флаги, уведомление идёт только по решениям, очередь читается живым
источником. Настоящие борда, `hermes` и реестр не трогаются: реестр — файл в `tmp_path`,
борда — sqlite со схемой `helpers.KANBAN_SCHEMA`, внешняя команда — `FakeRun`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import helpers
from helpers import KANBAN_SCHEMA, install_project, stub_cards
from step_pipeline import project as project_mod
from step_pipeline import setup_flow

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT / "step_pipeline" / "engine"
sys.path.insert(0, str(ENGINE))

import cli  # noqa: E402 - алиас пакета из helpers
import config as config_mod  # noqa: E402 - движок на sys.path
import observer  # noqa: E402
import snapshot  # noqa: E402
import step_metrics  # noqa: E402

#: Фиксированный момент: 20.11.2026, 12:00 MSK — как в соседних тестах смотрителя.
NOW = 1795164000.0

#: Блок наблюдения «включено, тихо»: уведомления в обычных случаях не нужны.
BLOCK = {"enabled": True, "interval_minutes": 45, "projects": ["*"], "notify": "off"}


# ───────────────────────────── помощники ─────────────────────────────

class FakeRun:
    """Подмена внешних команд: запоминает вызов и тело карточки, кладёт карточку в борду.

    Карточка без строки в борде невидима (`keeper_heal.card_in_board`), поэтому подделка
    обязана её вставить — иначе проверка «одна карточка» проверяла бы пустоту.
    """

    def __init__(self, db: Path, create_out: str = "t_abc12345", rc: int = 0) -> None:
        self.db = Path(db)
        self.calls: list[list[str]] = []
        self.bodies: list[str] = []
        self.create_out = create_out
        self.rc = rc

    def __call__(self, cmd, timeout):
        cmd = list(cmd)
        self.calls.append(cmd)
        if "--body-file" in cmd:
            path = Path(cmd[cmd.index("--body-file") + 1])
            self.bodies.append(path.read_text(encoding="utf-8") if path.is_file() else "")
        out = ""
        if "create" in cmd:
            out = self.create_out
            key = cmd[cmd.index("--idempotency-key") + 1]
            insert_card(self.db, self.create_out, "ready", key)
        return SimpleNamespace(returncode=self.rc, stdout=out, stderr="")

    def creates(self) -> list[list[str]]:
        return [call for call in self.calls if "create" in call]


def insert_card(db: Path, card_id: str, status: str = "ready", key: str = "",
                title: str = "карточка", assignee: str = "demo",
                heartbeat: int = 0) -> None:
    """Строка борды по схеме `helpers.KANBAN_SCHEMA` (её видят `stub_cards` и сканер)."""
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
        have = {row[1] for row in con.execute("PRAGMA table_info(tasks)")}
        row = {"id": card_id, "title": title, "status": status, "assignee": assignee,
               "idempotency_key": key, "created_at": int(NOW), "tenant": "plan"}
        if "last_heartbeat_at" in have:
            row["last_heartbeat_at"] = heartbeat
        con.execute("INSERT OR REPLACE INTO tasks (" + ", ".join(row) + ") VALUES ("
                    + ", ".join("?" * len(row)) + ")", tuple(row.values()))
        con.commit()
    finally:
        con.close()


def make_registry(tmp_path: Path, roots: list[Path], block: dict | None = None,
                  ids: list[str] | None = None) -> Path:
    """Реестр проектов во временном файле: записи и, если задан, блок `observer`."""
    entries = [{"id": (ids or [root.name for root in roots])[index],
                "name": root.name, "root": root.as_posix()}
               for index, root in enumerate(roots)]
    data: dict = {"projects": entries}
    if block is not None:
        data["observer"] = block
    path = tmp_path / "projects.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def _edit_config(root: Path, **updates) -> None:
    """Дописать ключи верхнего уровня в `pipeline.json` проекта."""
    path = root / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(updates)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _write_last(root: Path, ts: float, notified_ts: float | None = None) -> Path:
    """Отметка интервала: `ts` последнего разбора и `notified_ts` уведомления."""
    state = root / ".pipeline" / "state"
    path = state / "observer" / "last.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ts": int(ts)}
    if notified_ts is not None:
        payload["notified_ts"] = int(notified_ts)
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _files(directory: Path) -> list[str]:
    if not directory.exists():
        return []
    return sorted(path.name for path in directory.iterdir() if path.is_file())


def _history(root: Path) -> list[dict]:
    path = root / ".pipeline" / "state" / "history.jsonl"
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()]


def _report_text(result: dict) -> str:
    return Path(result["report_path"]).read_text(encoding="utf-8")


@pytest.fixture()
def sandbox(tmp_path: Path, monkeypatch) -> SimpleNamespace:
    """Окружение наблюдателя: борда в tmp, реестр — файл теста, живые пути не читаются."""
    for name in ("PIPELINE_STATE_DIR", "PIPELINE_CONFIG", "PIPELINE_REPO", "PIPELINE_PLAN"):
        monkeypatch.delenv(name, raising=False)
    db = tmp_path / "board.db"
    con = sqlite3.connect(db)
    try:
        con.executescript(KANBAN_SCHEMA)
    finally:
        con.close()
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
    return SimpleNamespace(tmp=tmp_path, db=db, run=FakeRun(db))


def _project(sandbox: SimpleNamespace, name: str = "demo") -> Path:
    return install_project(sandbox.tmp / name)


# ───────────────────────────── Т1: выключен — тишина ─────────────────────────────

def test_disabled_without_block_keeps_silence(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т1: блока `observer` нет — статус `disabled`, ни файла, ни карточки, ни строки."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE", str(make_registry(sandbox.tmp, [root])))
    cfg = config_mod.load(root)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_DISABLED
    assert result["report_path"] == ""
    assert not (root / ".pipeline" / "state" / "observer").exists()
    assert stub_cards(sandbox.db) == []
    assert _history(root) == []


def test_disabled_by_false_block(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т1: `enabled: false` — тот же тихий проход, что и без блока."""
    root = _project(sandbox)
    block = {**BLOCK, "enabled": False}
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], block)))
    cfg = config_mod.load(root)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_DISABLED
    assert not (root / ".pipeline" / "state" / "observer").exists()
    assert stub_cards(sandbox.db) == []


def test_typo_in_enabled_is_bad_config(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т1: `enabled: "да"` — `bad_config` с названием ключа, а не тихое выключение."""
    root = _project(sandbox)
    block = {**BLOCK, "enabled": "да"}
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], block)))
    cfg = config_mod.load(root)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_BAD_CONFIG
    assert "observer.enabled" in result["reason"]
    assert not (root / ".pipeline" / "state" / "observer").exists()
    assert stub_cards(sandbox.db) == []


# ───────────────────────────── Т2: интервал не истёк ─────────────────────────────

def test_interval_holds_silence(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т2: `ts = now − 600` при интервале 45 мин — `skipped`, новых файлов нет."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 600)
    before = _files(root / ".pipeline" / "state" / "observer")

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_SKIPPED
    assert result["reason"] == observer.REASON_INTERVAL
    assert _files(root / ".pipeline" / "state" / "observer") == before
    assert stub_cards(sandbox.db) == []


# ───────────────────────────── Т3: интервал истёк ─────────────────────────────

def test_interval_expired_reports_and_cards(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т3: отчёт существует, в тексте имя проекта; одна карточка и одна строка истории."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_REPORTED
    report = Path(result["report_path"])
    assert report.is_file()
    assert "demo" in _report_text(result)
    cards = stub_cards(sandbox.db)
    assert len(cards) == 1
    assert str(cards[0]["key"]).startswith("observer:")
    create = sandbox.run.creates()[0]
    assert create[create.index("--skill") + 1] == "pipeline-keeper"
    assert create[create.index("--assignee") + 1] == "demo"
    assert create[create.index("--max-runtime") + 1] == "30m"
    history = _history(root)
    assert [row["action"] for row in history] == ["observer_report"]


# ───────────────────────────── Т4: все на паузе ─────────────────────────────

def test_all_paused_exits_with_line(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т4: окно паузы у всех проектов — `paused`, причина «на паузе», ни файла, ни карточки."""
    first = _project(sandbox, "demo")
    second = _project(sandbox, "shop")
    window = {"enabled": True, "windows": [{"from": "00:00", "to": "23:59"}]}
    _edit_config(first, quiet_hours=window)
    _edit_config(second, quiet_hours=window)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [first, second], BLOCK)))
    cfg = config_mod.load(first)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_PAUSED
    assert "на паузе" in result["reason"]
    assert result["report_path"] == ""
    assert not (first / ".pipeline" / "state" / "observer").exists()
    assert stub_cards(sandbox.db) == []


# ───────────────────────────── Т5: отчёт не рождает действий ─────────────────────────────

def test_report_creates_no_action_cards(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т5: только карточка `observer:`; ни `planloop:`, ни `keeper:`, ни стопов, ни правок."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    plan = root / "docs" / "plans" / "1-demo.md"
    plan_sha = hashlib.sha256(plan.read_bytes()).hexdigest()
    prompts = sorted((root / "docs" / "prompts").rglob("*"))

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_REPORTED
    cards = stub_cards(sandbox.db)
    assert len(cards) == 1
    assert str(cards[0]["key"]).startswith("observer:")
    assert [card for card in cards if str(card["key"]).startswith("planloop:")] == []
    assert [card for card in cards if str(card["key"]).startswith("keeper:")] == []
    assert list((root / ".pipeline" / "state").glob("plan_*_stop.json")) == []
    assert hashlib.sha256(plan.read_bytes()).hexdigest() == plan_sha
    assert sorted((root / "docs" / "prompts").rglob("*")) == prompts


# ───────────────────────────── Т6: три проекта — один отчёт ─────────────────────────────

def test_three_projects_one_report(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т6: три проекта списка дают ОДИН отчёт, в тексте все три id, история — одна строка."""
    roots = [_project(sandbox, name) for name in ("demo", "shop", "third")]
    ids = ["demo", "shop", "third"]
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, roots, BLOCK, ids=ids)))
    cfg = config_mod.load(roots[0])
    _write_last(roots[0], NOW - 3600)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_REPORTED
    assert len(result["projects"]) == 3
    assert set(result["projects"]) == set(ids)
    reports = sorted((roots[0] / ".pipeline" / "state" / "observer").glob("report-*.md"))
    assert len(reports) == 1
    text = reports[0].read_text(encoding="utf-8")
    for project_id in ids:
        assert f"Проект {project_id}" in text
    assert [row["action"] for row in _history(roots[0])] == ["observer_report"]


# ───────────────────────────── Т7: файл доезжает движком ─────────────────────────────

def test_observer_registered_in_engine(tmp_path: Path) -> None:
    """Т7: `observer.py` в списке движка; отпечаток меняется от его байтов, не от соседа."""
    assert "observer.py" in config_mod.ENGINE_FILES
    assert setup_flow.ENGINE_FILES == config_mod.ENGINE_FILES

    base = tmp_path / "engine"
    base.mkdir()
    for name in config_mod.ENGINE_FILES:
        (base / name).write_bytes(b"x")
    first = setup_flow.engine_digest(base)
    (base / "observer.py").write_bytes(b"y")
    second = setup_flow.engine_digest(base)
    (base / "foreign.py").write_bytes(b"z")
    third = setup_flow.engine_digest(base)

    assert second != first
    assert third == second


# ───────────────────────────── Т8: строка видна в ленте ─────────────────────────────

def test_row_visible_in_feed_and_openable(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т8: в ленте есть `observer_report` с ярлыком «разбор» и файлом, файл читается."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    cfg_dict = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    rows = snapshot.events(root, cfg_dict)["rows"]
    row = [item for item in rows if item["kind"] == "observer_report"][0]
    assert row["label"] == "разбор"
    assert row["file"] == result["report"]
    text = snapshot.read_text_safe(root, row["file"])["text"]
    assert text.startswith("# Разбор конвейеров")


# ───────────────────────────── Т9: CLI пробрасывает флаги ─────────────────────────────

def test_cli_parser_accepts_observe() -> None:
    """Т9: `keeper --observe --now --json` разбирается парсером панельного CLI."""
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    parsed = parser.parse_args(["keeper", "--observe", "--now", "--json", "--project", "."])
    assert parsed.observe is True
    assert parsed.now is True
    assert parsed.json is True
    assert parsed.handler is cli.cmd_keeper


def test_cli_forwards_observe_flags(project: Path, monkeypatch) -> None:
    """Т9: `cmd_keeper` зовёт `keeper_heal.py` с `--observe --now --json`, без `--scan`."""
    calls: list[dict] = []

    def fake_run_engine(project_root, name, *args, **kwargs):
        calls.append({"name": name, "args": list(args)})
        return SimpleNamespace(returncode=0, stdout="{}", stderr="")

    monkeypatch.setattr(project_mod, "run_engine", fake_run_engine)
    args = argparse.Namespace(project=str(project), scan=False, heal=False, observe=True,
                              now=True, dry_run=False, json=True)

    code = cli.cmd_keeper(args)

    assert code == 0
    assert calls[0]["name"] == "keeper_heal.py"
    assert "--observe" in calls[0]["args"] and "--now" in calls[0]["args"]
    assert "--json" in calls[0]["args"] and "--scan" not in calls[0]["args"]


# ───────────────────────────── Т10: уведомление по решениям ─────────────────────────────

def test_notify_only_on_decisions_and_not_too_often(sandbox: SimpleNamespace,
                                                    monkeypatch, capsys) -> None:
    """Т10: без решений — тишина; с решением и старым `notified_ts` — одна строка и отметка."""
    root = _project(sandbox)
    block = {**BLOCK, "notify": "decisions", "notify_min_gap_hours": 6}
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], block)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    capsys.readouterr()

    quiet = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert quiet["notified"] is False
    assert "[notify]" not in capsys.readouterr().err

    # Заблокированная карточка даёт строку `решение`, а отметка уведомления — старше промежутка.
    insert_card(sandbox.db, "t_blocked01", "blocked", key="planloop:17:S3", title="шаг S3")
    _write_last(root, NOW - 3600, notified_ts=NOW - 7 * 3600)
    first = observer.observe(cfg, now=NOW, run=sandbox.run)
    err = capsys.readouterr().err
    assert first["notified"] is True
    assert err.count("[notify]") == 1
    saved = json.loads(observer.last_path(Path(cfg.state_dir)).read_text(encoding="utf-8"))
    assert saved["notified_ts"] == int(NOW)

    # Повтор в пределах промежутка — строки нет даже принудительным разбором.
    again = observer.observe(cfg, now=NOW, force=True, run=sandbox.run)
    assert again["notified"] is False
    assert "[notify]" not in capsys.readouterr().err


# ───────────────────────────── Т11: очередь — живой источник ─────────────────────────────

def _queue_file(root: Path, payload) -> Path:
    path = root / ".pipeline" / "state" / "queue.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def test_queue_absent_is_empty_not_error(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т11(1): файла нет — строка очереди `ok` со значением «очередь пуста», отчёт и карточка."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_REPORTED
    source = [item for item in result["sources"] if item["name"] == "queue"][0]
    assert source["status"] == "ok"
    assert "очередь пуста" in source["detail"]
    assert Path(result["report_path"]).is_file()
    assert len(stub_cards(sandbox.db)) == 1


def test_queue_broken_is_error_line(sandbox: SimpleNamespace, monkeypatch) -> None:
    """Т11(2): `[]` в файле очереди — строка `error` с причиной, но проход завершается."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _queue_file(root, [])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    assert result["status"] == observer.STATUS_REPORTED
    source = [item for item in result["sources"] if item["name"] == "queue"][0]
    assert source["status"] == "error"
    assert "не объект JSON" in source["detail"]
    assert Path(result["report_path"]).is_file()
    assert len(stub_cards(sandbox.db)) == 1


def test_queue_wait_marked_self_and_overdue_decision(sandbox: SimpleNamespace,
                                                     monkeypatch) -> None:
    """Т11(3): ожидание в пределах предела — `само`, сверх предела — `решение`."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    since = int(NOW) - 600
    _write_last(root, NOW - 3600)
    _queue_file(root, {"9": {"step": "S3", "holder_plan": "17", "holder_card": "t_1",
                             "since": since}})

    fresh = observer.observe(cfg, now=NOW, run=sandbox.run)
    text = _report_text(fresh)

    assert "держит шаг S3 плана 17" in text
    assert f"since {since}" in text
    line = [row for row in text.splitlines() if "держит шаг S3" in row][0]
    assert "(само:" in line

    # Предел проекта — 12 ч; ожидание старше него помечается как вопрос владельцу.
    old_since = int(NOW) - int(cfg.queue_wait_limit) - 600
    _write_last(root, NOW - 3600)
    _queue_file(root, {"9": {"step": "S3", "holder_plan": "17", "holder_card": "t_1",
                             "since": old_since}})
    overdue = observer.observe(cfg, now=NOW, run=sandbox.run)
    text = _report_text(overdue)
    line = [row for row in text.splitlines() if "держит шаг S3" in row][0]
    assert "(решение:" in line


# ───────────────────────────── паритет поиска реестра (Д2) ─────────────────────────────

def test_projects_path_matches_project_module(tmp_path: Path, monkeypatch) -> None:
    """Д2: порядок поиска реестра совпадает с `project.projects_file` в трёх состояниях."""
    env_file = tmp_path / "env.json"
    env_file.write_text("{}", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE", str(env_file))
    assert observer.projects_path() == project_mod.projects_file()

    monkeypatch.delenv("PIPELINE_PROJECTS_FILE")
    home = tmp_path / "hermes-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setenv("HERMES_HOME", str(home))
    assert observer.projects_path() == project_mod.projects_file()

    (home / "projects.json").write_text("{}", encoding="utf-8")
    assert observer.projects_path() == project_mod.projects_file() == home / "projects.json"


# ──────────────── профиль карточки и хвост лога роли (F1, реестр 17-S9) ────────────────

def test_card_profile_and_log_errors_reach_report(sandbox: SimpleNamespace,
                                                  monkeypatch) -> None:
    """F1/F8: профиль карточки доходит до разбора, хвост лога роли даёт строку «решение».

    До правки `_read_cards` не отдавал `assignee`, поэтому источник логов всегда был
    `skipped` с ложной причиной, а строка карточки печатала «профиль —».
    """
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    insert_card(sandbox.db, "t_run00001", "running", key="planloop:17:S9",
                title="шаг S9", assignee="pipeline", heartbeat=int(NOW) - 120)
    log = sandbox.tmp / "agent.log"
    log.write_text("INFO: старт\nERROR: постановка не собралась\n", encoding="utf-8")
    monkeypatch.setattr(step_metrics, "agent_log",
                        lambda role: log if role == "pipeline" else None)

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    source = [item for item in result["sources"] if item["name"] == "logs"][0]
    assert source["status"] == "ok", source
    assert "профиль pipeline" in text
    line = [row for row in text.splitlines() if "ошибки в логе роли pipeline" in row][0]
    assert "(решение:" in line


def test_cards_without_profile_are_named_honestly(sandbox: SimpleNamespace,
                                                  monkeypatch) -> None:
    """F1: карточка без профиля — причина `skipped` названа точно, а не «ролей нет»."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    insert_card(sandbox.db, "t_run00002", "running", key="planloop:17:S9",
                title="шаг S9", assignee="")

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    source = [item for item in result["sources"] if item["name"] == "logs"][0]
    assert source["status"] == "skipped"
    assert "нет профиля-исполнителя" in source["detail"]


# ──────────────── свежесть cron по возрасту истории (F2, реестр 17-S9) ────────────────

def _write_history(root: Path, stamps: list[int]) -> Path:
    """Строки истории хоста: `ts` и действие, как их пишет `gate.append_history`."""
    path = root / ".pipeline" / "state" / "history.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"ts": stamp, "at": "20.11.2026 12:00:00", "plan": "", "step": "",
             "action": "observer_report", "detail": "", "report": ""} for stamp in stamps]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def _write_cron(root: Path, driver: str = "pipeline") -> Path:
    path = root / ".pipeline" / "cron.json"
    path.write_text(json.dumps({"driver": driver}), encoding="utf-8")
    return path


def test_silent_cron_line_when_history_stale(sandbox: SimpleNamespace,
                                             monkeypatch) -> None:
    """F2/F9: живая метка cron и история старше периода джобы с запасом — строка «cron молчит»."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _write_cron(root, "pipeline")
    _write_history(root, [int(NOW) - 6 * 3600])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    source = [item for item in result["sources"] if item["name"] == "cron"][0]
    assert source["status"] == "ok", source
    assert "последняя запись истории 6 ч 0 мин назад" in source["detail"]
    line = [row for row in text.splitlines() if "cron молчит" in row][0]
    assert "6 ч 0 мин" in line
    assert "(решение:" in line


def test_fresh_history_keeps_cron_quiet(sandbox: SimpleNamespace, monkeypatch) -> None:
    """F2: история свежее интервала — строки «cron молчит» нет."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _write_cron(root, "pipeline")
    _write_history(root, [int(NOW) - 300])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    source = [item for item in result["sources"] if item["name"] == "cron"][0]
    assert source["status"] == "ok", source
    assert "cron молчит" not in text


def test_cron_without_history_is_skipped_not_silent(sandbox: SimpleNamespace,
                                                    monkeypatch) -> None:
    """F2: метка есть, истории нет — `skipped` с причиной, а не выдуманная строка молчания."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _write_cron(root, "pipeline")

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    source = [item for item in result["sources"] if item["name"] == "cron"][0]
    assert source["status"] == "skipped"
    assert "истории нет" in source["detail"]
    assert "cron молчит" not in text


def test_one_hour_silence_is_not_cron_death(sandbox: SimpleNamespace,
                                            monkeypatch) -> None:
    """F14/F07: час молчания при `interval_minutes: 45` — норма живого часового cron.

    История проекта обновляется самим проходом наблюдения раз в час, поэтому порог
    молчания — период джобы смотрителя плюс запас, а не интервал наблюдения.
    """
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _write_cron(root, "pipeline")
    _write_history(root, [int(NOW) - 60 * 60])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    source = [item for item in result["sources"] if item["name"] == "cron"][0]
    assert source["status"] == "ok", source
    assert "последняя запись истории 1 ч 0 мин назад" in source["detail"]
    assert "cron молчит" not in text


def test_silence_beyond_hour_and_grace_names_cron_death(sandbox: SimpleNamespace,
                                                        monkeypatch) -> None:
    """F14/F07: молчание сверх часа с запасом — строка «cron молчит» с меткой `решение`."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root], BLOCK)))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 3600)
    _write_cron(root, "pipeline")
    _write_history(root, [int(NOW) - 90 * 60])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    line = [row for row in text.splitlines() if "cron молчит" in row][0]
    assert "1 ч 30 мин" in line
    assert "периода джобы" in line
    assert "1 ч 15 мин" in line
    assert "(решение:" in line


def test_silence_measure_comes_from_cron_period() -> None:
    """F14/F07: мера молчания — период джобы плюс запас; длинный интервал её поднимает."""
    assert observer._silence_limit(45 * 60) == 75 * 60
    assert observer._silence_limit(0) == 75 * 60
    assert observer._silence_limit(120 * 60) == 135 * 60


def test_long_interval_raises_silence_limit(sandbox: SimpleNamespace,
                                            monkeypatch) -> None:
    """F14/F07, соседняя ветка: интервал 2 ч делает нормальным возраст истории 90 мин."""
    root = _project(sandbox)
    monkeypatch.setenv("PIPELINE_PROJECTS_FILE",
                       str(make_registry(sandbox.tmp, [root],
                                         {**BLOCK, "interval_minutes": 120})))
    cfg = config_mod.load(root)
    _write_last(root, NOW - 7200)
    _write_cron(root, "pipeline")
    _write_history(root, [int(NOW) - 90 * 60])

    result = observer.observe(cfg, now=NOW, run=sandbox.run)

    text = _report_text(result)
    assert result["status"] == "reported", result["status"]
    assert "cron молчит" not in text
