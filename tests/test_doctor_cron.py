# -*- coding: utf-8 -*-
"""Джобы профиля проекта глазами `doctor` (план 20, S7).

Зачем: в профиле `doorsystem` джоба `b5199fdb001d` (`pipeline_watchdog.py`) падала
с первого запуска (первый инцидент 23.11.2026, `failure_streak` 234), скрипта не было
ни в профиле, ни в одном коммите плагина, а `doctor` про неё молчал: он проверял только
свою джобу по имени и через `cron list`. Джоба, которая не может запуститься, жила
месяцами.

Что доказывает файл: `doctor` читает `cron/jobs.json` профиля проекта ТОЛЬКО чтением
(без новых вызовов `hermes` и без записи в чужой профиль) и даёт три вида строк —
проблему «скрипт джобы отсутствует» с копируемой командой снятия, предупреждение
«второй сторож» и предупреждение «джоба выключена». Джобы других проектов в том же
профиле не проверяются, отсутствие `jobs.json` не роняет диагностику.

Окружение подменено: `proj.profile_dir` (autouse `isolated_hermes_home`) смотрит
в pytest-tmp, борда — `PIPELINE_KANBAN_DB` во временном файле, `proj.run_hermes`
и `snap.snapshot` — заглушки. Живой профиль, живая борда и `hermes` не нужны.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from step_pipeline import cli, doctor, setup_flow
from step_pipeline import project as proj
from step_pipeline import snapshot as snap

PROFILE = "demo"
PREFIX = f"cron-джобы профиля {PROFILE}:"


def job(job_id: str, name: str, script: str | None, workdir: str | None,
        enabled: bool = True) -> dict:
    """Словарь джобы ровно теми полями, которые читает шаг (формат `cron/jobs.json`)."""
    return {"id": job_id, "name": name, "script": script,
            "enabled": enabled, "workdir": workdir}


def write_jobs(profile: str, jobs: list[dict]) -> Path:
    """Записать `cron/jobs.json` профиля в pytest-tmp (живой профиль не трогается)."""
    path = proj.profile_dir(profile) / "cron" / "jobs.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"jobs": jobs, "updated_at": "2026-12-09T00:00:00"},
                               ensure_ascii=False), encoding="utf-8")
    return path


def make_scripts(profile: str, names: list[str]) -> None:
    """Создать файлы скриптов в `scripts/` профиля."""
    scripts = proj.profile_dir(profile) / "scripts"
    scripts.mkdir(parents=True, exist_ok=True)
    for name in names:
        (scripts / name).write_text("print(1)\n", encoding="utf-8")


def cron_rows(report: doctor.Report, level: str) -> list[str]:
    """Строки отчёта заданного уровня с префиксом шага (прочие находки doctor не мешают)."""
    return [item for item in getattr(report, level) if item.startswith(PREFIX)]


@pytest.fixture()
def cron_project(project: Path, monkeypatch, tmp_path: Path) -> Path:
    """Проект с установленным движком и погашенными посторонними источниками doctor'а."""
    db = tmp_path / "kanban.db"
    db.write_text("", encoding="utf-8")
    monkeypatch.setenv("PIPELINE_KANBAN_DB", str(db))
    monkeypatch.setattr(snap, "snapshot", lambda *a, **k: {})
    monkeypatch.setattr(proj, "run_hermes", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout="План: страж шага (конвейер)", stderr=""))
    # Доверие и ключи — согласием: иначе doctor красный по причине, к джобам не относящейся.
    monkeypatch.setattr(setup_flow, "is_project_trusted", lambda role, path: True)
    monkeypatch.setattr(setup_flow, "has_saved_credential", lambda role: (True, "demo"))
    (project / ".pipeline" / "VERSION").write_text(setup_flow.plugin_version() + "\n",
                                                   encoding="utf-8")
    setup_flow.write_engine_marker(project)
    return project


def test_missing_script_is_a_problem_with_command(cron_project: Path, capsys):
    """Т1: копия замера — проблема с именем, скриптом, id и командой `cron rm`."""
    write_jobs(PROFILE, [job("b5199fdb001d", "Конвейеры: контроль каждые 45 минут (3 проекта)",
                             "pipeline_watchdog.py", str(cron_project))])

    report = doctor.collect(cron_project, with_lint=False)

    problems = cron_rows(report, "problems")
    assert len(problems) == 1, problems
    line = problems[0]
    assert "Конвейеры: контроль каждые 45 минут (3 проекта)" in line
    assert "pipeline_watchdog.py" in line
    assert "b5199fdb001d" in line
    assert f"hermes --profile {PROFILE} cron rm b5199fdb001d" in line
    text = doctor.format_report(report)
    assert "ЕСТЬ ПРОБЛЕМЫ" in text

    code = cli.cmd_doctor(SimpleNamespace(project=str(cron_project), plan=""))

    out = capsys.readouterr().out
    assert code == 1, out
    assert "pipeline_watchdog.py" in out


def test_working_plugin_jobs_are_not_problems(cron_project: Path):
    """Т2: штатные джобы плагина с живыми скриптами — ни проблем, ни предупреждений."""
    make_scripts(PROFILE, ["pipeline_tick.py", "pipeline_keeper.py", "pipeline_commands.py"])
    write_jobs(PROFILE, [
        job("150df5265fcb", "План: страж шага (конвейер)", "pipeline_tick.py", str(cron_project)),
        job("9d343ffcd41c", "План: смотритель (конвейер)", "pipeline_keeper.py", str(cron_project)),
        job("70c666163ecc", "План: команды (конвейер)", "pipeline_commands.py", str(cron_project)),
    ])

    report = doctor.collect(cron_project, with_lint=False)

    assert cron_rows(report, "problems") == []
    assert cron_rows(report, "warnings") == []
    assert not any("cron rm" in item for item in report.problems + report.warnings)


def test_second_watchdog_is_a_warning(cron_project: Path):
    """Т3: свой второй сторож плагина — предупреждение о дубле, а не проблема."""
    make_scripts(PROFILE, ["watchdog_launcher.py"])
    write_jobs(PROFILE, [job("c698999cfa20", "Конвейеры: сторож плагина (каждые 45 минут)",
                             "watchdog_launcher.py", str(cron_project))])

    report = doctor.collect(cron_project, with_lint=False)

    assert cron_rows(report, "problems") == []
    warnings = cron_rows(report, "warnings")
    assert len(warnings) == 1, warnings
    line = warnings[0]
    assert "Конвейеры: сторож плагина (каждые 45 минут)" in line
    assert "watchdog_launcher.py" in line
    assert "c698999cfa20" in line
    assert "смотрител" in line


def test_disabled_job_is_a_warning(cron_project: Path):
    """Т4: выключенная джоба — предупреждение с командой включения."""
    make_scripts(PROFILE, ["unblock_after_s7.py"])
    write_jobs(PROFILE, [job("6d73c2dde96b", "Конвейеры: разблокировка после S7",
                             "unblock_after_s7.py", str(cron_project), enabled=False)])

    report = doctor.collect(cron_project, with_lint=False)

    assert cron_rows(report, "problems") == []
    warnings = cron_rows(report, "warnings")
    assert len(warnings) == 1, warnings
    line = warnings[0]
    assert "Конвейеры: разблокировка после S7" in line
    assert "6d73c2dde96b" in line
    assert f"hermes --profile {PROFILE} cron resume 6d73c2dde96b" in line


def test_profile_without_jobs_file_does_not_crash(cron_project: Path):
    """Т5: профиль без `jobs.json` — заметка, а не исключение и не проблема."""
    assert not (proj.profile_dir(PROFILE) / "cron" / "jobs.json").exists()

    report = doctor.collect(cron_project, with_lint=False)

    assert cron_rows(report, "problems") == []
    notes = cron_rows(report, "notes")
    assert any("jobs.json нет или не читается" in item for item in notes), notes
    assert "ИТОГ" in doctor.format_report(report)


def test_foreign_job_is_not_checked(cron_project: Path):
    """Т6: джоба другого проекта в том же профиле — не наша, в проверку не попадает."""
    make_scripts(PROFILE, ["pipeline_tick.py"])
    write_jobs(PROFILE, [
        job("150df5265fcb", "План: страж шага (конвейер)", "pipeline_tick.py", str(cron_project)),
        job("405d39b25cd8", "Чужой проект: сторож", "other_watchdog.py", "C:\\Projects\\other"),
    ])

    report = doctor.collect(cron_project, with_lint=False)

    assert cron_rows(report, "problems") == []
    assert not any("405d39b25cd8" in item for item in cron_rows(report, "warnings"))
    notes = cron_rows(report, "notes")
    assert any("не проверялись" in item and "1" in item for item in notes), notes

    write_jobs(PROFILE, [
        job("405d39b25cd8", "Чужой проект: сторож", "other_watchdog.py", "C:\\Projects\\other"),
    ])
    only_foreign = doctor.collect(cron_project, with_lint=False)
    assert cron_rows(only_foreign, "problems") == []


def test_ready_criterion_line(cron_project: Path):
    """Т7 («Готово =»): мёртвая джоба краснит doctor, чистая фикстура даёт ИТОГ: OK."""
    make_scripts(PROFILE, ["pipeline_tick.py", "pipeline_keeper.py", "pipeline_commands.py"])
    healthy = [
        job("150df5265fcb", "План: страж шага (конвейер)", "pipeline_tick.py", str(cron_project)),
        job("9d343ffcd41c", "План: смотритель (конвейер)", "pipeline_keeper.py", str(cron_project)),
        job("70c666163ecc", "План: команды (конвейер)", "pipeline_commands.py", str(cron_project)),
    ]
    dead = job("b5199fdb001d", "Конвейеры: контроль каждые 45 минут (3 проекта)",
               "pipeline_watchdog.py", str(cron_project))
    write_jobs(PROFILE, healthy + [dead])

    text = doctor.format_report(doctor.collect(cron_project, with_lint=False))
    assert "ЕСТЬ ПРОБЛЕМЫ" in text
    assert any("pipeline_watchdog.py" in line and "cron rm" in line
               for line in text.splitlines())

    write_jobs(PROFILE, healthy)
    text = doctor.format_report(doctor.collect(cron_project, with_lint=False))
    assert "ИТОГ: OK" in text


# ─────────── джоба стража: пара «имя + workdir» (план 19, S10) ───────────

def _cron_listing(job_id: str, name: str, workdir: str) -> str:
    """Джоба в настоящем формате `cron list`: Name, Schedule, Script, Workdir."""
    lines = [f"  {job_id} [active]", f"    Name:      {name}", "    Schedule:  */10 * * * *",
             "    Script:    pipeline_tick.py"]
    if workdir:
        lines.append(f"    Workdir:   {workdir}")
    return "\n".join(lines) + "\n"


def _write_marker(project: Path, name: str) -> None:
    """Метка мастера: какую джобу он завёл (без неё проверка джобы стража не идёт)."""
    path = project / ".pipeline" / "cron.json"
    path.write_text(json.dumps({"driver": PROFILE, "name": name, "workdir": str(project),
                                "skipped": False}, ensure_ascii=False), encoding="utf-8")


def test_tick_job_found_by_name_and_workdir(cron_project: Path, monkeypatch):
    """Т8: джоба с именем проекта и его workdir — заметка «есть», проблем про неё нет."""
    name = setup_flow.cron_job_name(cron_project)
    _write_marker(cron_project, name)
    listing = _cron_listing("150df5265fcb", name, str(cron_project))
    monkeypatch.setattr(proj, "run_hermes", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=listing, stderr=""))

    report = doctor.collect(cron_project, with_lint=False)

    notes = [item for item in report.notes if item.startswith("cron-джоба стража")]
    assert any(f"есть ({name}, профиль {PROFILE})" in item for item in notes), report.notes
    assert not [item for item in report.problems if "cron-джоба стража" in item], report.problems


def test_tick_job_bound_to_foreign_project_is_a_problem(cron_project: Path, monkeypatch):
    """Т9: то же имя, чужой workdir — проблема с id и командой `cron edit --workdir`."""
    name = setup_flow.cron_job_name(cron_project)
    _write_marker(cron_project, name)
    listing = _cron_listing("150df5265fcb", name, r"C:\Projects\other")
    monkeypatch.setattr(proj, "run_hermes", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=listing, stderr=""))

    report = doctor.collect(cron_project, with_lint=False)

    problems = [item for item in report.problems if "cron-джоба стража" in item]
    assert len(problems) == 1, report.problems
    line = problems[0]
    assert "150df5265fcb" in line
    assert "чужому каталогу" in line and r"C:\Projects\other" in line
    assert "cron edit" in line and f'--workdir "{cron_project}"' in line


def test_foreign_tick_job_of_other_project_is_a_problem(cron_project: Path, monkeypatch):
    """Т10: список разобран, нашей джобы нет, есть джоба стража соседнего проекта.

    Проба ревьюера A (F1/F6): маркер нашего проекта + джоба «План: страж шага (alpha)» с
    workdir `alpha`. До правки это уходило в заметку «вывод не разобрать», и состояние было
    неотличимо от действительно неразобранного вывода (проба C). Теперь — проблема с id,
    workdir и командой, а заметки «не разобрать» нет.
    """
    _write_marker(cron_project, setup_flow.cron_job_name(cron_project))
    listing = _cron_listing("aaaabbbbcccc", "План: страж шага (alpha)", "alpha")
    monkeypatch.setattr(proj, "run_hermes", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=listing, stderr=""))

    report = doctor.collect(cron_project, with_lint=False)

    problems = [item for item in report.problems if "cron-джоба стража" in item]
    assert len(problems) == 1, report.problems
    line = problems[0]
    assert "aaaabbbbcccc" in line
    assert "План: страж шага (alpha)" in line
    assert "чужому каталогу alpha" in line
    assert "cron edit" in line and f'--workdir "{cron_project}"' in line
    assert not [item for item in report.notes if "не разобрать" in item], report.notes


def test_orphan_tick_job_is_reported_as_not_bound(cron_project: Path, monkeypatch):
    """Т11: чужая джоба с пустым workdir — проблема «не привязана к проекту», не заметка.

    Тот же корень F1/F6 с другого края: джоба с другим именем и пустым workdir уходила в
    заметку «вывод не разобрать», поэтому исход «джоба не привязана к проекту» был
    недостижим.
    """
    _write_marker(cron_project, setup_flow.cron_job_name(cron_project))
    listing = _cron_listing("ddddeeeeffff", "План: страж шага (beta)", "")
    monkeypatch.setattr(proj, "run_hermes", lambda *a, **k: SimpleNamespace(
        returncode=0, stdout=listing, stderr=""))

    report = doctor.collect(cron_project, with_lint=False)

    problems = [item for item in report.problems if "cron-джоба стража" in item]
    assert len(problems) == 1, report.problems
    line = problems[0]
    assert "ddddeeeeffff" in line
    assert "не привязана к проекту" in line
    assert not [item for item in report.notes if "не разобрать" in item], report.notes

