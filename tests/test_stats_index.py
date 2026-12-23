# -*- coding: utf-8 -*-
"""Индекс артефактов по mtime (план 27, шаг S5): снимок и метрики цикла не перечитывают архив.

Пять случаев договора шага (Д6):

T1 — изменение одного файла перечитывает только его; индекс артефактов живёт на процесс
     (`snapshot._artifact_index`) и сбрасывается `snapshot.clear_cache()`;
T2 — удаление файла убирает его из индекса и из чисел; возврат файла возвращает числа;
T3 — `cycle_metrics` с индексом равен расчёту без индекса (все ключи, `by_plan`, `errors`);
T4 — `fingerprint` меняется при правке файла и не меняется без неё; состав меток прежний;
T5 — исчезнувший во время обхода файл не роняет расчёт, а даёт строку в `errors`.

Стенд скопирован из `tests/test_stats.py` и `tests/test_autonomy_stats.py` (импорт из
соседнего тестового модуля запрещён правилом шага): фикстура пишется в `tmp_path`.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import helpers  # noqa: F401  (загружает плагин и алиасы модулей)
import project as proj
import snapshot
from step_pipeline import stats

CONFIG = {
    "project": "demo",
    "board": "demo",
    "paths": {"plans": "docs/plans", "reviews": "docs/reviews",
              "research": "docs/research", "state": ".pipeline/state"},
    "markers": {"journal": "журнал", "steps": "шаг"},
    "step_id_regex": r"(?P<id>[A-Za-z]{1,4}\d+[A-Za-z]?(?:-\d+)?)",
}

CONSTITUTION = "Конституция: docs/CONSTITUTION.md\n"

JOURNAL = """## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| — | S1 | — | — | открыт |
"""


def plan_text(title: str, *, constitution: bool = True, research: bool = False,
              edits: int | None = None) -> str:
    """Текст плана: шапка, необязательные `Конституция:` и `## Разведка`, шаги, журнал."""
    text = f"# {title}\n\n"
    if constitution:
        text += CONSTITUTION + "\n"
    if research:
        text += "## Разведка\n\nСмотрели готовые решения.\n\n"
    text += "## Шаги\n\n### S1. Первый шаг (1 дн)\n\n- Файл: `app/x.py`\n\n"
    if edits is not None:
        text += f"Правки по разведке: {edits}\n\n"
    return text + JOURNAL


def artifact_text(rows: list[str], columns: int = 8) -> str:
    """Артефакт разведки: раздел `## Кандидаты` и таблица; вердикт — последняя ячейка."""
    head = ["Кандидат", "Ссылка", "Звёзды", "Дата коммита", "Лицензия",
            "Что даёт", "Стоимость, дн", "Вердикт"]
    lines = ["# 1. Разведка: готовые решения", "", "## Кандидаты", "",
             "| " + " | ".join(head[:columns - 1] + [head[-1]]) + " |",
             "|" + "---|" * columns]
    for number, verdict in enumerate(rows, start=1):
        values = [f"кандидат-{number}", f"https://example.com/{number}", "10",
                  "2024-01-01", "MIT", "польза", "2"]
        cells = values[:columns - 1] + [verdict]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", "## Итог", "", "Решение: go", ""]
    return "\n".join(lines)


def report_text(verdict: str, sha: str | None = None) -> str:
    """Файл вердикта ревью плана: строка конституции, вердикт, метка версии плана."""
    text = ("# 1. Ревью плана\n\n## Вердикт шага\n\n"
            "Конституция: п.1, п.7 — нарушений нет\n\n"
            f"## ВЕРДИКТ: {verdict}\n")
    if sha is not None:
        text += f"\nplan_sha256: {sha}\n"
    return text


def registry_text(statuses: list[str]) -> str:
    """Реестр находок постановки: шапка таблицы и строка на находку (R11)."""
    rows = ["# Реестр находок постановки", "",
            "| ID | Класс | Находка | Что сделать | Статус |",
            "|---|---|---|---|---|"]
    rows += [f"| F-{number} | замысел | находка {number} | что-то | {status} |"
             for number, status in enumerate(statuses, start=1)]
    return "\n".join(rows) + "\n"


def make_project(root: Path, plans: dict[str, str], *,
                 artifacts: dict[str, str] | None = None,
                 history: list[dict | str] | None = None) -> Path:
    """Проект-фикстура: `pipeline.json`, планы, артефакты разведки, история тиков."""
    (root / "docs" / "plans").mkdir(parents=True)
    (root / "docs" / "reviews").mkdir(parents=True)
    (root / "docs" / "research").mkdir(parents=True)
    (root / "pipeline.json").write_text(json.dumps(CONFIG, ensure_ascii=False), encoding="utf-8")
    for name, text in plans.items():
        (root / "docs" / "plans" / name).write_text(text, encoding="utf-8")
    for name, text in (artifacts or {}).items():
        (root / "docs" / "research" / name).write_text(text, encoding="utf-8")
    if history is not None:
        state = root / ".pipeline" / "state"
        state.mkdir(parents=True)
        lines = [item if isinstance(item, str) else json.dumps(item, ensure_ascii=False)
                 for item in history]
        (state / "history.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return root


def plan_sha(root: Path, name: str) -> str:
    """sha256 сырых байтов файла плана — как его считает R6."""
    return hashlib.sha256((root / "docs" / "plans" / name).read_bytes()).hexdigest()


def proof(root: Path, plan: str, step: str, sha: str, outcomes: list[str],
          *, mtime: int) -> Path:
    """Файл доказательства прогонов с заданным `mtime` (порядок файлов — по нему)."""
    runs_dir = root / ".pipeline" / "state" / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    path = runs_dir / f"plan-{plan}-{step}-{sha}.json"
    rows = [{"command": f"cmd-{number}", "outcome": outcome, "code": 0}
            for number, outcome in enumerate(outcomes)]
    path.write_text(json.dumps({"plan": plan, "step": step, "sha": sha,
                                "total": len(rows),
                                "green": sum(1 for row in rows if row["outcome"] == "green"),
                                "runs": rows}, ensure_ascii=False), encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


def package_file(root: Path, plan: str, step: str, mode: str) -> Path:
    """Файл пакета шага: шапка чисел с режимом `целиком` или `фрагменты`."""
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    path = state / f"package-plan-{plan}-{step}.md"
    path.write_text("ПАКЕТ ШАГА — демо\n\n"
                    f"Объём пакета: 1000 символов; режим: {mode}; "
                    "файлов целиком: 1, фрагментами: 0\n\nтело\n", encoding="utf-8")
    return path


def test_index_rereads_only_changed_file(tmp_path: Path, monkeypatch) -> None:
    """T1: второй вызов не открывает файлов, правка одного плана перечитывает только его."""
    root = make_project(
        tmp_path / "project",
        {"1-plan.md": plan_text("1. План", research=True, edits=2)},
        artifacts={"1-prior-art.md": artifact_text(["берём"])},
    )
    reviews = root / "docs" / "reviews"
    (reviews / "plan-1.md").write_text(
        report_text("APPROVE", sha=plan_sha(root, "1-plan.md")), encoding="utf-8")
    (reviews / "prompt-1-S1-findings.md").write_text(
        registry_text(["закрыто", "открыто"]), encoding="utf-8")
    proof(root, "1", "S1", "a" * 40, ["green"], mtime=2_000_000_000)
    package_file(root, "1", "S1", "целиком")
    cfg = proj.read_config(root)

    reads: list[Path] = []
    original = stats._read_bytes

    def counting(path, errors, kind):
        reads.append(Path(path))
        return original(path, errors, kind)

    monkeypatch.setattr(stats, "_read_bytes", counting)
    index = stats.ArtifactIndex()
    first = stats.cycle_metrics(root, cfg, index=index)
    assert len(index) > 0
    assert first["plans_total"] == 1

    reads.clear()
    second = stats.cycle_metrics(root, cfg, index=index)
    assert reads == []
    assert second == first

    plan_file = root / "docs" / "plans" / "1-plan.md"
    with plan_file.open("a", encoding="utf-8") as handle:
        handle.write("\nДописанная строка тела плана.\n")
    reads.clear()
    changed = stats.cycle_metrics(root, cfg, index=index)
    assert set(reads) == {plan_file}
    assert changed == stats.cycle_metrics(root, cfg)

    # Проводка: индекс на процесс один и тот же, `clear_cache` его сбрасывает.
    snapshot.clear_cache()
    wired = snapshot._artifact_index(root)
    assert snapshot._artifact_index(root) is wired
    snapshot.clear_cache()
    assert snapshot._artifact_index(root) is not wired


def test_index_drops_deleted_file(tmp_path: Path) -> None:
    """T2: удалённый реестр находок уходит из индекса и из чисел; возврат — числа назад."""
    root = make_project(
        tmp_path / "project",
        {"1-plan.md": plan_text("1. План")},
        history=[{"ts": 1000.0, "action": "create_fix", "plan": 1, "step": "S1"}],
    )
    registry = root / "docs" / "reviews" / "prompt-1-S1-findings.md"
    registry.write_text(registry_text(["закрыто", "закрыто", "открыто"]), encoding="utf-8")
    cfg = proj.read_config(root)

    index = stats.ArtifactIndex()
    first = stats.cycle_metrics(root, cfg, index=index)
    assert first["findings_total"] == 3
    assert first["findings_closed"] == 2
    assert registry in index
    size = len(index)

    registry.unlink()
    removed = stats.cycle_metrics(root, cfg, index=index)
    assert removed["findings_total"] == 0
    assert removed["findings_closed"] == 0
    assert registry not in index
    assert len(index) == size - 1
    assert removed == stats.cycle_metrics(root, cfg)

    registry.write_text(registry_text(["закрыто", "закрыто", "открыто"]), encoding="utf-8")
    restored = stats.cycle_metrics(root, cfg, index=index)
    assert restored == first


def test_index_metrics_equal_without_index(tmp_path: Path) -> None:
    """T3: `cycle_metrics` с индексом равен расчёту без индекса — все ключи и `errors`."""
    root = make_project(
        tmp_path / "project",
        {"1-plan.md": plan_text("1. План", research=True, edits=2)},
        artifacts={"1-prior-art.md": artifact_text(["берём", "не берём: дорого"])},
        history=[
            {"ts": 1000.0, "action": "create_step", "plan": 1, "step": "S1"},
            {"ts": 1100.0, "action": "create_fix", "plan": 1, "step": "S1",
             "cause": "блокирующая"},
            {"ts": 1700.0, "action": "create_review", "plan": 1, "step": "S1"},
            {"ts": 1800.0, "action": "close_step", "plan": 1, "step": "S1", "commit": ""},
        ],
    )
    reviews = root / "docs" / "reviews"
    (reviews / "plan-1.md").write_text(
        report_text("APPROVE", sha=plan_sha(root, "1-plan.md")), encoding="utf-8")
    (reviews / "prompt-1-S1-findings.md").write_text(
        registry_text(["закрыто", "открыто"]), encoding="utf-8")
    # Реестр без шапки таблицы — строка в `errors` у обоих расчётов, на своём месте.
    (reviews / "prompt-1-S2-findings.md").write_text("# Реестр\n\nбез таблицы\n", encoding="utf-8")
    proof(root, "1", "S1", "a" * 40, ["red", "green"], mtime=2_000_000_000)
    package_file(root, "1", "S1", "фрагменты")
    cfg = proj.read_config(root)

    index = stats.ArtifactIndex()
    with_index = stats.cycle_metrics(root, cfg, index=index)
    without = stats.cycle_metrics(root, cfg)
    assert with_index == without
    assert with_index["plans_total"] == 1
    assert with_index["findings_total"] == 2
    assert any("prompt-1-S2-findings.md" in line for line in with_index["errors"])
    assert any("prompt-1-S2-findings.md" in line for line in without["errors"])

    with (root / "docs" / "plans" / "1-plan.md").open("a", encoding="utf-8") as handle:
        handle.write("\nПравка тела плана после разбора.\n")
    (reviews / "plan-1.md").write_text(
        report_text("REQUEST_CHANGES", sha=plan_sha(root, "1-plan.md")), encoding="utf-8")
    after_with = stats.cycle_metrics(root, cfg, index=index)
    after_without = stats.cycle_metrics(root, cfg)
    assert after_with == after_without


def test_fingerprint_changes_on_edit_and_stable_without(tmp_path: Path) -> None:
    """T4: отпечаток свежий на каждый вызов: правка видна сразу, без правки — равен."""
    root = make_project(tmp_path / "project", {"1-plan.md": plan_text("1. План")})
    cfg = json.loads((root / "pipeline.json").read_text(encoding="utf-8"))
    cfg["profiles"] = {"driver": "demo-driver"}
    (root / "pipeline.json").write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    drafts = root / "docs" / "plans" / "drafts"
    drafts.mkdir(parents=True, exist_ok=True)
    (drafts / "2-draft.md").write_text("# Черновик\n", encoding="utf-8")
    (root / "docs" / "reviews" / "plan-1.md").write_text(
        report_text("APPROVE", sha=plan_sha(root, "1-plan.md")), encoding="utf-8")
    state = root / ".pipeline" / "state"
    state.mkdir(parents=True, exist_ok=True)
    (state / "plan_1_stop.json").write_text("{}\n", encoding="utf-8")

    base = snapshot.fingerprint(root, "1", False, None)
    assert snapshot.fingerprint(root, "1", False, None) == base

    labels = {entry[0].split(":", 1)[0] for entry in base}
    assert {"config", "plan", "draft", "state", "review", "board", "registry", "profile",
            "key"} <= labels
    assert [entry[0] for entry in base if entry[0].startswith("key:")] == [
        "key:board", "key:plan", "key:preview", "key:root"]

    plan_file = root / "docs" / "plans" / "1-plan.md"
    old_ns = plan_file.stat().st_mtime_ns
    with plan_file.open("a", encoding="utf-8") as handle:
        handle.write("\nДописанная строка плана.\n")
    new_ns = max(plan_file.stat().st_mtime_ns, old_ns) + 1_000_000
    os.utime(plan_file, ns=(new_ns, new_ns))
    after_plan = snapshot.fingerprint(root, "1", False, None)
    assert after_plan != base

    (root / "docs" / "reviews" / "1-S1.md").write_text("# Ревью шага\n", encoding="utf-8")
    after_review = snapshot.fingerprint(root, "1", False, None)
    assert after_review != after_plan

    (state / "plan_1_stop.json").write_text('{"stop": "причина"}\n', encoding="utf-8")
    after_state = snapshot.fingerprint(root, "1", False, None)
    assert after_state != after_review

    assert snapshot.fingerprint(root, "2", False, None) != after_state


def test_vanished_proof_file_does_not_break_metrics(tmp_path: Path, monkeypatch) -> None:
    """T5: файл исчез во время чтения (и между листингом и stat) — ошибка строкой."""
    root = make_project(tmp_path / "project", {"1-plan.md": plan_text("1. План")})
    gone = proof(root, "1", "S1", "a" * 40, ["red"], mtime=2_000_000_000)
    proof(root, "1", "S2", "b" * 40, ["green"], mtime=2_000_000_100)
    cfg = proj.read_config(root)

    original = stats._read_bytes

    def vanishing(path, errors, kind):
        target = Path(path)
        if target == gone and gone.exists():
            gone.unlink()
        return original(path, errors, kind)

    monkeypatch.setattr(stats, "_read_bytes", vanishing)
    data = stats.cycle_metrics(root, cfg, index=stats.ArtifactIndex())
    assert any(gone.name in line for line in data["errors"])
    assert data["first_run_steps"] == 1
    assert data["first_run_red_steps"] == 0

    # Тот же исход, если файл исчез между листингом и `entry.stat()`: запись без stat.
    other = proof(root, "2", "S1", "c" * 40, ["red"], mtime=2_000_000_200)
    real_scan = stats._scan_dir

    def racing_scan(directory, pattern):
        result = []
        for name, path, st in real_scan(directory, pattern):
            if path == other:
                other.unlink()
                result.append((name, path, None))
            else:
                result.append((name, path, st))
        return result

    monkeypatch.setattr(stats, "_read_bytes", original)
    monkeypatch.setattr(stats, "_scan_dir", racing_scan)
    second = stats.cycle_metrics(root, cfg, index=stats.ArtifactIndex())
    assert any(other.name in line for line in second["errors"])
    assert second["first_run_steps"] == 1
    assert second["first_run_red_steps"] == 0
    monkeypatch.setattr(stats, "_scan_dir", real_scan)
    clean = stats.cycle_metrics(root, cfg)
    assert clean["first_run_steps"] == second["first_run_steps"]
    assert clean["first_run_red_steps"] == second["first_run_red_steps"]
