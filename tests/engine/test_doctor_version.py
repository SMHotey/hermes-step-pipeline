# -*- coding: utf-8 -*-
"""План 23, шаг S6: doctor называет дрейф версии движка, мастер не заводит второй сторож.

Зачем: 10.12 07:30 `hermes pipeline doctor` печатал «ИТОГ: OK», когда `.pipeline/VERSION`
был 0.53.0, а пакет в репозитории — 0.54.0. Слепое пятно: doctor сверял версию с пакетом,
из которого запущен, а не с пакетом-чекаутом проекта. Вторая половина: мастер
`ensure_keeper_cron` узнавал штатного сторожа подстрокой имени и заводил дубль, если
джоба смотрителя называлась иначе.

Что доказывает файл (шесть случаев):
- Т1: расхождение версий — проблема с обеими версиями и командой обновления;
- Т2: версии равны — замечания о версии нет;
- Т2б: пакет проекта важнее установленного (замер 10.12 07:30);
- Т3: второй прогон мастера не добавляет сторожей;
- Т4: штатный сторож на месте — `watchdog_launcher` не создаётся;
- Т4б: сторож под старым именем — второй не заводится.

Окружение подменено: проект — `engine_kit.make_project` (копия движка в `.pipeline/`),
борда — `PIPELINE_KANBAN_DB` в tmp, `snap.snapshot` и `proj.run_hermes` — заглушки,
доверие и ключ — согласием, профили — в pytest-tmp. Живой профиль не читается.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from engine_kit import ENGINE

#: Корень репозитория: плагин импортируется как пакет (как в test_tick.py).
ROOT = ENGINE.parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from step_pipeline import doctor, setup_flow  # noqa: E402
from step_pipeline import project as proj  # noqa: E402
from step_pipeline import snapshot as snap  # noqa: E402


class Result:
    """Ответ поддельного `hermes` для мастера установки."""

    def __init__(self, stdout: str = "", returncode: int = 0) -> None:
        self.stdout = stdout
        self.stderr = ""
        self.returncode = returncode


class FakeCronProfile:
    """Поддельный профиль, который ДЕРЖИТ список cron-джоб между вызовами мастера.

    Формат строк — как у настоящего `cron list` (id [status], Name, Schedule, Script,
    Workdir), чтобы `parse_cron_jobs` разбирал его без поблажек.
    """

    def __init__(self, jobs: list[dict[str, str]] | None = None) -> None:
        self.jobs: list[dict[str, str]] = list(jobs or [])
        self.calls: list[tuple] = []

    def __call__(self, *argv, timeout=180):
        items = [str(item) for item in argv]
        self.calls.append(tuple(argv))
        verb = items[3] if len(items) > 3 and items[2] == "cron" else ""
        if verb == "list":
            return Result(self.render())
        options: dict[str, str] = {}
        index = 0
        while index < len(items):
            if items[index].startswith("--"):
                following = items[index + 1] if index + 1 < len(items) else ""
                options[items[index]] = "" if following.startswith("--") else following
                index += 2 if not following.startswith("--") else 1
            else:
                index += 1
        if verb == "create":
            job = {"id": f"{0xc0ffee00 + len(self.jobs):012x}", "status": "active",
                   "name": options.get("--name", ""),
                   "script": Path(options.get("--script", "")).name,
                   "workdir": options.get("--workdir", ""),
                   "schedule": options.get("", "") or ""}
            self.jobs.append(job)
            return Result(job["id"])
        return Result()

    def render(self) -> str:
        blocks = []
        for job in self.jobs:
            lines = [f"  {job['id']} [{job['status']}]",
                     f"    Name:      {job['name']}",
                     "    Schedule:  */10 * * * *"]
            if job.get("script"):
                lines.append(f"    Script:    {job['script']}")
            if job.get("workdir"):
                lines.append(f"    Workdir:   {job['workdir']}")
            blocks.append("\n".join(lines))
        return "\n".join(blocks) + ("\n" if blocks else "")

    def creates(self) -> list[tuple]:
        return [call for call in self.calls if "create" in call]


@pytest.fixture()
def doctor_project(project: Path, monkeypatch, tmp_path: Path) -> Path:
    """Проект с установленным движком и погашенными посторонними источниками doctor'а."""
    db = tmp_path / "kanban.db"
    db.write_text("", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
    monkeypatch.setattr(proj, "profile_dir", lambda name: tmp_path / "profiles" / name)
    monkeypatch.setattr(snap, "snapshot", lambda *a, **k: {})
    monkeypatch.setattr(proj, "run_hermes",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout="", stderr=""))
    monkeypatch.setattr(setup_flow, "is_project_trusted", lambda role, path: True)
    monkeypatch.setattr(setup_flow, "has_saved_credential", lambda role: (True, "demo"))
    return project


def write_version(project: Path, version: str) -> None:
    (project / ".pipeline" / "VERSION").write_text(version + "\n", encoding="utf-8")


def version_problems(report: doctor.Report) -> list[str]:
    """Проблемы, где названы обе версии (проект и пакет)."""
    return [item for item in report.problems if "проект" in item and "пакет" in item]


def test_t1_version_skew_is_a_problem_with_both_versions(doctor_project: Path):
    """Т1: .pipeline/VERSION 0.0.1 против версии пакета — проблема с обеими версиями."""
    package = setup_flow.plugin_version()
    write_version(doctor_project, "0.0.1")

    report = doctor.collect(doctor_project, with_lint=False)

    problems = version_problems(report)
    assert len(problems) == 1, report.problems
    item = problems[0]
    assert "0.0.1" in item and package in item
    assert "hermes pipeline setup --upgrade" in item
    assert not item.startswith("движок:")
    assert "ЕСТЬ ПРОБЛЕМЫ" in doctor.format_report(report)


def test_t2_equal_versions_no_version_problem(doctor_project: Path):
    """Т2: версии равны — замечание `версия движка: X`, ни одной проблемы о версии."""
    package = setup_flow.plugin_version()
    write_version(doctor_project, package)

    report = doctor.collect(doctor_project, with_lint=False)

    assert not version_problems(report), report.problems
    assert not [item for item in report.problems
                if "hermes pipeline setup --upgrade" in item and "проект" in item]
    assert any(f"версия движка: {package}" in item for item in report.notes), report.notes


def test_t2b_project_package_wins_over_installed(doctor_project: Path):
    """Т2б: свой пакет проекта важнее установленного (замер 10.12 07:30)."""
    package = setup_flow.plugin_version()
    write_version(doctor_project, package)
    own_package = doctor_project / "step_pipeline"
    own_package.mkdir(parents=True, exist_ok=True)
    (own_package / "plugin.yaml").write_text("name: step_pipeline\nversion: 9.9.9\n",
                                             encoding="utf-8")

    report = doctor.collect(doctor_project, with_lint=False)

    problems = version_problems(report)
    assert len(problems) == 1, report.problems
    assert f"проект {package}, пакет 9.9.9" in problems[0]
    assert "hermes pipeline setup --upgrade" in problems[0]


def _stub_cron(monkeypatch, tmp_path: Path, jobs: list[dict[str, str]] | None = None
               ) -> tuple[Path, FakeCronProfile]:
    """Профили и CLI подменены: мастер пишет скрипты в tmp, `cron list` — из состояния."""
    home = tmp_path / "home"
    monkeypatch.setattr(proj, "profile_dir", lambda name: home / "profiles" / name)
    profile = FakeCronProfile(jobs)
    monkeypatch.setattr(proj, "run_hermes", profile)
    return home, profile


def test_t3_second_master_run_adds_no_watchdogs(tmp_path: Path, monkeypatch):
    """Т3: второй прогон мастера не добавляет сторожей и не пересоздаёт джобу."""
    home, profile = _stub_cron(monkeypatch, tmp_path)
    project = tmp_path / "shop"
    project.mkdir()

    setup_flow.ensure_keeper_cron("demo", project, setup_flow.Log(), skip=False)

    assert len(profile.jobs) == 1
    assert profile.jobs[0]["name"] == setup_flow.KEEPER_JOB
    assert profile.jobs[0]["script"] == "pipeline_keeper.py"
    assert len(profile.creates()) == 1
    script = home / "profiles" / "demo" / "scripts" / "pipeline_keeper.py"
    assert script.is_file()

    setup_flow.ensure_keeper_cron("demo", project, setup_flow.Log(), skip=False)

    assert len(profile.creates()) == 1
    assert len(profile.jobs) == 1
    assert profile.jobs[0]["name"] == setup_flow.KEEPER_JOB
    assert script.is_file()


def test_t4_existing_keeper_creates_no_watchdog(tmp_path: Path, monkeypatch):
    """Т4: штатный сторож на месте — `watchdog_launcher` не создаётся."""
    jobs = [{"id": "9d343ffcd41c", "status": "active", "name": setup_flow.KEEPER_JOB,
             "script": "pipeline_keeper.py", "workdir": str(tmp_path / "shop")}]
    _home, profile = _stub_cron(monkeypatch, tmp_path, jobs)
    project = tmp_path / "shop"
    project.mkdir()

    setup_flow.ensure_keeper_cron("demo", project, setup_flow.Log(), skip=False)

    assert profile.creates() == []
    assert [job["id"] for job in profile.jobs] == ["9d343ffcd41c"]
    assert not [job for job in profile.jobs
                if "watchdog_launcher" in job.get("name", "")
                or "watchdog_launcher" in job.get("script", "")]
    assert [job for job in profile.jobs if job["script"] == "pipeline_keeper.py"].__len__() == 1


def test_t4b_keeper_under_old_name_is_recognised(tmp_path: Path, monkeypatch):
    """Т4б: джоба смотрителя под старым именем узнаётся по скрипту — второй нет."""
    old_name = "План: смотритель"
    jobs = [{"id": "c0ffee000001", "status": "active", "name": old_name,
             "script": "pipeline_keeper.py", "workdir": str(tmp_path / "shop")}]
    _home, profile = _stub_cron(monkeypatch, tmp_path, jobs)
    project = tmp_path / "shop"
    project.mkdir()

    setup_flow.ensure_keeper_cron("demo", project, setup_flow.Log(), skip=False)

    assert profile.creates() == []
    assert len(profile.jobs) == 1
    assert profile.jobs[0]["name"] == old_name
