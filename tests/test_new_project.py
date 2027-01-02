# -*- coding: utf-8 -*-
"""`hermes pipeline new`: новый проект одной командой (план 30, S1).

Шесть случаев постановки: `--dry-run` ничего не пишет; полный путь на `seo-affiliate`
даёт файлы конвейера, один коммит и карточку автора плана; установка получает
`no_smoke=True` и `yes=True`; непустой каталог — отказ без записей; `--no-git` не
заводит `.git`; seo-ключи на `python-web` — ошибка использования (код 2).
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli
import project as proj
import setup_flow
from step_pipeline import brief

PREFIXES = ("[1/5] каркас:", "[2/5] git:", "[3/5] setup:", "[4/5] бриф:", "[5/5] план:")


def _parse(argv: list[str]) -> argparse.Namespace:
    """Разбор строки тем же парсером, каким её видит `python -m step_pipeline.cli`."""
    parser = argparse.ArgumentParser()
    cli.build_parser(parser)
    return parser.parse_args(argv)


class _FakeHermes:
    """Подмена `proj.run_hermes`: журнал вызовов и ответ с id карточки."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def __call__(self, *argv: str, timeout: int = 180) -> SimpleNamespace:
        self.calls.append(list(argv))
        return SimpleNamespace(returncode=0, stdout='{"id": "t_card0001"}', stderr="")


@pytest.fixture()
def stand(tmp_path: Path, monkeypatch):
    """Герметичный стенд: свой cwd, git-идентичность, без токена бота и сети."""
    fake = _FakeHermes()
    monkeypatch.setattr(proj, "run_hermes", fake)
    monkeypatch.delenv(setup_flow.TOKEN_ENV, raising=False)
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Тест")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.ru")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Тест")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.ru")
    monkeypatch.chdir(tmp_path)
    return fake


def _run_cli(monkeypatch, capsys, argv: list[str]):
    capsys.readouterr()
    code = cli.run(_parse(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def _git(project: Path, *argv: str) -> str:
    res = subprocess.run(["git", "-C", str(project), *argv], capture_output=True, text=True,
                         encoding="utf-8", errors="replace", timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout.strip()


def test_dry_run_prints_steps_and_writes_nothing(tmp_path: Path, monkeypatch, capsys, stand):
    target = tmp_path / "dry-site"
    argv = ["new", str(target), "--stack", "seo-affiliate", "--partner", "ozon",
            "--url", "https://example.ru", "--email", "owner@example.ru",
            "--dry-run", "--yes"]
    code, out, err = _run_cli(monkeypatch, capsys, argv)
    assert code == 0, err
    assert "dry-run" in out
    for prefix in PREFIXES:
        assert prefix in out, (prefix, out)
    assert not target.exists()
    assert stand.calls == []


def test_full_path_seo_affiliate_creates_pipeline_commit_and_card(tmp_path: Path, monkeypatch,
                                                                   capsys, stand):
    site = tmp_path / "site"
    argv = ["new", str(site), "--stack", "seo-affiliate", "--partner", "ozon",
            "--url", "https://example.ru", "--email", "owner@example.ru", "--yes", "--plan"]
    code, out, err = _run_cli(monkeypatch, capsys, argv)
    assert code == 0, err
    assert (site / ".pipeline" / "gate.py").is_file()
    cfg = json.loads((site / "pipeline.json").read_text(encoding="utf-8"))
    assert cfg["board"]
    text = (site / "docs" / "BRIEF.md").read_text(encoding="utf-8")
    sections = brief.parse_brief(text)
    for name in brief.SECTIONS:
        assert name in sections, name
    assert "Стек: seo-affiliate" in sections["Стек"]
    assert (site / ".git").is_dir()
    assert _git(site, "rev-list", "--count", "HEAD") == "1"
    assert _git(site, "log", "-1", "--format=%s") == "каркас seo-affiliate: site"
    for prefix in PREFIXES:
        assert prefix in out, (prefix, out)
    creates = [call for call in stand.calls
               if "create" in call and "--skill" in call
               and call[call.index("--skill") + 1] == "pipeline-plan-authoring"]
    assert len(creates) == 1, stand.calls
    call = creates[0]
    key = call[call.index("--idempotency-key") + 1]
    assert key.startswith("architect:site:"), key
    assert call[call.index("--assignee") + 1] == cfg["profiles"]["driver"]
    assert "t_card0001" in out


def test_setup_is_called_with_no_smoke_and_yes(tmp_path: Path, monkeypatch, capsys, stand):
    seen: list[argparse.Namespace] = []
    real = setup_flow.run_setup

    def spy(ns):
        seen.append(ns)
        return real(ns)

    monkeypatch.setattr(setup_flow, "run_setup", spy)
    web = tmp_path / "web"
    code, out, err = _run_cli(monkeypatch, capsys,
                              ["new", str(web), "--stack", "python-web", "--yes"])
    assert code == 0, err
    assert len(seen) == 1
    assert seen[0].no_smoke is True
    assert seen[0].yes is True
    assert Path(seen[0].project).resolve() == web.resolve()
    assert not [call for call in stand.calls if any("smoke" in arg for arg in call)]
    assert (web / ".pipeline" / "gate.py").is_file()
    assert (web / "pipeline.json").is_file()
    assert "[5/5] план: пропущен" in out


def test_nonempty_directory_is_refused_without_writes(tmp_path: Path, monkeypatch, capsys,
                                                      stand):
    taken = tmp_path / "taken"
    taken.mkdir()
    (taken / "a.txt").write_text("занято", encoding="utf-8")
    code, out, err = _run_cli(monkeypatch, capsys,
                              ["new", str(taken), "--stack", "python-web", "--yes"])
    assert code == 1
    assert "ошибка" in err
    assert "не пуст" in err
    assert sorted(path.name for path in taken.iterdir()) == ["a.txt"]
    assert stand.calls == []
    assert not (taken / ".git").exists()
    assert not (taken / ".pipeline").exists()


def test_no_git_skips_git_step(tmp_path: Path, monkeypatch, capsys, stand):
    nogit = tmp_path / "nogit"
    code, out, err = _run_cli(monkeypatch, capsys,
                              ["new", str(nogit), "--stack", "python-web", "--no-git",
                               "--yes"])
    assert code == 0, err
    assert not (nogit / ".git").exists()
    assert (nogit / ".pipeline" / "gate.py").is_file()
    assert (nogit / "pipeline.json").is_file()
    assert "[2/5] git:" in out
    assert "пропущен" in out


def test_seo_keys_on_python_web_are_usage_error(tmp_path: Path, monkeypatch, capsys, stand):
    cases = (["--partner", "ozon"], ["--url", "https://example.ru"],
             ["--email", "owner@example.ru"], ["--owner", "ИП"],
             ["--referral-link", "ozon=https://example.ru/go"])
    for index, extra in enumerate(cases):
        target = tmp_path / f"web-KEY-{index}"
        code, out, err = _run_cli(monkeypatch, capsys,
                                  ["new", str(target), "--stack", "python-web", *extra,
                                   "--yes"])
        assert code == 2, (extra, code, err)
        assert "seo-affiliate" in err, (extra, err)
        assert not target.exists(), extra
        assert stand.calls == [], extra
