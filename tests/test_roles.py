# -*- coding: utf-8 -*-
"""Роли: манифест скилла, категории установщика и протокол планирования."""
from __future__ import annotations

import re
import sys
from pathlib import Path

PLUGIN = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import setup_flow                                      # noqa: E402

ROLES = PLUGIN / "step_pipeline" / "roles"
KEY_LINE = r"^[ ]*[A-Za-z_][A-Za-z0-9_-]*:(?: .*)?$"
ITEM_LINE = r"^[ ]*-(?: .*)?$"
SKILL_ANCHORS = ("## Режим планирования", "plan-mode status", "(рекомендуется)",
                 "drafts/", "plan --accept", "Допущения")


def frontmatter_lines(skill: Path) -> list[str]:
    """Строки frontmatter между первой и второй строкой `---` (stdlib, без PyYAML)."""
    lines = skill.read_text(encoding="utf-8").splitlines()
    assert lines and lines[0] == "---", f"{skill}: файл не начинается строкой ---"
    for index in range(1, len(lines)):
        if lines[index] == "---":
            return lines[1:index]
    raise AssertionError(f"{skill}: frontmatter не закрыт строкой ---")


def top_level(skill: Path) -> dict[str, str]:
    """Поля верхнего уровня: `ключ: значение` без отступа и без `-`."""
    fields: dict[str, str] = {}
    for line in frontmatter_lines(skill):
        if not line.strip() or line[0] == " " or line[0] == "-":
            continue
        key, sep, value = line.partition(":")
        assert sep, f"{skill}: строка frontmatter без двоеточия: {line!r}"
        fields[key] = value.strip()
    return fields


def test_roles_have_skill_and_category():
    """У каждой роли есть SKILL.md, `name` равен каталогу, категории совпадают с ролями."""
    roles = sorted(path.name for path in ROLES.iterdir() if path.is_dir())
    assert roles, "каталог ролей пуст"
    for name in roles:
        skill = ROLES / name / "SKILL.md"
        assert skill.is_file(), f"{name}: нет SKILL.md"
        assert top_level(skill).get("name") == name, f"{name}: name не совпадает с каталогом"
    assert set(roles) == set(setup_flow.SKILL_CATEGORIES), "роли и SKILL_CATEGORIES разошлись"
    assert len(roles) == len(setup_flow.SKILL_CATEGORIES) == 10


def test_frontmatter_is_yaml_subset():
    """Frontmatter разбирается без PyYAML: `---`, без табов, ключи/списки с отступом."""
    for skill in sorted(ROLES.glob("*/SKILL.md")):
        lines = frontmatter_lines(skill)
        assert lines, f"{skill}: пустой frontmatter"
        for line in lines:
            assert "\t" not in line, f"{skill}: таб в frontmatter: {line!r}"
            if not line.strip():
                continue
            match = re.match(f"(?:{KEY_LINE})|(?:{ITEM_LINE})", line)
            assert match, f"{skill}: строка не ключ и не элемент списка: {line!r}"
            indent = len(line) - len(line.lstrip(" "))
            assert indent % 2 == 0, f"{skill}: отступ не кратен двум: {line!r}"
        fields = top_level(skill)
        for key in ("name", "description", "version"):
            assert fields.get(key), f"{skill}: нет поля {key}"


def test_descriptions_are_short_quoted_triggers():
    """`description` — одна строка в двойных кавычках, до 150 символов, без хвостовых пробелов."""
    for skill in sorted(ROLES.glob("*/SKILL.md")):
        lines = [line for line in frontmatter_lines(skill) if line.startswith("description:")]
        assert len(lines) == 1, f"{skill}: поле description должно быть ровно одно"
        line = lines[0]
        assert line == line.rstrip(), f"{skill}: хвостовые пробелы в description"
        raw = line[len("description:"):].strip()
        assert len(raw) >= 2 and raw[0] == raw[-1] == '"', \
            f"{skill}: description не в двойных кавычках"
        value = raw[1:-1]
        assert value, f"{skill}: пустое description"
        assert len(value) <= 150, f"{skill}: description длиннее 150 символов ({len(value)})"


def test_plan_authoring_skill_has_planning_mode_protocol():
    """В скилле планирования есть раздел режима с протоколом и запретом утверждать самому."""
    text = (ROLES / "pipeline-plan-authoring" / "SKILL.md").read_text(encoding="utf-8")
    for anchor in SKILL_ANCHORS:
        assert anchor in text, f"в скилле нет якоря {anchor!r}"
    section = text.split("## Режим планирования", 1)[1].split("\n## ", 1)[0]
    assert "не утверждает план сам" in section, "нет прямого запрета утверждать план самому"
    assert "plan-mode on" in section, "не сказано, какой командой включить режим"


def test_plan_authoring_skill_has_brief_mode():
    """T12: в скилле есть режим «бриф → план» с протоколом и проверкой черновика."""
    skill = ROLES / "pipeline-plan-authoring" / "SKILL.md"
    text = skill.read_text(encoding="utf-8")
    assert "## Режим «бриф → план»" in text, "нет раздела режима «бриф → план»"
    section = text.split("## Режим «бриф → план»", 1)[1].split("\n## ", 1)[0]
    for anchor in ("docs/BRIEF.md", "docs/PLAN-FORMAT.md", "docs/CONSTITUTION.md",
                   "drafts/", "plan --check", "Допущения"):
        assert anchor in section, f"в разделе режима нет {anchor!r}"
    assert "бриф" in top_level(skill).get("description", ""), \
        "description во frontmatter не упоминает бриф"


def test_roles_readme_mentions_brief_mode():
    """T13: строка роли в README называет режим и каталог черновиков."""
    text = (ROLES / "README.md").read_text(encoding="utf-8")
    rows = [line for line in text.splitlines()
            if line.startswith("|") and "`pipeline-plan-authoring`" in line]
    assert len(rows) == 1, "строка роли `pipeline-plan-authoring` должна быть одна"
    assert "бриф → план" in rows[0], "строка README не называет режим «бриф → план»"
    assert "docs/plans/drafts/" in rows[0], "строка README не называет каталог черновиков"


def test_reviewer_skill_requires_recommendations_section():
    """Раздел рекомендаций обязан ехать в комплекте: .hermes/ в gitignore."""
    text = (ROLES / "pipeline-reviewer" / "SKILL.md").read_text(encoding="utf-8")
    assert "## Рекомендации владельцу" in text
    assert "## Рекомендации" in text.split("## Принцип независимости")[0]


def test_prompter_skill_writes_prompt_in_chunks():
    """Правило «писать частями» — защита от лимита вывода модели."""
    text = (ROLES / "pipeline-prompter" / "SKILL.md").read_text(encoding="utf-8")
    assert "## Как писать файл постановки" in text
    assert "40–70 строк" in text or "40-70 строк" in text


def test_spec_anchors_resolve_to_code():
    """Каждая ссылка #ANCHOR:имя в спеке обязана находить комментарий в коде."""
    spec = (PLUGIN / "docs" / "PLAN-FORMAT.md").read_text(encoding="utf-8")
    refs = set(re.findall(r"#ANCHOR:([^`\s,;|]+)", spec))
    assert refs, "в спеке не осталось якорей — проверь, не откатили ли перевод адресов"
    code = "".join(p.read_text(encoding="utf-8")
                   for p in (PLUGIN / "step_pipeline" / "engine").glob("*.py"))
    def _anchor_hits(name: str) -> int:
        """Вхождений якоря с точным именем: символ слова сразу после имени — это другой якорь.

        Без границы `прогоны` совпадал бы с `прогоны_исполнение`: подсчёт подстрокой валил
        шаг, который вводил якорь с общим префиксом (план 9-S2, якорь `прогоны_исполнение`).
        """
        return len(re.findall(rf"# ANCHOR:{re.escape(name)}(?![\w])", code))

    missing = sorted(r for r in refs if not _anchor_hits(r))
    assert not missing, f"якоря без кода: {missing}"
    doubled = sorted(r for r in refs if _anchor_hits(r) > 1)
    assert not doubled, f"якорь встречается дважды: {doubled}"

