# -*- coding: utf-8 -*-
"""Гейт формы промта-постановки для агента-исполнителя.

Проверяет, что постановка шага плана действительно готова к выдаче: все обязательные
блоки на месте, они не пустые, в блоке гейтов есть команда и ожидаемый результат,
заглушек вида `TBD` и `<...>` не осталось, а блок «Ревью» называет роль и вердикт.

Запуск:
    python .pipeline/check_task_prompt.py docs/prompts/<файл>.md
    python .pipeline/check_task_prompt.py <файл> --quiet
    python .pipeline/check_task_prompt.py <файл> --role reviewer   # своё имя роли
    python .pipeline/check_task_prompt.py <файл> --risk high       # спека high-шага

Выход: 0 — промт годен; 1 — есть нарушения; 2 — файл не найден.

Проверки:
    C1  все 9 обязательных блоков присутствуют (включая «Ревью»)
    C2  ни один блок не пустой
    C3  нет заглушек (TBD/TODO/FIXME/???/заполнить/<...>)
    C4  блок «Как проверить» содержит хотя бы одну команду
    C5  в блоке «Как проверить» есть ожидаемый результат (passed/EXIT/ожидается)
    C6  объём промта не меньше 800 символов
    C7  блок «Ревью» называет роль ревьюера и вердикт APPROVE/REQUEST_CHANGES; у шага
        с `Риск: high` при `risk_gate: spec` — ещё и блок «Спека» нужного объёма
        и состава (четыре подраздела, не меньше 600 символов)
    C8  объём промта не больше 45000 символов (длина в символах, не в байтах)
    W1  в блоке «Вопросы» не больше 3 вопросительных знаков (предупреждение)
    W2  в блоке «Роль и цель» есть строка `Артефакт:` — путь файла, который шаг создаёт
        первым (предупреждение: правило живёт в роли постановщика, а не в примере шага)
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

REQUIRED_SECTIONS = (
    ("role", "Роль и цель"),
    ("context", "Контекст"),
    ("bounds", "Границы"),
    ("tasks", "Что сделать"),
    ("gates", "Как проверить"),
    ("stops", "Стоп-сигналы"),
    ("report", "Формат отчёта"),
    ("questions", "Вопросы"),
    ("review", "Ревью"),
)

MIN_PROMPT_CHARS = 800
#: Потолок объёма постановки (29-S1): замер `len(text)` дал 50 630 символов у постановки
#: 28-S7 и 47 265 у 28-S8 — обе выше предела, среднее ревью постановки упиралось в объём.
#: Порог — константа для всех стеков, не ключ `pipeline.json`; длина считается в символах
#: (`len(text)`), а не в байтах: кириллица в UTF-8 весит вдвое.
MAX_PROMPT_CHARS = 45000
MAX_QUESTIONS = 3
#: Спека высокорискового шага (8-S2B): блок «Спека» с четырьмя подразделами и объёмом
#: тела не меньше 600 символов — на воде такой объём не набрать, поэтому норма и есть
#: требование к содержанию. Подразделы ищутся подстрокой в теле блока (D9): оформление
#: `###` или жирным не важно, важен смысл заголовка.
SPEC_SECTION = "Спека"
SPEC_MIN_CHARS = 600
SPEC_SUBSECTIONS = ("Замысел", "Границы", "Критерии готовности", "Риски")
RISK_CLASSES = ("low", "normal", "high")
PLACEHOLDER_TOKENS = ("TBD", "TODO", "FIXME", "???", "заполнить")
PLACEHOLDER_ANGLE = re.compile(r"<[^<>\n]{0,40}>")
VERDICT_HINT = re.compile(r"APPROVE|REQUEST_CHANGES", re.IGNORECASE)
COMMAND_HINT = re.compile(
    r"(?:python|pytest|grep|rg\b|git\s|npm|pnpm|yarn|cargo|go\s+test|make\b|dotnet|"
    r"scripts/|alembic|docker|bash|powershell|\.venv)",
    re.IGNORECASE,
)
EXPECTED_HINT = re.compile(r"(passed|failed|EXIT|ожида|вернёт|вернет|PASS|FAIL)")

#: Строка артефакта шага (17-S6): путь, по которому страж проверяет, начал ли шаг работу.
#: Источник пути один — объявление в блоке «Роль и цель», а не первый файл из «Что сделать»:
#: «первый файл списка» это совпадение, а не намерение постановщика.
ARTIFACT_SECTION = "Роль и цель"
ARTIFACT_LINE_RE = re.compile(r"^(?:[-*+]\s+)?(\*\*)?артефакт", re.IGNORECASE)
ARTIFACT_QUOTED_RE = re.compile(r"`([^`]*)`")
ARTIFACT_TRAILING = " \t.,;"
#: Значения, которыми постановка отказывается от артефакта: шаг нового файла не создаёт,
#: стражу нечего ждать. Отказ — такое же законное объявление, как путь.
ARTIFACT_NONE_VALUES = ("", "нет", "—", "-")



def split_sections(text: str) -> dict[str, str]:
    """Разложить markdown на блоки `## <заголовок> -> тело`."""
    sections: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("## "):
            if current is not None:
                sections[current] = "\n".join(buffer).strip()
            current = line[3:].strip()
            buffer = []
        elif current is not None:
            buffer.append(line)
    if current is not None:
        sections[current] = "\n".join(buffer).strip()
    return sections


def find_section(sections: dict[str, str], marker: str) -> str | None:
    lowered = marker.lower()
    for title, body in sections.items():
        if lowered in title.lower():
            return body
    return None


def artifact_line(text: str) -> str | None:
    """Путь файла-артефакта шага из объявленной строки блока «Роль и цель».

    Источник пути один (решение Д1 постановки): объявление начинается словом `Артефакт:`
    — допустимы маркер списка `- ` и `**` вокруг слова. Текст перед словом в той же строке
    считается прозой: объявлением такая строка не является. Несколько кандидатов проверка
    не перебирает: первое объявление в блоке — ответ.

    Как читается значение: содержимое первых обратных кавычек, иначе первое слово после
    двоеточия; краевые точки и запятые срезаются. `None` — объявления нет: строки нет
    вовсе, блока нет или после слова не стоит двоеточие.
    """
    body = find_section(split_sections(text), ARTIFACT_SECTION)
    if not body:
        return None
    for line in body.splitlines():
        stripped = line.strip()
        match = ARTIFACT_LINE_RE.match(stripped)
        if not match:
            continue
        rest = stripped[match.end():].strip().lstrip("*").strip()
        if not rest.startswith(":"):
            continue
        rest = rest[1:].strip()
        quoted = ARTIFACT_QUOTED_RE.search(rest)
        if quoted:
            value = quoted.group(1)
        else:
            words = rest.split()
            value = words[0] if words else ""
        value = value.strip().strip(ARTIFACT_TRAILING).strip()
        return value or None
    return None


def find_placeholders(text: str) -> list[str]:
    found: list[str] = []
    for lineno, line in enumerate(text.splitlines(), start=1):
        for token in PLACEHOLDER_TOKENS:
            if token in line:
                found.append(f"{lineno}: {token}")
        for match in PLACEHOLDER_ANGLE.finditer(line):
            inner = match.group(0)[1:-1]
            # `<...>` как плейсхолдер отличается от кода с операторами внутри.
            if any(ch in inner for ch in "=([\"]|"):
                continue
            found.append(f"{lineno}: {match.group(0)}")
    return found


def spec_problems(text: str) -> list[str]:
    """Пункты спеки высокорискового шага: пусто — спека на месте и полная.

    Проверка детерминированная и без модели: блок «Спека» уровня 2, тело не короче
    `SPEC_MIN_CHARS`, в теле названы все четыре подраздела. Требование предъявляет
    вызывающий (у постановки это `Риск: high` при `risk_gate: spec`); сама функция
    отвечает только на вопрос «спека готова?».
    """
    body = find_section(split_sections(text), SPEC_SECTION)
    if body is None:
        return [f"нет блока «{SPEC_SECTION}»: у шага с «Риск: high» спецификация обязательна"]
    problems: list[str] = []
    size = len(body.strip())
    if size < SPEC_MIN_CHARS:
        problems.append(f"тело спеки {size} символов из {SPEC_MIN_CHARS}")
    lowered = body.lower()
    missing = [name for name in SPEC_SUBSECTIONS if name.lower() not in lowered]
    if missing:
        problems.append("в спеке нет подразделов: "
                        + ", ".join(f"«{name}»" for name in missing))
    return problems


def check_prompt(text: str, reviewer_role: str = "reviewer",
                 reviewer_skill: str = "", risk: str = "",
                 risk_gate: str = "spec") -> list[tuple[str, str, str]]:
    """Прогнать все проверки. Возвращает список (уровень, код, сообщение).

    *risk* — класс риска шага (`low`/`normal`/`high`, пусто — «неизвестен»). Спека
    проверяется только при `risk == "high"` и `risk_gate == "spec"`: в режиме `hold`
    высокорисковый шаг держит ручной допуск, и форма постановки прежняя.
    """
    results: list[tuple[str, str, str]] = []
    sections = split_sections(text)

    missing = [marker for _, marker in REQUIRED_SECTIONS if find_section(sections, marker) is None]
    if missing:
        results.append(("FAIL", "C1", "нет обязательных блоков: " + ", ".join(missing)))
    else:
        results.append(("PASS", "C1", f"все {len(REQUIRED_SECTIONS)} обязательных блока на месте"))

    empty = [marker for _, marker in REQUIRED_SECTIONS
             if find_section(sections, marker) is not None and not find_section(sections, marker)]
    if empty:
        results.append(("FAIL", "C2", "пустые блоки: " + ", ".join(empty)))
    else:
        results.append(("PASS", "C2", "пустых блоков нет"))

    placeholders = find_placeholders(text)
    if placeholders:
        results.append(("FAIL", "C3", "остались заглушки: " + ", ".join(placeholders[:8])))
    else:
        results.append(("PASS", "C3", "заглушек нет"))

    gates = find_section(sections, "Как проверить") or ""
    if COMMAND_HINT.search(gates):
        results.append(("PASS", "C4", "в блоке гейтов есть команда"))
    else:
        results.append(("FAIL", "C4", "в блоке «Как проверить» нет ни одной команды"))

    if EXPECTED_HINT.search(gates):
        results.append(("PASS", "C5", "в блоке гейтов есть ожидаемый результат"))
    else:
        results.append(("FAIL", "C5", "в блоке «Как проверить» нет ожидаемого результата"))

    size = len(text)
    if size >= MIN_PROMPT_CHARS:
        results.append(("PASS", "C6", f"объём {size} символов"))
    else:
        results.append(("FAIL", "C6", f"объём {size} символов < {MIN_PROMPT_CHARS}: это набросок"))

    review = find_section(sections, "Ревью") or ""
    role_ok = re.search(re.escape(reviewer_role), review, re.IGNORECASE) is not None
    skill_ok = bool(reviewer_skill) and reviewer_skill.lower() in review.lower()
    reasons: list[str] = []
    if not ((role_ok or skill_ok) and VERDICT_HINT.search(review)):
        reasons.append(f"в блоке «Ревью» нет роли `{reviewer_role}` "
                       f"и вердикта APPROVE/REQUEST_CHANGES")
    # Спека — вторая обязанность C7 (D1): отдельного кода не заводим, иначе строка роли
    # постановщика, ARCHITECTURE.md и «проверок 10» разъехались бы с номером проверки.
    want_spec = (str(risk or "").strip().lower() == "high"
                 and str(risk_gate or "spec").strip().lower() == "spec")
    if want_spec:
        reasons.extend(spec_problems(text))
    if not reasons:
        results.append(("PASS", "C7", "блок «Ревью» называет роль и вердикт"))
    else:
        results.append(("FAIL", "C7", "; ".join(reasons)))

    # Потолок объёма (29-S1): строка не зависит от прочих проверок (как C6). Единица —
    # символы `len(text)`, не байты: постановка на кириллице не должна проваливаться за
    # длину UTF-8. Ровно предел — годно, на символ больше — FAIL с числом и пределом.
    if size > MAX_PROMPT_CHARS:
        results.append(("FAIL", "C8", f"постановка {size} символов, предел {MAX_PROMPT_CHARS}"))
    else:
        results.append(("PASS", "C8", f"постановка {size} символов, предел {MAX_PROMPT_CHARS}"))

    questions = find_section(sections, "Вопросы") or ""
    marks = questions.count("?")
    if marks > MAX_QUESTIONS:
        results.append(("WARN", "W1", f"в блоке «Вопросы» {marks} вопросительных знаков "
                                      f"(> {MAX_QUESTIONS})"))
    else:
        results.append(("PASS", "W1", f"вопросов в пределах нормы ({marks})"))

    # Артефакт шага (17-S6): правило сначала в роли постановщика, поэтому отсутствие строки —
    # предупреждение, а не провал постановки. Отказ («Артефакт: нет») — законное объявление.
    artifact = artifact_line(text)
    if artifact is None:
        results.append(("WARN", "W2", "в блоке «Роль и цель» нет строки `Артефакт:`: "
                                      "страж не предупредит о шаге, который ещё ничего "
                                      "не записал"))
    elif artifact.strip().lower() in ARTIFACT_NONE_VALUES:
        results.append(("PASS", "W2", "артефакта нет: шаг объявил, что файла не создаёт"))
    else:
        results.append(("PASS", "W2", f"артефакт шага назван: {artifact}"))

    return results


def _setup_stdio() -> None:
    """UTF-8 в stdout/stderr: на Windows-консолях cp1251 русский текст падает."""
    for stream in (sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if reconf is None:
            continue
        try:
            reconf(encoding="utf-8", errors="replace")
        except (ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    parser = argparse.ArgumentParser(description="Гейт формы промта-постановки для агента")
    parser.add_argument("path", help="путь к файлу промта (docs/prompts/<файл>.md)")
    parser.add_argument("--quiet", action="store_true", help="печатать только нарушения и итог")
    parser.add_argument("--role", default="reviewer",
                        help="имя профиля ревьюера (по умолчанию `reviewer`)")
    parser.add_argument("--skill", default="", help="имя скилла ревьюера (необязательно)")
    parser.add_argument("--risk", default="",
                        help="класс риска шага: при `high` требуется блок «Спека» "
                             "(по умолчанию пусто — спека не требуется)")
    parser.add_argument("--risk-gate", dest="risk_gate", default="spec",
                        help="режим риск-гейта: spec (по умолчанию) или hold")
    args = parser.parse_args(argv)

    path = Path(args.path)
    if not path.is_file():
        print(f"ОШИБКА: файл промта не найден: {path}")
        return 2

    text = path.read_text(encoding="utf-8")
    results = check_prompt(text, args.role, args.skill, risk=args.risk,
                           risk_gate=args.risk_gate)

    for level, code, message in results:
        if args.quiet and level == "PASS":
            continue
        print(f"{level} {code} {message}")

    failures = [item for item in results if item[0] == "FAIL"]
    if failures:
        print(f"ИТОГ: FAIL — нарушений {len(failures)}")
        return 1
    print(f"ИТОГ: PASS — проверок {len(results)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
