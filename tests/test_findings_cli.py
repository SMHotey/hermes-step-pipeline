# -*- coding: utf-8 -*-
"""Закрытие находки шага командой: `hermes pipeline plan --finding|--list-findings` (план 22, S2).

Зачем команда: находку, которую ревьюер оставил `не блокирует` и адресовал владельцу, до
сих пор закрывали правкой Markdown руками, а движок снимает код с держания шага только при
статусе ровно `закрыто` (`gate.closed_step_finding_codes`). Команда пишет тот же файл и тот
же формат, поэтому второго носителя статуса не появляется.

Что проверяется (случаи плана Т1–Т6):
- закрытие пишет `закрыто` и факт в одну строку, движок читает результат своим разбором;
- пустой факт и неизвестный id/адрес — отказ с кодом 2, файл байт в байт прежний;
- соседние строки, шапка и преамбула целы, переводы строк (в том числе CRLF) не меняются;
- `--list-findings` файл не меняет, `--json` даёт `total` и `rows`;
- повторное закрытие — отказ: первый факт владельца не перезаписывается.

Обработчик зовётся напрямую (`cli.cmd_plan`), а не через `cli.run`: `run` переключает
настоящие потоки через `proj.setup_stdio()`, и `capsys` становится бесполезен (так же в
`tests/test_plan_accept.py`).
"""
from __future__ import annotations

import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

import helpers  # noqa: F401  (загружает плагин и алиасы)
import cli

TESTS = Path(__file__).resolve().parent
ENGINE = TESTS.parent / "step_pipeline" / "engine"
if str(ENGINE) not in sys.path:
    sys.path.insert(0, str(ENGINE))

import gate  # noqa: E402 - движок импортирует соседей плоско

# Стенд: пять колонок реестра шага, преамбула до таблицы и три строки в трёх статусах.
# `F01` стоит в колонке «Находка» намеренно: код держания шага движок берёт оттуда
# (`registry.finding_code`), и закрытие обязано его не трогать.
REGISTRY = (
    "# Реестр находок шага 1-S1\n"
    "\n"
    "Находки ревью шага 1-S1. Закрывает владелец командой `hermes pipeline plan --finding`.\n"
    "\n"
    "| ID | Класс | Находка | Что сделать | Статус |\n"
    "|---|---|---|---|---|\n"
    "| F1 | значимая       | F01 «правка вне объявленных файлов» — `a.py` | назвать объём шага"
    " | не блокирует |\n"
    "| F2 | блокирующая    | F03 «гейт красный» — `t.py`                  | починить гейт"
    "      | открыто      |\n"
    "| F3 | стилистическая | лишняя пустая строка в отчёте                | убрать строку"
    "      | закрыто      |\n"
)

FACT = "решение владельца 06.12: объём принят"

# Живой вид реестра 17-S10 (F1 ревью 23-S1): шестая ячейка `Закрыто: …` дописана ПЕРЕД статусом.
# Страж такую строку читает с шага 23-S1; ручная ветка закрытия обязана видеть её так же.
SIX_CELLS_REGISTRY = (
    "# Реестр находок шага 1-S1\n"
    "\n"
    "| ID | Класс | Находка | Что сделать | Статус |\n"
    "|---|---|---|---|---|\n"
    "| F1 | стилистическая | лишняя пустая строка в отчёте | убрать строку | закрыто |\n"
    "| F2 | блокирующая | F03 «гейт красный» — `t.py` | починить гейт"
    " | Закрыто: круг 1 | открыто |\n"
)


def _cmd(project: Path, *, listing: bool = False, check: str = "", accept: str = "",
         list_findings: str = "", finding: list[str] | None = None, fact: str = "",
         as_json: bool = False) -> int:
    """Вызвать обработчик так, как его позвал бы `hermes pipeline plan ...`."""
    return cli.cmd_plan(Namespace(list=listing, check=check, accept=accept,
                                  list_findings=list_findings, finding=finding or [],
                                  fact=fact, json=as_json, project=str(project)))


def _registry(project: Path, text: str = REGISTRY) -> Path:
    """Реестр шага 1-S1 с точными байтами: `newline=""` нужен, иначе Windows сложит CRLF."""
    path = project / "docs" / "reviews" / "step-1-S1-findings.md"
    path.write_bytes(text.encode("utf-8"))
    return path


def _rows(path: Path) -> list[dict]:
    """Строки реестра — тем же разбором движка, каким их читает тик."""
    return gate.load_findings(path, gate.STEP_FINDINGS_HEADER, gate.STEP_FINDINGS_KEYS,
                              kinds=gate.STEP_FINDING_KINDS)


def _row_of(project: Path, name: str) -> Path:
    return project / "docs" / "reviews" / f"step-{name}-findings.md"


def test_close_writes_closed_status_and_fact(project: Path, monkeypatch, capsys):
    """Т1: закрытие пишет `закрыто` и факт в одну строку, движок видит `закрыто`."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_text(encoding="utf-8")

    assert _cmd(project, finding=["1-S1", "F1"], fact=FACT) == 0

    after = path.read_text(encoding="utf-8")
    rows = {row["id"]: row for row in _rows(path)}
    assert rows["F1"]["status"] == "закрыто"
    assert rows["F1"]["action"].endswith(f"— закрыто: {FACT}")
    # Прочие ячейки строки — прежний текст: код держания шага берётся из «Находки».
    assert rows["F1"]["kind"] == "значимая"
    assert rows["F1"]["text"] == "F01 «правка вне объявленных файлов» — `a.py`"
    line = [item for item in after.splitlines() if item.startswith("| F1 ")]
    assert len(line) == 1
    assert line[0].endswith("| закрыто |")
    assert len(after.splitlines()) == len(before.splitlines())
    out = capsys.readouterr().out
    assert "F1" in out and "закрыто" in out


def test_empty_fact_refused(project: Path, monkeypatch, capsys):
    """Т2: пустой факт — отказ с кодом 2, файл байт в байт прежний."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_bytes()

    assert _cmd(project, finding=["1-S1", "F1"], fact="   ") == 2

    assert path.read_bytes() == before
    assert "факт" in capsys.readouterr().err.casefold()


def test_unknown_id_refused(project: Path, monkeypatch, capsys):
    """Т3: неизвестный id — отказ с кодом 2, файл прежний, текст называет id."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_bytes()

    assert _cmd(project, finding=["1-S1", "F99"], fact=FACT) == 2

    assert path.read_bytes() == before
    assert "F99" in capsys.readouterr().err


def test_unknown_address_refused(project: Path, monkeypatch, capsys):
    """Т3, подслучай: неизвестный адрес (плана 9 нет) — отказ с кодом 2, файла не касается."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_bytes()

    assert _cmd(project, finding=["9-S1", "F1"], fact=FACT) == 2
    assert _cmd(project, list_findings="9-S1") == 2

    assert path.read_bytes() == before
    assert capsys.readouterr().err.strip()


def test_neighbour_rows_and_header_intact(project: Path, monkeypatch):
    """Т4: закрывается средняя строка — преамбула, шапка, разделитель и соседи те же байты."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_text(encoding="utf-8").splitlines()

    assert _cmd(project, finding=["1-S1", "F2"], fact=FACT) == 0

    after = path.read_text(encoding="utf-8").splitlines()
    assert len(after) == len(before)
    touched = 0
    for old, new in zip(before, after):
        if old == new:
            continue
        assert old.startswith("| F2 "), old
        touched += 1
    assert touched == 1
    # Соседи остались в прежних статусах: закрытие средней строки их не нормализовало.
    rows = {row["id"]: row for row in _rows(path)}
    assert rows["F1"]["status"] == "не блокирует"
    assert rows["F3"]["status"] == "закрыто"
    assert rows["F2"]["status"] == "закрыто"
    assert [item for item in after if item.startswith("# ")][0] == before[0]


def test_crlf_registry_stays_crlf(project: Path, monkeypatch):
    """Т4, подслучай: реестр с CRLF остаётся с CRLF — наивная перезапись дала бы дифф «весь файл»."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project, REGISTRY.replace("\n", "\r\n"))

    assert _cmd(project, finding=["1-S1", "F1"], fact=FACT) == 0

    data = path.read_bytes()
    assert b"\r\n" in data
    assert b"\r\r\n" not in data
    assert data.count(b"\r\n") == len(data.splitlines())
    assert {row["id"]: row["status"] for row in _rows(path)}["F1"] == "закрыто"


def test_list_findings_does_not_change_file(project: Path, monkeypatch, capsys):
    """Т5: `--list-findings` печатает путь и статусы, файл байт в байт прежний; `--json` — total."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    before = path.read_bytes()

    assert _cmd(project, list_findings="1-S1") == 0
    out = capsys.readouterr().out
    assert "docs/reviews/step-1-S1-findings.md" in out
    for status in ("не блокирует", "открыто", "закрыто"):
        assert status in out
    assert path.read_bytes() == before

    assert _cmd(project, list_findings="1-S1", as_json=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["path"] == "docs/reviews/step-1-S1-findings.md"
    assert payload["total"] == 3
    assert {row["id"] for row in payload["rows"]} == {"F1", "F2", "F3"}
    assert set(payload["rows"][0]) == {"id", "kind", "status", "text"}
    assert path.read_bytes() == before


def test_close_row_with_extra_cell_keeps_fact(project: Path, monkeypatch, capsys):
    """Т7 (F1 ревью 23-S1): строка с шестой ячейкой закрывается командой без ручной правки.

    Реестр живого вида 17-S10: `Закрыто: круг 1` дописан отдельной колонкой перед статусом.
    До правки ручная ветка отказывала «ячеек 6, нужно 5», и строку правили руками; теперь
    склейка та же, что у стража, — лишняя ячейка уходит в «Что сделать», факт дописывается.
    """
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project, SIX_CELLS_REGISTRY)
    before = path.read_text(encoding="utf-8").splitlines()

    assert _cmd(project, finding=["1-S1", "F2"], fact=FACT) == 0

    after = path.read_text(encoding="utf-8").splitlines()
    assert len(after) == len(before)
    rows = {row["id"]: row for row in _rows(path)}
    assert rows["F2"]["status"] == "закрыто"
    assert "починить гейт" in rows["F2"]["action"]
    assert "Закрыто: круг 1" in rows["F2"]["action"]
    assert FACT in rows["F2"]["action"]
    assert rows["F1"]["status"] == "закрыто"          # соседняя строка не тронута
    line = [item for item in after if item.startswith("| F2 ")]
    assert len(line) == 1
    assert line[0].count("|") == len(gate.STEP_FINDINGS_KEYS) + 1, line[0]


def test_close_row_with_missing_cells_still_refused(project: Path, monkeypatch, capsys):
    """Т7, граница: строки с нехваткой ячеек команда по-прежнему не правит."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project, SIX_CELLS_REGISTRY.replace(
        "| починить гейт | Закрыто: круг 1 | открыто |", "| починить гейт |"))
    before = path.read_bytes()

    assert _cmd(project, finding=["1-S1", "F2"], fact=FACT) == 2

    assert path.read_bytes() == before
    err = capsys.readouterr().err
    assert "ячеек 4" in err and "нужно 5" in err


def test_second_close_refused(project: Path, monkeypatch, capsys):
    """Т6: повторное закрытие — отказ: первый факт владельца не перезаписывается."""
    monkeypatch.delenv("PIPELINE_CONFIG", raising=False)
    monkeypatch.delenv("PIPELINE_REPO", raising=False)
    path = _registry(project)
    assert _cmd(project, finding=["1-S1", "F1"], fact=FACT) == 0
    snapshot = path.read_bytes()
    capsys.readouterr()

    assert _cmd(project, finding=["1-S1", "F1"], fact="другой факт") == 2

    assert path.read_bytes() == snapshot
    assert "закрыто" in capsys.readouterr().err.casefold()


def test_live_registry_19_s1_lists_five_open_findings(capsys):
    """Г6 закреплён тестом: живой реестр шага 19-S1 читается командой, файл не меняется.

    Живой файл лежит в `docs/reviews/` (каталог в `.gitignore`): если его нет — случай
    пропускается, доказательство закрытия даёт стенд выше (С4: живые строки не закрываем).
    """
    repo = TESTS.parent
    live = _row_of(repo, "19-S1")
    if not live.is_file():
        pytest.skip("живого реестра 19-S1 нет в этом дереве")
    before = live.read_bytes()

    assert _cmd(repo, list_findings="19-S1", as_json=True) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["total"] == len(_rows(live))
    assert {row["id"] for row in payload["rows"] if row["status"] == "не блокирует"} >= {
        "F3", "F8", "F13", "F20", "F24"}
    assert live.read_bytes() == before
