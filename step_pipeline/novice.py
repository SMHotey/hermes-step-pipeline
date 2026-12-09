"""Авто-приём плана новичком: решение, жест приёма, отмена и журнал решений.

Зачем дверь: утверждение плана сегодня — три отдельных жеста владельца (перенос,
проверка формы, включение ведения). Новичок, который формата не читал, на этом месте
бросает работу или утверждает план наугад. Здесь приём — один жест с честной дверью:
план принимается, только если его проверил тот же линтер, что у `plan --check`, и в
тексте нет риск-слов и шагов класса `high`. Иначе — отказ с причиной, названной
человеку.

Что считается риск-словом: стем в подстроке текста плана без учёта регистра —
`деплой`, `миграц`, `удал`, `деньг`, `оплат`. Отказ дешёвый: полный жест
`hermes pipeline plan --accept N` остаётся владельцу и записан в причине отказа.

Как отменять: `hermes pipeline start --undo N` возвращает план в черновики, снимает
запись утверждения и номер из `driven_plans`, пока не истекло окно `novice.undo_hours`
и план ещё не начат.

Каждое решение (приём, отказ, отмена) дословно ложится строкой в
`docs/reports/novice-decisions.md`: дата, план, решение, причина, что проверено и какой
командой отменить. Строка журнала — след решения, а не второе утверждение: файл плана,
запись утверждения и ведение меняет только `plan_accept.approve` (R1).
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from . import plan_accept
from . import project as proj

try:
    from .engine import config as engine_config
    from .engine import next_step as engine_next_step
except ImportError:  # pragma: no cover - движка нет: дверь закрыта (fail-closed)
    engine_config = None
    engine_next_step = None

DECISIONS_REL = "docs/reports/novice-decisions.md"
RISK_WORDS = ("деплой", "миграц", "удал", "деньг", "оплат")
DECISION_COLUMNS = ("Дата", "План", "Решение", "Причина", "Что проверено", "Как отменить")
#: Окно отмены по умолчанию, часов: значение ключа `novice.undo_hours`, когда его нет.
UNDO_HOURS_DEFAULT = 24

#: Четыре строки объяснения шага: ключи в порядке показа и подписи рядом с ними.
#: Объяснение — функция от полей шага: ни файлов, ни сети, ни модели (Д1).
EXPLAIN_KEYS = ("what", "why", "check", "skip")
EXPLAIN_LABELS = {"what": "Что делаем", "why": "Зачем", "check": "Чем проверим",
                  "skip": "Что будет, если не делать"}

#: Что именно проверяет дверь — эта же строка уходит в журнал решений.
CHECKS = "линтер плана (plan_lint), риск-слова, шаги риска high"
#: Причина приёма в журнале: дверь не «молча пропустила», а перечислила, что проверено.
ACCEPT_REASON = "линтер чист, риск-слов нет, шагов high нет"
ENGINE_MISSING = ("движок не найден: авто-приём работает только в проекте с установленным "
                  "движком (.pipeline) — утверди план командой plan --accept")


def decisions_path(project) -> Path:
    """Путь журнала решений: каталог `docs/reports/` в проекте, имя задано планом."""
    return Path(project) / DECISIONS_REL


def risk_words_in(text: str) -> list[str]:
    """Сработавшие стемы риск-слов в порядке `RISK_WORDS` (регистронезависимая подстрока).

    Словоформы ловятся намеренно («удаление», «удалось»): отказ дешёвый, а полный жест
    `plan --accept N` остаётся владельцу — иначе новичок протащил бы опасный шаг.
    """
    lowered = str(text or "").lower()
    return [word for word in RISK_WORDS if word in lowered]


def high_steps(cfg, draft) -> list[str]:
    """Идентификаторы шагов класса `high` из разбора движка (`next_step.plan_steps`).

    Своего парсера «Риск:» здесь нет: класс риска сводит `next_step._risk_of`, и второй
    разбор разошёлся бы с тем, по которому страж держит шаг на ручном допуске.
    """
    if engine_next_step is None:
        return []
    try:
        steps = engine_next_step.plan_steps(cfg, Path(draft))
    except Exception:  # noqa: BLE001 — битый план отсекает линтер, не этот проход
        return []
    return [str(step.id) for step in steps if str(getattr(step, "risk", "")) == "high"]


def should_auto_accept(draft, cfg) -> tuple[bool, str]:
    """Решение двери и причина: `(True, "")` — принимать, иначе `(False, причина)`.

    Порядок проверок фиксирован, первая сработавшая причина и есть ответ человеку:
    наличие движка → выключенный ключ → линтер → риск-слова → шаги `high`.
    """
    if engine_config is None or engine_next_step is None:
        return False, ENGINE_MISSING
    novice = getattr(cfg, "novice", None) or {}
    if not novice.get("auto_accept"):
        return False, ("novice.auto_accept выключен: включи ключ или утверди план командой "
                       "plan --accept с его номером")
    draft = Path(draft)
    try:
        text = draft.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        return False, f"черновик не читается: {exc}"
    problems = plan_accept.check_draft(cfg.repo, draft)
    if problems:
        first = str(problems[0])
        rest = len(problems) - 1
        tail = f" (ещё находок: {rest})" if rest else ""
        return False, f"план не линтер-чист: {first}{tail}"
    words = risk_words_in(text)
    if words:
        return False, "риск-слова в плане: " + ", ".join(words)
    steps = high_steps(cfg, draft)
    if steps:
        return False, "шаги с риском high: " + ", ".join(steps)
    return True, ""


def accept(project, plan) -> dict:
    """Жест приёма: перенос, утверждение и ведение делает `plan_accept.approve` (R1).

    Возвращает словарь `ok` / `code` (0/1/2) / `plan` / `status` / `reason` / `message` /
    `file` / `approval_file` / `driven` / `journal` / `idempotent`. Повторный приём по уже
    утверждённому плану вторую строку журнала не пишет (R8): это нажатие, а не решение.
    """
    project = Path(project)
    result = _blank(project)
    text = str(plan).strip()
    if not text.isdecimal():
        return _refused(result, 2, "bad-number",
                        f"номер плана должен быть числом, получено: {plan!r}")
    number = str(int(text))
    result["plan"] = number

    try:
        draft: Path | None = plan_accept.find_draft(project, number)
    except ValueError as exc:
        draft = None
        missing = str(exc)
    else:
        missing = ""
    final = plan_accept.find_plan(project, number)

    if draft is None and final is None:
        return _refused(result, 1, "missing", f"ошибка: {missing}")

    if draft is None:
        # Черновика нет, план есть: повтор нажатия. Решение уже принято и записано.
        approved = plan_accept.approve(project, number)
        if not approved.get("ok"):
            return _from_approve(result, approved)
        status = str(approved.get("status") or "")
        if status in ("unchanged", "reapproved"):
            result.update(ok=True, code=0, status=status, idempotent=True,
                          file=approved.get("file", ""),
                          approval_file=approved.get("approval_file", ""),
                          driven=approved.get("driven", ""),
                          message=str(approved.get("message") or ""))
            return result
        return _accepted(result, approved)

    cfg = _load_config(project)
    if cfg is None:
        decision, reason = False, ENGINE_MISSING
    else:
        decision, reason = should_auto_accept(draft, cfg)
    if not decision:
        append_decision(project, _record(number, "отказ", reason, CHECKS, "—"))
        return _refused(result, 1, "refused", f"ошибка: {reason}")

    approved = plan_accept.approve(project, number)
    if not approved.get("ok"):
        append_decision(project, _record(number, "отказ",
                                        str(approved.get("message") or approved.get("status")),
                                        CHECKS, "—"))
        return _from_approve(result, approved)
    result = _accepted(result, approved)
    append_decision(project, _record(number, "приём", ACCEPT_REASON, CHECKS,
                                     f"hermes pipeline start --undo {number}"))
    return result


def undo(project, plan) -> dict:
    """Жест отмены: ведение → запись утверждения → файл, в этом порядке (R5).

    Порядок такой, чтобы падение на любом шаге оставляло план либо целиком принятым,
    либо целиком отменённым повтором: сначала снимается ведение и запись, и только потом
    файл уходит в черновики. Отказ не двигает ни один из трёх следов.
    """
    project = Path(project)
    result = _blank(project)
    text = str(plan).strip()
    if not text.isdecimal():
        return _refused(result, 2, "bad-number",
                        f"номер плана должен быть числом, получено: {plan!r}")
    number = str(int(text))
    result["plan"] = number

    final = plan_accept.find_plan(project, number)
    if final is None:
        return _refused(result, 1, "missing", f"ошибка: плана {number} нет в каталоге планов")
    record = _read_approval(project, number)
    if record is None:
        return _refused(result, 1, "not-accepted",
                        f"ошибка: план {number} не утверждён — отменять нечего")

    hours = _undo_hours(project)
    stamp = _approved_timestamp(record)
    if stamp is None:
        return _refused(result, 1, "expired",
                        f"ошибка: в записи утверждения плана {number} нет даты — "
                        f"отмена окном невозможна, верни план руками")
    if _undo_expired(stamp, hours):
        return _refused(result, 1, "expired",
                        f"ошибка: окно отмены плана {number} истекло "
                        f"({hours} ч с утверждения) — верни план руками: перенеси файл в "
                        f"docs/plans/drafts и убери номер из driven_plans")

    state = proj.state_dir(project) / f"plan_{number}_state.json"
    if state.is_file():
        return _refused(result, 1, "started",
                        f"ошибка: план {number} уже начат (есть {state.name}) — "
                        f"отмена доступна только до первого шага")

    target = plan_accept.drafts_dir(project) / final.name
    keep_draft = False
    if target.exists():
        try:
            same = (target.read_text(encoding="utf-8", errors="replace")
                    == final.read_text(encoding="utf-8", errors="replace"))
        except OSError as exc:
            return _refused(result, 1, "conflict", f"ошибка: черновик не читается: {exc}")
        if not same:
            return _refused(result, 1, "conflict",
                            f"ошибка: в черновиках уже есть другой {target.name} — "
                            f"чужой черновик не перезаписываем")
        keep_draft = True

    driven = plan_accept.undrive_plan(project, number)
    try:
        Path(plan_accept.approval_file(project, number)).unlink()
    except FileNotFoundError:
        pass
    target.parent.mkdir(parents=True, exist_ok=True)
    if keep_draft:
        final.unlink()
    else:
        os.replace(final, target)
    append_decision(project, _record(number, "отмена", "владелец отменил приём", CHECKS,
                                     f"hermes pipeline start --auto-accept {number}"))
    result.update(ok=True, code=0, status="undone", file=_shown(target, project),
                  approval_file="", driven=driven, idempotent=False,
                  message=f"Приём плана {number} отменён: план вернулся в черновики, "
                          f"ведение снято ({driven}), запись утверждения удалена")
    return result


def append_decision(project, record: dict) -> Path:
    """Дописать строку решения в журнал; файла нет — сначала шапка таблицы.

    Вертикальные черты внутри ячеек заменяются на `/`, пустые ячейки — на `—`: иначе
    строка таблицы распадалась бы на лишние колонки и журнал перестал читаться глазами.
    """
    path = decisions_path(project)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = not path.exists() or path.stat().st_size == 0
    cells = [_cell(record.get(column, "")) for column in DECISION_COLUMNS]
    with path.open("a", encoding="utf-8", newline="\n") as fh:
        if fresh:
            fh.write("| " + " | ".join(DECISION_COLUMNS) + " |\n")
            fh.write("|" + "|".join("---" for _ in DECISION_COLUMNS) + "|\n")
        fh.write("| " + " | ".join(cells) + " |\n")
    return path


# ───────────────────────────── наставник: строки шага ─────────────────────────────

def explain(plan, step) -> dict[str, str]:
    """Четыре строки объяснения шага простым языком (Д1, Д2).

    Вход — словари от `next_step.build_package` (`plan` и `step`), выход — ровно
    `EXPLAIN_KEYS` строк в этом порядке. Возможности модели здесь нет и быть не должно:
    объяснение — функция от полей шага, поэтому одинаковый вход даёт одинаковый ответ.
    Пустые поля не ломают: каждая строка остаётся непустой и честной — «проверок в плане
    не объявлено» лучше выдуманного гейта.
    """
    plan = plan if isinstance(plan, dict) else {}
    step = step if isinstance(step, dict) else {}
    step_id = _line(step.get("id"))
    title = _line(step.get("title"))
    files = [_line(item) for item in step.get("files") or [] if _line(item)]
    plan_id = _line(plan.get("plan_id"))

    if step_id and title:
        what = f"Шаг {step_id} «{title}»"
    elif step_id:
        what = f"Шаг {step_id}"
    elif title:
        what = f"Шаг «{title}»"
    else:
        what = f"Шаг плана {plan_id}" if plan_id else "Шаг плана без названия"
    if files:
        shown = ", ".join(files[:3])
        rest = f" и ещё {len(files) - 3}" if len(files) > 3 else ""
        what = f"{what} · файлы: {shown}{rest}"

    why = _line(step.get("goal")) or "цель шага в плане не записана"

    check = _check_line(step)

    dod = _line(step.get("dod"))
    tail = ("шаг не закроется, следующий не начнётся, журнал плана останется без строки")
    skip = f"Готово = {dod}. Без этого: {tail}" if dod else f"Без этого шага: {tail}"

    return {key: _line(value) for key, value in
            {"what": what, "why": why, "check": check, "skip": skip}.items()}


def read_decisions(project, limit: int = 20) -> dict:
    """Последние `limit` строк журнала решений (Д3): формат — собственность этого модуля.

    Возвращает `{"path", "exists", "columns", "rows"}`: `path` относительный (ту же строку
    печатает CLI после приёма), `columns` — `DECISION_COLUMNS`, `rows` — строки таблицы
    списками ячеек, старые сверху. Шапка, разделитель и строки с другим числом ячеек
    пропускаются; битый или нечитаемый файл — пустые `rows`, а не исключение: панель
    отвечает на вопрос «что решали», а не падает на испорченном журнале.
    """
    path = decisions_path(project)
    result = {"path": DECISIONS_REL, "exists": path.is_file(),
              "columns": list(DECISION_COLUMNS), "rows": []}
    if not result["exists"]:
        return result
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return result
    rows: list[list[str]] = []
    width = len(DECISION_COLUMNS)
    for line in lines:
        text = line.strip()
        if not text.startswith("|") or not text.endswith("|"):
            continue
        cells = [cell.strip() for cell in text.strip("|").split("|")]
        if len(cells) != width or cells[0] == DECISION_COLUMNS[0]:
            continue
        if all(set(cell) <= {"-", ":", " "} for cell in cells):
            continue
        rows.append(cells)
    if limit and limit > 0:
        rows = rows[-int(limit):]
    result["rows"] = rows
    return result


def undo_status(project, plan) -> dict:
    """Доступна ли отмена приёма — тем же расчётом, что у `undo` (Д4).

    Второй проверки окна быть не может: расхождение «кнопка разрешает, команда отказывает» —
    худший вид расхождения панели и CLI. Поэтому причины те же, что в `undo`, слово в слово
    по смыслу: «плана нет», «не утверждён», окно истекло, «план уже начат».
    """
    project = Path(project)
    text = _line(plan)
    result = {"plan": "", "available": False, "reason": "", "command": ""}
    if not text.isdecimal():
        result["reason"] = "номер плана должен быть числом"
        return result
    number = str(int(text))
    result["plan"] = number
    final = plan_accept.find_plan(project, number)
    if final is None:
        result["reason"] = f"плана {number} нет в каталоге планов"
        return result
    record = _read_approval(project, number)
    if record is None:
        result["reason"] = f"план {number} не утверждён — отменять нечего"
        return result
    hours = _undo_hours(project)
    stamp = _approved_timestamp(record)
    if stamp is None:
        result["reason"] = f"в записи утверждения плана {number} нет даты — окно не проверить"
        return result
    if _undo_expired(stamp, hours):
        result["reason"] = f"окно отмены плана {number} истекло ({hours} ч с утверждения)"
        return result
    if (proj.state_dir(project) / f"plan_{number}_state.json").is_file():
        result["reason"] = f"план {number} уже начат — отмена доступна только до первого шага"
        return result
    result.update(available=True,
                  command=f"hermes pipeline start --undo {number}")
    return result


# ───────────────────────────── внутреннее ─────────────────────────────

def _check_line(step: dict) -> str:
    """Строка «чем проверим»: первый прогон, иначе первый гейт, иначе честный отказ."""
    for run in step.get("runs") or []:
        if not isinstance(run, dict):
            continue
        command = _line(run.get("command"))
        if not command:
            continue
        expect = _line(run.get("expect")) or "exit"
        value = _line(run.get("value"))
        if expect == "exit":
            return f"Прогон: {command} — ждём код {value or '0'}"
        if expect == "contains":
            return f"Прогон: {command} — ждём в выводе «{value}»"
        if expect == "regex":
            return f"Прогон: {command} — ждём совпадение с «{value}»"
        return f"Прогон: {command}"
    gates = [_line(gate) for gate in step.get("gates") or [] if _line(gate)]
    if gates:
        return f"Гейт: {gates[0]}"
    return "проверок в плане не объявлено — шаг закроется по отчёту, а не по зелёному прогону"


def _line(value: object) -> str:
    """Строка в одну линию: объяснение живёт строкой панели, переводы строк ей чужие."""
    return " ".join(str(value if value is not None else "").split())


def _blank(project: Path) -> dict:
    """Заготовка ответа: панель и CLI читают одни и те же ключи."""
    return {"ok": False, "code": 1, "plan": "", "status": "", "reason": "", "message": "",
            "file": "", "approval_file": "", "driven": "",
            "journal": str(decisions_path(project)), "idempotent": False}


def _refused(result: dict, code: int, status: str, message: str) -> dict:
    result.update(ok=False, code=code, status=status, reason=message, message=message)
    return result


def _from_approve(result: dict, approved: dict) -> dict:
    """Отказ `approve` переносится как есть: его код и статус — контракт панели."""
    result.update(ok=False, code=int(approved.get("code") or 1),
                  status=str(approved.get("status") or ""),
                  reason=str(approved.get("message") or ""),
                  message=str(approved.get("message") or ""),
                  file=str(approved.get("file") or ""),
                  approval_file=str(approved.get("approval_file") or ""),
                  driven=str(approved.get("driven") or ""))
    return result


def _accepted(result: dict, approved: dict) -> dict:
    result.update(ok=True, code=0, status=str(approved.get("status") or "approved"),
                  reason="", idempotent=False,
                  file=str(approved.get("file") or ""),
                  approval_file=str(approved.get("approval_file") or ""),
                  driven=str(approved.get("driven") or ""),
                  message=str(approved.get("message") or ""))
    return result


def _load_config(project: Path):
    """`engine.config.Config` проекта; движка нет или конфиг битый — `None` (fail-closed)."""
    if engine_config is None:
        return None
    try:
        return engine_config.load(project)
    except Exception:  # noqa: BLE001 — отказ с причиной, а не молчаливый приём
        return None


def _undo_hours(project: Path) -> int:
    """Окно отмены в часах — единственный расчёт часов (Д4, F2 реестра шага 21-S6).

    `undo` и `undo_status` берут окно только отсюда: второй расчёт разошёлся бы с первым,
    и кнопка панели разрешала бы то, в чём команда отказывает.
    """
    cfg = _load_config(project)
    if cfg is None:
        return UNDO_HOURS_DEFAULT
    return int((getattr(cfg, "novice", None) or {}).get("undo_hours", UNDO_HOURS_DEFAULT))


def _undo_expired(stamp: float, hours: int) -> bool:
    """Истекло ли окно отмены: то же сравнение у команды и у кнопки (Д4)."""
    return datetime.now().timestamp() - stamp > hours * 3600


def _read_approval(project: Path, number: str) -> dict | None:
    """Запись утверждения; файла нет или он битый — `None`."""
    path = Path(plan_accept.approval_file(project, number))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _approved_timestamp(record: dict) -> float | None:
    """Момент утверждения: `review_reset_at`, иначе `approved_at`; нет даты — `None`."""
    raw = record.get("review_reset_at")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return float(raw)
    text = str(record.get("approved_at") or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _record(number: str, decision: str, reason: str, checks: str, undo: str) -> dict:
    return {
        "Дата": datetime.now().isoformat(timespec="seconds"),
        "План": number,
        "Решение": decision,
        "Причина": reason,
        "Что проверено": checks,
        "Как отменить": undo,
    }


def _cell(value: object) -> str:
    """Ячейка таблицы: без вертикальных черт и переводов строк, пустая — `—`."""
    text = " ".join(str(value if value is not None else "").split())
    text = text.replace("|", "/")
    return text or "—"


def _shown(path: Path, project: Path) -> str:
    """Путь относительно проекта, иначе имя файла."""
    try:
        return Path(path).resolve().relative_to(Path(project).resolve()).as_posix()
    except ValueError:
        return Path(path).name
