# -*- coding: utf-8 -*-
"""Канал уведомлений в `doctor`: три причины вместо одной немой строки (шаг 15-S5).

План 15 требовал от диагностики различить «выключено владельцем», «нет переменной токена» и
«нет переменной чата» и к каждой причине дать команду, которая её лечит. Проверяем функцию
`doctor.notify_rows` напрямую, без снимка, борды и подпроцессов: у неё собственный вход, а
сеть подменена так, что вызов `get_me` роняет тест — при выключенном канале и при недостаче
значений его быть не должно.

Значения в `.env` фиктивные (`123:FAKE`, `42`): секрет в тестах не живёт, а тест «имена, а не
значения» утверждает, что ни одна строка отчёта токена не содержит.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from step_pipeline import doctor, setup_flow
from step_pipeline import project as proj
from step_pipeline import snapshot as snap

TOKEN = "123:FAKE"
CHAT = "42"
TOKEN_ENV = setup_flow.TOKEN_ENV
CHAT_ENV = setup_flow.CHAT_ENV


def notify_cfg(project: Path, **flags) -> dict:
    """Конфиг фикстурного проекта с состоянием канала из теста (остальные ключи — как есть)."""
    cfg = proj.read_config(project)
    notify = dict(cfg.get("notify") or {})
    notify.update(flags)
    cfg["notify"] = notify
    return cfg


def driver_of(cfg: dict) -> str:
    return setup_flow.roles_from_config(cfg)[0]


def write_env(project: Path, driver: str, *, token: bool = False, chat: bool = False) -> None:
    """Положить в `.env` профиля драйвера только запрошенные переменные.

    Путь берётся через `proj.profile_dir`: автоподстановка `tests/conftest.py` подменяет его
    на pytest-tmp, поэтому настоящие профили Hermes тест не трогает.
    """
    lines: list[str] = []
    if token:
        lines.append(f"{TOKEN_ENV}={TOKEN}")
    if chat:
        lines.append(f"{CHAT_ENV}={CHAT}")
    path = proj.profile_dir(driver) / ".env"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(line + "\n" for line in lines), encoding="utf-8")


@pytest.fixture()
def no_network(monkeypatch):
    """Telegram, который падает при вызове: там, где сети быть не должно, тест это докажет."""
    def boom(*_args, **_kwargs):
        raise AssertionError("сеть вызвана")

    monkeypatch.setattr(doctor.telegram, "get_me", boom)


class TestDisabledChannel:
    def test_owner_disabled_channel_names_owner_and_recipe(self, project: Path, no_network):
        """Выключено владельцем, значений нет: причина названа и рецепт ведёт к мастеру."""
        cfg = notify_cfg(project, enabled=False, skipped=True)
        driver = driver_of(cfg)

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert problems == []
        assert len(notes) == 1
        line = notes[0]
        assert "выключен владельцем" in line
        assert "notify.skipped=true" in line
        assert "hermes pipeline setup" in line
        assert "--yes" in line and "--no-smoke" in line
        # Порядок ветвей (Р10 постановки): у включённого канала `skipped` не спрашивается.
        cfg["notify"]["enabled"] = True
        forced_notes, forced_problems = doctor.notify_rows(project, cfg, driver)
        assert forced_notes == []
        assert len(forced_problems) == 1

    def test_channel_off_without_skip_is_unfinished_setup(self, project: Path, no_network):
        """`enabled=false` без `skipped` — незакрытый шаг установки, а не выбор владельца."""
        cfg = notify_cfg(project, enabled=False)
        assert "skipped" not in (cfg.get("notify") or {})
        driver = driver_of(cfg)

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert problems == []
        assert len(notes) == 1
        assert "шаг Telegram в установке не закрыт" in notes[0]
        assert "hermes pipeline setup" in notes[0]

    def test_disabled_channel_with_env_values_shows_enable_command(
            self, project: Path, no_network):
        """Значения уже лежат: хватает включить канал одним ключом конфига."""
        cfg = notify_cfg(project, enabled=False, skipped=True)
        driver = driver_of(cfg)
        write_env(project, driver, token=True, chat=True)

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert problems == []
        assert len(notes) == 1
        line = notes[0]
        assert "выключен владельцем" in line
        assert "hermes pipeline config --project" in line
        assert "--set notify.enabled true" in line


class TestEnabledChannel:
    def test_enabled_channel_without_token_is_a_problem(self, project: Path, no_network):
        """Включённый канал без токена теряет уведомления молча — это проблема, не заметка."""
        cfg = notify_cfg(project, enabled=True)
        driver = driver_of(cfg)
        write_env(project, driver, chat=True)

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert notes == []
        assert len(problems) == 1
        assert TOKEN_ENV in problems[0]
        assert "hermes pipeline setup" in problems[0]
        assert "@" not in problems[0]

    def test_enabled_channel_without_chat_is_a_problem(self, project: Path, no_network):
        """Пинг без chat id бессмыслен: отказ обязан быть проблемой и без сети."""
        cfg = notify_cfg(project, enabled=True)
        driver = driver_of(cfg)
        write_env(project, driver, token=True)

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert notes == []
        assert len(problems) == 1
        assert CHAT_ENV in problems[0]
        assert "hermes pipeline setup" in problems[0]

    def test_enabled_channel_reports_ready_bot_and_chat(self, project: Path, monkeypatch):
        """Настроенный канал печатает «канал настроен» с именем бота и chat id."""
        cfg = notify_cfg(project, enabled=True)
        driver = driver_of(cfg)
        write_env(project, driver, token=True, chat=True)
        monkeypatch.setattr(doctor.telegram, "get_me",
                            lambda _token, **_kwargs: {"username": "pipe_bot"})

        notes, problems = doctor.notify_rows(project, cfg, driver)

        assert problems == []
        assert notes == [f"Telegram: канал настроен — @pipe_bot → {CHAT}"]

    def test_output_names_variables_but_not_values(self, project: Path, monkeypatch):
        """Токен не попадает ни в строки, ни в готовый текст отчёта: только имена."""
        cfg = notify_cfg(project, enabled=True)
        driver = driver_of(cfg)
        write_env(project, driver, token=True, chat=True)
        monkeypatch.setattr(doctor.telegram, "get_me",
                            lambda _token, **_kwargs: {"username": "pipe_bot"})

        notes, problems = doctor.notify_rows(project, cfg, driver)
        report = doctor.Report(notes=list(notes), problems=list(problems))

        assert TOKEN not in doctor.format_report(report)
        for line in notes + problems:
            assert TOKEN not in line


class TestCollectWiring:
    def test_collect_uses_notify_rows(self, project: Path, monkeypatch, tmp_path: Path):
        """`collect` только распаковывает: уровня note у канала фикстуры хватает на итог OK.

        Итог `doctor` в этом тесте не проверяется: у фикстурного проекта свои проблемы
        (доверие, ключи), к каналу они не относятся. Внешние источники погашены так же, как
        в `tests/test_doctor_drift.py`.
        """
        db = tmp_path / "kanban.db"
        db.write_text("", encoding="utf-8")
        monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
        monkeypatch.setattr(snap, "snapshot", lambda *_args, **_kwargs: {})
        monkeypatch.setattr(proj, "run_hermes",
                            lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="",
                                                                      stderr=""))

        report = doctor.collect(project, with_lint=False)
        text = doctor.format_report(report)

        assert any("шаг Telegram в установке не закрыт" in note for note in report.notes)
        assert "Telegram: не настроен" not in text
        assert not any(problem.startswith("Telegram:") for problem in report.problems)


def write_health(project: Path, **sections: Any) -> Path:
    """Витрина здоровья в каталоге состояния фикстурного проекта.

    Форма — живой `health.json` из `.pipeline/state` (ключи `collected_at`,
    `collected_ts`, `keeper`, `notify`, `tick`, `stops`): строки `doctor` и плитки
    панели под другую форму не подстраиваются.
    """
    state = proj.state_dir(project)
    state.mkdir(parents=True, exist_ok=True)
    payload: dict[str, Any] = {"collected_at": "13.12.2026 13:00:00",
                               "collected_ts": 1797156000}
    payload.update(sections)
    path = state / doctor.HEALTH_FILE
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def collect_report(project: Path, monkeypatch, tmp_path: Path):
    """`doctor.collect` фикстурного проекта с погашенными внешними источниками."""
    db = tmp_path / "kanban.db"
    db.write_text("", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
    monkeypatch.setattr(snap, "snapshot", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(proj, "run_hermes",
                        lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stdout="",
                                                                  stderr=""))
    return doctor.collect(project, with_lint=False)


class TestVitrineRows:
    """Две строки диагностики из `health.json`: смотритель и доставка (шаг 24-S5).

    Стенд — фикстура `project`: витрину пишем сами, сеть и борда не нужны вовсе.
    """

    def test_silent_keeper_is_a_warning_with_both_numbers(self, project: Path):
        """V1: обход 130 мин при умолчании движка 120 — замечание с возрастом и порогом.

        Боевой вход: `proj.read_config` фикстуры, в `pipeline.json` ключа `keeper` нет
        (F07 шага 24-S5 — прежний тест вписывал порог руками и маскировал дефект).
        """
        write_health(project, keeper={"silent_minutes": 130,
                                      "note": "отметка обхода есть"},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00",
                             "code": "", "unreachable_since": None})
        cfg = proj.read_config(project)

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert len(warnings) == 1, warnings
        line = warnings[0]
        assert line.startswith("смотритель:")
        assert "130" in line and "120" in line
        assert "hermes pipeline keeper --scan --now" in line
        assert not any(note.startswith("смотритель:") for note in notes)
        assert any(note.startswith("доставка:") for note in notes)

    def test_keeper_quiet_under_default_threshold_is_a_note(self, project: Path):
        """V1: 100 мин тишины при умолчании 120 — ещё не молчит, замечания нет."""
        write_health(project, keeper={"silent_minutes": 100},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})
        cfg = proj.read_config(project)

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert warnings == []
        keeper_lines = [note for note in notes if note.startswith("смотритель:")]
        assert keeper_lines == ["смотритель: последний обход 100 мин назад"], notes

    def test_explicit_threshold_in_config_wins_over_default(self, project: Path):
        """V1: ключ `keeper.silence_minutes` в `pipeline.json` сильнее умолчания движка."""
        write_health(project, keeper={"silent_minutes": 100},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})
        cfg = proj.read_config(project)
        cfg["keeper"] = {"silence_minutes": 60}

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert len(warnings) == 1, warnings
        assert "100" in warnings[0] and "60" in warnings[0]
        assert not any(note.startswith("смотритель:") for note in notes)

    def test_keeper_not_an_object_falls_back_to_default(self, project: Path):
        """V1: `keeper` строкой (роль) — не порог; берётся умолчание движка, без падения."""
        write_health(project, keeper={"silent_minutes": 130},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})
        cfg = proj.read_config(project)
        cfg["keeper"] = "reviewer"

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert len(warnings) == 1, warnings
        assert "120" in warnings[0]

    def test_failed_delivery_is_a_warning_with_code(self, project: Path):
        """V2: журнал доставки с отказом — замечание с кодом отказа."""
        write_health(project, keeper={"silent_minutes": 5},
                     notify={"journal": True, "last_ok_at": None,
                             "code": "notify_unreachable",
                             "unreachable_since": "13.12.2026 12:00:00"})
        cfg = proj.read_config(project)

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert len(warnings) == 1, warnings
        assert warnings[0].startswith("доставка:")
        assert "notify_unreachable" in warnings[0]
        assert any(note.startswith("смотритель:") for note in notes)

    def test_all_alive_has_no_warnings(self, project: Path):
        """V3: свежая отметка и живая доставка — обе строки в notes, замечаний нет."""
        write_health(project, keeper={"silent_minutes": 5},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00",
                             "code": "", "unreachable_since": None})
        cfg = proj.read_config(project)

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert warnings == []
        assert any(note.startswith("смотритель:") for note in notes)
        assert any(note.startswith("доставка: жива") for note in notes)

    def test_disabled_keeper_is_a_note_not_a_problem(self, project: Path):
        """V4: `keeper.silence_minutes: 0` — выключено владельцем, замечания нет."""
        write_health(project, keeper={"silent_minutes": 5},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})
        cfg = proj.read_config(project)
        cfg["keeper"] = {"silence_minutes": 0}

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert warnings == []
        keeper_lines = [note for note in notes if note.startswith("смотритель:")]
        assert len(keeper_lines) == 1
        assert "выключен" in keeper_lines[0]

    def test_keeper_off_file_disables_the_check(self, project: Path):
        """V4: файл-выключатель `.pipeline/state/keeper.off` — то же «выключен»."""
        write_health(project, keeper={"silent_minutes": 5},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})
        cfg = proj.read_config(project)
        (proj.state_dir(project) / doctor.OFF_MARKER).write_text("", encoding="utf-8")

        notes, warnings = doctor.vitrine_rows(project, cfg)

        assert warnings == []
        assert any("выключен" in note for note in notes if note.startswith("смотритель:"))

    def test_collect_carries_both_lines(self, project: Path, monkeypatch, tmp_path: Path):
        """V5: строки доезжают до отчёта `collect`, а не остаются в функции."""
        write_health(project, keeper={"silent_minutes": 5},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})

        report = collect_report(project, monkeypatch, tmp_path)

        assert any(note.startswith("смотритель:") for note in report.notes)
        assert any(note.startswith("доставка:") for note in report.notes)

    def test_collect_warns_about_silent_keeper_on_real_entry(self, project: Path, monkeypatch,
                                                             tmp_path: Path):
        """V5/F07: `collect` без ключа `keeper` в конфиге — предупреждение с умолчанием 120.

        Это боевой путь панели и `hermes pipeline doctor`: конфиг читается проектом,
        а не собирается тестом, поэтому подмешать порог здесь негде.
        """
        write_health(project, keeper={"silent_minutes": 130},
                     notify={"journal": True, "last_ok_at": "13.12.2026 13:00:00"})

        report = collect_report(project, monkeypatch, tmp_path)

        keeper_warnings = [line for line in report.warnings
                           if line.startswith("смотритель:")]
        assert len(keeper_warnings) == 1, report.warnings
        assert "130" in keeper_warnings[0] and "120" in keeper_warnings[0]
        assert not any(problem.startswith("смотритель:") for problem in report.problems)

    def test_collect_says_no_data_without_vitrine(self, project: Path, monkeypatch,
                                                  tmp_path: Path):
        """V5: витрины нет — честное «нет данных» вместо догадки, и это не проблема."""
        report = collect_report(project, monkeypatch, tmp_path)

        assert any("нет данных" in note for note in report.notes
                   if note.startswith("смотритель:"))
        assert any("нет данных" in note for note in report.notes
                   if note.startswith("доставка:"))
        assert not any(problem.startswith(("смотритель:", "доставка:"))
                       for problem in report.problems)
