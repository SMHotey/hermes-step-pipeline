# План 30. Новый проект одной командой: `hermes pipeline new`, стеки каркасов, план запуска и чек-лист

> Дата: 02.01.2027. Основание: разбор 0.70.0 (`docs/reports/2027-01-02_analiz-plagina-0.70.md`,
> §6 «Новый проект: что есть и что добавить») и запрос владельца о возможностях для разработки
> новых проектов. Состояние дерева на 02.01.2027: версия 0.70.0, 2 555 тестов, `ruff check .`
> чистый; стеков каркаса два (`python-web`, `seo-affiliate`), `--scaffold` не делает `git init`,
> не ставит конвейер и не пишет `docs/BRIEF.md` для `python-web`; путь от пустого каталога до
> карточки автора плана — 5–6 ручных команд (демо-приёмка `docs/demo/README.md`: scaffold 0,97 с,
> setup 33,9 с, бриф 0,84 с, приём плана 0,69 с, плюс venv и pip 83 с). Зависимость: S8 (выпуск
> 0.72.0) идёт после выпуска 0.71.0 (план 29, S11); S1–S7 от S8 не зависят. Смежные планы: 21
> (бриф, каркас, «бриф → план» — берём его `scaffold.py`, `brief.py`, `architect.py`), 28
> (`seo-affiliate`, каталог партнёрок — берём `affiliate.py`, `partners.py`).

Конституция: docs/CONSTITUTION.md, 10 пунктов. План отвечает: п.1 (план файлом в git), п.2
(закрытый шаг — дата, коммит, прогоны), п.3 (у каждого шага стоп-сигнал и риск), п.4 (круги правок
не отменяются), п.5 (страж детерминирован: чек-лист запуска и `--smoke` — факты борды и файлов, не
мнение модели), п.6 (разведка до решения — `docs/research/30-prior-art.md`), п.7 (гейт — команда и
прогон), п.8 (новых ролей нет), п.9 (рантайм — stdlib; новые каркасы без внешних пакетов, CI
каркаса ставит только зависимости своего стека), п.10 (правки после утверждения — через ревью).

## Цель

Пустой каталог → работающий проект с конвейером одной командой:
`hermes pipeline new <путь> --stack <стек> [--answers brief.json | --brief файл] [--plan] [--yes]`
ставит каркас, делает `git init` и первый коммит, ставит конвейер (та же `setup`), пишет бриф и,
с `--plan`, заказывает карточку автору плана; `--dry-run` печатает шаги. Стеков каркаса четыре:
`python-web`, `seo-affiliate`, `python-cli`, `telegram-bot`; у каждого — единый контракт: `tests/`,
`ruff`, CI, `README.md`, `docs/BRIEF.md`-заготовка, один гейт `scripts/check.py`, маркер
`.pipeline-scaffold.json`. Для проекта с каркасом есть шаблон плана «запуск проекта»
(`step_pipeline/templates/plan-template-bootstrap.md`) и чек-лист запуска `bootstrap: k/4` в
`health --brief` и на вкладке «Наставник». `start --plan` на проекте без `pipeline.json` отказывает
кодом 2 с рецептом `setup`. `doctor --smoke` по явному согласию проверяет, что роль реально
запускается. `partners check --stale` предупреждает об устаревших записях каталога. README и
документация исправлены, выпущена версия 0.72.0 с раскаткой движка.

## Контекст

Что уже есть (проверено по коду 02.01.2027):

- Каркас: `step_pipeline/scaffold.py` (`STACKS`: `python-web`, `seo-affiliate`; плейсхолдер
  `{{name}}`, отказ на непустом каталоге, `py_compile` всех `.py`, `dry_run`, пропуск кэшей);
  `step_pipeline/affiliate.py` (`generate`: `sitegen/`, `content/`, 5 гейтов, `docs/DEPLOY.md`,
  предзаполненный `docs/BRIEF.md`).
- Бриф: `step_pipeline/brief.py` (`STACKS = ("python-web", "seo-affiliate")`, 11 вопросов,
  `docs/BRIEF.md` из 7 разделов, `validate_brief`/`validate_text`).
- «Бриф → план»: `step_pipeline/architect.py` (`order`, карточка роли `pipeline-plan-authoring`,
  тело с брифом и форматом); `plan_mode.py` (режим планировщика); `novice.py`
  (`start --auto-accept N`, `start --undo N`, журнал `docs/reports/novice-decisions.md`).
- Чужой репозиторий: `step_pipeline/adopt.py` (baseline по манифестам python/node/go/rust →
  `docs/reports/baseline.md` → карточка автору плана).
- Установка: `step_pipeline/setup_flow.py` (борда, профили ролей `prompter`/`reviewer`/`scout`
  клоном драйвера, cron стража/команд/обновления/смотрителя, доверие, `--yes`, `--no-cron`,
  `--no-profiles`); `doctor.py` (файлы, контракт, профили, ключи, Telegram, смотритель, доставка,
  cron; «ИТОГ: OK»).
- Продуктовое: `step_pipeline/partners.py` (встроенный каталог 4 записи `no_data` от 26.12.2026,
  `partners list/show/check/add/remove`).

Чего нет и что болит (разбор 0.70.0, §6):

- Одна команда: `--scaffold` не делает `git init`, не ставит `.pipeline`/`pipeline.json`, не пишет
  `docs/BRIEF.md` для `python-web`, не заказывает план — путь из 5–6 команд в разных вызовах.
- Стеков два; `adopt` распознаёт 4 языка, каркасов под них и под CLI/Telegram-бота нет.
- `scripts/check.py` в каркасах нет: гейты `seo-affiliate` — пять отдельных команд, у `python-web`
  — только CI.
- README неточен: про `seo-affiliate` сказано, что `hermes pipeline start --project ~/sites/gid`
  берёт готовый бриф и составляет план; на деле карточку заказывает `--plan`, и проект должен быть
  поставлен (`pipeline.json` создаёт `setup`).
- `start --plan` на проекте без `pipeline.json` создаёт карточку (роль получит план, но конвейер
  его не поведёт): предохранителя с рецептом `setup` нет.
- Нет шаблона плана «запуск проекта» и чек-листа запуска в `health`/панели (каркас → бриф → план
  → первый закрытый шаг нигде не сведён).
- `doctor` не проверяет, что агент роли реально запускается (README это признаёт).
- Каталог партнёрок статичен: `checked_at` не проверяется на давность.

## Разведка

Артефакт: **`docs/research/30-prior-art.md`** (разведка 02.01.2027: чем собрать новый проект
одной командой — генераторы каркасов, шаблоны планов запуска, stdlib-клиент Telegram Bot API,
проверка запуска ролей; кандидатов 8). Гейт: `python .pipeline/scout_report.py docs/research/30-prior-art.md` → PASS.

| Кандидат | Ссылка | Звёзды | Дата коммита | Лицензия | Что даёт | Стоимость, дн | Вердикт |
|---|---|---|---|---|---|---|---|
| `scaffold.py`, `affiliate.py`, `brief.py` | `step_pipeline/scaffold.py` | свой код | 2027-01-01 | MIT | каркас, бриф, генератор seo-сайта; надстраиваем `new` | 1.0 | форкаем |
| `setup_flow.py` | `step_pipeline/setup_flow.py` | свой код | 2027-01-01 | MIT | установка конвейера в проект; вызываем из `new` | 0.5 | форкаем |
| `architect.order` | `step_pipeline/architect.py` | свой код | 2027-01-01 | MIT | карточка автору плана; добавляем предохранитель и шаблон | 0.5 | форкаем |
| `doctor.py` | `step_pipeline/doctor.py` | свой код | 2027-01-01 | MIT | проверки установки; добавляем `--smoke` | 1.0 | форкаем |
| cookiecutter | https://github.com/cookiecutter/cookiecutter | обзор 02.01.2027 не проводился | — | BSD-3-Clause | идея шаблона с плейсхолдерами; зависимость не берём (рантайм stdlib) | 0 | своё |
| python-telegram-bot / aiogram | https://github.com/python-telegram-bot/python-telegram-bot | не перепроверялось | — | LGPL-3.0 / MIT | идеи методов Bot API (`getUpdates`, `pre_checkout_query`, `successful_payment`, `sendInvoice` XTR); код не копируем | 0 | своё |
| github/spec-kit | https://github.com/github/spec-kit | не перепроверялось | — | не проверялась | идея шаблона плана запуска; текст не копируем | 0 | своё |
| Telegram Bot API (официальная документация) | https://core.telegram.org/bots/api | не применимо | — | — | форма методов и платежей XTR; справочник, не код | 0 | своё |

Решение: go — только stdlib и собственный код; `new` — надстройка над существующими
`scaffold`/`affiliate`/`setup_flow`/`brief`/`architect`, второго пути установки не заводится;
`telegram-bot` — свой минимальный stdlib-клиент Bot API (long-poll, `sendMessage`, платежи
Telegram Stars через `sendInvoice` с `currency: XTR`, `answerPreCheckoutQuery`,
`successful_payment`), без внешних библиотек.

Лицензии кандидатов: свой код репозитория — MIT; cookiecutter, python-telegram-bot/aiogram и
github/spec-kit не перепроверялись и не берутся, их код и текст не копируются — только идеи;
Telegram Bot API — публичная спецификация.

Правки по разведке: 1 — вместо одной идеи «сделать шаблоны на cookiecutter» каркасы остаются
своими файлами с плейсхолдером `{{name}}` (зависимость запрещена инвариантом stdlib); `new` не
пишет второй установщик.

## Допущения

1. `new` — надстройка: вызывает `scaffold.scaffold`/`affiliate.generate`, `setup_flow.run_setup`,
   `brief.write_brief`, `architect.order`; своего copies установки нет. Без `--yes` шаги setup
   спрашивают как обычно; с `--yes` — без вопросов; `--dry-run` печатает шаги и ничего не пишет.
2. Отказ или ошибка любого шага `new` останавливает команду кодом 1 с именем шага; уже созданное
   не удаляется (повтор в непустом каталоге откажет, как `--scaffold` сегодня).
3. Контракт каркаса един для всех стеков: `tests/`, `ruff`, CI, `README.md`, `docs/BRIEF.md`
   (заготовка 7 разделов), `scripts/check.py` (один гейт: линтер + тесты + специфичные проверки),
   маркер `.pipeline-scaffold.json` (`{"name", "stack", "version"}`).
4. Новые стеки — без внешних пакетов в рантайме: `python-cli` и `telegram-bot` на stdlib
   (`unittest`); `python-web` остаётся на FastAPI/uvicorn/Jinja2 (как сейчас), его зависимости
   ставятся `pip install -r requirements.txt`.
5. `telegram-bot` не содержит бизнес-логики продуктов владельца и секретов: токен только в `.env`
   (`.env.example` в каркасе, `.env` в `.gitignore`), сеть в тестах не используется (фейковый
   транспорт), платежи — только Telegram Stars (`XTR`), без внешних эквайрингов.
6. `doctor --smoke` тратит токены модели: только по явному флагу `--smoke` и подтверждению
   (`--yes`), по умолчанию доктор ведёт себя как раньше; `new` передаёт установке `--no-smoke`;
   в тестах — заглушка `hermes`, реальная модель не вызывается.
7. Маркер `.pipeline-scaffold.json` — только признак каркаса для чек-листа; страж на него не
   опирается. Проекты без маркера чек-лист не показывают (старые проекты не шумят).
8. `pipeline.json` этого проекта и реестр проектов не правятся; выпуск 0.72.0 — после 0.71.0.
9. S1 проверяется на `seo-affiliate` (бриф пишет `affiliate.generate`): у `python-web` заготовки
   `docs/BRIEF.md` до S2 нет, без `--answers`/`--brief` проект идёт без брифа, `--plan` до S2
   откажет; условие для `python-web` — после S2.

## Шаги

### S1. `hermes pipeline new`: каркас, git, setup, бриф и карточка плана одной командой (2 дн) `pipeline`

- Цель: `hermes pipeline new <путь> --stack python-web|seo-affiliate|python-cli|telegram-bot`
  доводит пустой каталог до проекта с конвейером (каркас, `git init` и первый коммит, `setup`,
  бриф, при `--plan` — карточка автору плана); `--dry-run` печатает шаги и ничего не пишет.
- Замер основания: путь сегодня — 5–6 команд (демо-приёмка `docs/demo/README.md`: scaffold 0,97 с,
  setup 33,9 с, бриф 0,84 с, акцепт 0,69 с); `--scaffold` не делает `git init`, не ставит
  конвейер, не заказывает план; `cli.py` подкоманды `new` не знает.
- Файлы: `step_pipeline/cli.py`, `step_pipeline/new_project.py`, `step_pipeline/scaffold.py`,
  `step_pipeline/affiliate.py`, `tests/test_new_project.py`, `README.md`, `docs/CONTEXT.md`,
  `CHANGELOG.md`.
- Что сделать:
  - подкоманда `new`: флаги `--project`/позиционный путь, `--stack`, `--name`, `--answers`,
    `--brief`, `--plan`, `--no-git`, `--dry-run`, `--yes`, и seo-ключи (`--partner`, `--url`,
    `--email`, `--owner`, `--referral-link`); для не-seo стеков seo-ключи — ошибка использования
    кодом 2;
  - порядок шагов: (1) каркас (`scaffold.scaffold` или `affiliate.generate`), (2) `git init -b main`
    и коммит «каркас <стек>: <имя>» при наличии `git` и без `--no-git`, (3) `setup` (те же шаги,
    что `setup --yes --no-smoke`: смоук — только `doctor --smoke --yes`; в тесте — заглушка
    `hermes`), (4) бриф (`--answers`/`--brief` → `brief.write_brief`; без них готовый
    `docs/BRIEF.md` каркаса остаётся как есть), (5) `--plan` → `architect.order`;
  - печать по шагам «[1/5] каркас: N файлов», «[2/5] git: коммит <sha>» и код возврата 1 с именем
    упавшего шага; отката нет — уже созданное остаётся;
  - тесты: `--dry-run` ничего не пишет (каталог не создан); полный путь на временном каталоге
    (`seo-affiliate`) с заглушкой `hermes` даёт `.pipeline/gate.py`, `pipeline.json`,
    `docs/BRIEF.md`, `.git` с одним коммитом и (с `--plan`) карточку, вызов установки идёт с
    `--no-smoke` (заглушка видит флаг); непустой каталог — отказ кодом 1 без единой записи;
    `--no-git` — без `.git`; seo-ключи на `python-web` — код 2.
- Тесты/гейты: `python -m pytest tests/test_new_project.py -q` → 0 failed (шесть случаев);
  `python -m pytest tests/test_setup_flow.py tests/test_brief.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_new_project.py -q` → exit 0
- Готово = `hermes pipeline new <путь> --stack seo-affiliate --yes` на пустом каталоге даёт проект
  с `.pipeline/gate.py`, `pipeline.json`, `docs/BRIEF.md` и одним коммитом; `--dry-run` ничего не
  пишет; повтор в непустом каталоге — отказ.
- Риск: normal
- Стоп, если `new` дублирует установку (второй набор шагов `setup`): он обязан вызывать
  `setup_flow`, а не копию; если `run_setup` не принимает нужных флагов — расширяется параметрами,
  а не форком.

### S2. Контракт каркаса: `docs/BRIEF.md` для `python-web`, `scripts/check.py` и маркер в обоих стеках (1.5 дн) `pipeline`

- Цель: у обоих существующих стеков единый контракт каркаса: `python-web` получает заготовку
  `docs/BRIEF.md` (7 разделов, пометка «заполни: hermes pipeline start»), оба стека — один гейт
  `scripts/check.py` (`check: ok`, код 0/1) и маркер `.pipeline-scaffold.json`.
- Замер основания: `seo-affiliate/gen` пишет `docs/BRIEF.md` (26.12.2026, план 28 S6), `python-web`
  — нет (12 файлов шаблона без `docs/`); гейты `seo-affiliate` — пять отдельных скриптов
  (`seo_audit.py`, `check_links.py`, `check_partner.py`, `check_content.py`, `check_legal.py`) плюс
  `unittest`; в `python-web` — `ruff` и `pytest` только в CI.
- Файлы: `step_pipeline/templates/scaffold/python-web/docs/BRIEF.md`,
  `step_pipeline/templates/scaffold/python-web/scripts/check.py`,
  `step_pipeline/templates/scaffold/seo-affiliate/scripts/check.py`,
  `step_pipeline/scaffold.py`, `step_pipeline/affiliate.py`, `tests/test_scaffold.py`,
  `tests/test_scaffold_affiliate.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - заготовка брифа `python-web`: те же 7 разделов и шапка, пустые поля с подсказками, строка
    `Стек: python-web`; `brief.validate_text` на ней — список ошибок (поля не заполнены), но файл
    читается `parse_brief` (7 разделов на месте);
  - `scripts/check.py` (stdlib): `python-web` — `python -m pytest` и `ruff check .` (нет `ruff` —
    шаг пропущен с предупреждением `ruff: нет`), `seo-affiliate` — `unittest` и все пять гейтов,
    итог «check: ok» и код 0, любая находка — код 1 с именем шага; тот же скрипт работает и без
    установленных зависимостей (шаг пропущен);
  - маркер `.pipeline-scaffold.json`: `{"name": "<имя>", "stack": "<стек>", "version": "<версия плагина>"}`
    пишется `scaffold.scaffold` (все стеки) и учитывается в `dry_run` (ничего не пишется);
  - тесты: `template_files("python-web")` содержит `docs/BRIEF.md` и `scripts/check.py`; после
    scaffold в проекте маркер валиден; `scripts/check.py` на сгенерированном `python-web` —
    прогон в тесте (без установленных fastapi шаг `pytest` пропущен, `ruff` — при наличии) даёт
    код 0; `seo-affiliate` `check.py` на сгенерированном проекте — «check: ok».
- Тесты/гейты: `python -m pytest tests/test_scaffold.py tests/test_scaffold_affiliate.py tests/test_brief.py -q`
  → 0 failed; `python -m pytest tests/test_scaffold_e2e.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_scaffold.py tests/test_scaffold_affiliate.py -q` → exit 0
- Готово = оба стека отдают `docs/BRIEF.md`, `scripts/check.py` и `.pipeline-scaffold.json`;
  `python scripts/check.py` в сгенерированном проекте печатает «check: ok» и выходит кодом 0.
- Риск: normal
- Стоп, если `scripts/check.py` требует сети/pip или падает на отсутствии ruff/pytest вместо
  пропуска: гейт обязан быть зелёным на чистом каркасе без установки пакетов.

### S3. Стек `python-cli`: каркас утилиты на stdlib (1 дн) `pipeline`

- Цель: третий стек каркаса `python-cli` — утилита командной строки на `argparse` с тестами
  `unittest`, линтером и CI; `start --scaffold <путь> --stack python-cli` и `new --stack python-cli`
  создают рабочий проект, `python scripts/check.py` — зелёный без установки пакетов.
- Замер основания: `STACKS` в `scaffold.py` — два стека; `brief.STACKS = ("python-web",
  "seo-affiliate")` — иной стек отказ; `adopt` распознаёт python/node/go/rust, каркаса под
  обычную python-утилиту нет.
- Файлы: `step_pipeline/templates/scaffold/python-cli/cli.py`,
  `step_pipeline/templates/scaffold/python-cli/tests/test_cli.py`,
  `step_pipeline/templates/scaffold/python-cli/README.md`,
  `step_pipeline/templates/scaffold/python-cli/docs/BRIEF.md`,
  `step_pipeline/templates/scaffold/python-cli/scripts/check.py`,
  `step_pipeline/templates/scaffold/python-cli/.github/workflows/ci.yml`,
  `step_pipeline/scaffold.py`, `step_pipeline/brief.py`, `step_pipeline/cli.py`,
  `tests/test_scaffold_cli_stack.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - шаблон `python-cli`: `cli.py` с `main(argv)` — подкоманда `hello` (печатает имя проекта) и
    `--version`; `tests/test_cli.py` на `unittest`; CI `ubuntu-latest` + `python -m unittest` +
    `ruff check .`; `README.md` с командами запуска и гейта; `docs/BRIEF.md`-заготовка; `check.py`
    (unittest + ruff при наличии);
  - `scaffold.STACKS["python-cli"]`, `brief.STACKS` += `python-cli`, валидация брифа принимает
    стек; seo-ключи на `python-cli` — код 2 (как на `python-web`);
  - маркер `.pipeline-scaffold.json` с `stack: python-cli` пишется как у остальных (S2);
  - тесты: scaffold создаёт файлы, `py_compile` проходит; `scripts/check.py` в сгенерированном
    проекте — «check: ok», код 0 (без сети); `python cli.py hello` печатает имя; `--dry-run`
    ничего не пишет; бриф со стеком `python-cli` валиден; seo-ключ на этом стеке — код 2.
- Тесты/гейты: `python -m pytest tests/test_scaffold_cli_stack.py -q` → 0 failed;
  `python -m pytest tests/test_scaffold.py tests/test_brief.py -q` → 0 failed;
  `ruff check step_pipeline tests` → clean.
- Прогон: `python -m pytest tests/test_scaffold_cli_stack.py -q` → exit 0
- Готово = `hermes pipeline start --scaffold <путь> --stack python-cli` создаёт проект; в нём
  `python scripts/check.py` — «check: ok», `python cli.py hello` печатает имя проекта.
- Риск: low
- Стоп, если шаблон тянет внешний пакет или `brief.validate_brief` ломается на новом стеке:
  стек добавляется через правку списка, а не обходом валидации.

### S4. Стек `telegram-bot`: stdlib-клиент Bot API, long-poll и Telegram Stars (2 дн) `pipeline`

- Цель: четвёртый стек каркаса `telegram-bot` — бот на stdlib без внешних библиотек: long-poll
  `getUpdates`, команды `/start` и `/help`, платежи Telegram Stars (`sendInvoice` с `currency: XTR`,
  `answerPreCheckoutQuery`, `successful_payment`), токен в `.env`, тесты на фейковом транспорте
  без сети, `scripts/check.py` и CI зелёные без токена и сети.
- Замер основания: в продуктах владельца приём денег — звёздами Telegram внутри бота (внешние
  эквайринги не нужны), модели — подписка opencode-go; стеков `telegram-bot` нет; `adopt`
  распознаёт python и не различает назначение.
- Файлы: `step_pipeline/templates/scaffold/telegram-bot/api.py`,
  `step_pipeline/templates/scaffold/telegram-bot/bot.py`,
  `step_pipeline/templates/scaffold/telegram-bot/payments.py`,
  `step_pipeline/templates/scaffold/telegram-bot/tests/test_bot.py`,
  `step_pipeline/templates/scaffold/telegram-bot/.env.example`,
  `step_pipeline/templates/scaffold/telegram-bot/.gitignore`,
  `step_pipeline/templates/scaffold/telegram-bot/README.md`,
  `step_pipeline/templates/scaffold/telegram-bot/docs/BRIEF.md`,
  `step_pipeline/templates/scaffold/telegram-bot/scripts/check.py`,
  `step_pipeline/templates/scaffold/telegram-bot/.github/workflows/ci.yml`,
  `step_pipeline/scaffold.py`, `step_pipeline/brief.py`, `tests/test_scaffold_bot_stack.py`,
  `README.md`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `api.py`: минимальный клиент Bot API через `urllib.request` (`call(method, payload)`), транспорт
    параметром (в тестах — фейковая функция, сеть не трогается);
  - `bot.py`: цикл `getUpdates` (offset, long-poll таймаут), маршрутизация `/start`, `/help` →
    `sendMessage`; формат апдейтов — по документации Bot API;
  - `payments.py`: `send_stars_invoice(chat_id, title, description, payload, stars)` →
    `sendInvoice` с `currency: "XTR"`, `prices: [{"label": title, "amount": stars}]`; обработчики
    `pre_checkout_query` (`answerPreCheckoutQuery ok: true`) и `successful_payment` (печать
    факта оплаты без секретов); без проверки конкретного продукта — каркас, не бизнес-логика;
  - `.env.example` (`BOT_TOKEN=`, `PAYMENT_STARS=1`), `.gitignore` (` .env`, `__pycache__/`), в
    README — про токен и `getUpdates` (webhook не обязателен);
  - `scaffold.STACKS["telegram-bot"]`, `brief.STACKS` += `telegram-bot`; seo-ключи — код 2;
  - тесты: фейковый транспорт отдаёт `update` с `/start` → бот отвечает `sendMessage`; `getUpdates`
    сдвигает offset; `pre_checkout_query` → `answerPreCheckoutQuery` с `ok: true`; `sendInvoice`
    уходит с `currency: XTR` и суммой в звёздах; `successful_payment` не падает и не печатает
    токен; `scripts/check.py` в сгенерированном проекте — «check: ok» без сети и токена.
- Тесты/гейты: `python -m pytest tests/test_scaffold_bot_stack.py -q` → 0 failed;
  `python -m pytest tests/test_scaffold.py tests/test_brief.py -q` → 0 failed;
  `ruff check step_pipeline tests` → clean.
- Прогон: `python -m pytest tests/test_scaffold_bot_stack.py -q` → exit 0
- Готово = `hermes pipeline start --scaffold <путь> --stack telegram-bot` создаёт бота; его
  `python scripts/check.py` — «check: ok» без токена и сети; `sendInvoice` идёт с `currency: XTR`;
  секреты в `.env.example` пустые, `.env` в `.gitignore`.
- Риск: normal
- Стоп, если для проверки нужна сеть или настоящий токен: тесты только на фейковом транспорте, а
  живая проверка — владелец вручную после получения токена; таймауты и лимиты Bot API — по
  документации, без догадок.

### S5. Шаблон плана «запуск проекта», предохранитель `start --plan` и правка README (1 дн) `pipeline`

- Цель: у автора плана есть шаблон плана запуска нового проекта
  (`step_pipeline/templates/plan-template-bootstrap.md`: каркас/CI → домен и страницы → контент →
  деплой, каждый шаг с «Файл», «Прогон» и «Готово =»); `start --plan` на проекте без
  `pipeline.json` отказывает кодом 2 с рецептом `setup`; README говорит про `--plan` верно.
- Замер основания: `step_pipeline/templates/plan-template.md` — общий шаблон без шагов запуска;
  `_cmd_start_plan` (`cli.py`) `pipeline.json` не проверяет (`proj.read_config` отдаёт пустой
  словарь); README в разделе `seo-affiliate` пишет `hermes pipeline start --project ~/sites/gid`
  «берёт готовый BRIEF и составляет план» — карточку заказывает только `--plan`.
- Файлы: `step_pipeline/templates/plan-template-bootstrap.md`, `step_pipeline/architect.py`,
  `step_pipeline/cli.py`, `step_pipeline/roles/pipeline-plan-authoring/SKILL.md`,
  `tests/test_architect_bootstrap.py`, `README.md`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - шаблон-bootstrap по нормативному формату: шапка с `Конституция:`, шаги S1 «CI и линтер
    зелёные», S2 «домен, страницы и SEO», S3 «контент», S4 «деплой по docs/DEPLOY.md» — с
    «Файл:», «Тесты/гейты:», «Прогон:», «Готово =», «Риск:»; для стека `seo-affiliate` — S2/S3
    про `sitegen` и гейты;
  - роль `pipeline-plan-authoring` (скилл): при маркере `.pipeline-scaffold.json` в проекте взять
    основу из шаблона-bootstrap и адаптировать под бриф;
  - предохранитель в `_cmd_start_plan`: нет `pipeline.json` в проекте — код 2, сообщение «проект
    не поставлен: hermes pipeline setup --project <путь>», карточка не создаётся; `--dry-run`
    отвечает тем же, ничего не заказывая;
  - README: абзац про `seo-affiliate` — «после `setup`: `hermes pipeline start --project <путь> --plan`»;
  - тесты: `start --plan` без `pipeline.json` — код 2 и ни одной карточки (заглушка `hermes` не
    вызвана); с `pipeline.json` — карточка создаётся; шаблон-bootstrap проходит `plan_lint` на
    временном проекте (эталон после подстановки имени); скилл ссылается на шаблон.
- Тесты/гейты: `python -m pytest tests/test_architect_bootstrap.py -q` → 0 failed;
  `python -m pytest tests/test_plan_lint.py tests/test_size_budget.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_architect_bootstrap.py -q` → exit 0
- Готово = шаблон-bootstrap валиден линтером; `start --plan` на проекте без `pipeline.json` даёт
  код 2 с рецептом `setup`; README не обещает лишнего.
- Риск: low
- Стоп, если предохранитель ломает законный заказ карточки по внешнему брифу (`--brief` без
  проекта): внешний бриф для чужого репозитория идёт через `adopt`, а не `start --plan`; если
  владельцу нужен заказ без `pipeline.json` — флаг `--force-plan` решением владельца, не молча.

### S6. Чек-лист запуска проекта: `bootstrap: k/4` в `health --brief` и на вкладке «Наставник» (1 дн) `pipeline`

- Цель: у проекта с каркасом виден прогресс запуска из четырёх пунктов — каркас (маркер
  `.pipeline-scaffold.json`), бриф (`docs/BRIEF.md` валиден), план утверждён (ведомый план того же
  проекта), первый шаг закрыт (в журнале плана есть `ЗАКРЫТ`); `health --brief` печатает
  «bootstrap: k/4», вкладка «Наставник» — ту же строку. Проекты без маркера строку не показывают.
- Замер основания: `health --brief` печатает планы/стопы/смотрителя/доставку; `novice` показывает
  текущий шаг и объяснение, но «путь новичка целиком» (демо-приёмка `docs/demo/README.md`) в
  витрине не сведён; маркера каркаса пока нет (появляется в S2).
- Файлы: `step_pipeline/engine/health.py`, `step_pipeline/snapshot.py`, `step_pipeline/ui_server.py`,
  `tests/test_health_bootstrap.py`, `tests/test_ui_server.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - расчёт `bootstrap` (чистые чтения: маркер JSON, `brief.validate_text`, запись утверждения/список
    ведомых планов, журнал плана) — четыре булевых пункта и строка `bootstrap: k/4: …`; нет
    маркера — блока нет; битый маркер — пункт «каркас» не выполнен, без исключения;
  - строка в `health --brief` (после «планы: …»), в JSON `health --json` (поле `bootstrap`) и в
    снимке панели для «Наставника»; вкладка «Наставник» показывает «Запуск проекта: k из 4:
    [x] каркас [x] бриф [ ] план [ ] первый шаг»;
  - тесты: проект с маркером и пустым брифом — 1/4; с валидным брифом — 2/4; с утверждённым
    планом — 3/4; с закрытым шагом — 4/4; проект без маркера — поля `bootstrap` нет; битый маркер
    не роняет `health`; `GET /api/health`/снимок отдают блок.
- Тесты/гейты: `python -m pytest tests/test_health_bootstrap.py -q` → 0 failed;
  `python -m pytest tests/engine/test_health.py tests/test_ui_server.py tests/test_snapshot_batch.py -q`
  → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_health_bootstrap.py -q` → exit 0
- Готово = `hermes pipeline health --brief` у проекта с каркасом печатает «bootstrap: k/4», у
  проекта без каркаса этой строки нет; вкладка «Наставник» показывает те же четыре пункта.
- Риск: low
- Стоп, если расчёт замедляет холодный снимок больше чем на 50 мс (замер `tools/panel_bench.py`):
  проверка читает только маркер, бриф, утверждение и журнал — иначе выносится в `health`, а панель
  берёт готовый блок из `health`.

### S7. `doctor --smoke`: пробная карточка роли по явному согласию (1.5 дн) `pipeline`

- Цель: `hermes pipeline doctor --smoke [--yes]` по явному согласию создаёт одну тестовую карточку
  роли-драйверу, ждёт её закрытия до 180 с и печатает «роль ответила за N с» либо код 1 с причиной
  (карточка не взята, профиль/ключ не настроен); без `--smoke` доктор ведёт себя как раньше.
- Замер основания: `doctor.py` проверяет файлы, контракт, профили, ключи, Telegram, смотрителя,
  доставку, cron — но не факт запуска агента; README говорит прямо: «Он не проверяет, что агенты
  запускаются: это подтверждает только первая карточка, дошедшая до статуса `done`».
- Файлы: `step_pipeline/doctor.py`, `step_pipeline/setup_flow.py`, `step_pipeline/cli.py`,
  `tests/test_doctor_smoke.py`, `README.md`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - флаги `doctor --smoke` и `--yes`; без `--yes` — вопрос подтверждения с предупреждением
    «израсходует токены модели»; в неинтерактивном режиме без `--yes` — отказ кодом 2;
  - карточка: готовый смоук `setup_flow` — `smoke_targets`/`create_smoke_card` для профиля драйвера
    (ключ `smoke_key(role, stamp)`, `--workspace dir:ПРОЕКТ` — без него воркер роли падает
    `Unknown skill(s)`), ожидание `wait_smoke_card` с общим дедлайном 180 с, причина и подсказка —
    `smoke_cause`/`smoke_repair`; своего ключа и своего опроса борды нет;
  - исходы: `done` → «роль ответила за N с», код 0; карточка не взята за 180 с → код 1 с причиной
    `smoke_cause` и командой `smoke_repair`; борды нет или `hermes` не ответил → код 1; карточку,
    оставшуюся после дедлайна, доктор архивирует (`hermes kanban --board <борда> archive <id>`) —
    тем же путём, что в стопе;
  - тесты (заглушка `hermes`, реальная модель не вызывается): done за секунду → код 0 и строка
    «роль ответила»; таймаут → код 1 и причина; без `--yes` в неинтерактивном режиме — код 2 и
    карточка не создана; без `--smoke` прежний вывод `doctor` не изменился.
- Тесты/гейты: `python -m pytest tests/test_doctor_smoke.py -q` → 0 failed;
  `python -m pytest tests/test_doctor_cron.py tests/test_doctor_deadline.py tests/test_doctor_notify.py -q`
  → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_doctor_smoke.py -q` → exit 0
- Готово = `doctor --smoke --yes` доводит тестовую карточку до `done` и печатает время ответа роли
  (в тесте — заглушка); без флага прежние проверки и «ИТОГ: OK» не меняются.
- Риск: normal
- Стоп, если `--smoke` тратит токены без явного согласия или оставляет тестовую карточку висеть в
  борде: без `--yes` карточка не создаётся, после ожидания карточка закрывается/архивируется
  решением доктора, а не остаётся `running`.

### S8. Каталог партнёрок: давность проверки, документация и выпуск 0.72.0 (1 дн) `pipeline`

- Цель: `partners check --stale N` (умолчание 90 дней) предупреждает об устаревших записях
  каталога (`checked_at` старше N дней), `partners list` показывает возраст в днях; README и
  `docs/CONTEXT.md` описывают `new`, стеки, `bootstrap`, `doctor --smoke` и `partners --stale`;
  выпущена версия 0.72.0 с раскаткой движка.
- Замер основания: `partners.py` проверяет только схему и формат даты `checked_at`; встроенный
  каталог — 4 записи от 26.12.2026 (на 02.01.2027 им 7 дней); документация новых команд в README
  ещё нет.
- Файлы: `step_pipeline/partners.py`, `step_pipeline/cli.py`, `tests/test_partners.py`, `README.md`,
  `docs/CONTEXT.md`, `CHANGELOG.md`, `step_pipeline/plugin.yaml`.
- Что сделать:
  - `partners check --stale N` (целое ≥ 1, иное — код 2): список записей с давностью больше N дней
    с датой `checked_at` и числом дней; находка — предупреждение (код 0, если схема цела), схема
    битая — код 1 как раньше;
  - `partners list`: колонка «возраст, дн»; `--json` — поле `age_days`;
  - README: раздел «Новый проект одной командой» (`new`), новые стеки (`python-cli`,
    `telegram-bot`), `bootstrap` в `health --brief`, `doctor --smoke`, `partners check --stale`;
  - `docs/CONTEXT.md` §4/§6/§9 по шагам S1–S7; версия `0.72.0` в `step_pipeline/plugin.yaml`
    (после `0.71.0` плана 29);
  - ручной шаг владельца в отчёт: `hermes pipeline setup --upgrade` и `hermes pipeline doctor`;
    коммит «0.72.0: …», тег `v0.72.0`, `git push origin v0.72.0`, GitHub-релиз (`gh release create`).
- Тесты/гейты: `python -m pytest tests/test_partners.py tests/test_scaffold.py tests/test_new_project.py -q`
  → 0 failed; `ruff check .` → clean; `hermes plugins validate step_pipeline` → ok;
  `hermes pipeline doctor` → «ИТОГ: OK».
- Прогон: `python -m pytest tests/test_partners.py -q` → exit 0
- Готово = `partners check --stale 1` предупреждает обо всех четырёх записях (им 7 дней), `--stale 90`
  молчит; версия 0.72.0 в `plugin.yaml`, тег и GitHub-релиз опубликованы; установленная копия и
  реестр проектов обновлены; `doctor` — «ИТОГ: OK».
- Риск: normal
- Стоп, если `--stale` превращает предупреждение в блокирующую ошибку или ломает `partners check`
  без флага: без `--stale` поведение прежнее; выпуск не состоялся — версия не поднята.

## Что НЕ входит в план

- Стеки `node`, `go`, `rust`, `static-landing` — отдельным планом после замера четырёх стеков.
- Деплой из плагина (домен, HTTPS, хостинг): остаётся на владельце по `docs/DEPLOY.md`; плагин
  только показывает пункт чек-листа и шаблон плана.
- Реестр пользовательских шаблонов каркасов в `pipeline.json`/каталоге профиля — после выпуска
  четырёх стеков (сейчас стеки — файлы шаблонов, новых ключей конфига план не вводит).
- Бизнес-логика продуктов владельца (модели, тарифы, датасеты) в каркасах не пишется: `telegram-bot`
  — минимальный бот с платежами Stars, а не готовый продукт.
- Переключение ключей и полная вкладка статистики токенов — черновик 18 (план 29, S6 — только
  агрегат по `metrics.jsonl`).
- Правка `pipeline.json` этого проекта и реестра проектов — решение владельца.
- Новые роли, второй генератор планов, LLM-оркестратор вместо стража — нет.

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 02.01.2027 | S1 (: каркас, git, setup, бриф и карточка плана одной командой) | 393b47a8ca50a2bfd961e69f162ce2bf76c883e9 | ревью `reviewer` — APPROVE (`docs/reviews/30-S1.md`, коммит `393b47a8ca50a2bfd961e69f162ce2bf76c883e9`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 18 с; объём: 6 файлов (вне постановки: 0) | ЗАКРЫТ |
| — | S2 (Контракт каркаса: BRIEF, check.py, маркер) | — | — | открыт |
| — | S3 (Стек python-cli) | — | — | открыт |
| — | S4 (Стек telegram-bot: Bot API, long-poll, Stars) | — | — | открыт |
| — | S5 (Шаблон плана запуска, предохранитель start --plan, README) | — | — | открыт |
| — | S6 (Чек-лист запуска bootstrap: k/4) | — | — | открыт |
| — | S7 (doctor --smoke: пробная карточка роли) | — | — | открыт |
| — | S8 (Давность каталога партнёрок, документация, выпуск 0.72.0) | — | — | открыт |
