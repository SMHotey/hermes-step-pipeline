# -*- coding: utf-8 -*-
"""Вопросы шага и дедлайн: регистрация, разбор, замер, уведомление, автоответ.

Что здесь: файл вопросов плана (`plan-<N>-questions.md`), строка вопроса и её разбор,
замер команды вопроса, окно выбора и его дедлайн, тексты уведомлений и просрочки,
регистрация вопросов из отчёта шага, автоответ по рекомендации, сторож просрочки,
причины удержания шага вопросом и дедлайном карточки, тексты дедлайна прогона.

Кто зовёт: `gate.py` (импортирует имена в конце файла и отдаёт их как свои:
`register_questions`, `sweep_questions`, `questions_view`, `answer_question`),
`step_card.py` и панель — через `gate`.

Чего здесь нет: решения стража (ветвей `decide`) и контекста. Проводка (`_now`, `notify`,
`attention`, `attention_text`, `load_state`, `save_state`, `append_history`, `GateError`)
берётся у модуля `gate` в момент вызова (`import gate` внутри функции): иначе подмены
`gate._now` в десяти файлах тестов не доедут до перенесённой функции.

Файл лежит россыпью в `.pipeline/` проекта, поэтому импорт движка плоский (каталог
добавляется в `sys.path`), как у соседних модулей движка.
"""
from __future__ import annotations

import re
import shlex
import subprocess
import sys
import time

from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # только подписи: `from __future__` их не исполняет
    import gate

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config as config_mod  # noqa: E402 - модуль движка рядом
import scout_report  # noqa: E402 - таблица вопросов плана разбирается его хелперами


def plan_questions_path(p: gate.Paths) -> Path:
    """Файл вопросов шага: рядом с отчётом ревью плана, `plan-N-questions.md` (допущение 4)."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    report = gate.plan_review_path(p)
    return report.with_name(f"{report.stem}-questions.md")


def plan_questions_rel(p: gate.Paths) -> str:
    """Путь файла вопросов для текстов карточек и уведомлений: относительный, не полный."""
    return p.cfg.rel(plan_questions_path(p))


def _question_rules() -> dict:
    """Правила разбора файла вопросов: тот же разбор, что у реестра находок (S5, п.1).

    Второго парсера таблицы нет: шапка, словарь статусов и вид идентификатора — параметры
    `parse_findings`/`add_findings`. ID собирается из `id_prefix="Q"` и `id_sep="-"` —
    теми же параметрами, что у находок («F» + «»); класса у вопроса нет, поэтому `kinds=None`.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    return {"id_re": gate.QUESTION_ID_RE, "id_prefix": "Q", "id_sep": "-",
            "statuses": gate.QUESTION_STATUSES,
            "kinds": None, "what": "файл вопросов", "what_at": "файле вопросов"}


def load_questions(path) -> list[dict]:
    """Прочитать файл вопросов. Файла нет — `[]` (норма); битый — `GateError`."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    return gate.load_findings(path, gate.QUESTIONS_HEADER, gate.QUESTIONS_KEYS, **_question_rules())


def write_questions(path, rows: list[dict], plan_id: str = "") -> Path:
    """Записать файл вопросов целиком: шапка нормативна, время вопроса — в состоянии плана."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    rules = _question_rules()
    rules.pop("what_at", None)
    number = str(plan_id or "").strip()
    title = f"# Вопросы плана {number}" if number else "# Вопросы шага"
    return gate.write_findings(path, rows, gate.QUESTIONS_HEADER, gate.QUESTIONS_KEYS, title=title, **rules)


def question_id_of(value) -> str:
    """Идентификатор вопроса из записи автора или команды: «Q1», «q-2» → `Q-1`, `Q-2`."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    text = str(value or "").strip().upper().replace(" ", "")
    match = gate.QUESTION_ID_RE.fullmatch(text) or re.fullmatch(r"Q(\d+)", text)
    return f"Q-{int(match.group(1))}" if match else ""


def question_options(options) -> list[dict]:
    """Варианты вопроса списком: `[{"letter": "A", "text": "…"}]` — для кнопок панели.

    Оформление автора («A) … / B) …») разбирается здесь, а не в разметке: у панели и у
    текста уведомления один источник вариантов. Вариантов может не быть вовсе — тогда и
    кнопок нет, ответ приходит свободным текстом.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    text = str(options or "").strip()
    if not text:
        return []
    marks = list(gate.QUESTION_OPTION_RE.finditer(text))
    if not marks:
        return [{"letter": "", "text": part.strip()}
                for part in re.split(r"\s*/\s*", text) if part.strip()]
    rows: list[dict] = []
    for pos, mark in enumerate(marks):
        end = marks[pos + 1].start() if pos + 1 < len(marks) else len(text)
        chunk = text[mark.end():end].strip(" /;,").strip("—–-").strip()
        rows.append({"letter": mark.group(1).upper(), "text": chunk})
    return rows


def parse_question_line(line: str) -> dict | None:
    """Строка вопроса из отчёта карточки (S5, п.2); `None` — строка вопросом не является.

    Форма: `Q<N>: <вопрос> — A) <вариант> (цена) / B) <вариант> (цена) — рекомендация <буква>`.
    Разбор терпим к автору: вариантов может не быть (вопрос со свободным ответом), а
    «рекомендации нет» даёт пустую рекомендацию — автовыбора по такому вопросу не будет.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    match = gate.QUESTION_LINE_RE.match(str(line or ""))
    if not match:
        return None
    # Переносы склеиваются в один пробел: абзац автора — один вопрос, и его ширина по
    # странице не должна попадать ни в текст, ни в варианты.
    body = " ".join(match.group("body").replace("`", "").split())
    head, recommend = body, ""
    mark = re.search(r"рекомендаци\w*", body, re.IGNORECASE)
    if mark:
        tail = body[mark.start():]
        head = body[:mark.start()].strip().strip("—–-").strip()
        if not gate.QUESTION_NO_RECOMMEND_RE.search(tail):
            letter = gate.QUESTION_RECOMMEND_RE.search(tail)
            recommend = letter.group(1).upper() if letter else ""
    # Варианты начинаются с метки `A)`/`А)` — текст вопроса это всё до неё. Деление по
    # первому тире резало вопрос, внутри которого автор поставил тире («… — кто первый?»),
    # и уносило половину вопроса в колонку вариантов.
    option = gate.QUESTION_OPTION_RE.search(head)
    if option:
        text = head[:option.start()].strip().strip("—–-/:;,.").strip()
        options = head[option.start():].strip()
    else:
        parts = [part.strip() for part in gate.QUESTION_DASH_RE.split(head) if part.strip()]
        text = (parts[0] if parts else head).strip()
        options = " — ".join(parts[1:]) if len(parts) > 1 else ""
    if not text:
        return None
    return {"id": f"Q-{int(match.group(1))}", "text": text, "options": options,
            "recommend": recommend}


def question_blocks(text) -> list[list[str]]:
    """Блоки строк отчёта, каждый начинается строкой `Q<N>:` (S5, п.2).

    Автор переносит абзац по ширине страницы, поэтому вопрос — блок до пустой строки,
    заголовка, строки таблицы или следующего `Q<N>:`. Обрыв на первом переносе терял хвост
    абзаца вместе с вариантами и рекомендацией (живой случай: `13-S2-prompt.md`).
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    blocks: list[list[str]] = []
    current: list[str] | None = None
    for raw in str(text or "").splitlines():
        line = raw.strip()
        if not line:
            current = None                    # пустая строка закрывает абзац
            continue
        if line.startswith("#") or line.startswith("|"):
            current = None                    # заголовок и таблица вопрос не продолжают
            continue
        if gate.QUESTION_LINE_START_RE.match(line):
            current = [line]
            blocks.append(current)
            continue
        if current is not None:
            current.append(line)              # перенос строки внутри абзаца автора
    return blocks


def parse_question_lines(text) -> list[dict]:
    """Все вопросы отчёта: по записи на блок `Q<N>:` (S5, п.2).

    Вопрос — абзац, а не строка. Второго разбора нет: блок склеивается в одну строку и
    уходит в тот же `parse_question_line`.
    """
    found: list[dict] = []
    for block in question_blocks(text):
        parsed = parse_question_line(" ".join(block))
        if parsed:
            found.append(parsed)
    return found


def parse_question_blocks(text) -> list[tuple[list[str], dict]]:
    """Пары «сырой абзац вопроса — разобранная запись» (S2B плана 10).

    Разбор тот же, что у `parse_question_lines` (второго парсера нет), но абзац остаётся
    рядом с записью: команда замера ищется в сыром тексте, а `parse_question_line` кавычки
    снимает — по разобранному тексту замер не найти.
    """
    found: list[tuple[list[str], dict]] = []
    for block in question_blocks(text):
        parsed = parse_question_line(" ".join(block))
        if parsed:
            found.append((block, parsed))
    return found


def question_measure_argv(block) -> list[str] | None:
    """`argv` команды замера из абзаца вопроса; `None` — вопрос не измерим (S2B плана 10).

    Правило постановки: команда — первый фрагмент в обратных кавычках абзаца, первый токен
    которого в белом списке (`sha256sum`, `shasum`, `grep`, `git rev-parse`). Форму выбирает
    белый список, а не текст находки: пайп, редирект, `sh -c` и `python -c` не исполняются —
    такой вопрос заводится как обычный. «Версия из манифеста» отдельного способа не имеет:
    это `grep` по `plugin.yaml`/`version.txt`.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    text = " ".join(block or [])
    for span in gate.QUESTION_COMMAND_RE.findall(text):
        try:
            argv = shlex.split(span, posix=True)
        except ValueError:            # незакрытая кавычка внутри фрагмента
            continue
        if not argv or argv[0] not in gate.QUESTION_MEASURE_PROGRAMS:
            continue
        if any(char in token for token in argv for char in gate.QUESTION_SHELL_CHARS):
            return None                # оболочка не участвует: команда не измерима
        if argv[0] == "git" and (len(argv) < 3
                                or argv[1] != gate.QUESTION_MEASURE_GIT_SUBCOMMAND):
            return None
        return argv
    return None


def measure_question(p: gate.Paths, block) -> dict | None:
    """Замер вопроса: `{"command", "ok", "detail"}`; `None` — команды замера нет (S2B).

    Исполнение — `_run` (argv без shell, `shlex.split`, `cwd` проекта, таймаут 60 с), одна
    точка подмены в тестах. Замер удался, если код возврата 0 и в объединённом выводе есть
    непустой текст: чтение без ответа — не ответ. Строка истории нужна и при неудаче:
    владелец видит, что команду страж пробовал и почему ответа нет.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    QUESTION_MEASURE_TIMEOUT = gate.QUESTION_MEASURE_TIMEOUT  # проводка: имя стоит в f-строке
    _text_of = gate._text_of  # проводка: имя стоит в f-строке
    argv = question_measure_argv(block)
    if not argv:
        return None
    command = " ".join(argv)
    try:
        done = gate._run(argv, cwd=Path(p.cfg.repo), timeout=QUESTION_MEASURE_TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"command": command, "ok": False,
                "detail": f"замер не удался: «{command}» — таймаут {QUESTION_MEASURE_TIMEOUT} с"}
    except OSError:
        return {"command": command, "ok": False,
                "detail": f"замер не удался: «{command}» — не запустилась"}
    output = " ".join(f"{_text_of(done.stdout)} {_text_of(done.stderr)}".split())
    if int(done.returncode or 0) != 0:
        return {"command": command, "ok": False,
                "detail": f"замер не удался: «{command}» — код {done.returncode}"}
    if not output:
        return {"command": command, "ok": False,
                "detail": f"замер не удался: «{command}» — пустой вывод"}
    detail = f"замерил: «{command}» → «{output}»"
    return {"command": command, "ok": True, "detail": detail[:gate.QUESTION_MEASURE_DETAIL]}


def question_measure(p: gate.Paths, step_id: str, text: str, block, state: dict) -> dict | None:
    """Замер вопроса с отметкой в состоянии плана: один замер на пару (шаг, текст).

    Отметка живёт в том же словаре `state`, который `register_questions` сохраняет
    `save_state`: второй `load_state`/`save_state` затёр бы снимок тика. На пути
    `questions.enforce: true` строки вопроса не заводится и общего сохранения не происходит,
    поэтому отметку сохраняет сам замер — иначе следующий тик исполнил бы команду снова.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    if not isinstance(state, dict):
        return None
    key = question_measure_key(step_id, text)
    marks = state.get(gate.QUESTION_MEASURE_STATE_KEY)
    marks = dict(marks) if isinstance(marks, dict) else {}
    if key in marks:
        mark = marks[key]
        return {"command": str(mark.get("command") or ""), "ok": bool(mark.get("ok")),
                "detail": str(mark.get("detail") or "")}
    measured = measure_question(p, block)
    if measured is None:
        return None
    marks[key] = dict(measured, at=time.strftime("%d.%m.%Y %H:%M:%S"))
    state[gate.QUESTION_MEASURE_STATE_KEY] = marks
    gate.append_history(p.cfg, {"ts": time.time(), "at": marks[key]["at"], "plan": p.plan_id,
                           "step": step_id, "action": "measure", "duration_s": 0.0,
                           "detail": measured["detail"], "commit": "", "stale": False,
                           "cause": ""})
    gate.save_state(p, state)
    return measured


def question_measure_key(step_id: str, text: str) -> str:
    """Ключ отметки замера: шаг и текст вопроса без лишних пробелов."""
    return f"{str(step_id or '').strip().upper()}|{' '.join(str(text or '').split())}"


def questions_enforce(p: gate.Paths) -> bool:
    """`questions.enforce` из живого конфига проекта: умолчание `true` (S2B плана 10).

    Ключ читается в движке (`p.cfg.state` — сырой конфиг, слитый с умолчаниями), а не в
    `config.py`: `config` — файл закрытого шага S2. Значение не `bool` — умолчание `true`:
    опечатка владельца не должна молча превращать правило в замер (это факт отчёта, а не
    WARNING в stdout конвейера).
    """
    raw = getattr(p.cfg, "state", None) or {}
    section = (raw.get("questions") or {}) if isinstance(raw, dict) else {}
    value = section.get("enforce") if isinstance(section, dict) else None
    return value if isinstance(value, bool) else True


def step_questions(path, step_id: str = "") -> list[dict]:
    """Открытые вопросы шага (или все открытые, если шаг не задан). Порядок — как в файле."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    want = str(step_id or "").strip().upper()
    return [item for item in load_questions(path)
            if item.get("status") == gate.QUESTION_OPEN
            and (not want or str(item.get("step") or "").strip().upper() == want)]


def question_view(item: dict, asked_at=None, timeout: float = 0) -> dict:
    """Вопрос для панели: ID, шаг, текст, варианты с ценой, рекомендация, момент и дедлайн.

    Дедлайн — момент автовыбора, поэтому он есть только там, где автовыбор возможен:
    рекомендация названа автором и таймаут не выключен. Иначе `deadline_at` пуст, и панель
    не обещает владельцу «осталось N мин» у вопроса, который будет ждать человека.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    asked = asked_at if isinstance(asked_at, (int, float)) else None
    recommend = str(item.get("recommend") or "").strip()
    deadline = (float(asked) + timeout) if (asked is not None and timeout > 0 and recommend) else None
    return {"id": item.get("id") or "", "step": item.get("step") or "",
            "text": item.get("text") or "",
            "options": question_options(item.get("options")),
            "options_text": item.get("options") or "",
            "recommend": recommend,
            "status": item.get("status") or "",
            "asked_at": gate._local_stamp(float(asked)) if asked is not None else "",
            # Нет рекомендации или таймаут выключен — ключ `null`, как в §4.8: панель читает
            # его как `row.deadline_at || ""`, и «пусто» должно быть одним значением, а не двумя.
            "deadline_at": gate._local_stamp(deadline) if deadline else None}


def questions_view(ctx: dict) -> list[dict]:
    """Открытые вопросы плана для панели: все шаги, а не только текущий.

    Вопрос другого шага владельцу нужен там же, где он смотрит шаг (вкладка «Шаг»), поэтому
    отбор по шагу здесь не делается: номер шага — поле строки, фильтрует страница.
    Момент и дедлайн берутся из состояния плана.
    """
    opened = ctx.get("plan_questions")
    if opened is None:
        opened = ctx.get("step_questions") or []
    if not opened:
        return []
    state = ctx.get("state") if isinstance(ctx.get("state"), dict) else {}
    stamps = state.get("questions") if isinstance(state.get("questions"), dict) else {}
    timeout = float(ctx.get("answer_timeout") or 0)
    rows: list[dict] = []
    for item in opened:
        asked = (stamps.get(item["id"]) or {}).get("asked_at")
        rows.append(question_view(item, asked, timeout))
    return rows


def _question_minutes(seconds: float) -> int:
    """Минуты для пометки «авто»: не меньше одной, иначе «0 мин» читалось бы как «сразу»."""
    return max(1, int(round(float(seconds) / 60)))


def question_notice_text(p: gate.Paths, item: dict, timeout: float = 0) -> str:
    """Уведомление о вопросе для человека: текст, варианты с ценой, рекомендация, ответ.

    Однострочное «варианты: A) … / B) …» в телефоне не читается, поэтому варианты идут
    списком, а строка ответа — последней: её и копируют в чат. Дедлайн называется только
    там, где автовыбор возможен (рекомендация есть и таймаут не выключен).
    """
    lines = [f"❓ {item.get('id')} — нужно ваше решение",
             f"план {p.plan_id}, шаг {item.get('step') or '—'}",
             "",
             " ".join(str(item.get("text") or "").split())]
    options = question_options(item.get("options"))
    if options:
        lines.append("")
        lines.extend(f"{opt['letter']}) {opt['text']}" for opt in options)
    recommend = str(item.get("recommend") or "").strip()
    lines.append("")
    if recommend:
        lines.append(f"Рекомендую {recommend}.")
        if timeout and timeout > 0:
            lines.append(f"Если не ответить за {_question_minutes(timeout)} мин, "
                         f"приму {recommend} сам.")
    else:
        lines.append("Рекомендации нет — жду вашего ответа.")
    lines.append(f"Ответить: /answer {item.get('id')} {recommend or '<вариант>'} "
                 f"или кнопкой в панели.")
    return "\n".join(lines)


def question_hold_reason(step_id: str, item: dict, tail: str = "") -> str:
    """Причина ожидания по вопросу: номер, текст, варианты, рекомендация, способ ответить."""
    recommend = str(item.get("recommend") or "").strip()
    parts = [f"шаг {step_id} ждёт ответа на вопрос {item.get('id')}: "
             f"{' '.join(str(item.get('text') or '').split())}"]
    if item.get("options"):
        parts.append(f"варианты: {item['options']}")
    parts.append(f"рекомендация {recommend}" if recommend else "рекомендации нет")
    parts.append(f"ответ: /answer {item.get('id')} {recommend or '<вариант>'} "
                 f"или окно в панели{tail}")
    return "; ".join(parts)


def step_report_texts(p: gate.Paths, step: dict, cards=()) -> list[str]:
    """Тексты отчётов шага, где автор мог выписать вопрос (S5, п.2).

    Источники — постановка, отчёт ревью постановки, отчёт ревью шага и результат каждой
    карточки шага. Чтение терпимое: нет файла или он не читается — вопроса из него просто
    нет, а тик не встаёт из-за отсутствия необязательного файла.

    Карточки фильтруются по шагу: ключ `planloop:<план>:<шаг>:<вид>` (S5, ревью шага).
    Результат карточки чужого шага — чужой отчёт, и вопрос из него завёл бы ложное ожидание
    текущему шагу. Карточка без ключа источником не считается: у неё нет адреса шага.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    texts: list[str] = []
    sid = step.get("id") or ""
    rel = gate.prompt_rel(p, sid)
    paths = [Path(p.repo) / rel] if rel else []
    paths += [gate.prompt_review_path(p, sid), gate.review_path(p, sid)]
    for path in paths:
        try:
            texts.append(Path(path).read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    prefix = f"planloop:{p.plan_id}:{sid}:"
    for card in cards or ():
        if not str(card.get("key") or "").startswith(prefix):
            continue
        texts.append(f"{card.get('result') or ''}\n{card.get('error') or ''}")
    return texts


def register_questions(p: gate.Paths, ctx: dict, state: dict | None = None) -> list[dict]:
    """Перенести строки вопросов из отчётов шага в файл вопросов (S5, п.2).

    Идемпотентно: страж только заводит недостающие строки со статусом «открыт» и пишет
    время вопроса в состояние плана. Дубликат — ровно пара «шаг + текст»: автор мог
    повторить вопрос в двух отчётах или повторить тик. ID присваивает `add_findings`
    (следующий свободный `Q-N` по файлу): нумерация в отчёте своя у каждого автора — каждая
    постановка пишет `Q1`, — поэтому номер автора ID реестра не задаёт (ревью шага S5:
    вопрос второго и следующих шагов молча терялся). Битый файл вопросов — причина в
    `ctx["step_questions_error"]`, второй файл молча не заводится.

    Уже записанный обрезанный вопрос приводится к полному тексту на месте (см.
    `_question_truncated_prefix`): до правки разбора вопрос обрывался на первом переносе,
    и в файле лежал кусок без вариантов и рекомендации. Второй строки при этом не заводится.

    Вопрос с командой замера (S2B плана 10) страж исполняет сам: `questions.enforce: true`
    (умолчание) — строка вопроса не заводится вовсе, владельцу остаётся строка истории
    «замерил: …»; `false` — правило понижено до замера, вопрос остаётся владельцу. Неудачный
    замер ничего не отменяет: вопрос заводится как обычный, а причина неудачи — в истории.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    step = ctx.get("next")
    if not step or ctx.get("step_questions_error"):
        return []
    sid = step.get("id") or ""
    path = plan_questions_path(p)
    current = load_questions(path)
    pairs = {(_question_pair_key(item)) for item in current}
    fresh: list[dict] = []
    migrated: list[dict] = []
    # Замер пишет отметку в снимок состояния тика: своего `load_state` у него нет.
    enforce = questions_enforce(p)
    if not isinstance(state, dict):
        state = ctx.get("state") if isinstance(ctx.get("state"), dict) else None
    for text in step_report_texts(p, step, ctx.get("cards") or []):
        for block, parsed in parse_question_blocks(text):
            item = dict(parsed, step=sid, status=gate.QUESTION_OPEN, answer="")
            pair = _question_pair_key(item)
            if pair in pairs:
                continue
            target = next((row for row in current if _question_truncated_prefix(row, item)), None)
            if target is not None:
                target["text"] = item["text"]
                target["options"] = item["options"]
                target["recommend"] = item["recommend"]
                pairs.add(_question_pair_key(target))
                migrated.append(target)
                continue
            measured = question_measure(p, sid, item["text"], block, state)
            pairs.add(pair)
            if measured is not None and measured.get("ok") and enforce:
                continue                  # измеримый вопрос не заводится: ответ в истории
            fresh.append(item)
    if migrated:
        write_questions(path, current, p.plan_id)
        ctx["step_questions"] = step_questions(path, sid)
        ctx["plan_questions"] = step_questions(path)
    if not fresh:
        return []
    rules = _question_rules()
    number = str(p.plan_id or "").strip()
    title = f"# Вопросы плана {number}" if number else "# Вопросы шага"
    rows = gate.add_findings(path, fresh, gate.QUESTIONS_HEADER, gate.QUESTIONS_KEYS, title=title, **rules)
    added = rows[len(current):]
    if not isinstance(state, dict):
        state = ctx.get("state") if isinstance(ctx.get("state"), dict) else gate.load_state(p)
    stamps = state.get("questions")
    stamps = dict(stamps) if isinstance(stamps, dict) else {}
    now = gate._now()
    for item in added:
        stamps[item["id"]] = dict(stamps.get(item["id"]) or {}, asked_at=now)
    state["questions"] = stamps
    ctx["state"] = state
    gate.save_state(p, state)
    # Решение этого же тика обязано видеть новый вопрос: файл перечитан, а не «запомнен».
    ctx["step_questions"] = step_questions(path, sid)
    ctx["plan_questions"] = step_questions(path)
    ctx["step_questions_rel"] = plan_questions_rel(p)
    return added


def _question_truncated_prefix(old: dict, new: dict) -> bool:
    """`old` — обрезанное начало `new`: тот же шаг, вопрос открыт, текст — префикс нового."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    if str(old.get("status") or "") != gate.QUESTION_OPEN:
        return False
    if str(old.get("step") or "").strip().upper() != str(new.get("step") or "").strip().upper():
        return False
    before = " ".join(str(old.get("text") or "").split()).lower()
    after = " ".join(str(new.get("text") or "").split()).lower()
    return len(before) >= gate.QUESTION_MIGRATION_MIN and before != after and after.startswith(before)


def _question_pair_key(item: dict) -> tuple[str, str]:
    """Ключ дубликата вопроса: шаг и текст, без регистра и лишних пробелов."""
    return (str(item.get("step") or "").strip().upper(),
            " ".join(str(item.get("text") or "").split()).lower())


def answer_timeout_seconds(cfg: config_mod.Config) -> int:
    """Секунды до автовыбора рекомендации: `notify.answer_timeout`, 0 — выключено (S5, п.5).

    Ноль берётся как есть (`_positive` здесь не годится: она съела бы ноль и вернула
    умолчание), нечисловое значение — умолчание `ANSWER_TIMEOUT_DEFAULT`.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    notify = cfg.notify if isinstance(getattr(cfg, "notify", None), dict) else {}
    raw = notify.get("answer_timeout", gate.ANSWER_TIMEOUT_DEFAULT)
    if isinstance(raw, bool):
        return gate.ANSWER_TIMEOUT_DEFAULT
    try:
        value = int(float(raw))
    except (TypeError, ValueError):
        return gate.ANSWER_TIMEOUT_DEFAULT
    return value if value > 0 else 0


def _open_questions_text(rows: list[dict]) -> str:
    """Перечень открытых вопросов для отказа: `Q-1 · шаг S5: текст` (S5, п.4)."""
    return "; ".join(f"{item.get('id')} · шаг {item.get('step') or '—'}: {item.get('text') or ''}"
                     for item in rows)


def find_question_plan(cfg: config_mod.Config, qid: str) -> dict:
    """План, которому принадлежит открытый вопрос: ответ из чата адресуется сам (S5, п.4)."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    found: list = []
    for spec in gate.plans_of(cfg):
        try:
            p = gate.resolve_paths(cfg, spec.id)
            rows = step_questions(plan_questions_path(p))
        except (gate.GateError, OSError, ValueError, config_mod.ConfigError):
            continue
        if any(item["id"] == qid for item in rows):
            found.append(p)
    if len(found) == 1:
        return {"plan": found[0], "plans": found, "error": ""}
    if not found:
        return {"plan": None, "plans": [], "error": f"нет открытого вопроса {qid}"}
    numbers = ", ".join(str(item.plan_id) for item in found)
    return {"plan": None, "plans": found,
            "error": f"вопрос {qid} открыт в нескольких планах ({numbers}): укажи --plan"}


def answer_question(cfg: config_mod.Config, plan_id, question_id, value, *,
                    auto: bool = False, note: str = "") -> dict:
    """Ответить на вопрос шага — единственный путь записи ответа (S5, п.4).

    Панель, `/answer`, CLI и автовыбор зовут эту функцию, поэтому файл вопросов руками не
    правится: два пути к одному состоянию разошлись бы. Проверки — номер вопроса, шаг
    вопроса (шага нет в плане — ответ не принимается) и статус «открыт». Отказ не
    исключение: и чат, и панель показывают его владельцу строкой.

    `note` (полная автономия, `autonomy: true`) — готовая пометка к автоответу вместо
    «авто: рекомендация по таймауту N мин»: в автономии вопрос закрывается сразу, и
    таймаут в пометке был бы ложью.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    AUTO_ANSWER_NOTE = gate.AUTO_ANSWER_NOTE  # проводка: имя стоит в f-строке
    qid = question_id_of(question_id)
    if not qid:
        return {"ok": False, "message": f"номер вопроса не вида Q-N: {question_id!r}"}
    # Ответ пишется дословно (§4.4): нормализация схлопывала бы авторский текст, а ячейку
    # от `|` и перевода строки защищает `findings_table`. Пустой ответ по-прежнему не ответ.
    value = str(value or "")
    if not value.strip():
        return {"ok": False, "message": f"нужен ответ: /answer {qid} <вариант>"}
    try:
        p = gate.resolve_paths(cfg, str(plan_id) if plan_id else None)
    except config_mod.ConfigError as exc:
        return {"ok": False, "message": str(exc)}
    path = plan_questions_path(p)
    try:
        rows = load_questions(path)
    except (gate.GateError, OSError, ValueError) as exc:
        return {"ok": False, "message": str(exc)}
    opened = _open_questions_text([item for item in rows
                                   if item.get("status") == gate.QUESTION_OPEN])
    target = next((item for item in rows if item["id"] == qid), None)
    if target is None:
        return {"ok": False, "message": f"нет вопроса {qid} в плане {p.plan_id}: "
                                        f"открытые — {opened or '—'}"}
    if target.get("status") != gate.QUESTION_OPEN:
        # Повторное нажатие с тем же ответом — не ошибка: ответ уже записан (двойной клик в
        # панели, повтор из чата). Другой ответ на закрытый вопрос — отказ с названием того,
        # что уже принято.
        if " ".join(value.split()) == " ".join(str(target.get("answer") or "").split()):
            return {"ok": True, "qid": qid,
                    "step": str(target.get("step") or "").strip().upper(),
                    "question": dict(target), "answer": value,
                    "message": f"вопрос {qid} уже закрыт тем же ответом: {value}"}
        return {"ok": False, "message": f"вопрос {qid} уже закрыт: "
                                        f"{target.get('answer') or '—'}; открытые — "
                                        f"{opened or '—'}"}
    step = str(target.get("step") or "").strip().upper()
    declared = gate.declared_steps(cfg, p)
    if declared and step not in declared:
        return {"ok": False,
                "message": (f"вопрос {qid} относится к шагу {step or '—'}, которого нет в "
                            f"плане {p.plan_id}: открытые — {opened or '—'}")}
    if auto:
        tail = note or f"{AUTO_ANSWER_NOTE} {_question_minutes(answer_timeout_seconds(cfg))} мин"
        answer = f"{value} — {tail}"
    else:
        answer = value
    target["status"] = gate.QUESTION_CLOSED
    target["answer"] = answer
    write_questions(path, rows, p.plan_id)
    state = gate.load_state(p)
    stamps = state.get("questions") if isinstance(state.get("questions"), dict) else {}
    if stamps.pop(qid, None) is not None:
        # Ожидание снимается вместе с поводом: записи в hold_steps/hold_released нет.
        if stamps:
            state["questions"] = stamps
        else:
            state.pop("questions", None)
        gate.save_state(p, state)
    return {"ok": True, "qid": qid, "step": step, "question": dict(target), "answer": answer,
            "message": f"вопрос {qid} закрыт: {answer}"}


def _question_alarm_due(entry: dict, now: float) -> bool:
    """Пора ли снова тревожить по вопросу без рекомендации: одна тревога в `QUESTION_ALARM_GAP`."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    last = entry.get("alarm_at")
    return not isinstance(last, (int, float)) or now - float(last) >= gate.QUESTION_ALARM_GAP


def question_idle_text(p: gate.Paths, item: dict, timeout: int) -> str:
    """Текст тревоги: вопрос без рекомендации стоит, автовыбор по таймауту не сработает."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    return gate.attention_text(
        p.plan_id,
        f"вопрос {item['id']} без рекомендации — конвейер стоит, шаг {item.get('step') or '—'}",
        evidence=[
            f"Вопрос: {item.get('text') or '—'}",
            f"Варианты: {item.get('options') or '—'}",
            f"Рекомендация не названа, поэтому автовыбор по таймауту "
            f"({_question_minutes(timeout)} мин) не срабатывает — вопрос закрывает владелец",
        ],
        todo=[f"ответить на вопрос {item['id']}: вариант или отклонение "
              f"(`python .pipeline/gate.py --plan {p.plan_id} --answer {item['id']} <буква>`)"],
        commands=[f"python .pipeline/gate.py --plan {p.plan_id} --status"],
    )


def sweep_questions(cfg: config_mod.Config, p: gate.Paths, ctx: dict, state: dict | None = None,
                    say=None) -> list[dict]:
    """Принять рекомендацию по таймауту (S5, п.5); запись идёт той же `answer_question`.

    Автовыбор — не молчаливое согласие: он работает только при названной рекомендации,
    пишет пометку «авто» и уведомляет владельца строкой. Вопрос без рекомендации, без
    известного времени вопроса и ключ `answer_timeout: 0` ждут человека — но вопрос без
    рекомендации, у которого истёк срок, не молчит: он поднимает тревогу и пишет строку
    в stderr, чтобы тик перестал быть «silent» (21.11.2026, план 34: вопрос с решением
    «рекомендации нет» ждал ответа 3 ч, таймера у него не было).

    Полная автономия (`autonomy: true`, PLAN-FORMAT §7b): вопрос закрывается сразу, не
    дожидаясь таймаута: рекомендация автора, без неё — первый вариант (`A`), без
    вариантов — ответ «продолжать». Пометка в ответе — `AUTONOMY_ANSWER_NOTE`, ноль
    `answer_timeout` автономию не выключает.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    autonomy = bool(getattr(cfg, "autonomy", False))
    timeout = answer_timeout_seconds(cfg)
    if timeout <= 0 and not autonomy:
        return []
    try:
        rows = load_questions(plan_questions_path(p))
    except (gate.GateError, OSError, ValueError):
        return []                      # причина уже в ctx: по ней решение даёт стоп
    if not isinstance(state, dict):
        state = ctx.get("state") if isinstance(ctx.get("state"), dict) else gate.load_state(p)
    stamps = state.get("questions") if isinstance(state.get("questions"), dict) else {}
    stamps = dict(stamps)
    now = gate._now()
    done: list[dict] = []
    alarmed = False
    for item in rows:
        if item.get("status") != gate.QUESTION_OPEN:
            continue
        recommend = str(item.get("recommend") or "").strip()
        entry = stamps.get(item["id"])
        entry = dict(entry) if isinstance(entry, dict) else {}
        asked = entry.get("asked_at")
        if autonomy:
            # Автономия не ждёт: рекомендация, иначе первый вариант, иначе «продолжать».
            if recommend:
                choice, why = recommend, "рекомендация"
            else:
                options = question_options(item.get("options"))
                first = next((row["letter"] for row in options if row["letter"]), "")
                choice = first or "продолжать"
                why = "первый вариант" if first else "вариантов нет"
            result = answer_question(cfg, p.plan_id, item["id"], choice, auto=True,
                                     note=f"{gate.AUTONOMY_ANSWER_NOTE} ({why})")
            if not result.get("ok"):
                continue
            stamps.pop(item["id"], None)
            done.append(result)
            (say or (lambda text: gate.notify(cfg, text)))(
                f"⏱ {item['id']} принят автоматически: {choice} ({why}) — "
                f"полная автономия")
            continue
        if not recommend or not isinstance(asked, (int, float)):
            # Вопрос без рекомендации автовыбором не закрывается никогда: решение срабатывает
            # только по букве варианта. Раньше такой вопрос просто `continue` — и стоял молча
            # до ответа владельца, а тик выходил «silent». Тревога не решает за человека: она
            # называет вопрос, будит и повторяется не чаще QUESTION_ALARM_GAP.
            if (isinstance(asked, (int, float)) and now - float(asked) >= timeout
                    and _question_alarm_due(entry, now)):
                entry["alarm_at"] = now
                stamps[item["id"]] = entry
                alarmed = True
                sent = gate.attention(cfg, question_idle_text(p, item, timeout),
                                 f"question_idle:{p.plan_id}:{item['id']}", say=say)
                print(f"[attention] план {p.plan_id}, вопрос {item['id']}: рекомендации нет, "
                      f"ждёт владельца {_question_minutes(now - float(asked))} мин — "
                      f"{'тревога отправлена' if sent else 'повтор подавлен'}",
                      file=sys.stderr)
            continue
        if now - float(asked) < timeout:
            continue
        result = answer_question(cfg, p.plan_id, item["id"], recommend, auto=True)
        if not result.get("ok"):
            continue
        stamps.pop(item["id"], None)
        done.append(result)
        (say or (lambda text: gate.notify(cfg, text)))(
            f"⏱ {item['id']} принят автоматически: {recommend} (рекомендация) — "
            f"прошло {_question_minutes(timeout)} мин")
    if done or alarmed:
        closed = {item["qid"] for item in done}
        if stamps:
            state["questions"] = stamps
        else:
            state.pop("questions", None)
        ctx["state"] = state
        gate.save_state(p, state)
        ctx["step_questions"] = [item for item in (ctx.get("step_questions") or [])
                                 if item["id"] not in closed]
        if ctx.get("plan_questions") is not None:
            ctx["plan_questions"] = [item for item in ctx.get("plan_questions") or []
                                     if item["id"] not in closed]
    return done


def sweep_plan_questions(cfg: config_mod.Config, p: gate.Paths, say=None) -> list[dict]:
    """Ответить на вопросы плана `docs/research/<N>-questions.md` в полной автономии.

    Таблица вопросов плана (`docs/research/TEMPLATE-questions.md`): `№ | Вопрос | Варианты |
    Рекомендация | Ответ`. Пустой «Ответ» держит план с исходом `needs-clarification`.
    В автономии (`autonomy: true`, PLAN-FORMAT §7b) ответ пустой строки заполняется
    рекомендацией автора; нет рекомендации — первый вариант из колонки «Варианты»; нет и
    вариантов — «продолжать». Файл правится только этим путём; возвращает список
    заполненных строк (`id`, `answer`), ничего не заполнено — пустой список.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    if not bool(getattr(cfg, "autonomy", False)):
        return []
    path = gate.scout_research_dir(p.cfg) / f"{p.plan_id}-questions.md"
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return []
    lines = text.splitlines()
    in_section = False
    header_seen = False
    done: list[dict] = []
    for idx, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("## "):
            in_section = "вопрос" in stripped[3:].lower()
            header_seen = False
            continue
        if not in_section or not stripped.startswith("|"):
            continue
        cells = scout_report.cells(stripped)
        if not header_seen:
            header_seen = True
            continue
        if cells and all(cell and all(ch in "-:" for ch in cell) for cell in cells):
            continue
        if len(cells) < len(analyze_questions_columns()) or cells[-1] not in scout_report.EMPTY_CELLS:
            continue
        recommend = cells[3].strip()
        if not recommend or recommend in scout_report.EMPTY_CELLS:
            match = re.match(r"^\s*([A-Za-zА-Яа-яЁё0-9]+)", cells[2].strip())
            recommend = match.group(1).strip() if match else ""
        answer = recommend or "продолжать"
        cells[-1] = answer
        indent = line[:len(line) - len(line.lstrip())]
        lines[idx] = indent + "| " + " | ".join(cells) + " |"
        done.append({"id": cells[0] or str(len(done) + 1), "answer": answer})
    if not done:
        return []
    try:
        path.write_text("\n".join(lines) + ("\n" if text.endswith("\n") else ""),
                        encoding="utf-8")
    except OSError as exc:
        print(f"вопросы плана {p.plan_id} не записаны: {path}: {exc}", file=sys.stderr)
        return []
    for item in done:
        (say or (lambda text: gate.notify(cfg, text)))(
            f"⏱ вопрос плана {item['id']} принят автоматически: {item['answer']} — "
            f"полная автономия")
    return done


def analyze_questions_columns() -> tuple[str, ...]:
    """Шапка таблицы вопросов плана — одна константа из `analyze` (второго списка нет)."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    return tuple(getattr(gate.analyze, "QUESTIONS_COLUMNS", ("№", "Вопрос", "Варианты",
                                                              "Рекомендация", "Ответ")))


def announce_questions(cfg: config_mod.Config, p: gate.Paths, state: dict | None = None,
                       say=None) -> list[dict]:
    """Уведомить владельца об открытых вопросах: на вопрос — одно, повтор не чаще часа.

    Открытые вопросы читаются из файла, а не из `ctx`: функция не зависит от того, успел ли
    тик собрать контекст. `notified_at` живёт в состоянии плана, как у тревог.
    """
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    opened = step_questions(plan_questions_path(p))
    if not opened:
        return []
    if not isinstance(state, dict):
        state = gate.load_state(p)
    stamps = state.get("questions") if isinstance(state.get("questions"), dict) else {}
    stamps = dict(stamps)
    now = gate._now()
    sent: list[dict] = []
    for item in opened:
        entry = stamps.get(item["id"])
        entry = dict(entry) if isinstance(entry, dict) else {}
        last = entry.get("notified_at")
        if isinstance(last, (int, float)) and now - float(last) < gate.QUESTION_NOTICE_GAP:
            continue
        if not isinstance(entry.get("asked_at"), (int, float)):
            entry["asked_at"] = now
        entry["notified_at"] = now
        stamps[item["id"]] = entry
        sent.append(item)
        (say or (lambda text: gate.notify(cfg, text)))(
            question_notice_text(p, item, answer_timeout_seconds(cfg)))
    if sent:
        state["questions"] = stamps
        gate.save_state(p, state)
    return sent


def _card_deadline_stop(ctx: dict) -> dict | None:
    """Владельческий стоп по висящей карточке (план 10, S2A).

    Заменяет молчаливое ожидание: карточка в нетерминальном статусе, дольше предела
    не менявшая последнего события, — это простой, о котором владелец должен узнать
    с командами, а не «в работе: карточка» каждые десять минут.

    Решение чистое: всё нужное пришло в `ctx["stuck_cards"]` из `build_ctx`. Отметка
    `card_deadline_reported` гасит повторный стоп на ту же карточку — стоп
    владельческий, снимается `--resume`, и без отметки он возвращался бы после каждого
    снятия. Другая карточка после снятия даёт новый стоп: гасится только свой id.
    """
    stuck = [item for item in (ctx.get("stuck_cards") or []) if isinstance(item, dict)]
    if not stuck:
        return None
    oldest = stuck[0]
    card_id = str(oldest.get("id") or "")
    if not card_id or card_id == str(ctx.get("card_deadline_reported") or ""):
        return None
    limits = ctx.get("watchdog")
    limit = int((limits or {}).get("card_deadline_hours") or 0) if isinstance(limits, dict) else 0
    age = int(oldest.get("age") or 0)
    status = str(oldest.get("status") or "")
    title = str(oldest.get("title") or "")[:60]
    tail = f" (предел {limit} ч)" if limit else ""
    reason = (f"карточка {card_id} висит {_ago(age)}{tail}: статус {status} — конвейер "
              f"не двигается, нужно решение владельца")
    details = "\n".join([
        f"- карточка {card_id} «{title}», статус {status}, последнее событие "
        f"{_ago(age)} назад;",
        f"- предел ожидания: `watchdog.card_deadline_hours` = {limit or '—'} ч "
        f"(предел смотрителя, `pipeline.json` проекта);",
        "Что сделать (одно из трёх):",
        f"  1) работа сделана — закрыть карточку: "
        f"`hermes kanban --board <борда> complete {card_id} --result \"…\"`;",
        f"  2) работа не пойдёт — заблокировать: "
        f"`hermes kanban --board <борда> block {card_id} \"причина\"`;",
        f"  3) карточка потеряна — снять прогон и выпустить заново: "
        f"`hermes kanban --board <борда> reclaim {card_id}`, затем тик закажет новую;",
        "Поднять предел: `watchdog.card_deadline_hours` в `pipeline.json` проекта "
        "(0 — проверка выключена).",
        "Стоп владельческий: снимается `python .pipeline/gate.py --resume`.",
    ])
    return {"action": "stop", "kind": "owner", "code": "card_deadline", "card_deadline": card_id,
            "reason": reason, "details": details}


def _run_deadline_stop(ctx: dict, base: dict) -> dict | None:
    """Попытка вышла за предел — стоп владельцу; одно условие на два места (Д2).

    Зовётся `decide` ВЫШЕ ветки `if stop:` (уже стоящий инцидентный стоп не должен
    глотать зависшую попытку) и `_stall_adjust` — второго разбора условия нет.
    Молчит на: не-ожидании (заказ работы и содержательный стоп важнее возраста, Д6),
    законном ожидании (`_legit_idle_wait`), отсутствии фактов, карточке правила 12 ч
    (`ctx["stuck_cards"]`, Д3), границе включительно (`age <= deadline_s`) и на попытке,
    по которой уже доложено (`run_deadline_reported`, Д4).
    """
    if not isinstance(base, dict) or base.get("action") != "idle":
        return None
    if _legit_idle_wait(base):
        return None
    card = str(base.get("card") or "")
    if not card:
        return None
    facts = (ctx.get("run_facts") or {}).get(card)
    if not isinstance(facts, dict):
        return None                     # таблицы/строки нет — источник молчит
    stuck = {str(item.get("id") or "") for item in (ctx.get("stuck_cards") or [])
             if isinstance(item, dict)}
    if card in stuck:
        return None                     # правило 12 ч сохраняет приоритет (Д3)
    deadline_s = int(facts.get("deadline_s") or 0)
    age = int(facts.get("age_s") or 0)
    if deadline_s <= 0 or age <= deadline_s:
        return None                     # ровно на пределе — ещё окно простоя
    marker = str(facts.get("run_deadline") or f"{int(facts.get('run_id') or 0)}@"
                 f"{int(facts.get('started_at') or 0)}")
    if marker and marker == str(ctx.get("run_deadline_reported") or ""):
        return None                     # по этой попытке уже доложено
    return _stall_stop(ctx, base, facts)


def _legit_idle_wait(base: dict) -> bool:
    """`idle` ждёт по делу (ответа, допуска, закрытия плана), а не простаивает молча."""
    import gate  # проводка по Д3: подмены gate.* доезжают до перенесённой функции
    return any(bool(base.get(flag)) for flag in gate.IDLE_WAIT_FLAGS)


def _stall_stop(ctx: dict, idle: dict, facts: dict) -> dict:
    """Владельческий стоп за верхней границей окна простоя (Д2, Д8; шаг 19-S3).

    Причина — **без живого возраста**: ветка стопа сравнивает предыдущую причину, и
    меняющийся текст уведомлял бы заново каждый тик. Числа живут в подробностях. Поля
    `card_deadline` здесь нет: оно принадлежит правилу 12 ч, и его отметка погасила бы
    то правило для этой карточки (Д8). Маркер повтора — `run_deadline` (попытка, а не
    карточка): его пишет `run_gate` в состояние плана (Д4).
    """
    card = str(facts.get("card") or "")
    step_id = str(idle.get("step") or (ctx.get("next") or {}).get("id") or "?")
    board = str(ctx.get("board") or "")
    target = f"--board {board} " if board else ""
    number = int(facts.get("attempt") or 0)
    grace = int(facts.get("grace_minutes") or 0)
    started = int(facts.get("started_at") or 0)
    marker = str(facts.get("run_deadline") or f"{int(facts.get('run_id') or 0)}@{started}")
    pid = int(facts.get("pid") or 0)
    process = f"pid {pid}" if pid else "pid не записан"
    # Команда снятия — в причине, а не только в подробностях: `--status` печатает
    # причину (`Решение: stop — …`), и владелец должен увидеть готовую команду там.
    reason = (f"попытка карточки {card} вышла за предел ожидания (шаг {step_id}): "
              f"конвейер не двигается, нужно решение владельца; снять: "
              f"hermes kanban {target}reclaim {card}")
    attempt = (f"попытка {number}" if number
               else "строки попытки нет, возраст от старта карточки")
    details = "\n".join([
        f"- карточка {card}, статус {facts.get('status') or '—'}, {attempt};",
        f"- процесс попытки: {process};",
        f"- идёт {_ago(facts.get('age_s') or 0)} при пределе "
        f"{_ago(facts.get('deadline_s') or 0)} (лимит роли "
        f"{_ago(facts.get('limit_s') or 0)} плюс {grace} мин, "
        f"`watchdog.run_deadline_grace_minutes`);",
        "Что сделать (одно из):",
        f"  1) снять зависшую попытку — тик закажет новую: "
        f"`hermes kanban {target}reclaim {card}`;",
        f"  2) работа не пойдёт — заблокировать: "
        f"`hermes kanban {target}block {card} \"причина\"`;",
        "Стоп владельческий: снимается `python .pipeline/gate.py --resume`.",
    ])
    return {"action": "stop", "kind": "owner", "code": "card_deadline", "card": card,
            "run_deadline": marker, "pid": pid, "reason": reason, "details": details}


def _ago(seconds: float) -> str:
    """Длительность по-русски: «4 ч 10 мин», «4 ч», «45 мин», «меньше минуты»."""
    total = max(0, int(seconds))
    hours, minutes = total // 3600, total % 3600 // 60
    if hours and minutes:
        return f"{hours} ч {minutes} мин"
    if hours:
        return f"{hours} ч"
    if minutes:
        return f"{minutes} мин"
    return "меньше минуты"

