# План 28. Фабрика реферальных SEO-проектов: каталог партнёрок, каркас `seo-affiliate`, партнёрские ссылки и гейты

> Дата: 26.12.2026. Основание: продуктовый запрос владельца — «добавить в плагин функцию,
> которая будет реализовывать готовые проекты для заработка на рефералах от различных
> партнерок». Состояние дерева на 26.12.2026: версия 0.68.1, `2348` тестов собирается
> (`pytest --collect-only`), `ruff check .` чистый; план 27 S7–S8 ещё открыт (выпуск 0.69.0).
> Смежные планы: 21 (бриф, каркас, «бриф → план» — берём его `scaffold.py`/`brief.py`/`cli.py`,
> не заменяя), 27 (качество и выпуск 0.69.0). Пересечение адресное: план не вводит второго
> генератора, линтера и роли, не трогает `step_pipeline/engine/` и `pipeline.json`.
> Зависимость: S8 (выпуск 0.70.0) выполняется только после закрытия 27-S8 (выпуск 0.69.0 и
> правка `docs/CONTEXT.md`/`CHANGELOG.md`/`README.md`); S1–S7 от 27-S8 не зависят, но в S7
> при совпадении файлов документации ждут его закрытия.

Конституция: docs/CONSTITUTION.md, 10 пунктов. План отвечает: п.1 (план файлом в git),
п.2 (закрытый шаг — дата, коммит, прогоны), п.3 (у каждого шага стоп-сигнал и риск),
п.4 (круги правок не отменяются), п.5 (страж детерминирован: гейты — команды, а не мнение
модели), п.6 (разведка до решения — `docs/research/28-prior-art.md`), п.7 (гейт — команда и
прогон; готовность проекта подтверждают пять машинных проверок), п.8 (новых ролей нет —
ролей остаётся девять), п.9 (рантайм — stdlib; внешние генераторы и PyPI-пакеты не
добавляются), п.10 (правки после утверждения — через ревью).

## Цель

В плагине появляется воспроизводимый путь «выбрал партнёрские программы → получил готовый
SEO-проект под реферальный заработок»: встроенный и пользовательский каталог партнёрских
программ с командой `hermes pipeline partners`; второй стек каркаса `seo-affiliate`,
который одной командой создаёт собираемый статический сайт на stdlib Python (реестр
партнёров, страницы программ, контент-кит на русском, юридические страницы под 152-ФЗ и
38-ФЗ, метаданные/JSON-LD/sitemap/robots/RSS, партнёрские директивы с
`rel="sponsored nofollow noopener"` и видимым блоком «Реклама», клик-цель под Метрику,
CI, тесты); проект проходит пять машинных гейтов (`seo_audit`, `check_links`,
`check_partner`, `check_content`, `check_legal`), несёт предзаполненный `docs/BRIEF.md`
для штатного «бриф → план» и документацию по контенту, SEO, праву и публикации; выпущена
версия 0.70.0 после 0.69.0.

## Контекст

Что уже есть и где болит (проверено 26.12.2026):

- Каркас один: `step_pipeline/scaffold.py:21-23` — `DEFAULT_STACK = "python-web"` и
  `STACKS = {DEFAULT_STACK: "python-web"}`, шаблон `step_pipeline/templates/scaffold/python-web/`
  (FastAPI + Jinja2 + pytest, 12 файлов). Плейсхолдер ровно один — `{{name}}`
  (`scaffold.py`), `_compile_written` компилирует все `.py` шаблона; сеть не используется.
  `hermes pipeline start --scaffold` вызывает `scaffold(project, name, dry_run=...)` без
  стека (ветка `cli.py::_cmd_start_scaffold`), поэтому выбрать стек из CLI нельзя.
- Бриф: `step_pipeline/brief.py:43` — `STACKS = ("python-web",)`, вопрос `stack` предлагает
  только его, валидация отклоняет любой другой стек (`brief.py:240-244`), номера/телефона
  партнёрской программы в вопросах и разделах нет.
- Партнёрских программ в плагине нет: поиск по `step_pipeline/` и `tests/` не находит ни
  `partners`, ни `affiliate`, ни `seo`-модуля/шаблона; каталога, гейтов SEO и разметки
  партнёрских ссылок нет. Есть только универсальный шаблон плана, бриф и каркас.
- Живой ориентир требований — `C:/Projects/mnerabotu` (SEO-сайт под партнёрские программы,
  Astro/Node, 8 планов): там уже есть `scripts/check_links.py`, `check_cpa.py`,
  `check_instruction.py`, `check_article.py`, `check_design.py`, `analytics_check.py`,
  `content_freshness.py`, реестр `data/partners.json` со статусами `active/no_data/none` и
  правилом «без кабинета — без партнёрской ссылки». Это чужой проект со своим стеком:
  копировать его код и Node-сборку в плагин нельзя — берём только требования к гейтам и
  формату данных.
- Ограничения: рантайм плагина — stdlib (CI без зависимостей), Python 3.11+;
  `tests/test_roles.py` держит девять ролей — новых ролей нет; `tests/test_size_budget.py`
  бюджеты размера распространяются только на четыре старых модуля, новые модули в него не
  добавляются, но `ruff check .` и общий порог покрытия 78 % действуют; шаблоны каркаса не
  должны содержать `__pycache__`/`.ruff_cache`/`.pytest_cache`/`*.pyc` (правило гигиены,
  план 27 S3/S8); генерация и тесты — без сети.
- Тесты-опора: `tests/test_scaffold.py` (каркас `python-web`), `tests/test_brief.py`
  (7 разделов), `tests/test_roles.py`, `tests/test_manifest_hygiene.py`,
  `tests/test_size_budget.py`; `.github/workflows/ci.yml` гоняет pytest+coverage, ruff, mypy и
  пороги ветвевого покрытия.

Чего нет: каталога партнёрских программ как данных и команды работы с ним; стека
`seo-affiliate` и генератора сайта; партнёрской разметки и проверок 38-ФЗ; SEO-сборки
(JSON-LD/sitemap/robots/RSS) и её гейтов; контент-кита, юридических шаблонов и гейтов
контента/права; поддержки `seo-affiliate` в брифе; документации и выпуска.

## Разведка

Артефакт: **`docs/research/28-prior-art.md`** (разведка 26.12.2026: чем собрать готовый
SEO-сайт под партнёрские ссылки без внешних зависимостей; кандидатов 10 — свой код
репозитория, локальный проект владельца, внешние генераторы Astro/Hugo/Nikola/MkDocs и
Lighthouse; звёзды/даты/лицензии — GitHub API на 26.12.2026). Гейт:
`python .pipeline/scout_report.py docs/research/28-prior-art.md` → PASS.

Решение: go — делаем своим кодом на stdlib: JSON-каталог партнёрок в плагине и
пользовательский каталог, второй стек `seo-affiliate` в существующих
`scaffold.py`/`brief.py`/`cli.py`, генератор статического сайта и пять гейтов — обычные
Python-скрипты. Внешние генераторы дают только идеи структуры и SEO-вывода; их код и
тексты не копируются, Node/Go/PyPI-пакеты в каркас не добавляются. Лицензии кандидатов:
свой код — MIT; mnerabotu не публикуется; Astro — NOASSERTION (не берём); Hugo —
Apache-2.0; Nikola и MkDocs Material — MIT; Lighthouse — Apache-2.0.

Правки по разведке: 0

## Допущения

1. Каталог партнёрок — данные, а не скрейпинг. Встроенный `step_pipeline/partners.json`
   содержит четыре стартовые карточки (Ozon, Яндекс Маркет, Aviasales, Островок) со статусом
   `no_data` и датой проверки 26.12.2026; наличие программы, условия, выплаты и допуск
   ссылок подтверждает владелец через `hermes pipeline partners add` или правку записи.
   Сеть при генерации и проверках не используется; выдуманных ставок и обещаний дохода нет.
2. Партнёрская ссылка попадает в проект только явно переданной владельцем
   (`--referral-link id=URL`). Без неё запись остаётся `no_data` с пустым `offer_url`, а в
   текстах нет партнёрских анкоров — такой проект собирается и проходит гейты зелёным.
   С переданной ссылкой проект намеренно красный в `check_partner.py`, пока не заполнены
   `ad_marking.advertiser` и (при `erid_required`) `ad_marking.erid`: маркировка рекламы по
   38-ФЗ не ослабляется ради «зелёного» теста, в отчёте гейт называет точное поле.
3. «Готовый проект» = собираемый `dist/`, зелёные пять гейтов, свои unittest-тесты и
   предзаполненный `docs/BRIEF.md` для штатного «бриф → план». Получение кабинета и
   реферальной ссылки, erid/ОРД у рекламодателя, домен/хостинг, регистрация в
   Яндекс.Вебмастере и Google Search Console, нишевые статьи и наполнение — действия
   владельца и следующих планов проекта, а не этой функции.
4. Стек `seo-affiliate` — статический сайт на stdlib Python 3.11+ без сети и внешних
   пакетов: свой markdown-рендер, HTML-шаблоны, `sitegen`; Node/Astro/Hugo/Jinja2 не
   используются. Ни JSON-LD, ни sitemap/RSS не требуют внешних библиотек.
5. В одном проекте можно выбрать несколько партнёрских программ (из разных партнёрок):
   каждая получает свою запись в `data/partners.json` и страницу `/programy/<id>/`, а
   страницы с её активной ссылкой — свой блок раскрытия. Статус `none` в каталоге выбрать
   нельзя (ошибка генератора).
6. Юридические тексты — шаблоны, а не юридическая консультация: реквизиты оператора и
   e-mail приходят из `--owner`/`--email` и `site.json.legal`; гейт проверяет только
   наличие реквизитов и маркеров (152-ФЗ/38-ФЗ), достаточность проверяет юрист владельца.
7. Новый проект не генерирует готовый план конвейера и не запускает `hermes pipeline setup`
   сам: он кладёт корректный `docs/BRIEF.md`, а `setup` и `start --plan` — отдельные
   штатные команды владельца (иначе `start --plan`/карточки профилей зависели бы от
   глобальной регистрации проекта и его board).

## Шаги

### S1. Каталог партнёрских программ и команда `partners` (1.5 дн) `pipeline`

- Цель: в плагине есть проверяемый данными каталог партнёрских программ (встроенный и
  пользовательский), команда `hermes pipeline partners` умеет `list`, `show`, `check`,
  `add`, `remove`, и сеть для этого не нужна.
- Файл: `step_pipeline/partners.py` (новый), `step_pipeline/partners.json` (новый,
  встроенный каталог), `step_pipeline/cli.py`, `tests/test_partners.py` (новый),
  `tests/fixtures/partners/valid.json`, `tests/fixtures/partners/invalid.json` (новые)
- Что сделать:
  - схема записи: `id` (`^[a-z][a-z0-9-]{1,40}$`), `name`, `program`, `category`, `site`
    (URL http/https), `model` (`cpa|referral|revshare|other`), `region`, `status`
    (`active|none|no_data`), `checked_at` (`YYYY-MM-DD`), `disclosure` (непустой текст
    раскрытия), `ad_marking` (`erid_required` bool, `ord` bool); опциональные `signup_url`,
    `terms_url`, `payout_note`, `cookie_days` (int или null); `source` проставляет загрузчик
    (`builtin|user`);
  - `load_catalog()`: встроенный `partners.json` + пользовательский файл (`PIPELINE_PARTNERS_FILE`
    или `<install_home>/partners.json`, отсутствие файла — пустой каталог); пользовательская
    запись с тем же `id` перекрывает встроенную; ошибки схемы — `CatalogError` с именем поля
    и `id`, а не трейсбек;
  - встроенный каталог: четыре стартовые карточки (Ozon, Яндекс Маркет, Aviasales, Островок)
    со статусом `no_data`, `checked_at: 2026-12-26`, нейтральным `disclosure`,
    `ad_marking.erid_required=true`, пустыми `payout_note`/`cookie_days` и без партнёрских
    ссылок;
  - CLI `partners`: `list` (таблица id/name/program/category/model/status/checked_at),
    `show <id>`, `check [ФАЙЛ]` (код 1 при находках), `add <JSON-файл>` (проверить и записать
    в пользовательский каталог, напечатать `добавлено: <id>`), `remove <id>` (только
    пользовательскую запись; встроенную удалить нельзя), `--json` для `list`/`show`;
    неизвестный id и битый файл — код 1 с человеческой ошибкой, неизвестная подкоманда — 2.
- Тесты/гейты: `python -m pytest tests/test_partners.py -q` → 0 failed; покрыть: встроенный
  каталог грузится, записей ≥4, каждая проходит `validate_entry`, статусы только из словаря;
  невалидные поле, URL, дата, статус, id, disclosure — `CatalogError` с именем поля;
  пользовательский каталог перекрывает запись и не меняет встроенный; `PIPELINE_PARTNERS_FILE`
  уводит запись в temp; `add` + `show` + `remove` roundtrip; `remove` встроенной — отказ;
  `check` битого файла — код 1; `list --json` — валидный JSON; monkeypatch сетевых вызовов
  не срабатывает (сеть не используется).
- Прогон: `python -m pytest tests/test_partners.py -q` → exit 0
- Готово = `python -m step_pipeline.cli partners check` → exit 0 и `python -m step_pipeline.cli partners list` печатает ≥4 строки; на временном `PIPELINE_PARTNERS_FILE` команда `add` добавляет запись, `show` её видит, `remove` убирает; встроенный `step_pipeline/partners.json` после команд не изменён.
- Риск: normal
- Стоп, если для проверки программы нужна сеть (доступность сайта/условий): проверка остаётся только по дате `checked_at` и схеме, сеть не используется.

### S2. Каркас `seo-affiliate`: генератор, сайт на stdlib и сборка (2 дн) `pipeline`

- Цель: `hermes pipeline start --scaffold <пустой каталог> --stack seo-affiliate --partner <id> --url <сайт> --email <адрес>` создаёт собираемый статический SEO-проект под выбранные партнёрки; сборка и тесты проекта зелёные без сети и внешних пакетов.
- Файл: `step_pipeline/scaffold.py`, `step_pipeline/affiliate.py` (новый), `step_pipeline/cli.py`, `step_pipeline/templates/scaffold/seo-affiliate/` (новый: `sitegen/__init__.py`, `sitegen/__main__.py`, `sitegen/build.py`, `sitegen/markdown.py`, `sitegen/templates/…`, `static/`, `content/`, `data/`, `.github/workflows/ci.yml`, `.gitignore`, `pyproject.toml`, `tests/test_site.py`), `step_pipeline/templates/affiliate/program-page.md` (новый), `tests/test_scaffold_affiliate.py` (новый)
- Что сделать:
  - `scaffold.STACKS` += `"seo-affiliate": "seo-affiliate"`; `scaffold(..., context=None)` подставляет `{{name}}` и ключи контекста, отказывает, если в записанных файлах осталось `{{`; поведение и файлы `python-web` не меняются;
  - CLI `start --scaffold`: новые ключи `--stack` (умолчание `python-web`), `--partner ID[,ID]` (повторяемый или через запятую), `--url`, `--email`, `--owner`, `--referral-link ID=URL` (повторяемый). Для `seo-affiliate` обязательны ≥1 `--partner`, `--url` (http/https, без завершающего `/`), `--email` (простая проверка адреса); для `python-web` новые ключи — ошибка использования (код 2). `--dry-run` печатает файлы и не пишет; непустой каталог — отказ как раньше;
  - `affiliate.generate(...)`: выбирает записи из каталога S1 (неизвестный id или статус `none` — ошибка), пишет `site.json` (`name`, `url`, `description`, `lang: "ru"`, `legal: {operator, email}`, `analytics: {metrika_id: ""}`, `partners: [id, …]`), `data/partners.json` (по записи на выбранную программу: `status: "active"` и `offer_url` только при переданном `--referral-link`, иначе `no_data` и пустой `offer_url`; `ad_marking.advertiser=""`, `erid=""` до заполнения владельцем), `content/programy/<id>.md` по шаблону `templates/affiliate/program-page.md` (без выдуманных условий, с датой `checked_at` и фразой «условия проверяйте на сайте программы»), стартовую `content/index.md`, `data/nav.json`;
  - `sitegen`: stdlib-сборщик: front matter (`title`, `description`, `updated`, `noindex`), маршруты `content/index.md → /`, `content/<slug>.md → /<slug>/`, `content/programy/<id>.md → /programy/<id>/`, `content/stati/<slug>.md → /stati/<slug>/`; вложенный markdown-рендер (h2–h4, абзацы, списки, ссылки, картинки, жирный, `код`; у заголовков `id` для анкоров; h1 даёт шаблон страницы); шаблоны base/page/article/program/404; авто-страницы `/programy/` и `/stati/`; `python -m sitegen --out DIR` (по умолчанию `dist`, чистая пересборка каталога вывода, `--help`, ошибка сборки — код 1 с путём файла);
  - сгенерированный `tests/test_site.py` (stdlib `unittest`): собирает сайт во временный каталог, проверяет `index.html`, страницу каждой выбранной программы, `404.html`, отсутствие `{{` в выводе, наличие title и одного `h1`; тест без сети;
  - `ci.yml` шаблона: checkout, setup-python 3.12, `python -m unittest discover -s tests -v`, `python -m sitegen --out dist`, без установки зависимостей.
- Тесты/гейты: `python -m pytest tests/test_scaffold_affiliate.py -q` → 0 failed; покрыть: один и два партнёра из разных партнёрок (две записи в `data/partners.json`, две страницы `content/programy/<id>.md`); в файлах нет `{{`; все `.py` компилируются; неизвестный `--partner` и отсутствие `--partner` — код 1 без трейсбека; непустой каталог — отказ; `--dry-run` не создаёт каталог; `python-web` по-прежнему генерируется и его тесты проходят; во временном проекте `python -m sitegen --out <tmp>/dist` → exit 0 и `python -m unittest discover -s tests` → exit 0; `--referral-link ozon=https://…` даёт `active` и `offer_url`, без него — `no_data` и пустой `offer_url`.
- Прогон: `python -m pytest tests/test_scaffold_affiliate.py -q` → exit 0
- Готово = во временном пустом каталоге `python -m step_pipeline.cli start --scaffold <tmp> --stack seo-affiliate --partner ozon,aviasales --url https://example.ru --email owner@example.ru --name "Гид"` завершается кодом 0; в проекте `python -m sitegen --out dist` → exit 0 и `python -m unittest discover -s tests` → exit 0; `dist/index.html` и страницы обеих программ на месте; без `--partner`/`--url`/`--email` для seo-affiliate — код 1 и сообщение, какого ключа не хватает.
- Риск: normal
- Стоп, если сборка сайта требует внешнего пакета (markdown, Jinja2 и т.п.): рендер остаётся своим минимальным на stdlib, требования к шаблону снижаются до поддерживаемого синтаксиса, зависимость не тянется.

### S3. Партнёрские ссылки, блок «Реклама» и гейт `check_partner.py` (1.5 дн) `pipeline`

- Цель: активная партнёрская ссылка появляется в HTML только директивой `partner:<id>`, с `rel="sponsored nofollow noopener"`, `target="_blank"`, `data-partner` и видимым блоком «Реклама» с рекламодателем/erid; без ссылки — текст без анкора; гейт ловит нарушения до публикации.
- Файл: `step_pipeline/templates/scaffold/seo-affiliate/sitegen/partner_links.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/sitegen/build.py`, `step_pipeline/templates/scaffold/seo-affiliate/sitegen/templates/…`, `step_pipeline/templates/scaffold/seo-affiliate/static/app.js`, `step_pipeline/templates/scaffold/seo-affiliate/scripts/check_partner.py` (новый), `tests/test_affiliate_partner_gate.py` (новый)
- Что сделать:
  - синтаксис markdown `[текст](partner:<id>)`: для `status == "active"` с непустым `offer_url` рендерить `<a href="{offer_url}" rel="sponsored nofollow noopener" target="_blank" data-partner="{id}">{текст}</a>`; для `no_data`/`none` или пустого `offer_url` — `<span class="partner-text" data-partner="{id}" data-partner-status="{status}">{текст}</span>` без `href`; неизвестный `id` — ошибка сборки (код 1); `partner:` в готовом HTML не остаётся;
  - для каждого активного партнёра, использованного на странице, в начало контента добавлять `<aside class="disclosure" data-disclosure="{id}">Реклама. Рекламодатель: {advertiser}. erid: {erid}. {disclosure}</aside>` (фраза про erid — только если `ad_marking.erid_required`; при `erid_required: false` и пустом erid её нет); несколько активных партнёров на странице — по блоку на каждого;
  - `static/app.js`: слушатель клика по `a[data-partner]`; при наличии `window.ym` и `window.METRIKA_ID` отправляет `reachGoal('partner_click', {partner: id})`, без Метрики не падает;
  - `scripts/check_partner.py` (stdlib, запускается из корня проекта после сборки): схема `data/partners.json` (`id`, `name`, `program`, `category`, `site`, `status`, `offer_url`, `disclosure`, `checked_at`, `ad_marking{erid_required, advertiser, erid, ord}`, `terms_url`), уникальность id; для `active`: `offer_url` http/https, непустые `disclosure` и `ad_marking.advertiser`, при `erid_required=true` — непустой `ad_marking.erid`; для неактивного `offer_url` обязан быть пустым; проверка `dist/**/*.html`: у каждого `<a data-partner>` `rel` содержит `sponsored`, `nofollow`, `noopener`, есть `target="_blank"`, `href` равен `offer_url` активной записи, текст непустой; на странице есть `aside[data-disclosure="{id}"]` с рекламодателем, erid (если нужен) и текстом раскрытия; в `content/**/*.md` нет прямой ссылки, равной `offer_url` любого партнёра (только директива); в `dist` нет подстроки `partner:`; при отсутствии активных партнёров — код 0 и строка «активных партнёрских ссылок нет»; ошибки — по строке `файл: правило: сообщение`, код 1.
- Тесты/гейты: `python -m pytest tests/test_affiliate_partner_gate.py -q` → 0 failed; покрыть: свежий проект без ссылок — `check_partner.py` exit 0; проект с `--referral-link` и заполненными `advertiser`/`erid` (правка `data/partners.json` в тесте) — HTML содержит `rel="sponsored nofollow noopener"`, `data-partner`, `target="_blank"`, блок «Реклама» с рекламодателем/erid, скрипт exit 0; мутации, каждая exit 1 со своим текстом: активная запись без `erid`, без `advertiser`, без `disclosure`; неактивная запись с `offer_url`; `partner:<неизвестный>`; прямая ссылка `offer_url` в markdown; в HTML нет `rel`/нет `target`/нет блока раскрытия; `partner:` в dist; две активные программы на одной странице — два блока и обе ссылки; неактивная директива — `<span>` без `href`.
- Прогон: `python -m pytest tests/test_affiliate_partner_gate.py -q` → exit 0
- Готово = на временном проекте с партнёркой ozon (без ссылки) `python scripts/check_partner.py` → exit 0; после `--referral-link ozon=https://…` и заполнения `advertiser`/`erid` в `data/partners.json` повторная сборка и `check_partner.py` → exit 0, в `dist` есть `sponsored nofollow noopener` и «Реклама»; без заполнения `erid` гейт → exit 1 с сообщением про erid.
- Риск: normal
- Стоп, если формулировка 38-ФЗ в шаблоне не сводится к проверяемым маркерам (у партнёрок разные варианты): маркеры выводятся из полей записи (`advertiser`, `erid`, `disclosure`), шаблон не объявляется юридически окончательным, а `docs/LEGAL.md` прямо говорит, что это шаблон и не консультация.

### S4. SEO-вывод и машинные гейты `seo_audit.py`/`check_links.py` (2 дн) `pipeline`

- Цель: каждая страница собирается с уникальными `title`/`description`, canonical, Open Graph, JSON-LD, sitemap/robots/RSS, а гейты ловят нарушение, битые ссылки и сирот до публикации.
- Файл: `step_pipeline/templates/scaffold/seo-affiliate/sitegen/seo.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/sitegen/build.py`, `step_pipeline/templates/scaffold/seo-affiliate/sitegen/templates/base.html` и партиалы, `step_pipeline/templates/scaffold/seo-affiliate/scripts/seo_audit.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/scripts/check_links.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/tests/test_seo.py` (новый), `tests/test_affiliate_seo_gates.py` (новый), `step_pipeline/affiliate.py`, `tests/test_scaffold_affiliate.py`
- Что сделать:
  - `sitegen/seo.py` и шаблоны: `<html lang="ru">`, charset, viewport, `<title>` из front matter (10–70 символов, уникален), `<meta name="description">` 50–200 символов, `<link rel="canonical" href="{site.url}{path}">`, robots meta (`noindex` по флагу), Open Graph (`og:title`, `og:description`, `og:url`, `og:type`, `og:site_name`, `og:locale=ru_RU`), Twitter `summary`; JSON-LD `@graph` schema.org: на всех страницах `WebSite`, на не-главной `BreadcrumbList`; главная — `Organization`; `/stati/<slug>/` и `/programy/<id>/` — `Article` (`headline`, `description`, `dateModified`, `datePublished`, `mainEntityOfPage`); страницы с `## Частые вопросы` — `FAQPage` с вопросами/ответами из раздела; `/programy/` и `/stati/` — `CollectionPage` + `ItemList`; `sitemap.xml` (все индексируемые canonical URL с `lastmod` из `updated`, без `noindex` и без 404), `robots.txt` (`User-agent: *`, `Allow: /`, `Sitemap: {site.url}/sitemap.xml`), `feed.xml` (RSS 2.0 по `/stati/`, сортировка по `updated` убыв., `guid` — canonical), `404.html` (`noindex`, вне sitemap), копирование `static/` в `dist/static/`; внешние шрифты/CDN не подключаются; Метрика — только при непустом `site.json.analytics.metrika_id`;
  - `scripts/seo_audit.py`: по `dist` и исходникам проверяет: title/description (длина, уникальность, непустые), canonical равен `site.url + path`, ровно один `<h1>`, `lang`, OG-теги, JSON-LD парсится и содержит обязательные `@type` по классу страницы, FAQPage согласован с видимыми вопросами (≥2 вопроса, каждый виден в тексте), у `<img>` есть непустые `alt`, `width`, `height`, sitemap/robots/feed/404 на месте и согласованы с набором страниц, нет ссылок на внешние CSS/шрифты, `404`/`noindex` не в sitemap; код 1 и строки `файл: правило: сообщение` при находке, код 0 и итоговая строка со счётчиками;
  - `scripts/check_links.py`: все внутренние `href`/`src` из `dist/**/*.html` разрешаются в файл (каталог → `index.html`), анкоры `#id` существуют в цели, пустой `href` — ошибка; внешние схемы только `http:`, `https:`, `mailto:`, `tel:`; обход достижимости от `index.html` помечает каждую страницу (кроме `404.html`) достижимой, сирота — ошибка; код 0/1 и итог (страниц, ссылок, сирот);
  - сгенерированный `step_pipeline/templates/scaffold/seo-affiliate/tests/test_seo.py`: собирает проект, проверяет `sitemap.xml`, `robots.txt`, `feed.xml`, `404.html`, JSON-LD парсится как JSON, canonical начинается с `site.url`;
  - правка генератора S2 и его теста: `step_pipeline/affiliate.py::generate` — `title` главной `{clean_name} — обзоры партнёрских программ` и префикс `{entry["name"]}: ` в `description` страницы программы (описания разных программ перестают дублироваться; `title` и `updated` не меняются); `tests/test_scaffold_affiliate.py` — ожидание счёта файлов (23 → 27) и строка замены заголовка в `::test_sitegen_errors`.
- Тесты/гейты: `python -m pytest tests/test_affiliate_seo_gates.py -q` → 0 failed; позитив: свежий проект с двумя партнёрами — `seo_audit.py` exit 0, `check_links.py` exit 0, сгенерированный `step_pipeline/templates/scaffold/seo-affiliate/tests/test_seo.py` зелёный; мутации с exit 1: дубль title, description вне 50–200, нет canonical, два `h1`, битая внутренняя ссылка, битый анкор, сирота, страница без записи в sitemap, noindex-страница в sitemap, нет `FAQPage` при разделе «Частые вопросы», неверный `@type` статьи, `img` без `alt`/`width`, нет `Sitemap:` в robots, статья пропала из `feed.xml`, внешний `<link rel="stylesheet" href="https://…">`.
- Прогон: `python -m pytest tests/test_affiliate_seo_gates.py -q` → exit 0
- Готово = на временном свежем проекте после `python -m sitegen --out dist`: `python scripts/seo_audit.py` → exit 0 и `python scripts/check_links.py` → exit 0; после правки `content/index.md` (дубль title и битая внутренняя ссылка) оба гейта → exit 1 с путём файла.
- Риск: normal
- Стоп, если проверка JSON-LD/FAQ требует тяжёлого HTML-парсера: разбор остаётся на stdlib `html.parser`/`re` + `json`, внешние пакеты не добавляются, объём требований `seo_audit.py` ограничивается проверяемым без мнения.

### S5. Контент-кит, юридические страницы и гейты `check_content.py`/`check_legal.py` (2 дн) `pipeline`

- Цель: свежий проект содержит осмысленные стартовые страницы на русском и юридические шаблоны под 152-ФЗ и 38-ФЗ, а гейты не дают оставить пустые/недописанные тексты и незаполненные реквизиты.
- Файл: `step_pipeline/templates/scaffold/seo-affiliate/content/` (`index.md`, `o-proekte.md`, `kak-my-proveryaem.md`, `kontakty.md`, `politika-konfidencialnosti.md`, `soglasie-na-obrabotku.md`, `reklama-i-partnerskie-ssylki.md`, `stati/kak-vybrat-partnerskuyu-programmu.md` — новые/обновление), `step_pipeline/templates/scaffold/seo-affiliate/scripts/check_content.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/scripts/check_legal.py` (новый), `step_pipeline/templates/scaffold/seo-affiliate/docs/CONTENT-OPS.md`, `step_pipeline/templates/scaffold/seo-affiliate/docs/SEO.md`, `step_pipeline/templates/scaffold/seo-affiliate/docs/LEGAL.md`, `step_pipeline/templates/scaffold/seo-affiliate/docs/DEPLOY.md` (новые), `step_pipeline/templates/scaffold/seo-affiliate/.github/workflows/ci.yml`, `step_pipeline/affiliate.py`, `step_pipeline/templates/affiliate/program-page.md`, `step_pipeline/templates/scaffold/seo-affiliate/tests/test_content.py` (новый), `tests/test_scaffold_affiliate.py`, `tests/test_affiliate_content_gates.py` (новый), `tests/test_affiliate_seo_gates.py`
- Что сделать:
  - контент-кит на русском без заглушек: главная (что за сайт и как читать материалы), «О проекте», «Как мы проверяем» (E-E-A-T: кто пишет, откуда данные, дата проверки, чего не обещаем), «Контакты» (оператор и e-mail из `site.json.legal`), «Политика конфиденциальности» (оператор, какие данные, цели, основания, cookie, сроки, права, отзыв согласия, контакты), «Согласие на обработку персональных данных» (цели, отзыв, дата), «Реклама и партнёрские ссылки» (раскрытие, «реклама», рекламодатель, erid/ОРД, порядок обновления), seed-статья ≥300 слов с `## Частые вопросы` и ≥2 вопросами/ответами; в шаблоне программы — разделы «Что это за программа», «Как мы проверяем», «Частые вопросы», дисклеймер «условия проверяйте на сайте программы» и дата `checked_at`; в текстах нет `TODO`/`{{`/lorem, реквизиты оператора и e-mail подставляются в markdown при генерации;
  - `check_content.py`: маршруты обязательных страниц; у каждой страницы front matter (`title`, `description`, `updated` в формате `YYYY-MM-DD`); объём текста (главная/страницы ≥100 слов, статьи ≥300 слов), у статей ≥2 `<h2>` и раздел «Частые вопросы» с ≥2 вопросами и непустыми ответами; у каждой программы из `data/partners.json` есть страница `/programy/<id>/`; в `dist` и `content` нет `{{`, `TODO`, `TBD`, `lorem ipsum`; вывод `check_content: ok — N страниц, M статей`; код 1 со строкой `файл: правило: сообщение`;
  - `check_legal.py`: `site.json.legal.operator` непустой, `legal.email` похож на e-mail, `site.json.url` — https; страницы `/politika-konfidencialnosti/`, `/soglasie-na-obrabotku/`, `/reklama-i-partnerskie-ssylki/`, `/kontakty/` есть в `dist`; в политике встречаются маркеры («персональн», «cookie», «цел», «согласи», «прав», «оператор», «отзыв»), в согласии — («согласи», «цел», «отзыв»), в раскрытии — («реклама», «партнёрск», «рекламодател»), при активной партнёрке с `erid_required=true` — маркер «erid»; в `dist/kontakty/` и в политике присутствуют operator и email из `site.json.legal`; код 1 при нарушении с перечнем правил;
  - `docs/*.md` проекта: CONTENT-OPS (правила публикации, каденс, чек-лист статьи, обновление `updated`, кто отвечает), SEO (правила title/description, URL, JSON-LD, sitemap/RSS, внутренние ссылки, Вебмастер/GSC — человеческий шаг), LEGAL (список реквизитов, 152-ФЗ/38-ФЗ, erid/ОРД/рекламодатель, что проверяют гейты и что остаётся человеку, «не юридическая консультация»), DEPLOY (сборка `dist`, статический хостинг, домен/HTTPS, `site.json.url` = canonical, id Метрики, что залить в Вебмастер/GSC);
  - CI шаблона: после сборки пять гейтов (`python scripts/seo_audit.py`, `python scripts/check_links.py`, `python scripts/check_partner.py`, `python scripts/check_content.py`, `python scripts/check_legal.py`); `.gitignore` проекта содержит `dist/`, `__pycache__/`, `.venv/`.
- Тесты/гейты: `python -m pytest tests/test_affiliate_content_gates.py -q` → 0 failed; позитив: свежий проект — `check_content.py` exit 0, `check_legal.py` exit 0, `python -m unittest discover -s tests` в сгенерированном проекте → exit 0; мутации (каждая exit 1 со своим текстом): статья <300 слов, нет FAQ, один вопрос в FAQ, `TODO` в тексте, нет обязательной страницы, нет `updated`, пустой `legal.operator`, битый `legal.email`, из политики убран маркер «cookie», из раскрытия убрано «реклама», активная партнёрка с `erid_required` и без слова «erid» в раскрытии; два партнёра — две страницы программ.
- Прогон: `python -m pytest tests/test_affiliate_content_gates.py -q` → exit 0
- Готово = во временном сгенерированном проекте после сборки все пять гейтов (`seo_audit.py`, `check_links.py`, `check_partner.py`, `check_content.py`, `check_legal.py`) → exit 0; после удаления файла политики или замены `legal.email` на `bad` — `check_legal.py` → exit 1 с сообщением, что именно не так; `python -m unittest discover -s tests` → exit 0.
- Риск: normal
- Стоп, если тексты-шаблоны начинают претендовать на юридическую полноту (нужны ИНН/адрес/реестр ОРД): в шаблоне остаются нейтральные формулировки и поля для владельца, `docs/LEGAL.md` прямо требует проверить текст у юриста до публикации; гейт проверяет только реквизиты/маркеры, а не достаточность.

### S6. Бриф под `seo-affiliate`, предзаполненный `docs/BRIEF.md` и связка с планом (1 дн) `pipeline`

- Цель: сгенерированный проект несёт готовый бриф для штатного «бриф → план», а бриф плагина умеет выбрать `seo-affiliate` и партнёрскую программу, не ломая семь разделов.
- Файл: `step_pipeline/brief.py`, `step_pipeline/affiliate.py`, `step_pipeline/cli.py`, `step_pipeline/templates/BRIEF.md`, `tests/test_brief.py`, `tests/test_scaffold_affiliate.py`, `tests/test_affiliate_brief.py` (новый)
- Что сделать:
  - `brief.STACKS = ("python-web", "seo-affiliate")`; вопрос «Стек» получает оба варианта, текст вопроса без «только для python-web»; новый необязательный вопрос `partner` в разделе «Стек» (варианты — id из каталога, умолчание пустое): при `stack == "seo-affiliate"` партнёр обязателен и обязан существовать в каталоге (ошибка с именем поля `partner`), при `python-web` строка не печатается; `render_brief` в разделе «Стек» печатает `Стек: …` и для `seo-affiliate` строку `Партнёрская программа: <id> — <name>`; `validate_text` это понимает; интервью предлагает выбор; `templates/BRIEF.md` — пример с обоими стеками;
  - `affiliate.generate` пишет `docs/BRIEF.md` на 7 разделов через `brief.render_brief`: замысел («SEO-сайт о <category> с партнёрскими программами <name…>»), пользователи («люди, которые ищут информацию о <category> и сравнивают программы»), три сценария, границы («без нишевых статей до подтверждения условий партнёрок; без обещаний дохода»), стек `seo-affiliate`, строка партнёрской программы, критерии успеха («сборка sitegen, пять гейтов и unittest зелёные; активная ссылка — только после кабинета и реквизитов маркировки»), ограничения («не выдумывать условия партнёрки; рекламные материалы маркировать; персональные данные — по 152-ФЗ»); сгенерированный `docs/BRIEF.md` проходит `brief.validate_text`;
  - CLI help `start --scaffold` печатает подсказку по стеку; `hermes pipeline start --project <сгенерированный>` видит существующий бриф (без `--force` отказ), `--plan` работает после `setup` — на уровне шага проверяется только корректность `docs/BRIEF.md`, без вызова движка.
- Тесты/гейты: `python -m pytest tests/test_brief.py tests/test_affiliate_brief.py tests/test_scaffold_affiliate.py -q` → 0 failed; покрыть: бриф с `seo-affiliate` и валидным `partner` рендерит обе строки и проходит `validate_text`; неизвестный `partner` и отсутствие `partner` при `seo-affiliate` — ошибка с полем; `python-web` — прежний вывод без партнёрской строки; в сгенерированном проекте `docs/BRIEF.md` существует, валиден, содержит `Стек: seo-affiliate` и `Партнёрская программа: <id>`; `parse_brief` возвращает 7 разделов; `step_pipeline/templates/BRIEF.md` упоминает `seo-affiliate`.
- Прогон: `python -m pytest tests/test_brief.py -q` → exit 0
- Готово = на временном проекте с `--stack seo-affiliate --partner ozon` файл `docs/BRIEF.md` есть, проходит `validate_text` и содержит обе строки; `hermes pipeline start --project <tmp>` без `--force` отказывает с сообщением про существующий бриф; бриф с партнёркой ozon валидируется и рендерится.
- Риск: normal
- Стоп, если вопрос `partner` ломает контракт «ровно семь разделов»: он остаётся строкой внутри раздела «Стек», число разделов не меняется, тесты на семь разделов остаются зелёными.

### S7. Документация плагина, демо-приёмка и гигиена (1 дн) `pipeline`

- Цель: владелец по README проходит путь «партнёрка → готовый проект → зелёные гейты» без чтения кода, а репозиторий отвечает требованиям гигиены и документации.
- Файл: `README.md`, `docs/CONTEXT.md`, `docs/ARCHITECTURE.md`, `CHANGELOG.md`, `tests/test_affiliate_e2e.py` (новый), `tests/test_manifest_hygiene.py`
- Что сделать:
  - README: раздел «Проекты под реферальные партнёрские программы» с командами `hermes pipeline partners list`, `hermes pipeline partners add`, `hermes pipeline start --scaffold ... --stack seo-affiliate --partner ... --url ... --email ...`, сборкой `python -m sitegen --out dist` и пятью гейтами; ограничения (плагин не получает кабинеты/выплаты, ссылки — только владельца, юридические тексты — шаблон, публикация вручную по `docs/DEPLOY.md`);
  - `docs/CONTEXT.md` §6/§7/§9: что появилось (каталог, `seo-affiliate`, гейты, бриф), грабли (сеть не используется; `no_data` по умолчанию; активная ссылка без advertiser/erid красная; проект без ссылок зелёный); `docs/ARCHITECTURE.md`: новые модули `partners.py`, `affiliate.py`, каталоги шаблонов в дереве пакета/§2.1; `CHANGELOG.md` — раздел 0.70.0 (если 0.69.0 ещё не выпущен — пометка «после 0.69.0»);
  - `tests/test_affiliate_e2e.py` (без сети, stdlib, обычный): `partners list` → ≥4 записи; `start --scaffold --stack seo-affiliate --partner ozon,aviasales --url https://example.ru --email owner@example.ru --name "Демо"`; `python -m sitegen --out dist`; пять гейтов exit 0; `python -m unittest discover -s tests` exit 0; `docs/BRIEF.md` валиден; `start --scaffold ... --dry-run` не пишет файлы;
  - гигиена: расширить `tests/test_manifest_hygiene.py` проверкой, что в `step_pipeline/templates/scaffold/seo-affiliate` и `step_pipeline/templates/affiliate` нет `__pycache__`, `.ruff_cache`, `.pytest_cache`, `*.pyc`; статическая проверка шаблонов на случайные `{{` (кроме разрешённых `{{name}}` и контекстных плейсхолдеров, перечисленных в `affiliate.py`/шаблоне).
- Тесты/гейты: `python -m pytest tests/test_affiliate_e2e.py tests/test_manifest_hygiene.py -q` → 0 failed; `ruff check .` → clean; `python -m pytest tests/test_brief.py tests/test_scaffold.py tests/test_scaffold_affiliate.py tests/test_partners.py tests/test_affiliate_partner_gate.py tests/test_affiliate_seo_gates.py tests/test_affiliate_content_gates.py tests/test_affiliate_brief.py -q` → 0 failed.
- Прогон: `python -m pytest tests/test_affiliate_e2e.py -q` → exit 0
- Готово = e2e-тест зелёный; README содержит команды и ограничения; `docs/CONTEXT.md`/`docs/ARCHITECTURE.md`/`CHANGELOG.md` обновлены и упоминают новые модули; гигиена-тест зелёный; `ruff check .` → exit 0.
- Риск: normal
- Стоп, если полный прогон тестов не укладывается в бюджет времени шага: в гейты шага идёт подмножество затронутых тестов и `ruff`, полный прогон — в S8; в отчёте указать, что прогнано.

### S8. Выпуск 0.70.0, раскатка и полный прогон (0.5 дн) `pipeline`

- Цель: функция доступна из установленного плагина, версия 0.70.0 выпущена, полный тестовый прогон зелёный.
- Файл: `step_pipeline/plugin.yaml`, `CHANGELOG.md`, `docs/CONTEXT.md`, `docs/ARCHITECTURE.md`, `README.md`
- Что сделать:
  - после закрытия 27-S8 (выпуск 0.69.0): версия 0.70.0 в `step_pipeline/plugin.yaml` и секция 0.70.0 в `CHANGELOG.md` (каталог партнёрок, `seo-affiliate`, пять гейтов, бриф/`docs/BRIEF.md`, демо); `docs/CONTEXT.md`/`docs/ARCHITECTURE.md` — фактические числа (модули, тесты, версия); `README.md` — финальные команды;
  - `python -m pytest` полный (фоном, ~50–65 мин на этом хосте), `ruff check .`, `hermes plugins validate step_pipeline`;
  - коммит, тег `v0.70.0`, `git push origin v0.70.0`, `gh release create v0.70.0`; синхронизировать установленную копию плагина и проверить, что из неё `hermes pipeline partners list` показывает ≥4 записей, а `hermes pipeline start --scaffold ... --stack seo-affiliate --dry-run` печатает файлы нового стека;
  - движок `step_pipeline/engine/` план не менял — `setup --upgrade` проектов реестра не требуется; если `doctor` показывает дрейф версии — раскатать как обычно и записать в отчёт.
- Тесты/гейты: `python -m pytest` → 0 failed (полный прогон); `ruff check .` → clean; `hermes plugins validate step_pipeline` → passed; `hermes pipeline partners check` → exit 0.
- Прогон: `ruff check .` → exit 0
- Прогон: `hermes pipeline partners check` → exit 0
- Готово = версия 0.70.0 в `plugin.yaml` и `CHANGELOG.md`, тег `v0.70.0` и GitHub Release опубликованы, полный pytest зелёный, установленная копия показывает новые команды, `docs/*` актуальны, план 27-S8 не нарушен (выпуск 0.69.0 уже был).
- Риск: normal
- Стоп, если план 27 S8 (0.69.0) ещё не закрыт: выпуск 0.70.0 откладывается, шаг ждёт; если полный pytest красный или validate не проходит — выпуск не делается, причина в отчёт, правится отдельной карточкой правок.

## Что НЕ входит в план

- Автоматическое получение партнёрских ссылок, регистрация в кабинетах, скрейпинг условий программ и проверка выплат сетью: каталог — данные, ссылку и реквизиты даёт владелец.
- Автоматический деплой на хостинг, покупка домена, настройка DNS/HTTPS, регистрация в Яндекс.Вебмастере и Google Search Console: в проекте только `docs/DEPLOY.md` и CI-сборка; действия — человек.
- Написание нишевых статей под конкретную семантику и внешние SEO-инструменты (API Метрики/Вебмастера, парсеры выдачи, анализ конкурентов): проект получает стартовый контент и правила; контент-план — штатный «бриф → план» после `hermes pipeline setup`/`pipeline start --plan`, не этот план.
- Генерация готового плана запуска внутри нового проекта: шаблон отдаёт `docs/BRIEF.md`, номер плана, утверждение и ведение — за владельцем/стражем.
- Юридическая экспертиза текстов и гарантии дохода: шаблоны и гейты проверяют маркеры/реквизиты, но не заменяют юриста; доход не гарантируется.
- Новые роли (ролей девять), второй движок/линтер, правка `pipeline.json` и планов 1–27, зависимости Node/Go/PyPI в рантайме плагина.
- Массовая миграция существующих проектов (mnerabotu) на `seo-affiliate`: их стек Astro/Node остаётся; шаблон не переписывает существующие проекты.

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 26.12.2026 | S1 (Каталог партнёрских программ и команда) | 4115431ce537d1c319dcafd939cef876c764b36b | ревью `reviewer` — APPROVE (`docs/reviews/28-S1.md`, коммит `4115431ce537d1c319dcafd939cef876c764b36b`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 34 с; объём: 6 файлов (вне постановки: 0) | ЗАКРЫТ |
| 30.12.2026 | S2 (Каркас : генератор, сайт на stdlib и сборка) | e8454e67a9adc9558fe3ff66601a6ca7eaa5fc2c | ревью `reviewer` — APPROVE (`docs/reviews/28-S2.md`, коммит `e8454e67a9adc9558fe3ff66601a6ca7eaa5fc2c`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 53 с; объём: 2 файлов (вне постановки: 0) | ЗАКРЫТ |
| 30.12.2026 | S3 (Партнёрские ссылки, блок «Реклама» и гейт) | 52a4c4f2f0b61a8188c0886a1e029d6563249f45 | ревью `reviewer` — APPROVE (`docs/reviews/28-S3.md`, коммит `52a4c4f2f0b61a8188c0886a1e029d6563249f45`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 1 мин 30 с; объём: 2 файлов (вне постановки: 0) | ЗАКРЫТ |
| 31.12.2026 | S4 (SEO-вывод и машинные гейты /) | db1f45fcc69128131458482f3eaa6c763aef88a5 | ревью `reviewer` — APPROVE (`docs/reviews/28-S4.md`, коммит `db1f45fcc69128131458482f3eaa6c763aef88a5`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 52 с; объём: 9 файлов (вне постановки: 0) | ЗАКРЫТ |
| 31.12.2026 | S5 (Контент-кит, юридические страницы и гейты /) | aa3f3c55679f9d549986788b1ad4c49cd0184f64 | ревью `reviewer` — APPROVE (`docs/reviews/28-S5.md`, коммит `aa3f3c55679f9d549986788b1ad4c49cd0184f64`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 15 с; объём: 21 файлов (вне постановки: 0) | ЗАКРЫТ |
| 01.01.2027 | S6 (Бриф под , предзаполненный и связка с планом) | a8f73b3375386dfca9243bece2df3e479540c831 | ревью `reviewer` — APPROVE (`docs/reviews/28-S6.md`, коммит `a8f73b3375386dfca9243bece2df3e479540c831`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 37 с; объём: 7 файлов (вне постановки: 0) | ЗАКРЫТ |
| 01.01.2027 | S7 (Документация плагина, демо-приёмка и гигиена) | da75fd1414090de01e1b6917b28f81c6c8df875f | ревью `reviewer` — APPROVE (`docs/reviews/28-S7.md`, коммит `da75fd1414090de01e1b6917b28f81c6c8df875f`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 37 с; объём: 6 файлов (вне постановки: 0) | ЗАКРЫТ |
| 01.01.2027 | S8 (Выпуск 0.70.0, раскатка и полный прогон) | d24914d47ae29d16f61ae24e90ad4f7f162d69aa | ревью `reviewer` — APPROVE (`docs/reviews/28-S8.md`, коммит `d24914d47ae29d16f61ae24e90ad4f7f162d69aa`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 9 с; объём: 4 файлов (вне постановки: 0) | ЗАКРЫТ |
