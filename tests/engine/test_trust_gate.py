# -*- coding: utf-8 -*-
"""Зачем: §S7 плана 19 — недоверенный профиль виден ДО заказа карточки.

Движок не читал `skills.trusted_project_dirs` вовсе: роль, которой проект не доверен,
получала карточку и работала без своего скилла — тихая деградация с зелёными статусами.
Шаг заводит ключ `skills.trust_check` (`warn` по умолчанию, `enforce` — по слову
владельца), движковый разбор доверия (паритет с плагином доказывается отдельно) и
проверку на единственном пути заказа карточки любой роли.

Стенд — фикстура проекта в подменённом `HERMES_HOME` (`isolated_hermes_home`), борда —
поддельный `hermes` в sqlite: живые профили машины не читаются и не пишутся.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

import config as config_mod
import gate
from engine_kit import cards, complete, make_project

STEP_CARD = "planloop:1:S1:step"
PROMPT_CARD = "planloop:1:S1:prompt"
PROMPT_TEXT = "# постановка шага S1\n"
OTHER_PROJECT = str(Path("C:/projects/other"))


# --- помощники стенда ---------------------------------------------------------------

def write_profile(home: Path, profile: str, text: str) -> Path:
    """Файл профиля Hermes: `{HERMES_HOME}/profiles/{имя}/config.yaml`."""
    path = Path(home) / "profiles" / profile / "config.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def trust_block(paths: list[str], key: bool = True) -> str:
    """`config.yaml` профиля с блок-списком доверенных путей (живой формат, F7)."""
    if not key:
        return "skills:\n  step:\n    - pipeline-next-step\n"
    body = "".join(f"    - {path}\n" for path in paths)
    return "skills:\n  trusted_project_dirs:\n" + body


def set_mode(root: Path, mode: str | None) -> None:
    """Режим доверия в `pipeline.json` проекта; `None` — ключа нет вовсе."""
    path = Path(root) / "pipeline.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    skills = dict(data.get("skills") or {})
    if mode is None:
        skills.pop("trust_check", None)
    else:
        skills["trust_check"] = mode
    data["skills"] = skills
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def stand(tmp_path: Path, name: str, *, mode: str | None = "warn",
          prompt: bool = True) -> Path:
    """Проект-фикстура: план 1, постановка шага (если нужна) и режим доверия."""
    root = make_project(tmp_path / name)
    if prompt:
        (root / "docs" / "prompts" / "2026-11-01_1-S1_prompt.md").write_text(
            PROMPT_TEXT, encoding="utf-8")
    set_mode(root, mode)
    return root


def init_board(p) -> None:
    """Схема поддельной борды: первая карточка создаёт таблицы."""
    gate._create_card(p, "[инициализация борды]", "", "demo", "init:board", ())


def run(root: Path, *, execute: bool = True, board_init: bool = True):
    """Один тик стража: пути, результат и собранные строки владельцу."""
    p = gate.resolve_paths(config_mod.load(root), "1")
    if board_init:
        init_board(p)
    sent: list[str] = []
    result = gate.run_gate(p, execute=execute, notify_fn=sent.append)
    return p, result, sent


def step_cards(db: Path) -> list[dict]:
    """Карточки шага S1 в поддельной борде (пустая база — тоже «карточек нет»)."""
    try:
        return [row for row in cards(db) if row["key"] == STEP_CARD]
    except Exception:  # noqa: BLE001 - борды ещё нет, значит и карточки нет
        return []


def prompt_cards(db: Path) -> list[dict]:
    try:
        return [row for row in cards(db) if row["key"] == PROMPT_CARD]
    except Exception:  # noqa: BLE001
        return []


def cards_like(db: Path, suffix: str) -> list[dict]:
    """Карточки, ключ которых оканчивается на `suffix` (вид заказа, а не шаг)."""
    try:
        return [row for row in cards(db) if str(row["key"]).endswith(suffix)]
    except Exception:  # noqa: BLE001 - борды нет, значит и карточек нет
        return []


# --- C1. Ключ `skills.trust_check` в конфигурации проекта ---------------------------

def test_trust_check_defaults_to_warn(tmp_path):
    """C1: проекта без ключа — режим `warn`; умолчание живёт в `DEFAULTS`."""
    root = stand(tmp_path, "default", mode=None)

    cfg = config_mod.load(root)

    assert cfg.trust_check == "warn"
    assert config_mod.DEFAULTS["skills"]["trust_check"] == "warn"


def test_trust_check_unknown_mode_is_config_error(tmp_path):
    """C1: мусор в ключе — `ConfigError` с адресом ключа, а не молчаливое `warn`."""
    root = stand(tmp_path, "strict", mode="strict")

    with pytest.raises(config_mod.ConfigError) as excinfo:
        config_mod.load(root)

    text = str(excinfo.value)
    assert "trust_check" in text
    assert "warn | enforce" in text


# --- C2. Движковый разбор доверия ---------------------------------------------------

def test_trust_reader_reads_block_list(tmp_path, isolated_hermes_home):
    """C2: блок-список — живой формат профиля; путь проекта найден → «доверен»."""
    root = stand(tmp_path, "block")
    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))

    info = gate.trust_state("demo", root)

    assert info["state"] == "trusted"
    assert info["profile"] == "demo"


def test_trust_reader_reads_inline_list(tmp_path, isolated_hermes_home):
    """C2: строчный список `[a, b]` — второй живой формат; тоже «доверен»."""
    root = stand(tmp_path, "inline")
    write_profile(isolated_hermes_home, "demo",
                  "skills:\n  trusted_project_dirs: [%s]\n" % Path(root).resolve())

    info = gate.trust_state("demo", root)

    assert info["state"] == "trusted"


def test_trust_reader_empty_list_is_untrusted(tmp_path, isolated_hermes_home):
    """C2: пустой список `[]` — это «не доверен», а не «нет данных»."""
    root = stand(tmp_path, "empty")
    write_profile(isolated_hermes_home, "demo", "skills:\n  trusted_project_dirs: []\n")

    info = gate.trust_state("demo", root)

    assert info["state"] == "untrusted"
    assert info["exists"] is True


def test_trust_reader_missing_profile_file_is_unknown(tmp_path, isolated_hermes_home):
    """C2: профиля на машине нет — «не прочитан», выдуманного «не доверен» нет."""
    root = stand(tmp_path, "absent")

    info = gate.trust_state("demo", root)

    assert info["state"] == "unknown"
    assert info["exists"] is False


def test_trust_reader_missing_key_is_unknown(tmp_path, isolated_hermes_home):
    """C2: файл профиля есть, ключа `trusted_project_dirs` нет — «не прочитан»."""
    root = stand(tmp_path, "nokey")
    write_profile(isolated_hermes_home, "demo", trust_block([], key=False))

    info = gate.trust_state("demo", root)

    assert info["state"] == "unknown"
    assert info["exists"] is True


def test_trust_parser_matches_setup_flow(tmp_path):
    """C2: движковый разбор и разбор плагина дают одинаковые списки на одной таблице.

    Два разбора одной формы без паритета разъедутся молча — это единственная защита
    от дрейфа (`setup_flow._parse_trusted_dirs` движку недоступен: он копируется в
    проект без пакета `step_pipeline`).
    """
    from step_pipeline import setup_flow

    samples = [
        "skills:\n  trusted_project_dirs:\n    - C:\\projects\\one\n    - C:\\projects\\two\n",
        "skills:\n  trusted_project_dirs: [C:\\projects\\one, C:\\projects\\two]\n",
        "skills:\n  trusted_project_dirs: []\n",
        "skills:\n  trusted_project_dirs:\n    - \"C:\\projects\\one\"\n"
        "    - 'C:\\projects\\two'\n",
        "skills:\n  trusted_project_dirs:\n    - C:\\projects\\one  # мой проект\n",
        "skills:\n  step:\n    - pipeline-next-step\n",
    ]

    for sample in samples:
        assert gate.parse_trusted_dirs(sample) == setup_flow._parse_trusted_dirs(sample), sample


# --- C3. Режим `warn`: карточка есть, недоверие видно -------------------------------

def test_warn_orders_card_and_warns(tmp_path, hermes_stub, isolated_hermes_home):
    """C3: `warn` — карточка шага заказана, строка владельцу и запись в состоянии."""
    root = stand(tmp_path, "warn", mode="warn")
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert any("demo" in line and "skills trust" in line for line in sent)
    warn = gate.load_state(p).get("trust_warn") or {}
    assert warn.get("profile") == "demo"
    assert "skills trust" in str(warn.get("command") or "")
    assert gate.load_stop(p) is None


def test_warn_covers_prompt_card(tmp_path, hermes_stub, isolated_hermes_home):
    """C3: проверка стоит на заказе ЛЮБОЙ карточки — постановщик тоже под ней.

    Шага без постановки не бывает: тик заказывает карточку промптеру из ветки шага и
    ставит свой `prompt_missing`. Проверяется, что заказ постановщика прошёл через
    правило доверия, а стоп остался про постановку, а не про доверие.
    """
    root = stand(tmp_path, "warn-prompt", mode="warn", prompt=False)
    write_profile(isolated_hermes_home, "prompter", trust_block([OTHER_PROJECT]))
    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in prompt_cards(hermes_stub)] == ["prompter"]
    assert any("prompter" in line and "skills trust" in line for line in sent)
    assert (gate.load_stop(p) or {}).get("code") != "trust_untrusted"


def test_preview_does_not_warn_and_stops_nothing(tmp_path, hermes_stub, isolated_hermes_home):
    """C3: предпросмотр только читает — ни карточки, ни строки, ни записи в состоянии."""
    root = stand(tmp_path, "preview", mode="warn")
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))

    p, result, sent = run(root, execute=False)

    assert result["decision"]["action"] == "create_step"
    assert gate.load_stop(p) is None
    assert step_cards(hermes_stub) == []
    assert "trust_warn" not in gate.load_state(p)
    assert not any("skills trust" in line for line in sent)


# --- C4. Режим `enforce`: карточки нет, стоп называет команду и уходит сам ----------

def test_enforce_blocks_card_with_trust_command(tmp_path, hermes_stub, isolated_hermes_home):
    """C4: `enforce` — карточки нет, инцидентный стоп с командой доверия."""
    root = stand(tmp_path, "enforce", mode="enforce")
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "stop"
    stop = gate.load_stop(p)
    assert stop and stop["kind"] == "incident"
    assert stop["code"] == "trust_untrusted"
    assert "demo" in stop["reason"]
    assert str(Path(root).resolve()) in stop["reason"]
    assert "skills trust" in stop["reason"]
    assert step_cards(hermes_stub) == []


def test_enforce_stop_survives_next_tick(tmp_path, hermes_stub, isolated_hermes_home):
    """C4: второй тик — ожидание с инцидентом, стоп не переставляется, карточки нет.

    Ловушка F5: стоп, записанный только в ветке исполнения, `decide` снял бы на
    следующем тике и карточка заказалась бы. Причина пере-выводится в `build_ctx`.
    """
    root = stand(tmp_path, "enforce-next", mode="enforce")
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))
    p, _first, sent = run(root)
    reason_before = (gate.load_stop(p) or {}).get("reason")
    sent_before = len(sent)

    result = gate.run_gate(p, notify_fn=sent.append)

    assert result["decision"]["action"] == "idle"
    assert result["decision"].get("incident") is True
    assert result["applied"] is False
    assert step_cards(hermes_stub) == []
    assert len(sent) == sent_before
    assert (gate.load_stop(p) or {}).get("reason") == reason_before


def test_enforce_clears_when_profile_trusts_project(tmp_path, hermes_stub,
                                                    isolated_hermes_home):
    """C4: доверие появилось — стоп снят сам, карточка заказана, `--resume` не нужен."""
    root = stand(tmp_path, "enforce-clear", mode="enforce")
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))
    p, _first, _sent = run(root)
    assert gate.load_stop(p) is not None

    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))
    result = gate.run_gate(p, notify_fn=lambda text: None)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert gate.load_stop(p) is None


def test_enforce_prompt_order_keeps_trust_stop(tmp_path, hermes_stub, isolated_hermes_home):
    """C4/F1: отказ по доверию не выдаётся за «постановку заказать не удалось».

    Ветка «нет постановки» заказывает карточку промптеру и пишет свой `prompt_missing`.
    Правило доверия останавливало заказ раньше, `create_card` возвращал None — и ветка
    затирала стоп `trust_untrusted` ложным «заказана роли … (карточку заказа создать
    не удалось)». Владелец получал стоп без команды `skills trust`.
    """
    root = stand(tmp_path, "enforce-prompt", mode="enforce", prompt=False)
    write_profile(isolated_hermes_home, "prompter", trust_block([OTHER_PROJECT]))
    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "stop"
    assert result["applied"] is True
    stop = gate.load_stop(p)
    assert stop and stop["kind"] == "incident"
    assert stop["code"] == "trust_untrusted"
    assert "prompter" in stop["reason"]
    assert "skills trust" in stop["reason"]
    assert str(Path(root).resolve()) in stop["reason"]
    assert prompt_cards(hermes_stub) == []
    assert step_cards(hermes_stub) == []
    # `result.detail` и `last_action` не называют несуществующую карточку.
    assert "не удалось" not in str(result["detail"])
    assert ": None" not in str(result["detail"])
    assert gate.load_state(p).get("last_action") == "stop:trust"
    sent_before = len(sent)

    second = gate.run_gate(p, notify_fn=sent.append)

    assert second["decision"]["action"] == "idle"
    assert second["decision"].get("incident") is True
    assert second["applied"] is False
    assert len(sent) == sent_before
    assert (gate.load_stop(p) or {}).get("reason") == stop["reason"]
    assert prompt_cards(hermes_stub) == []


def test_enforce_review_order_keeps_trust_stop(tmp_path, hermes_stub, isolated_hermes_home):
    """C4/F1: та же грань на соседней ветке — ревью не заказано, стоп про доверие.

    Находка — класс, а не строка: все ветки заказа после отказа по доверию обязаны
    промолчать о борде. Здесь проверяется ветка `create_review`: `detail` называл
    «карточка ревью: None», а `touch("create_review:None")` стирал ожидание.
    """
    root = stand(tmp_path, "enforce-review", mode="enforce")
    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))
    p, _first, _sent = run(root)
    assert complete(hermes_stub, ":step") == 1
    write_profile(isolated_hermes_home, "reviewer", trust_block([OTHER_PROJECT]))

    sent: list[str] = []
    result = gate.run_gate(p, notify_fn=sent.append)

    assert result["decision"]["action"] == "stop"
    stop = gate.load_stop(p) or {}
    assert stop.get("code") == "trust_untrusted"
    assert "reviewer" in str(stop.get("reason") or "")
    assert "skills trust" in str(stop.get("reason") or "")
    assert cards_like(hermes_stub, ":review:1") == []
    assert ": None" not in str(result["detail"])
    assert gate.load_state(p).get("last_action") == "stop:trust"


# --- C5. Доверенный профиль — полная тишина ----------------------------------------

@pytest.mark.parametrize("mode", ["warn", "enforce"])
def test_trusted_profile_is_silent(tmp_path, hermes_stub, isolated_hermes_home, mode):
    """C5: «доверен» не даёт ни предупреждения, ни стопа — в обоих режимах."""
    root = stand(tmp_path / mode, "trusted", mode=mode)
    write_profile(isolated_hermes_home, "demo", trust_block([str(Path(root).resolve())]))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert gate.load_stop(p) is None
    assert "trust_warn" not in gate.load_state(p)
    assert not any("skills trust" in line or "не доверен" in line for line in sent)


# --- C6. Нет данных — нет проверки; ключ не прочитан — предупреждение --------------

def test_missing_profile_is_not_checked(tmp_path, hermes_stub, isolated_hermes_home):
    """C6: профиля на машине нет — карточка заказывается, проверки нет вовсе."""
    root = stand(tmp_path, "noprofile", mode="enforce")

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert gate.load_stop(p) is None
    assert not any("skills trust" in line or "не прочитано" in line for line in sent)


def test_unreadable_trust_key_warns_without_stop(tmp_path, hermes_stub,
                                                 isolated_hermes_home):
    """C6: файл профиля есть, ключ не разобран — предупреждение без стопа."""
    root = stand(tmp_path, "unreadable", mode="warn")
    write_profile(isolated_hermes_home, "demo", trust_block([], key=False))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert any("не прочитано" in line for line in sent)
    assert gate.load_stop(p) is None


def test_unreadable_trust_key_does_not_stop_in_enforce(tmp_path, hermes_stub,
                                                       isolated_hermes_home):
    """C6: правило, которое останавливает конвейер, не включается на неразобранном файле."""
    root = stand(tmp_path, "unreadable-enforce", mode="enforce")
    write_profile(isolated_hermes_home, "demo", trust_block([], key=False))

    p, result, sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert any("не прочитано" in line for line in sent)
    assert gate.load_stop(p) is None


# --- C7. Ключ не задан — прежнее поведение -----------------------------------------

def test_absent_key_keeps_previous_behaviour(tmp_path, hermes_stub, isolated_hermes_home):
    """C7: проекта без ключа — карточка заказывается, стопа нет (умолчание `warn`)."""
    root = stand(tmp_path, "absent-key", mode=None)
    write_profile(isolated_hermes_home, "demo", trust_block([OTHER_PROJECT]))

    p, result, _sent = run(root)

    assert result["decision"]["action"] == "create_step"
    assert [row["assignee"] for row in step_cards(hermes_stub)] == ["demo"]
    assert gate.load_stop(p) is None
