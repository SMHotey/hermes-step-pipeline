# -*- coding: utf-8 -*-
"""Бриф проекта: десять вопросов с умолчаниями и `docs/BRIEF.md` (план 21, шаг S1).

Бриф — вход для роли архитектора: человек без опыта отвечает на вопросы (Enter —
умолчание) и получает семь разделов, из которых строится план без знания формата.
Модуль детерминирован: ни модели, ни сети, ни установленного плагина.

Публичные функции:
    render_brief(answers) -> str          Markdown с семью разделами
    validate_brief(answers) -> list[str]  ошибки с названием поля; пустой список — годен
    load_answers(path) -> dict            ответы из JSON-файла (`--answers`)
    save_brief(project, answers, force)   проверить, собрать и записать бриф
    write_brief(project, text, force)     записать готовый текст (`--brief`)
    validate_text(text) -> list[str]      проверка готового файла брифа
    parse_brief(text) -> dict             разделы готового файла
    interview() -> dict                   вопросы в терминале по одному
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

#: Где бриф живёт в проекте (относительно корня).
BRIEF_REL = Path("docs") / "BRIEF.md"

#: Семь разделов брифа — в этом порядке они печатаются.
SECTIONS = (
    "Замысел",
    "Пользователи",
    "Сценарии",
    "Границы",
    "Стек",
    "Критерии успеха",
    "Ограничения",
)

#: Поля, без которых бриф не годен (остальные закрываются умолчаниями).
REQUIRED = ("idea", "users", "success")

#: Стеки, для которых есть каркас (S2 плана 21). Остальное — отказ с названием поля.
STACKS = ("python-web",)

HEADER_NOTE = (
    "> Собран командой `hermes pipeline start`. Разделы — вход для роли архитектора\n"
    "> (`pipeline-plan-authoring`): план строится по этому файлу, а не по чату.\n"
    "> Правится текст, а не формат: разделы остаются те же семь."
)


class BriefError(ValueError):
    """Отказ брифа: одна или несколько причин, каждая — готовой строкой для человека."""

    def __init__(self, errors: Sequence[str] | str) -> None:
        if isinstance(errors, str):
            errors = [errors]
        self.errors = [str(item) for item in errors]
        super().__init__("\n".join(self.errors))


@dataclass(frozen=True)
class Question:
    """Один вопрос интервью: где печатается, чем закрывается, что считается умолчанием."""

    id: str
    text: str
    section: str
    default: Any
    choices: tuple[str, ...] = ()
    label: str = ""          # подпись пункта в разделе «Ограничения»


QUESTIONS: tuple[Question, ...] = (
    Question(
        id="idea",
        text="Что за продукт? Одной фразой: для кого и какую задачу он решает.",
        section="Замысел",
        default="Небольшой сервис, который решает одну задачу пользователя",
    ),
    Question(
        id="users",
        text="Кто им пользуется? Назовите, кто именно.",
        section="Пользователи",
        default="Автор проекта и первые несколько пользователей",
    ),
    Question(
        id="scenarios",
        text="Три главных сценария: что человек делает и что получает. По строке на сценарий.",
        section="Сценарии",
        default=(
            "Открыть сервис и выполнить основное действие",
            "Посмотреть результат действия",
            "Вернуться позже и продолжить с того же места",
        ),
    ),
    Question(
        id="boundaries",
        text="Что в первую версию НЕ входит? Границы объёма.",
        section="Границы",
        default="Один пользователь, без регистрации и оплаты",
    ),
    Question(
        id="stack",
        text="На чём строим? Сейчас каркас ставится только для python-web.",
        section="Стек",
        default="python-web",
        choices=STACKS,
    ),
    Question(
        id="success",
        text="Как поймём, что готово? Критерии успеха.",
        section="Критерии успеха",
        default="Основной сценарий проходит без ошибок, тесты зелёные",
    ),
    Question(
        id="constraints",
        text="Какие общие ограничения — время, деньги, люди?",
        section="Ограничения",
        default="Один разработчик, локальный запуск, без внешних сервисов",
        label="Общие",
    ),
    Question(
        id="deadline",
        text="Срок первой версии?",
        section="Ограничения",
        default="Две недели",
        label="Срок",
    ),
    Question(
        id="quality",
        text="Какое качество достаточно — тесты, линтер, ревью?",
        section="Ограничения",
        default="Тесты на основной сценарий, линтер без ошибок",
        label="Качество",
    ),
    Question(
        id="prohibitions",
        text="Что делать запрещено?",
        section="Ограничения",
        default="Без платежей и сбора личных данных",
        label="Запреты",
    ),
)

QUESTIONS_BY_ID = {q.id: q for q in QUESTIONS}


def _text(value: Any) -> str:
    """Значение ответа одной строкой: списки склеиваются через точку с запятой."""
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        return "; ".join(part for part in (_text(item) for item in value) if part)
    return str(value).replace("\r", "").strip()


def _items(value: Any) -> list[str]:
    """Значение ответа пунктами: список — как есть, строку режем по строкам и `;`."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        result: list[str] = []
        for item in value:
            result.extend(_items(item))
        return result
    result = []
    for line in str(value).replace("\r", "").split("\n"):
        for chunk in line.split(";"):
            item = chunk.strip().lstrip("-*•").strip()
            if item:
                result.append(item)
    return result


def defaults() -> dict[str, Any]:
    """Умолчания всех десяти вопросов (новый объект: списки можно менять не боясь)."""
    return {
        q.id: list(q.default) if isinstance(q.default, (list, tuple)) else q.default
        for q in QUESTIONS
    }


def brief_path(project: str | Path) -> Path:
    """Путь брифа в проекте: `<project>/docs/BRIEF.md`."""
    return Path(project).expanduser() / BRIEF_REL


def _merged(answers: Mapping[str, Any] | None) -> dict[str, Any]:
    data = defaults()
    data.update(dict(answers or {}))
    return data


def render_brief(answers: Mapping[str, Any] | None = None) -> str:
    """Собрать Markdown брифа: шапка и семь разделов в порядке `SECTIONS`.

    Недостающие ответы берутся из умолчаний; явно пустое значение остаётся пустым —
    такой бриф отклонит `validate_brief`, а не молча подменит ответ.
    """
    data = _merged(answers)
    stack = _text(data.get("stack")) or STACKS[0]
    lines: list[str] = ["# Бриф проекта", "", HEADER_NOTE, ""]
    for section in SECTIONS:
        questions = [q for q in QUESTIONS if q.section == section]
        lines.extend([f"## {section}", ""])
        if section == "Сценарии":
            items = _items(data.get("scenarios"))
            lines.extend([f"- {item}" for item in items] or ["- "])
        elif section == "Стек":
            lines.append(f"Стек: {stack}")
            if stack not in STACKS:
                lines.append("")
                lines.append(f"> Готового каркаса для стека «{stack}» пока нет: "
                             f"есть {', '.join(STACKS)}.")
        elif section == "Ограничения":
            bullets = []
            for q in questions:
                value = _text(data.get(q.id))
                if value:
                    bullets.append(f"- {q.label or q.section}: {value}")
            lines.extend(bullets or ["- "])
        else:
            value = _text(data.get(questions[0].id)) if questions else ""
            lines.append(value or "")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def validate_brief(answers: Mapping[str, Any] | None) -> list[str]:
    """Ошибки брифа строками с названием поля; пустой список — бриф годен."""
    if answers is not None and not isinstance(answers, Mapping):
        return [f"Ответы: ожидался объект с полями вопросов, получено {type(answers).__name__}"]
    data = dict(answers or {})
    errors: list[str] = []
    for qid in REQUIRED:
        q = QUESTIONS_BY_ID[qid]
        if not _text(data.get(qid)):
            errors.append(f"Поле «{q.section}» ({qid}) не заполнено: {q.text}")
    stack = _text(data.get("stack"))
    if stack and stack not in STACKS:
        errors.append(
            f"Поле «Стек» (stack) = «{stack}»: поддерживается {', '.join(STACKS)}")
    return errors


def parse_brief(text: str) -> dict[str, str]:
    """Разделы готового брифа: `## Имя` → текст до следующего `## `."""
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if line.startswith("## "):
            current = line[3:].strip()
            sections.setdefault(current, [])
            continue
        if line.startswith("# "):
            current = None
            continue
        if current is not None:
            sections[current].append(line)
    return {name: "\n".join(body).strip() for name, body in sections.items()}


def validate_text(text: str) -> list[str]:
    """Ошибки готового файла брифа: все семь разделов на месте, три — не пустые."""
    sections = parse_brief(text)
    errors: list[str] = []
    for name in SECTIONS:
        body = sections.get(name)
        if body is None:
            errors.append(f"Раздел «{name}» отсутствует в файле брифа")
        elif name in ("Замысел", "Пользователи", "Критерии успеха") and not body.strip():
            errors.append(f"Раздел «{name}» пуст: бриф без него не годится")
    return errors


def load_answers(path: str | Path) -> dict[str, Any]:
    """Ответы из JSON-файла: объект, ключи — id вопросов (`--answers`)."""
    source = Path(path).expanduser()
    if not source.is_file():
        raise BriefError(f"Файл ответов не найден: {source}")
    try:
        data = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BriefError(
            f"Файл ответов не разобран как JSON: {source} ({exc.lineno}:{exc.colno})") from exc
    except OSError as exc:
        raise BriefError(f"Файл ответов не прочитан: {source} ({exc})") from exc
    if not isinstance(data, dict):
        raise BriefError(f"Файл ответов должен содержать объект: {source}")
    return data


def write_brief(project: str | Path, text: str, force: bool = False) -> Path:
    """Записать готовый текст в `docs/BRIEF.md`; существующий — только с `force`."""
    path = brief_path(project)
    if path.exists() and not force:
        raise BriefError(f"Бриф уже есть: {path}. Перезапись — только с --force")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def save_brief(project: str | Path, answers: Mapping[str, Any] | None,
               force: bool = False) -> Path:
    """Проверить ответы, собрать бриф и записать его в проект."""
    errors = validate_brief(answers)
    if errors:
        raise BriefError(errors)
    return write_brief(project, render_brief(answers), force=force)


def _default_text(question: Question) -> str:
    if isinstance(question.default, (list, tuple)):
        return " / ".join(str(item) for item in question.default)
    return str(question.default)


def interview(prompt_fn: Callable[[str], str] = input,
              echo: Callable[[str], None] = print) -> dict[str, Any]:
    """Спросить десять вопросов по одному; пустой ввод — умолчание.

    Возвращаются полные ответы: умолчания уже подставлены, поэтому бриф после
    интервью проходит `validate_brief` только с теми ответами, что человек ввёл.
    """
    answers: dict[str, Any] = defaults()
    echo("Бриф проекта: десять вопросов. Enter — умолчание из скобок.")
    for number, question in enumerate(QUESTIONS, start=1):
        echo("")
        echo(f"{number}. [{question.section}] {question.text}")
        if question.choices:
            echo(f"   варианты: {', '.join(question.choices)}")
        echo(f"   умолчание: {_default_text(question)}")
        try:
            raw = prompt_fn("> ")
        except (EOFError, KeyboardInterrupt) as exc:
            raise BriefError(
                "Нет терминала: ответьте на вопросы интерактивно или укажите "
                "--answers <файл>") from exc
        value = (raw or "").strip()
        if value:
            answers[question.id] = _items(value) if question.id == "scenarios" else value
    return answers
