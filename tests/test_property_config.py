# -*- coding: utf-8 -*-
"""Property-тесты валидации конфигурации (план 27, шаг S7).

Область — ключи `pipeline.json` со строгими валидаторами (ответ Q2 = A): для каждого
класс отвергаемого мусора обязан дать `ConfigError` с именем ключа в тексте, а не
`KeyError`/`TypeError`/`AttributeError`. Зазор по секциям-не-объектам (`skills`,
`runtimes`, `paths`, `profiles`, `kanban`, `git`, `markers`, `notify`, `board`,
`driven_plans`) в тест не входит: `step_pipeline/engine/config.py` шаг не правит, зазор
назван в отчёте и `docs/CONTEXT.md`.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

import pytest

from step_pipeline.engine import config as config_mod
from step_pipeline.engine.config import ConfigError

SEED = 20261225
ENV_KEYS = ("PIPELINE_CONFIG", "PIPELINE_REPO", "PIPELINE_BOARD", "PIPELINE_PLANS",
            "PIPELINE_ASSUME_DEFAULTS")

#: Ключ (точка — вложенность) → заведомо отвергаемый мусор. Законные значения
#: (`null`, `false`/`[]` у строковых режимов, `"0m"` у `queue_wait_limit`, числовые
#: строки у целочисленных ключей, неизвестное поле у `max_plan_growth`/`quiet_hours`)
#: сюда не входят — см. докстроку.
GARBAGE: dict[str, list] = {
    "max_fix_rounds": ["x", 0, -1, 1.5, True, [], {}],
    "max_fix_rounds_high": ["x", 0, -1, True, [], {}],
    "max_stale_rebuilds": ["x", -1, True, [], {}],
    "one_step_per_repo": ["true", 1, "x", 0, [], {}],
    "queue_wait_limit": ["x", "12", 12, 0, "12x", "h", [], {}],
    "max_plan_growth": [
        "x", 5, [], {"percent": "x"}, {"percent": -1}, {"percent": 1.5},
        {"percent": True}, {"percent": []}, {"chars_per_finding": "x"},
        {"chars_per_finding": -5}, {"enforce": "yes"}, {"enforce": 1},
    ],
    "step_runs": [
        "x", [], 5, {"timeout": "x"}, {"timeout": 0}, {"timeout": True},
        {"budget": "x"}, {"budget": 0}, {"path": "x"}, {"path": "venv2"},
        {"path": 5}, {"unknown_key": 1},
    ],
    "novice": [
        "x", [], 5, {"auto_accept": "yes"}, {"auto_accept": 1},
        {"undo_hours": "x"}, {"undo_hours": 0}, {"undo_hours": True},
        {"unknown_key": 1},
    ],
    "budgets": [
        "x", [], 5, {"nobody": {}}, {"step": "x"}, {"step": []},
        {"step": {"max_calls": "x"}}, {"step": {"max_calls": 0}},
        {"step": {"max_output_tokens": "x"}}, {"step": {"unknown_field": 1}},
    ],
    "tools": [
        "x", [], 5, {"unknown_key": 1}, {"stall_seconds": "x"},
        {"stall_seconds": 0}, {"stall_repeats": "x"}, {"stall_repeats": 0},
    ],
    "runtime_guard": [
        "x", [], 5, {"enabled": "yes"}, {"enabled": 1}, {"escalations": "x"},
        {"escalations": -1}, {"factor": "x"}, {"factor": 1.0}, {"factor": 0.5},
        {"unknown_key": 1},
    ],
    "quiet_hours": [
        "x", [], 5, {"enabled": "yes"}, {"windows": "x"}, {"windows": 1},
        {"windows": {"start": "23:00"}}, {"windows": [{"start": "25:00", "end": "06:00"}]},
        {"windows": [{"start": "23:00", "end": "23:00"}]},
        {"windows": [{"start": "x", "end": "06:00"}]},
    ],
    "prompt_review": ["мусор", "x", 1],
    "risk_gate": ["мусор", "x", 1],
    "skills.trust_check": ["мусор", "x", 1],
    "runtimes.step": ["x", None, "12", "0m", 42, [], True],
    "step_id_regex": ["(", "x", "[A-Z]+"],
}


def _write(root: Path, payload: dict) -> Path:
    path = root / "pipeline.json"
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return path


def _apply(key: str, value) -> dict:
    """Собрать конфиг с одним мусорным значением по пути `a.b.c`."""
    data: dict = {"board": "testboard"}
    node = data
    parts = key.split(".")
    for part in parts[:-1]:
        node = node.setdefault(part, {})
    node[parts[-1]] = value
    return data


@pytest.fixture()
def root(tmp_path: Path, monkeypatch) -> Path:
    """Каталог проекта с пустым окружением конфига (иначе хост подставит чужой файл)."""
    for name in ENV_KEYS:
        monkeypatch.delenv(name, raising=False)
    project = tmp_path / "cfg-project"
    project.mkdir()
    return project


def test_baseline_config_loads(root: Path):
    """Базовый случай: `{"board": "testboard"}` грузится без ошибок."""
    _write(root, {"board": "testboard"})
    cfg = config_mod.load(root)
    assert cfg.board == "testboard"


def test_garbage_in_validated_keys_raises_config_error(root: Path):
    """Каждый класс отвергаемого мусора — `ConfigError` с именем ключа в тексте."""
    cases = [(key, value) for key, values in GARBAGE.items() for value in values]
    assert len(cases) >= 50, len(cases)
    for key, value in cases:
        _write(root, _apply(key, value))
        try:
            config_mod.load(root)
        except ConfigError as exc:
            last = key.split(".")[-1]
            assert last in str(exc), f"{key}={value!r}: в тексте ошибки нет имени ключа: {exc}"
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise AssertionError(
                f"{key}={value!r}: вместо ConfigError — {type(exc).__name__}: {exc}") from exc
        else:
            raise AssertionError(f"{key}={value!r}: мусор принят без ошибки")


def test_random_garbage_never_escapes_as_other_exception(root: Path):
    """Случайный микс мусора по тем же ключам: только ConfigError, не чужие типы."""
    rng = random.Random(SEED)
    keys = sorted(GARBAGE)
    junk = ["x", 0, -1, 1.5, True, False, [], {}, None, "мусор", [1], {"a": 1}]
    checked = 0
    for _ in range(120):
        data: dict = {"board": "testboard"}
        for key in rng.sample(keys, rng.randint(1, 3)):
            value = rng.choice(junk)
            node = data
            parts = key.split(".")
            for part in parts[:-1]:
                node = node.setdefault(part, {})
            node[parts[-1]] = value
        _write(root, data)
        try:
            config_mod.load(root)
        except ConfigError:
            checked += 1
        except (KeyError, TypeError, AttributeError, ValueError) as exc:
            raise AssertionError(
                f"конфиг {data!r}: вместо ConfigError — {type(exc).__name__}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - любой чужой тип — провал с входом
            raise AssertionError(
                f"конфиг {data!r}: неожиданное {type(exc).__name__}: {exc}") from exc
        else:
            checked += 1  # законное сочетание (null/false у режимов) — тоже не провал
    assert checked == 120
