# -*- coding: utf-8 -*-
"""Генератор SEO-проекта под партнёрские программы (план 28, шаг S2; бриф — шаг S6).

Поверх шаблона каркаса `seo-affiliate` пишет файлы, зависящие от партнёров и
контекста владельца: `site.json`, `data/partners.json`, `data/nav.json`, страницу
каждой выбранной программы по шаблону `templates/affiliate/program-page.md` и
предзаполненный `docs/BRIEF.md` на семь разделов (`brief.render_brief`).
Главная страница приходит из контент-кита шаблона; её тексты получают значения
контекста (`description`, `updated`, `programs_list`). Сеть не используется: записи каталога
берутся из `step_pipeline/partners.json` и пользовательского каталога каталога S1.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

try:
    from . import brief as brief_mod
    from . import partners
    from . import scaffold as scaffold_mod
except ImportError:  # pragma: no cover - отладка файлом
    import brief as brief_mod  # type: ignore
    import partners  # type: ignore
    import scaffold as scaffold_mod  # type: ignore

STACK = "seo-affiliate"
TEMPLATES_DIR = Path(__file__).resolve().parent / "templates" / "affiliate"
PROGRAM_PAGE_TEMPLATE = "program-page.md"

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


class AffiliateError(scaffold_mod.ScaffoldError):
    """Отказ генерации SEO-проекта: сообщение для человека, без трейсбека."""


def parse_partners(values: list[str] | None) -> list[str]:
    """Разобрать `--partner`: список строк (каждая может быть списком через запятую).

    Пустые токены выкидываются, дубли схлопываются с сохранением порядка,
    пустой результат — `AffiliateError` с именем ключа.
    """
    ids: list[str] = []
    for raw in values or []:
        for token in str(raw or "").split(","):
            token = token.strip()
            if token and token not in ids:
                ids.append(token)
    if not ids:
        raise AffiliateError("--partner не передан: укажи хотя бы один id партнёрской программы")
    return ids


def _url_problem(value: str) -> str:
    """Проверить http/https-адрес своим разбором, без сетевых библиотек; пусто — адрес верный."""
    if not value:
        return "пустой адрес"
    if any(ch.isspace() for ch in value):
        return "адрес с пробельными символами"
    lowered = value.lower()
    if lowered.startswith("https://"):
        rest = value[8:]
    elif lowered.startswith("http://"):
        rest = value[7:]
    else:
        return "ожидается адрес http/https"
    host = re.split(r"[/?#]", rest, maxsplit=1)[0]
    if not host:
        return "пустой домен"
    return ""


def parse_referral_links(values: list[str] | None) -> dict[str, str]:
    """Разобрать `--referral-link ID=URL`: повтор id, пустой id и битый URL — отказ."""
    links: dict[str, str] = {}
    for raw in values or []:
        item = str(raw or "").strip()
        if "=" not in item:
            raise AffiliateError(
                f"--referral-link: ожидается ID=URL, получено {raw!r}")
        entry_id, link = item.split("=", 1)
        entry_id = entry_id.strip()
        if not entry_id:
            raise AffiliateError(f"--referral-link: пустой id в {raw!r}")
        problem = _url_problem(link)
        if problem:
            raise AffiliateError(f"--referral-link {entry_id}: {problem}: {link!r}")
        if entry_id in links:
            raise AffiliateError(f"--referral-link: повторный id {entry_id}")
        links[entry_id] = link
    return links


def _check_site_url(url: str) -> None:
    """Проверить `--url` по сырому значению: пробельные символы, включая ведущие и
    замыкающие, — отказ; адрес не обрезается и попадает в `site.json` как передан."""
    raw = url or ""
    if not raw.strip():
        raise AffiliateError("--url не передан: укажи адрес сайта http/https без завершающего /")
    problem = _url_problem(raw)
    if problem:
        raise AffiliateError(f"--url: {problem}: {raw!r}")
    if raw.endswith("/"):
        raise AffiliateError(f"--url: завершающий / не допускается: {raw!r}")


def _check_email(email: str) -> None:
    if not email:
        raise AffiliateError("--email не передан: укажи контактный адрес владельца сайта")
    if not EMAIL_RE.fullmatch(email):
        raise AffiliateError(f"--email: неверный адрес {email!r}")


def _load_catalog() -> dict[str, dict]:
    """Каталог партнёрских программ S1; ошибка схемы — `AffiliateError`."""
    try:
        return partners.load_catalog()
    except partners.CatalogError as exc:
        raise AffiliateError(f"каталог партнёрских программ: {exc}") from exc


def _json_text(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _program_page(template: str, values: dict[str, str]) -> str:
    """Подставить значения записи в шаблон страницы; остаток `{{` — отказ."""
    text = template
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", str(value))
    if "{{" in text:
        raise AffiliateError(
            f"в шаблоне страницы программы остался плейсхолдер: {values.get('id', '')}")
    return text


def generate(project: Path | str, name: str, partners: list[str], url: str,
             email: str, owner: str = "", referral_links: dict[str, str] | None = None,
             dry_run: bool = False) -> list[str]:
    """Создать SEO-проект в `project`; вернуть отсортированные пути файлов (posix).

    `partners` — разобранный список id (порядок сохраняется), `referral_links` —
    разобранный словарь id → URL. `dry_run` ничего не пишет и возвращает тот же
    список путей. Ни один байт не пишется, если валидация не прошла.
    """
    clean_name = (name or "").strip()
    if not clean_name:
        raise AffiliateError("пустое имя проекта: передай --name или назови каталог назначения")
    partner_ids = list(dict.fromkeys(partners or []))
    if not partner_ids:
        raise AffiliateError("--partner не передан: укажи хотя бы один id партнёрской программы")
    links = dict(referral_links or {})
    _check_site_url(url)
    _check_email(email)
    catalog = _load_catalog()
    records: list[dict] = []
    for entry_id in partner_ids:
        record = catalog.get(entry_id)
        if record is None:
            raise AffiliateError(
                f"неизвестная партнёрская программа {entry_id!r}: "
                f"доступны {', '.join(sorted(catalog))}")
        if record.get("status") == "none":
            raise AffiliateError(
                f"партнёрская программа {entry_id!r}: статус none — программа отключена")
        records.append(record)
    for entry_id in links:
        if entry_id not in partner_ids:
            raise AffiliateError(
                f"--referral-link {entry_id}: программа не выбрана в --partner")

    operator = (owner or "").strip() or clean_name
    description = (f"{clean_name}: обзоры партнёрских программ, "
                   f"условия и даты проверки")

    entries: list[dict] = []
    for record in records:
        link = links.get(record["id"], "")
        active = bool(link)
        marking = record.get("ad_marking") or {}
        entries.append({
            "id": record["id"],
            "name": record["name"],
            "program": record["program"],
            "category": record["category"],
            "site": record["site"],
            "status": "active" if active else "no_data",
            "offer_url": link if active else "",
            "disclosure": record["disclosure"],
            "checked_at": record["checked_at"],
            "ad_marking": {
                "erid_required": bool(marking.get("erid_required")),
                "advertiser": "",
                "erid": "",
                "ord": bool(marking.get("ord")),
            },
            "terms_url": record.get("terms_url") or "",
        })

    updated = max(entry["checked_at"] for entry in entries)
    site_data = {
        "name": clean_name,
        "url": url,
        "description": description,
        "lang": "ru",
        "legal": {"operator": operator, "email": email},
        "analytics": {"metrika_id": ""},
        "partners": partner_ids,
    }
    nav: list[dict] = [
        {"title": "Главная", "url": "/"},
        {"title": "Программы", "url": "/programy/"},
        {"title": "Статьи", "url": "/stati/"},
    ]
    for entry in entries:
        nav.append({"title": entry["name"], "url": f"/programy/{entry['id']}/"})

    page_template = (TEMPLATES_DIR / PROGRAM_PAGE_TEMPLATE).read_text(encoding="utf-8")
    page_template = page_template.replace("\r\n", "\n").replace("\r", "\n")

    generated: dict[str, str] = {
        "site.json": _json_text(site_data),
        "data/partners.json": _json_text(entries),
        "data/nav.json": _json_text(nav),
    }
    for entry in entries:
        page_text = _program_page(page_template, {
            "id": entry["id"],
            "name": entry["name"],
            "program": entry["program"],
            "category": entry["category"],
            "site": entry["site"],
            "status": entry["status"],
            "checked_at": entry["checked_at"],
            "disclosure": entry["disclosure"],
        })
        page_text = page_text.replace(
            "description: ", f"description: {entry['name']}: ", 1)
        generated[f"content/programy/{entry['id']}.md"] = page_text

    programs_list = "\n".join(
        f"- [{entry['name']}](/programy/{entry['id']}/)" for entry in entries)
    categories = ", ".join(dict.fromkeys(entry["category"] for entry in entries))
    names = ", ".join(entry["name"] for entry in entries)
    brief_answers = {
        "idea": f"SEO-сайт о {categories} с партнёрскими программами {names}",
        "users": f"люди, которые ищут информацию о {categories} и сравнивают программы",
        "scenarios": [
            "Выбрать программу в разделе «Программы» и прочитать условия с датой проверки",
            "Перейти по партнёрской ссылке и увидеть раскрытие рекламы",
            "Прочитать статью в разделе «Статьи» и вернуться к списку программ",
        ],
        "boundaries": ("без нишевых статей до подтверждения условий партнёрок; "
                       "без обещаний дохода"),
        "stack": STACK,
        "partner": partner_ids[0],
        "success": ("сборка sitegen, пять гейтов и unittest зелёные; активная ссылка — "
                    "только после кабинета и реквизитов маркировки"),
        "constraints": ("не выдумывать условия партнёрки; рекламные материалы маркировать; "
                        "персональные данные — по 152-ФЗ"),
        "deadline": "",
        "quality": "",
        "prohibitions": "",
    }
    generated["docs/BRIEF.md"] = brief_mod.render_brief(brief_answers)
    context = {"name": clean_name, "url": url, "email": email, "owner": operator,
               "description": description, "updated": updated,
               "programs_list": programs_list}
    template_paths = scaffold_mod.scaffold(
        project, clean_name, stack=STACK, dry_run=dry_run, context=context)
    if not dry_run:
        root = Path(project).expanduser()
        for relative, text in generated.items():
            _write_text(root / relative, text)
    return sorted(set(template_paths) | set(generated))
