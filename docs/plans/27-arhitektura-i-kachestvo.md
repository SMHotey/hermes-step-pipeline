# План 27. Архитектура и инженерное качество — один запуск движка, бюджет размера, декомпозиция, контракт

> Дата: 15.12.2026. Основание: полный аудит 0.66.0
> (`docs/reports/2026-12-15_analiz-plagina-0.66.md` §2, §5 P2 и замеры §1) и перепроверка
> кода 0.66.0: `step_pipeline/engine/gate.py` 11 827 строк / 425 функций, `snapshot.py` 2 549,
> `ui_server.py` 3 793, `setup_flow.py` 2 834, `keeper_heal.py` 2 104; тестов собрано 2 220
> (`pytest --collect-only`, 15.12.2026); `ruff check .` чистый; HEAD `8e1587a`, версия 0.66.0.
> **Зависимость: план начинается только после принятия и выпуска плана 26 (0.68.0)** — правит
> `step_pipeline/engine/gate.py` и `step_pipeline/snapshot.py`, которые план 26 уже перестроил;
> S2 закрывает цель холодного снимка < 1,5 с, оставленную планом 25 S6 (числовая цель
> < 1,5 с не подтверждена — отложена ответом A на Q-2, см. журнал S2). Смежные планы: 25
> (P0 панели), 26 (P1 панели), 19 S12 (копирование движка по `*.py`), 19 S13 (первый срез
> декомпозиции `gate.py`), 24 (health и самоконтроль).

Конституция: docs/CONSTITUTION.md, 10 пунктов. План отвечает: п.1 (план файлом в git), п.2
(закрытый шаг — дата, коммит, прогоны), п.5 (страж детерминирован: `--snapshot` — тот же
расчёт, без мнения модели), п.6 (разведка до решения), п.7 (гейты — команды и замеры,
golden-вердикты остаются контрактом), п.8 (новых ролей нет), п.9 (рантайм — только stdlib;
новые dev/CI-зависимости — с обоснованием), п.10 (правки после утверждения — через ревью).

## Цель

Холодный снимок собирается одним запуском движка (`gate.py --snapshot --json`, < 1,5 с на этом
дереве) при сохранении прежнего CLI и откате для старой копии движка; в CI есть бюджет размера
файла и функции и таблица переходов `docs/ARCHITECTURE.md`; `gate.py` и `snapshot.py` уменьшены
срезами (журнал/git — в `engine/journal.py`, экран шага — в `step_view.py`) при сохранении
`gate.py` точкой входа и зелёных golden-вердиктов; плагин и движок связаны одним машинным
контрактом `contract.json` с проверкой версии протокола; `setup --upgrade` ждёт идущий тик и
подменяет файлы атомарно; у панели есть `/api/metrics` и предупреждения о медленных запросах;
индекс артефактов по mtime ускоряет снимок и метрики цикла; в CI — ветвевое покрытие с порогами
по модулям, типизация (dev), property-тесты парсера/`safe_path`/валидации конфига, контрактные
тесты API и e2e UI с axe; `docs/ARCHITECTURE.md` и `docs/CONTEXT.md` актуальны; выпущена версия
0.69.0 с раскаткой движка по реестру проектов.

## Контекст

Что уже есть и где болит (проверено 15.12.2026):

- Монолиты: `engine/gate.py` — 11 827 строк, 425 функций; крупнейшие функции `run_gate`
  (407 строк, `gate.py:10069`), `build_ctx` (382, `gate.py:3604`), `main` (362,
  `gate.py:11420`), `_decide_base` (358, `gate.py:5046`). `ui_server.py` — 3 793 строки (146
  функций, `_validate_patch` на `ui_server.py:783` — 309 строк), `snapshot.py` — 2 549,
  `setup_flow.py` — 2 834, `ui/index.html` — 4 440 строк / 255 805 байт.
- Процесс на запрос: `_build_snapshot` (`snapshot.py:1631`) поднимает три процесса —
  `gate.py --plans` (1,27–1,32 с), `gate.py --status` (1,07–1,38 с), `next_step.py`
  (0,41–0,43 с) по аудиту §1; холодный снимок 5,1–5,7 с. В плане 25 S6 зафиксировано «после»;
  цель < 1,5 с достигается только объединённым запросом.
- Дублирование контрактов: `ui_server.CONFIG_KEYS`, `RUNTIME_KEYS`, `RISK_GATE_MODES`,
  `PROMPT_REVIEW_MODES`, `BUDGET_ROLES`, `BUDGET_FIELDS`, `NUMBER_KEYS`
  (`ui_server.py:162–184`) продублированы из `engine/config.py` и держатся тестами паритета
  (комментарии `ui_server.py:169–178`); `dispatcher.ROLE_DEFAULTS` (`dispatcher.py:34`)
  дублирует `config.DEFAULTS.profiles`; `doctor.py:32–37` импортирует движок отдельным
  `try/except`.
- Раскатка: `setup_flow.upgrade` (`setup_flow.py:687`) копирует движок и роли, не глядя на
  идущий тик: замок тика `<state>/tick.lock` (план 20) упомянут в `setup_flow.py` только
  комментарием (`setup_flow.py:1571`); копирование идёт по файлам без атомарной подмены.
- Архив: `stats.cycle_metrics` (`stats.py:703`) каждый холодный снимок читает 386 отчётов
  ревью/планов/прогонов и зовёт git — ~0,32 с по аудиту §1; `snapshot.fingerprint`
  (`snapshot.py:376`) делает ~1 100 `stat` за вызов (37,8–52,9 мс); индекса по `mtime` нет.
- Качество: CI (`.github/workflows/ci.yml`) гоняет pytest с покрытием только по строкам
  (`fail_under = 78` в `.coveragerc`, отдельный гейт `gate.py` 78); ветвевого покрытия и
  порогов по модулям нет; в `requirements-dev.txt` только `pytest`, `coverage==7.17.0`,
  `ruff==0.17.4` — типизации нет; property-тестов парсера/`safe_path`/валидации конфига нет;
  контрактных тестов HTTP API и e2e UI с axe нет; `/api/metrics` нет (только `State.log`,
  `ui_server.py:305`).
- Документация и гигиена: `docs/ARCHITECTURE.md:5` утверждает «0.28.5, 1016 тестов,
  gate.py — 6432 строки»; `docs/CONTEXT.md:5` — «Обновлён 2026-11-16»; в шаблоне
  `step_pipeline/templates/scaffold/python-web/.ruff_cache` лежит в рабочем дереве (в git не
  отслеживается, 15.12.2026); `git count-objects -v` — 6 786 loose-объектов (аудит 15.12
  называл 6 773).
- Тесты: 2 220 собрано (`pytest --collect-only`, 15.12.2026); golden-вердикты
  `tests/engine/golden/` — контракт поведения стража; `ruff check .` чистый.

Чего нет: батч-режима движка; бюджета размера и таблицы переходов; машинного контракта и
версии протокола; наблюдаемости панели; индекса артефактов; ветвевого покрытия, типизации,
property-тестов, контрактных тестов API, e2e UI; актуальных цифр в ARCHITECTURE/CONTEXT.

## Разведка

Артефакт: **`docs/research/27-prior-art.md`** (разведка 15.12.2026: чем упорядочить
архитектуру и инженерное качество — один запуск движка, бюджет размера, контракт, покрытие;
кандидатов 11). Гейт: `python .pipeline/scout_report.py docs/research/27-prior-art.md` → PASS.

| Кандидат | Ссылка | Звёзды | Дата коммита | Лицензия | Что даёт | Стоимость, дн | Вердикт |
|---|---|---|---|---|---|---|---|
| `engine/gate.py` — CLI и решения | `step_pipeline/engine/gate.py:11420` | свой код | 2026-12-15 | MIT | готовые `--plans`/`--status`; добавляем батч `--snapshot` | 1.0 | форкаем |
| `snapshot._build_snapshot` | `step_pipeline/snapshot.py:1631` | свой код | 2026-12-15 | MIT | сбор трёх вызовов; переводим на один с откатом | 0.5 | форкаем |
| Дубли словарей движка | `step_pipeline/ui_server.py:162` | свой код | 2026-12-15 | MIT | список дублей и тестов паритета; сводим в `contract.json` | 0.8 | форкаем |
| `setup_flow.upgrade` | `step_pipeline/setup_flow.py:687` | свой код | 2026-12-15 | MIT | путь обновления и маркер; добавляем ожидание `tick.lock` | 0.6 | форкаем |
| `stats.cycle_metrics` | `step_pipeline/stats.py:703` | свой код | 2026-12-15 | MIT | расчёт по архиву; добавляем индекс по `(mtime, size)` | 0.8 | форкаем |
| CI и `.coveragerc` | `.github/workflows/ci.yml` | свой код | 2026-12-15 | MIT | pytest+coverage; добавляем ветки, пороги, ruff, типизацию | 0.5 | форкаем |
| LangGraph/Temporal/Prefect | https://github.com/langchain-ai/langgraph | 46k/25k/24k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея durable-исполнения; движку зависимости противопоказаны | 0 | своё |
| github/spec-kit | https://github.com/github/spec-kit | ~155k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея машинного контракта; текст не копируем | 0 | своё |
| Tencent/LoopForge | https://github.com/Tencent/LoopForge | ~6,7k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея перезапуска с узла; в P2 не входит | 0 | своё |
| gastownhall/beads | https://github.com/gastownhall/beads | ~29k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея графа зависимостей; это P3 | 0 | своё |
| Playwright + axe-core | https://playwright.dev | не применимо | 2026-12-15 | Apache-2.0 / MPL-2.0 | headless-браузер и аудит доступности; только dev/CI | 0.5 | своё |

Решение: go — ядро плана своим кодом на stdlib (батч-режим движка, бюджет размера
AST-тестом, `contract.json`, индекс по mtime, `/api/metrics`); внешние проекты дают только
идеи. Playwright и axe-core — кандидаты в dev/CI-зависимости (S7), их установку согласует
владелец; рантайм остаётся stdlib-only.

Лицензии кандидатов: свой код репозитория — MIT; внешние кандидаты не проверялись и не
берутся, их код и текст не копируются. Playwright (Apache-2.0) и axe-core (MPL-2.0) — только
как dev-инструменты в CI, если владелец согласует.

Правки по разведке: 2 — (1) контракт — один файл `step_pipeline/contract.json` с проверкой
версии протокола, без кодогенерации и внешних инструментов; (2) постоянный stdio-воркер
движка отклонён: один batched-запрос `--snapshot` проще, не держит процесс и допускает откат
для старой копии движка.

## Допущения

1. `gate.py --snapshot --json` — новый режим того же CLI; прежние `--plans`, `--status` и
   `next_step.py` не меняются. `snapshot.py` пробует новый режим и при отказе (старая копия
   движка в проекте, нет ключа `plans`) молча переходит на три прежних вызова — совместимость
   установленных копий.
2. Декомпозиция идёт срезами: вынесенные имена остаются доступны из `gate.py`/
   `snapshot.py` реэкспортом, поэтому тесты и golden-вердикты не переписываются; бюджет
   размера фиксирует потолок по факту и только понижается.
3. Новые dev/CI-зависимости (mypy или pyright, Playwright, axe-core) — только в
   `requirements-dev.txt` и CI с обоснованием; рантайм движка и плагина остаётся stdlib.
   Если владелец не согласует браузерную зависимость, S7 оставляет статический аудит разметки
   в том же тестовом файле — это вопрос владельцу, а не решение шага.
4. Индекс артефактов — кэш в памяти процесса (`snapshot`/`stats`), обновляемый по
   `(mtime_ns, size)`; markdown остаётся источником истины, индекс только ускоряет повторный
   разбор и сбрасывается по `mtime` каталога.
5. `contract.json` — файл в пакете плагина, копируется в проект рядом с движком; движок без
   файла работает по встроенным умолчаниям как раньше; несовместимая мажорная версия
   протокола — отказ движка и режим чтения панели, совпадающая версия — норма.
6. `docs/ARCHITECTURE.md` и `docs/CONTEXT.md` актуализируются в S8 после кодовых шагов, чтобы
   цифры совпадали с выпуском 0.69.0; таблица переходов появляется раньше (S3) и в S8
   дополняется.
7. Планы 25 и 26 приняты и выпущены до старта этого плана; файл `gate.py` в этой волне правит
   только этот план. Раскатка движка по реестру — в S8, потому что движок в плане меняется
   (S2, S4, S5, S6).
8. `git gc` в S8 — локальная операция рабочего места, в коммит не входит; если владелец
   против — строка в отчёте, а не блокер.

## Шаги

### S1. `/api/metrics` и предупреждения о медленных запросах (1 дн) `pipeline`

- Цель: у панели есть машинная витрина своей работы — латентность по маршрутам, попадания и
  промахи кэша, число запусков движка, активные SSE-клиенты, очередь заданий; запрос дольше
  порога печатает предупреждение в журнал сервера и считается в метриках.
- Замер основания: сейчас у панели только `State.log` (`step_pipeline/ui_server.py:305`,
  200 строк) и `/api/health` с версией (`ui_server.py:3045`); счётчиков нет; в аудите §5.13
  предложен `/api/metrics`; в плане 25 S3 появились задания (`jobs`), S2 — SSE-подписчики и
  watcher, S4 — кэши `/api/step`, `/api/projects`, `dispatcher`.
- Файлы: `step_pipeline/ui_server.py`, `step_pipeline/dispatcher.py`,
  `step_pipeline/snapshot.py`, `tests/test_ui_metrics.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `Metrics` в `ui_server.py` (потокобезопасный): по маршруту `count`, `total_ms`, `max_ms`,
    `last_ms`; счётчики `cache_hits`, `cache_misses` (снимок, `/api/step`, `/api/projects`,
    диспетчер); `engine_runs` (вызовы `proj.run_engine`/`_run_engine`); `sse_clients` (текущие
    и пик); `jobs_active`, `jobs_total`; `slow_requests`;
  - `GET /api/metrics` — JSON с этими полями и порогом `slow_threshold_ms` (константа
    `METRICS_SLOW_MS = 500` в `ui_server.py`, значение в ответе, новый ключ конфига не
    заводится); guard из плана 25 S5 действует;
  - обёртка обработки запроса в `do_GET`/`do_POST` меряет время `perf_counter()` и при
    превышении пишет в `state.note` «медленный запрос: GET /api/step 640 мс»;
  - тесты: четыре случая — `/api/metrics` отдаёт поля, `count` растёт после запроса;
    `cache_hits` растёт на повторном `/api/step`; `engine_runs` растёт при `tick`; запрос с
    искусственной задержкой даёт `slow_requests` и строку в `state.tail()`; плюс пятый —
    `GET /api/metrics` с чужим `Host` → 403.
- Тесты/гейты: `python -m pytest tests/test_ui_metrics.py -q` → 0 failed (пять случаев);
  `python -m pytest tests/test_ui_server.py tests/test_dispatcher.py -q` → 0 failed;
  `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_ui_metrics.py -q` → exit 0
- Готово = `/api/metrics` отвечает JSON со всеми счётчиками; медленный запрос виден в метриках
  и журнале; guard действует; тесты зелёные.
- Риск: normal
- Стоп, если обёртка замедляет обработку заметно (замер до/после) или ломает поток SSE: замер
  в отчёт; обёртка не должна ждать поток.

### S2. `gate.py --snapshot --json`: один запуск движка на снимок, холодный снимок < 1,5 с (2 дн) `pipeline`

- Цель: холодный снимок собирается одним процессом движка вместо трёх: `gate.py --snapshot
  --json` отдаёт планы, статус, паузу, следующий шаг и метаданные; `snapshot.py` использует
  его, а при старой копии движка в проекте — прежние три вызова.
- Замер основания: `_build_snapshot` (`step_pipeline/snapshot.py:2294`) поднимает три процесса
  — `gate.py --plans` (1,27–1,32 с), `gate.py --status` (1,07–1,38 с), `next_step.py`
  (0,41–0,43 с) по аудиту §1; холодный снимок 5,1–5,7 с, «после» P0 — в отчёте плана 25 S6;
  цель < 1,5 с после объединённого запроса (бриф, аудит §6).
- Файлы: `step_pipeline/engine/gate.py`, `step_pipeline/snapshot.py`,
  `step_pipeline/engine/state_io.py`, `tests/engine/test_gate_snapshot.py`,
  `tests/test_snapshot_batch.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - в `gate.py` (в `main`) новый флаг `--snapshot`: одна сборка контекста `build_ctx`, один
    разбор планов (логика `--plans`), статус выбранного плана (логика `--status --plan N` или
    все планы), `pause` (`quiet_hours`), `plan_mode`, следующий шаг через импорт `next_step` в
    том же процессе; JSON `{"ok": true, "plans": [...], "status": {...}, "next": {...},
    "pause": {...}, "plan_mode": {...}}`; `--plan N` сужает статус и следующий шаг до плана;
  - `snapshot._build_snapshot`: пробует `gate.py --snapshot --json` (с `--plan`, если задан);
    при ненулевом коде, отсутствии ключа `plans` или ошибке «неизвестный аргумент» — откат на
    прежние три вызова и признак «старый движок» в кэше процесса; иначе новый путь;
  - старые `--plans`, `--status`, `next_step.py` не меняются; golden-вердикты
    (`tests/engine/golden/`) не трогаются;
  - `tests/engine/test_gate_snapshot.py`: сравнение `--snapshot` с тремя старыми вызовами на
    стенде (планы: id, file, state, next, stop, closed; статус: state, next, hold, stop;
    `pause`, `plan_mode`), `--snapshot --plan N` не тянет чужие планы в статус, пустой проект,
    `--snapshot` без `--json` печатает человеческий текст;
  - `tests/test_snapshot_batch.py`: стенд с новым движком использует один вызов (счётчик
    вызовов `proj.run_engine` = 1), стенд со старым движком-заглушкой (без режима) — три
    вызова и тот же снимок;
  - замер в отчёт шага: холодный снимок через `tools/panel_bench.py` до/после.
- Тесты/гейты: `python -m pytest tests/engine/test_gate_snapshot.py -q` → 0 failed (четыре
  случая: совпадение со старым выводом по планам и статусу; `--snapshot --plan N`; пустой
  проект; `--snapshot` без `--json`); `python -m pytest tests/test_snapshot_batch.py -q` → 0
  failed (два случая: один вызов движка; откат на три вызова); `python -m pytest
  tests/engine/test_golden_verdicts.py tests/engine/test_gate_decide.py
  tests/engine/test_next_step.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/engine/test_gate_snapshot.py -q` → exit 0
- Прогон: `python -m pytest tests/test_snapshot_batch.py -q` → exit 0
- Готово = холодный снимок этого дерева < 1,5 с (замер `tools/panel_bench.py`, отчёт шага);
  `--snapshot` даёт те же данные, что три прежних вызова; старая копия движка работает
  по-прежнему; golden-вердикты не менялись.
- Риск: normal
- Стоп, если `--snapshot` расходится с тремя старыми вызовами хотя бы в одном поле на стенде
  или меняет golden-вердикт: режим не подключается, расхождение — в отчёт; цель < 1,5 с
  откладывается решением владельца, а не ослаблением сравнения.

### S3. Бюджет размера файлов и функций в CI и таблица переходов движка (1 дн) `pipeline`

- Цель: рост монолитов остановлен: CI валит превышение бюджета размера файла или функции, а
  `docs/ARCHITECTURE.md` содержит таблицу переходов (кто пишет и кто читает состояние между
  плагином и движком), чтобы декомпозиция шла по адресам, а не по памяти.
- Замер основания: `engine/gate.py` 11 827 строк / 425 функций, `run_gate` 407 строк,
  `build_ctx` 382, `main` 362, `_decide_base` 358 (`gate.py:10069`, `3604`, `11420`, `5046`);
  `ui_server.py` 3 793 строки, `snapshot.py` 2 549, `keeper_heal.py` 2 104;
  `docs/ARCHITECTURE.md:5` называет «0.28.5, 1016 тестов, gate.py — 6432 строки»; в CI
  (`.github/workflows/ci.yml`) проверки размера нет — только pytest и покрытие.
- Файлы: `tests/test_size_budget.py`, `.github/workflows/ci.yml`, `docs/ARCHITECTURE.md`,
  `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `tests/test_size_budget.py` — AST-проверка без внешних зависимостей: бюджеты в словаре
    теста ставятся по факту на начало S3 (после S1 и S2) для всех файлов — `gate.py`,
    `ui_server.py`, `snapshot.py`, `keeper_heal.py`, функция ≤ 450 строк (`run_gate` —
    потолок по факту, остальные — фактические); превышение — падение с именем
    файла/функции и числом; тест проверяет, что бюджет не выше фактического размера
    (понижать можно, поднимать — нет);
  - в CI (`.github/workflows/ci.yml`, джобы `tests` и `tests-matrix`) тест бежит как часть
    `pytest`; отдельным шагом — `ruff check .`, если его ещё нет;
  - `docs/ARCHITECTURE.md`: раздел «Переходы состояния» таблицей — артефакт → кто пишет
    (движок/плагин/роль) → кто читает → формат → инвариант; строки: `pipeline.json`,
    `plan_N_state.json`, `plan_N_stop.json`, `queue.json`, `tick.lock`, `.pipeline/state/runs/`,
    `metrics.jsonl`, `notify.jsonl`, `health.json`, реестры находок `docs/reviews/`,
    `kanban.db`, реестр проектов/`projects.json`, снимок панели;
  - тест: бюджет ловит искусственное превышение на временной копии строки/функции; таблица
    переходов содержит ≥ 10 строк и раздел есть.
- Тесты/гейты: `python -m pytest tests/test_size_budget.py -q` → 0 failed (четыре случая:
  текущие файлы в бюджете; превышение строки в минимальном примере ловится; превышение длины
  функции ловится; бюджет не выше фактического размера); `ruff check .` → clean.
- Прогон: `python -m pytest tests/test_size_budget.py -q` → exit 0
- Готово = CI падает при росте файла/функции выше бюджета; `ARCHITECTURE.md` содержит таблицу
  переходов ≥ 10 строк; тесты зелёные.
- Риск: normal
- Стоп, если бюджет заставляет править чужие большие функции до декомпозиции: потолок ставится
  по факту (не выше фактического), снижение — в S4; в отчёт — список самых длинных функций.

### S4. Декомпозиция срезами: журнал и git из `gate.py`, экран шага из `snapshot.py` (2 дн) `pipeline`

- Цель: `gate.py` и `snapshot.py` стали меньше и раздельнее без изменения поведения: журнал и
  git-хелперы вынесены из `gate.py` в `engine/journal.py`, экран шага и `git show` — из
  `snapshot.py` в `step_view.py`; `gate.py` остаётся точкой входа, старые имена доступны,
  golden-вердикты зелёные, бюджеты S3 понижены.
- Замер основания: `gate.py` — 11 827 строк, 425 функций; внутри смешаны журнал и коммиты
  (`append_journal_row`, `commit_files`, `journal_scope_tail` — см. `docs/PLAN-FORMAT.md` §6),
  решения (`_decide_base`, `run_gate`), карточки/борда, уведомления; `snapshot.py` —
  2 549 строк, внутри `_git_show` (`snapshot.py:1493`) и `step_detail` (`snapshot.py:1816`)
  рядом со снимком и кэшем; `run_gate` 407 строк, `build_ctx` 382.
- Файлы: `step_pipeline/engine/gate.py`, `step_pipeline/engine/journal.py`,
  `step_pipeline/snapshot.py`, `step_pipeline/step_view.py`,
  `tests/engine/test_journal_module.py`, `tests/test_step_view.py`,
  `tests/test_size_budget.py`, `docs/ARCHITECTURE.md`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `engine/journal.py`: перенести из `gate.py` запись строки журнала, чтение коммита и
    файлов коммита, хвост объёма (`append_journal_row`, `journal_scope_tail`, `commit_files` и
    их приватные помощники); `gate.py` импортирует и реэкспортирует имена (старые вызовы и
    тесты не меняются); новый модуль в `step_pipeline/engine/` копируется в проект правилом
    `*.py` (план 19 S12);
  - `step_view.py`: перенести из `snapshot.py` `_git_show`, `step_detail` и их помощники;
    `snapshot.py` реэкспортирует `step_detail`/`_git_show` для совместимости; кэш `git show`
    по `(root, sha)` из плана 25 S4 остаётся в `step_view.py`;
  - понизить потолки в `tests/test_size_budget.py`: `gate.py` и `snapshot.py` — по факту после
    выноса (ниже, чем до среза); `run_gate` в этом срезе не трогается, его потолок — факт
    после выноса, не выше него;
  - `tests/engine/test_journal_module.py`: `journal` импортируется без `gate`,
    `append_journal_row` пишет ту же строку (формат `ДД.ММ.ГГГГ`, хвост `объём:`), повторное
    закрытие — no-op; `tests/test_step_view.py`: `step_detail` из `step_view` отдаёт прежний
    контракт полей, `_git_show` кэшируется по sha; прежние тесты журнала и экрана шага
    зелёные без правок;
  - в отчёт — таблица «файл: строк до → после, функций до → после».
- Тесты/гейты: `python -m pytest tests/engine/test_journal_module.py tests/test_step_view.py
  -q` → 0 failed; `python -m pytest tests/engine/test_journal_scope.py
  tests/engine/test_commit.py tests/engine/test_next_step.py tests/test_ui_server.py
  tests/test_preview.py -q` → 0 failed; `python -m pytest tests/engine/test_golden_verdicts.py
  -q` → 0 failed (golden не менялись); `python -m pytest tests/test_size_budget.py -q` → 0
  failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/engine/test_journal_module.py tests/test_step_view.py -q` → exit 0
- Прогон: `python -m pytest tests/engine/test_golden_verdicts.py -q` → exit 0
- Готово = `gate.py` и `snapshot.py` уменьшились до факта после выноса, `gate.py` стал точкой
  входа с реэкспортом, `engine/journal.py` и `step_view.py` созданы, golden-вердикты и прежние
  тесты зелёные без правок, бюджеты понижены.
- Риск: normal
- Стоп, если golden-вердикт или тест требует изменить ожидаемое поведение, а не импорт: вынос
  откатывается для этого куска, причина — в отчёт; `GOLDEN_UPDATE=1` в этом шаге запрещён
  (поведение не менялось).

### S5. Индекс артефактов по mtime: снимок и метрики цикла не перечитывают весь архив (1.5 дн) `pipeline`

- Цель: повторный холодный снимок и `stats.cycle_metrics` не читают сотни отчётов, планов и
  прогонов заново: разобранные файлы кэшируются по `(mtime, size)`, изменённый файл
  переразбирается один, markdown остаётся источником истины.
- Замер основания: `stats.cycle_metrics` (`step_pipeline/stats.py:703`) каждый холодный
  снимок читает 386 отчётов ревью/планов/прогонов и зовёт git — ~0,32 с по аудиту §1;
  `snapshot.fingerprint` (`step_pipeline/snapshot.py:376`) делает ~1 100 `stat` за вызов
  (37,8–52,9 мс); план 25 S4 кэширует метрики по отпечатку в памяти, но смена одного файла
  инвалидирует весь расчёт; индекса по mtime нет.
- Файлы: `step_pipeline/stats.py`, `step_pipeline/snapshot.py`, `tests/test_stats_index.py`,
  `tests/test_stats.py`, `tests/test_ui_server.py`, `tests/test_size_budget.py`,
  `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - в `stats.py`: `ArtifactIndex` — словарь `path -> (mtime_ns, size, parsed)`, чтение и
    разбор только изменившихся файлов; `cycle_metrics(root, cfg, index=None)` использует
    индекс, если он передан (без индекса поведение прежнее); обход каталогов — `os.scandir`,
    а не `glob`;
  - в `snapshot.py`: индекс живёт на процесс (ключ — root) и передаётся в
    `stats.cycle_metrics`; `fingerprint` считает отпечаток по `scandir`-снимку каталогов (один
    проход, `DirEntry.stat()` кэшируется ОС), результат кэшируется на 0,5 с в процессе
    (watcher и запросы делят его);
  - тесты: пять случаев — изменение одного файла перечитывает только его (счётчик открытий
    через monkeypatch чтения файла); удаление файла убирает его из индекса; `cycle_metrics` без
    индекса равен варианту с индексом; `fingerprint` меняется при правке файла и не меняется
    без правки; исчезнувший во время обхода файл не роняет расчёт;
  - бюджетный файл `snapshot.py` после правки: в том же шаге потолок в
    `tests/test_size_budget.py` пересчитывается по факту (тест по-прежнему ловит рост выше
    потолка);
  - в отчёт — замер `tools/panel_bench.py` до/после: `stats_ms`, `fingerprint_ms`.
- Тесты/гейты: `python -m pytest tests/test_stats_index.py -q` → 0 failed (пять случаев);
  `python -m pytest tests/test_stats.py tests/test_ui_server.py -q` → 0 failed; `ruff check
  step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_stats_index.py -q` → exit 0
- Готово = изменение одного артефакта переразбирает только его; `stats.cycle_metrics` с
  индексом не читает неизменённые файлы; `fingerprint` быстрее (в отчёте цифры до/после);
  поведение без индекса прежнее.
- Риск: normal
- Стоп, если на реальном дереве метрики с индексом расходятся с полным расчётом: расхождение
  — блокирующий дефект, индекс не подключается; в отчёт — файлы с расхождением.

### S6. Один машинный контракт плагин↔движок и координация `setup --upgrade` с идущим тиком (1.5 дн) `pipeline`

- Цель: плагин и движок сверяют словари и версию протокола по одному файлу `contract.json`, а
  `setup --upgrade` не перезаписывает движок под идущим тиком: ждёт освобождения `tick.lock`
  или называет, кого ждёт.
- Замер основания: словари продублированы и держатся тестами паритета — `CONFIG_KEYS`,
  `RUNTIME_KEYS`, `RISK_GATE_MODES`, `PROMPT_REVIEW_MODES`, `BUDGET_ROLES`, `BUDGET_FIELDS`,
  `NUMBER_KEYS` (`step_pipeline/ui_server.py:162–184`) против `engine/config.py`;
  `dispatcher.ROLE_DEFAULTS` (`step_pipeline/dispatcher.py:34`) против
  `config.DEFAULTS.profiles`; `doctor.py:32–37` импортирует движок отдельным `try`;
  `setup_flow.upgrade` (`step_pipeline/setup_flow.py:687`) копирует файлы, не глядя на
  `<state>/tick.lock` (`setup_flow.py:1571` — только комментарий).
- Файлы: `step_pipeline/contract.json`, `step_pipeline/ui_server.py`,
  `step_pipeline/engine/config.py`, `step_pipeline/setup_flow.py`, `step_pipeline/doctor.py`,
  `tests/test_contract.py`, `tests/test_setup_upgrade_lock.py`, `tests/test_size_budget.py`,
  `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `contract.json`: `protocol` (целое, 1), `roles`, `runtimes_defaults`,
    `risk_gate_modes`, `prompt_review_modes`, `budget_roles`, `budget_fields`, `config_keys`,
    `role_defaults`, `status_labels`; файл лежит в пакете плагина, `setup_flow.copy_engine`
    копирует его в `.pipeline/contract.json`; `engine/config.py` читает контракт рядом, при
    отсутствии — встроенные умолчания как сейчас; `ui_server` читает контракт плагина;
  - проверка версии протокола: плагин при старте сервера сравнивает `protocol` своего
    контракта и контракта проекта; разные major — строка в журнале/шапке и режим только чтения
    для действий панели, движок с чужим major не стартует с ошибкой «протокол N, ожидался M»;
    совпадение — норма; прежние проекты без `contract.json` работают как раньше;
  - parity-тесты переводятся на сверку всех трёх источников (контракт плагина, контракт
    проекта, ключи движка) — существующие проверки не удаляются;
  - `setup_flow.upgrade`: перед копированием проверять `<state>/tick.lock` (PID и время
    начала); живой замок (моложе порога, процесс жив) — ждать до `upgrade_wait_seconds`
    (параметр, умолчание 60 с, шаг 2 с), затем отказ с текстом «идёт тик (PID N, начат
    HH:MM), повторите позже» и кодом 2; протухший замок не ждёт (его снимет движок);
    копирование идёт во временный каталог с подменой файлов `os.replace` по файлам (тик не
    видит полузаписанный файл);
  - тесты: `tests/test_contract.py` — четыре случая (контракт плагина = движку; изменение
    словаря в одном месте ловится; разные major → отказ/режим чтения; отсутствие
    `contract.json` в проекте — прежнее поведение); `tests/test_setup_upgrade_lock.py` —
    четыре случая (живой замок → ожидание и отказ с PID; протухший замок → обновление идёт;
    нет замка → обновление идёт; подмена файлов атомарна — открытый `gate.py` не падает);
  - бюджетный файл `ui_server.py` после правки: в том же шаге потолок в
    `tests/test_size_budget.py` пересчитывается по факту (тест по-прежнему ловит рост выше
    потолка);
- Тесты/гейты: `python -m pytest tests/test_contract.py tests/test_setup_upgrade_lock.py -q`
  → 0 failed (восемь случаев); `python -m pytest tests/test_setup_flow.py
  tests/test_setup_engine_files.py tests/test_doctor_drift.py tests/test_ui_server.py -q` → 0
  failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_contract.py tests/test_setup_upgrade_lock.py -q` → exit 0
- Готово = плагин и движок сверяются с `contract.json` и версией протокола; расхождение
  словарей ловится одним тестом; `setup --upgrade` при идущем тике ждёт и называет PID, файлы
  подменяет атомарно; прежние проекты без контракта работают.
- Риск: normal
- Стоп, если `setup --upgrade` начинает ждать живой замок дольше согласованного срока или
  ломает `doctor`: срок ожидания — параметр функции, а не константа в потоке; в отчёт — PID и
  текст отказа.

### S7. Качество: ветвевое покрытие по модулям, типизация (dev), property-тесты, контрактные тесты API, e2e UI + axe (2 дн) `pipeline`

- Цель: регрессии ловятся раньше релиза: ветвевое покрытие с порогами по модулям
  (`ui_server`, `snapshot`, `stats`), статическая типизация как dev-проверка, property-тесты
  парсера плана, `safe_path` и валидации конфига, контрактные тесты HTTP API и e2e-аудит
  доступности UI.
- Замер основания: CI (`.github/workflows/ci.yml`) считает только строковое покрытие
  (`fail_under = 78` в `.coveragerc`, отдельный гейт `gate.py` 78); ветвевого покрытия и
  порогов по модулям нет; в `requirements-dev.txt` только `pytest`, `coverage==7.17.0`,
  `ruff==0.17.4` — типизации нет; property-тестов парсера/`safe_path`/конфига нет; контрактных
  тестов HTTP API нет; e2e UI и axe нет; аудит §2.5 называет это пробелом качества.
- Файлы: `.coveragerc`, `.github/workflows/ci.yml`, `requirements-dev.txt`, `mypy.ini`,
  `tests/test_property_plan.py`, `tests/test_property_paths.py`,
  `tests/test_property_config.py`, `tests/test_api_contract.py`, `tests/test_ui_a11y_e2e.py`,
  `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `.coveragerc`: `branch = True` в `[run]`; пороги по модулям — отдельные шаги CI
    `coverage report --include=**/ui_server.py --fail-under=<факт − 2>` и то же для
    `snapshot.py`, `stats.py` (факты снимаются в шаге и фиксируются в отчёте; порог не ниже
    фактического минус 2 пункта; существующий `fail_under` не снижается);
  - `requirements-dev.txt`: `mypy` как dev-зависимость с обоснованием в комментарии (только
    проверка, в рантайм не входит); конфиг `mypy.ini` для четырёх модулей (`ui_server.py`,
    `snapshot.py`, `stats.py`, `dispatcher.py`), шаг CI запускает проверку;
  - property-тесты на stdlib (`random`, `itertools`): парсер плана (любой набор
    заголовков/пунктов не роняет `next_step`/`plan_lint`, разбор сохраняет шаги), `safe_path`
    (не выходит за корень на `..`, абсолютных путях, пустых и юникод-именах), валидация
    конфига (любой JSON-мусор в ключах даёт `ConfigError` с именем ключа, не `KeyError`/
    `TypeError`);
  - контрактные тесты HTTP API (`tests/test_api_contract.py`): фикстуры набора ключей верхнего
    уровня для `/api/snapshot`, `/api/step`, `/api/projects`, `/api/dispatcher`, `/api/metrics`,
    `/api/health`, `/api/notify`, `/api/config`, `/api/checks`, `/api/setup`; изменение набора
    ключей — падение с диффом;
  - e2e UI и axe (`tests/test_ui_a11y_e2e.py`): панель на временном проекте открывается в
    headless-браузере (Playwright — dev-зависимость только CI), проверяются клавиатурная
    навигация по вкладкам, focus-trap в диалоге, `aria-live`, консоль без ошибок; axe-core
    подключается локальным файлом (dev-ассет, не CDN) и валит `critical`/`serious` нарушения;
    если владелец не согласует браузерную зависимость, тот же файл содержит только статический
    аудит разметки по тем же правилам, а отказ фиксируется в отчёте;
  - в отчёт — фактические проценты ветвевого покрытия по четырём модулям до/после, число
    property-кейсов, результат e2e/axe.
- Тесты/гейты: `python -m pytest tests/test_property_plan.py tests/test_property_paths.py
  tests/test_property_config.py -q` → 0 failed; `python -m pytest tests/test_api_contract.py -q`
  → 0 failed; `python -m pytest tests/test_ui_a11y_e2e.py -q` → 0 failed; `ruff check .` →
  clean; `mypy --config-file mypy.ini step_pipeline/ui_server.py step_pipeline/snapshot.py
  step_pipeline/stats.py step_pipeline/dispatcher.py` → Success.
- Прогон: `python -m pytest tests/test_property_plan.py tests/test_property_paths.py tests/test_property_config.py tests/test_api_contract.py -q` → exit 0
- Прогон: `python -m pytest tests/test_ui_a11y_e2e.py -q` → exit 0
- Готово = ветвевое покрытие считается и пороги по модулям стоят в CI; типизация (dev)
  проходит на четырёх модулях; property-тесты и контрактные тесты API зелёные и ловят поломку
  (проверено откатом одной схемы); e2e UI с axe (или согласованный статический аудит) зелёный.
- Риск: normal
- Стоп, если порог покрытия или типизация заставляет переписать работающий код движка или
  ослабить существующий тест: порог ставится по факту, а не наоборот; в отчёт — список
  исключений с причиной.

### S8. Документация, гигиена и выпуск 0.69.0 с раскаткой движка по реестру (1 дн) `pipeline`

- Цель: документация описывает фактическое устройство (0.69.0, актуальные размеры и тесты,
  таблица переходов, контракт, индекс), репозиторий вычищен, версия 0.69.0 выпущена и движок
  раскатан по всем проектам реестра.
- Замер основания: `docs/ARCHITECTURE.md:5` утверждает «0.28.5, 1016 тестов, gate.py — 6432
  строки»; `docs/CONTEXT.md:5` — «Обновлён 2026-11-16»; в шаблоне
  `step_pipeline/templates/scaffold/python-web/.ruff_cache` лежит в рабочем дереве (в git не
  отслеживается, 15.12.2026); `git count-objects -v` — 6 786 loose-объектов; в этой волне
  движок менялся (S2, S4, S5, S6) — без `setup --upgrade` копии в проектах останутся на
  0.66.0 и маркер `ENGINE.sha256` разойдётся.
- Файлы: `docs/ARCHITECTURE.md`, `docs/CONTEXT.md`, `README.md`, `CHANGELOG.md`,
  `step_pipeline/plugin.yaml`, `step_pipeline/templates/scaffold/python-web/`,
  `tests/test_manifest_hygiene.py`.
- Что сделать:
  - `docs/ARCHITECTURE.md`: состояние 0.69.0, фактические числа (тесты, строки `gate.py`/
    `snapshot.py`/`ui_server.py`), новые разделы — «Наблюдаемость панели (`/api/metrics`)»,
    «Контракт плагин↔движок (`contract.json`)», «Индекс артефактов», обновлённая таблица
    переходов из S3;
  - `docs/CONTEXT.md`: §6/§7/§9 — что сделано волной 25–27 и какие грабли добавились (кэш
    снимка и reconnect, watcher, `jobs`, owner-подтверждение, `contract.json`, `--snapshot`,
    индекс по mtime), «Обновлён 15.12.2026»; `README.md` — новые возможности панели и команда
    замера `tools/panel_bench.py`; `CHANGELOG.md` — секция 0.69.0;
  - гигиена: удалить `step_pipeline/templates/scaffold/python-web/.ruff_cache` из рабочего
    дерева; расширить `tests/test_manifest_hygiene.py` проверкой, что `.ruff_cache` и
    `__pycache__` не попадают в индекс шаблона; `git gc` — локальная операция, в коммит не
    входит, в отчёте строка «loose-объектов до/после»;
  - выпуск: версия 0.69.0 в `plugin.yaml`, секция `CHANGELOG.md`, полный `python -m pytest`,
    `ruff check .`, `hermes plugins validate step_pipeline`, коммит, тег `v0.69.0`,
    `git push origin v0.69.0`, `gh release create v0.69.0`;
  - синхронизировать установленную копию плагина; раскатать движок по реестру: по каждому
    проекту реестра панели `hermes pipeline setup --upgrade --project <путь> --yes` (этот
    проект — первым), затем в каждом `hermes pipeline doctor` — без дрейфа версии;
  - `tools/panel_bench.py` на этом дереве — итоговая строка холодного снимка < 1,5 с в отчёт
    шага.
- Тесты/гейты: `python -m pytest` → 0 failed (полный прогон, ~50–65 мин на этом хосте,
  фоном); `ruff check .` → clean; `hermes plugins validate step_pipeline` → passed.
- Прогон: `ruff check .` → exit 0
- Прогон: `hermes plugins validate step_pipeline` → exit 0, вывод содержит "Validation passed"
- Прогон: `hermes pipeline doctor` → exit 0
- Готово = версия 0.69.0 в `plugin.yaml` и `CHANGELOG.md`, тег `v0.69.0` и GitHub Release
  опубликованы, полный pytest зелёный, установленная копия и движок всех проектов реестра на
  0.69.0, в каждом `doctor` без дрейфа версии и `ENGINE.sha256` сходится,
  `docs/ARCHITECTURE.md`/`docs/CONTEXT.md` актуальны, `.ruff_cache` из шаблона убран.
- Риск: normal
- Стоп, если у проекта реестра идёт шаг (живой замок тика или карточка шага не в терминальном
  статусе): раскатка этого проекта откладывается до закрытия шага (правило «одно дерево — один
  шаг», план 17 S8), список отложенных — в отчёт шага; если `doctor` после раскатки называет
  дрейф — раскатка считается незавершённой.

## Что НЕ входит в план

- Панель P0 (план 25) и UX/адаптивность P1 (план 26): закрыты до этого плана; здесь только
  наблюдаемость и инженерное качество.
- Постоянный stdio-воркер движка: отклонён в S2 — одного batched-запроса `--snapshot`
  достаточно, процесс-долгожитель усложняет замок тика и совместимость со старой копией.
- Полная декомпозиция `gate.py` до < 3 тыс. строк за один план: S4 — первый срез
  (журнал/git) и вынос экрана шага из `snapshot.py`; остальные зоны (решения, карточки,
  уведомления) — следующий план после замера и с бюджетом S3.
- «Требует внимания» в панели и остальные UX-правки — план 26; здесь не дублируются.
- P3 (продукт, после P0–P2, отдельный план-разведка; в этой волне план 28 не создаётся):
  - шаблоны и пресеты процесса в `pipeline.json` (по мотивам LoopForge/Spec Kit);
  - уровни автономии и классы решений владельца (по мотивам andon), ревьюер на другой
    модели/провайдере, ретро-предложения по метрикам;
  - инлайн-ревью диффа и опциональный PR-поток, «Needs you»-инбокс, бюджет/стоимость по плану
    и шагу (данные токенов уже есть в диспетчере);
  - изоляция ревью в git worktree и отдельный эксперимент параллельных шагов с merge-очередью,
    граф зависимостей шагов (ADR 0001: параллельные шаги без worktree не вводить);
  - удалённый/мобильный доступ только с токеном/HTTPS-прокси/Tailscale, интерактивные кнопки
    Telegram.
- Второй сканер симптомов, новые роли (ролей уже девять), замена детерминированного стража
  LLM-оркестратором — нет.
- Правка `pipeline.json` (в том числе `driven_plans`, `profiles`) и планов 1–24 — решение
  владельца, этот план их не трогает.

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 16.12.2026 | S1 (и предупреждения о медленных запросах) | a4647c129f3294812078f6d5dcd2c5b4d09aaa47 | ревью `reviewer` — APPROVE (`docs/reviews/27-S1.md`, коммит `a4647c129f3294812078f6d5dcd2c5b4d09aaa47`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 48 с; объём: 3 файлов (вне постановки: 0) | ЗАКРЫТ |
| 17.12.2026 | S2 (: один запуск движка на снимок, холодный снимок < 1,5 с) | e4d120e45be573586d4acae28089a775ace7f4ca | ревью `reviewer` — APPROVE (`docs/reviews/27-S2.md`, коммит `e4d120e45be573586d4acae28089a775ace7f4ca`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 1 мин 41 с; объём: 4 файлов (вне постановки: 1: tests/test_ui_server.py); числовая цель «Готово =» < 1,5 с не подтверждена (лучший замер 9000 мс, `docs/reviews/27-S2.md`), отложена ответом A на Q-2 (`docs/reviews/plan-27-questions.md`) | ЗАКРЫТ |
| 23.12.2026 | S3 (Бюджет размера файлов и функций в CI и таблица переходов движка) | cadbde6e7286759b9e0d7fdda9b447c82e3049d2 | ревью `reviewer` — APPROVE (`docs/reviews/27-S3.md`, коммит `cadbde6e7286759b9e0d7fdda9b447c82e3049d2`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 1 мин 7 с; объём: 5 файлов (вне постановки: 0) | ЗАКРЫТ |
| 23.12.2026 | S4 (Декомпозиция срезами: журнал и git из , экран шага из) | c3bb582bed7b998aa9193d8493641fc23a282282 | ревью `reviewer` — APPROVE (`docs/reviews/27-S4.md`, коммит `c3bb582bed7b998aa9193d8493641fc23a282282`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 5 мин 22 с; объём: 2 файлов (вне постановки: 0) | ЗАКРЫТ |
| 23.12.2026 | S5 (Индекс артефактов по mtime: снимок и метрики цикла не перечитывают весь архив) | f1a006625a83f6527032bdde42f180f79f5df04f | ревью `reviewer` — APPROVE (`docs/reviews/27-S5.md`, коммит `f1a006625a83f6527032bdde42f180f79f5df04f`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 34 с; объём: 6 файлов (вне постановки: 0) | ЗАКРЫТ |
| 25.12.2026 | S6 (Один машинный контракт плагин↔движок и координация с идущим тиком) | 5018133e0bafa4a65c43eb98abf3c0941b9d6eca | ревью `reviewer` — APPROVE (`docs/reviews/27-S6.md`, коммит `5018133e0bafa4a65c43eb98abf3c0941b9d6eca`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 45 с; объём: 3 файлов (вне постановки: 0) | ЗАКРЫТ |
| 26.12.2026 | S7 (Качество: ветвевое покрытие по модулям, типизация (dev), property-тесты, контрактные тесты API, e2e UI + axe) | f9f608656a194c7d1c0c10166b8477db80bc1b88 | ревью `reviewer` — APPROVE (`docs/reviews/27-S7.md`, коммит `f9f608656a194c7d1c0c10166b8477db80bc1b88`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 1 мин 37 с; объём: 3 файлов (вне постановки: 0) | ЗАКРЫТ |
| 26.12.2026 | S8 (Документация, гигиена и выпуск 0.69.0 с раскаткой движка по реестру) | bc8d06a4aeb36975d2b5ee825ef7f38317e296b2 | ревью `reviewer` — APPROVE (`docs/reviews/27-S8.md`, коммит `bc8d06a4aeb36975d2b5ee825ef7f38317e296b2`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 3/3, 5 мин 41 с; объём: 1 файлов (вне постановки: 0) | ЗАКРЫТ |
