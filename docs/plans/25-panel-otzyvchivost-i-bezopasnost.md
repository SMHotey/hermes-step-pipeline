# План 25. Панель: отзывчивость и безопасность — SSE без пересборки, фоновые задания, дешёвые запросы, guard

> Дата: 15.12.2026. Основание: полный аудит 0.66.0
> (`docs/reports/2026-12-15_analiz-plagina-0.66.md`, замеры 15.12.2026) и перепроверка кода
> 0.66.0: `step_pipeline/ui_server.py` 3 793 строки, `snapshot.py` 2 549, `stats.py` 1 290,
> `dispatcher.py` 404; `ruff check .` чистый, тестов собрано 2 220 (`pytest --collect-only`,
> 15.12.2026), HEAD `8e1587a`, версия 0.66.0. Смежные планы: 24 (закрыт), 19 (S11 — нагрузка
> панели), 15 (очередь планов), 26 (UX и адаптивность — после этого плана), 27 (архитектура
> и качество — после 26). Это первая волна P0: простая вкладка не запускает движок, долгие
> действия не держат HTTP, горячие запросы отвечают из кэша, GET закрыт тем же guard, что POST.

Конституция: docs/CONSTITUTION.md, 10 пунктов. План отвечает: п.1 (план файлом в git), п.2
(закрытый шаг имеет дату, коммит и прогоны), п.3 (любое ожидание и отказ называются
человеческим языком), п.5 (страж детерминирован: кэш и guard — код, не мнение модели), п.6
(разведка до решения), п.7 (гейты — команды и замеры), п.9 (новых зависимостей нет: только
stdlib), п.10 (правки после утверждения — через ревью).

## Цель

Открытая вкладка панели в простое не запускает движок (0 запусков в час) и потребляет < 2 %
ядра; переподключение EventSource в пределах `SNAPSHOT_MAX_AGE` не пересобирает снимок; все
SSE-подписчики делят один watcher отпечатка; клик «Тик» и остальные долгие действия отвечают
< 200 мс и идут фоновыми заданиями с прогрессом и хвостом лога; `/api/step` тёплый < 80 мс и
отдаёт 304 при неизменных источниках, `/api/dispatcher` холодный < 300 мс, `/api/projects`
не блокируется на пересборке; `/` и JSON отдаются с gzip; GET и POST проходят один guard
(`Host`, `Origin`, `Sec-Fetch-Site`), и сервер не стартует на не-loopback адресе. Замеры «до»
и «после» лежат в `docs/reports/` и получены одной командой на одном стенде.

## Контекст

Что уже есть (проверено чтением 15.12.2026):

- `snapshot.snapshot()` кэширует снимок по отпечатку и собирает его на ключ в одиночку
  (`_INFLIGHT`) — `step_pipeline/snapshot.py:1844`; кэш на `CACHE_TTL = 2.5 с`
  (`snapshot.py:82`), а `max_age=None` в `snapshot()` означает именно `CACHE_TTL`
  (`snapshot.py:2503`).
- SSE-поток `_events` (`step_pipeline/ui_server.py:2920`): первый кадр и пересборка зовут
  `_snapshot_with_version(..., ttl=None)` (`ui_server.py:2946`, `ui_server.py:2969`); поток
  живёт `EVENTS_MAX_SECONDS = 25` (`ui_server.py:209`) и закрывается, EventSource
  переподключается; в цикле каждого соединения свой `snap.fingerprint` раз в
  `EVENTS_POLL = 0.5 с` (`ui_server.py:2962`, `ui_server.py:207`), пересборка не чаще
  `EVENTS_MIN_BUILD = 3.0` (`ui_server.py:216`). В браузере `visibilitychange`
  (`step_pipeline/ui/index.html:4434`) гасит только таймер, EventSource не закрывает;
  поток открывается в `startEvents` (`ui/index.html:3913`).
- Долгие действия синхронны: `act_tick` (`ui_server.py:360`) зовёт `_run_engine(state,
  "--run", ...)` с `timeout=900` (`ui_server.py:347`) и затем ещё `snap.snapshot`
  (`ui_server.py:376`); `act_dispatcher` (`ui_server.py:467`) — движок и `hermes kanban` с
  таймаутами 180–900 с; `act_update` (`ui_server.py:1432`) — сеть и установка; мастер
  `_post_setup` (`ui_server.py:3207`). Образец фонового жеста уже есть — `_start_gesture`
  (`ui_server.py:569`): daemon-поток, немедленный ответ, состояние в снимке. В браузере
  `panelBusy` (`ui/index.html:1081`, `1962`) гасит все кнопки до ответа.
- Запросы панели: `/api/step` (`ui_server.py:3052`) на каждый запрос зовёт
  `snapshot.step_detail` (`snapshot.py:1816`) с двумя `git show` в `_git_show`
  (`snapshot.py:1493`, вызовы на строках 1507–1511), кэша и ETag нет; `/api/dispatcher`
  (`dispatcher.py:291`, кэш 15 с — `dispatcher.py:53`) читает весь `task_runs` без фильтра
  (`dispatcher.py:146`), `_token_stats` делает два сканирования `sessions` на профиль
  (`dispatcher.py:261–270`); `/api/projects` (`ui_server.py:2603`) держит `projects_cache`
  только на `CACHE_TTL = 2.5 с` и пересобирает синхронно; `stats.cycle_metrics`
  (`stats.py:703`) зовётся в холодной сборке (`snapshot.py:2432`) без кэша.
- Скин: `_snapshot_with_version` (`ui_server.py:2835`) разбирает и снова собирает JSON ~200 КБ
  (`json.loads` + `json.dumps`), `ui_sha` читает и хеширует 256 КБ `ui/index.html` на каждый
  вызов (`ui_server.py:143`), `plugin_version` читает манифест (`ui_server.py:133`); `/`
  отдаётся без ETag и gzip (`ui_server.py:2989`), ETag/304 есть только у `/api/snapshot`
  (`ui_server.py:3005–3010`).
- Безопасность: `_local_only` проверяет только `client_address` (`ui_server.py:2395`);
  `_guard_post` (`ui_server.py:2398`) проверяет Content-Type, `Origin`, `Sec-Fetch-Site` и
  метку панели, но не `Host`; `/api/snapshot` (`ui_server.py:2996`), `/api/health`
  (`ui_server.py:3045`) и `/` (`ui_server.py:2989`) `_local_only` не вызывают; `--host`
  (`step_pipeline/cli.py:131`) уходит прямо в `ThreadingHTTPServer` (`ui_server.py:3741`).
- Замеры аудита 15.12: холодный снимок 5,1–5,7 с (3 запуска движка); тёплый ~38 мс;
  `fingerprint` 37,8–52,9 мс за вызов (~1 100 `stat`); `/api/step` 0,34–0,54 с; `/api/dispatcher`
  1,6–2,0 с; `/api/projects` ~0,23 с на тёплом кэше; HTML 255 805 байт и снимок ~199 КБ без
  сжатия; простой одной вкладки — ~120–130 пересборок в час, ~370–390 запусков движка в час,
  18–20 % ядра.

Чего нет: воспроизводимой команды замера панели в репозитории; кэша и ETag у `/api/step`;
stale-while-revalidate у `/api/projects`; реестра фоновых заданий; единого guard на GET.
Живая панель на 127.0.0.1:8770 в аудите работала из установленной копии 0.62.0 — её
поведение не считается истиной для кода 0.66.0.

## Разведка

Артефакт: **`docs/research/25-prior-art.md`** (разведка 15.12.2026: чем убрать пересборку
снимка на reconnect, сделать долгие действия фоновыми, удешевить горячие запросы и закрыть
GET guard-ом; кандидатов 11). Гейт: `python .pipeline/scout_report.py
docs/research/25-prior-art.md` → PASS.

| Кандидат | Ссылка | Звёзды | Дата коммита | Лицензия | Что даёт | Стоимость, дн | Вердикт |
|---|---|---|---|---|---|---|---|
| `ui_server._events` | `step_pipeline/ui_server.py:2920` | свой код | 2026-12-15 | MIT | поток и кадры; меняем первый кадр на кэш и выносим отпечаток в watcher | 0.6 | форкаем |
| `snapshot.snapshot` | `step_pipeline/snapshot.py:1844` | свой код | 2026-12-15 | MIT | кэш по отпечатку и `_INFLIGHT` уже готовы | 0.3 | форкаем |
| `ui_server._start_gesture` | `step_pipeline/ui_server.py:569` | свой код | 2026-12-15 | MIT | образец фонового жеста для реестра заданий | 0.6 | форкаем |
| `dispatcher._cards`/`_token_stats` | `step_pipeline/dispatcher.py:120` | свой код | 2026-12-15 | MIT | SQL и кэш; фильтр по нетерминальным карточкам и mtime | 0.5 | форкаем |
| `ui_server._guard_post` | `step_pipeline/ui_server.py:2398` | свой код | 2026-12-15 | MIT | проверки Origin/Sec-Fetch-Site; добавляем Host и все GET | 0.4 | форкаем |
| `snapshot._git_show` | `step_pipeline/snapshot.py:1493` | свой код | 2026-12-15 | MIT | текст коммита; кэш по sha и ETag экрана шага | 0.4 | форкаем |
| `stats.cycle_metrics` | `step_pipeline/stats.py:703` | свой код | 2026-12-15 | MIT | расчёт метрик; кэш по отпечатку в снимке | 0.2 | форкаем |
| Tencent/LoopForge | https://github.com/Tencent/LoopForge | ~6,7k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея human-gate; код не берём | 0 | своё |
| BloopAI/vibe-kanban | https://github.com/BloopAI/vibe-kanban | ~29k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея отклика вкладок; чужой UI-стек несовместим | 0 | своё |
| LangGraph/Temporal/Prefect | https://github.com/langchain-ai/langgraph | 46k/25k/24k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея реестра долгих операций; хватает потока и словаря в `State` | 0 | своё |
| mitaku/andon | https://github.com/mitaku/andon | ~0,2k (обзор 15.12.2026) | 2026-12-15 | не проверялась | идея классов решений; это P3 | 0 | своё |

Решение: go — всё своим кодом на stdlib: форкаем собственные механизмы, внешние проекты дают
только идеи и их код не берётся (п.9 конституции).

Лицензии кандидатов: своего кода достаточно (MIT); внешние кандидаты не проверялись и не
берутся — ни их текст, ни их код.

Правки по разведке: 2 — (1) фоновые действия включаются полем `async: true` в теле запроса,
а не сменой умолчания POST: старые клиенты и 213 тестов `tests/test_ui_server.py` сохраняют
прежний синхронный контракт (инвариант совместимости API); (2) сервер с `--host` вне петли не
стартует, а не получает режим токена: инвариант «UI слушает только localhost», удалённый
доступ с токеном — P3.

## Допущения

1. Базовая линия меряется скриптом `tools/panel_bench.py` на реальном дереве (21 план, 386
   отчётов) и сохраняется JSON; цифры аудита 15.12 — ориентир, при расхождении главнее замер
   S1. «После» меряется тем же скриптом на том же хосте и той же командой.
2. Цель «холодный снимок < 2,5 с» в этом плане упирается в три запуска движка; остаток
   снимает объединённый режим `gate.py --snapshot --json` из плана 27 S2 (цель < 1,5 с). S6
   фиксирует фактическое «после» и разрыв до цели; цель не отменяется, а передаётся плану 27.
3. Фоновые действия включаются полем `"async": true` в теле `POST /api/action` и
   `POST /api/setup`; без поля ответ прежний (синхронный). Страница панели всегда шлёт
   `async: true`. Это совместимое расширение контракта, а не смена умолчания.
4. Один watcher отпечатка живёт на процесс панели, опрашивает активные ключи раз в 1 с и
   будит подписчиков `threading.Condition`; новых зависимостей нет.
5. `gzip` включается при `Accept-Encoding: gzip`; тестовые клиенты, читающие JSON, обязаны
   учитывать `Content-Encoding` (urllib не разжимает автоматически) — это правка тест-хелпера,
   а не отключение сжатия.
6. План 26 (UX) начинается только после принятия и выпуска этого плана: он правит те же
   `step_pipeline/ui_server.py`, `step_pipeline/ui/index.html`, `step_pipeline/snapshot.py`.
7. План 23 S6 (коммит `8e1587a`, 0.66.0) закрыт кодом, а строка журнала S6 в плане 23 ещё
   «открыт» — прошлый план здесь не правится; новый план начинается с номера 25.
8. Движок (`.pipeline/` в проектах) этим планом не меняется: правятся модули плагина
   (`ui_server.py`, `snapshot.py`, `stats.py`, `dispatcher.py`, `cli.py`), поэтому
   `hermes pipeline setup --upgrade` потребителям не требуется.

## Шаги

### S1. Базовая линия панели: скрипт замера и зафиксированные цифры «до» (0.5 дн) `pipeline`

- Цель: до правок панели есть воспроизводимый замер её стоимости — холодный и тёплый снимок,
  отпечаток, `/api/step`, `/api/dispatcher`, `/api/projects`, простой SSE, размеры ответов — и
  отчёт с цифрами «до».
- Замер основания: аудит 15.12 дал холодный снимок 5,1–5,7 с (3 запуска движка), `fingerprint`
  37,8–52,9 мс, `/api/step` 0,34–0,54 с, `/api/dispatcher` 1,6–2,0 с, простой одной вкладки
  ~120–130 пересборок в час (`ui_server.py:2946`, `snapshot.py:2503`, `ui_server.py:209`);
  воспроизводимой команды замера в репозитории нет, есть только `tools/tick_latency.py` для
  тика.
- Файлы: `tools/panel_bench.py`, `tests/test_panel_bench.py`,
  `docs/reports/2026-12-15_panel-baseline.md`, `docs/reports/2026-12-15_panel-baseline.json`,
  `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `tools/panel_bench.py --root <путь> [--out <json>]`: замеры `time.perf_counter()` —
    `snapshot.snapshot(max_age=0)`, `snapshot.snapshot(max_age=60)`,
    `snapshot.fingerprint(root, ...)`, `snapshot.step_detail(root, plan, step)`,
    `dispatcher.build(rows)`, `stats.cycle_metrics(root, cfg)`, размеры `ui/index.html` и
    `/api/snapshot`; отдельно — счётчик сборок снимка и запусков движка за 60 с простоя на
    `ui_server.make_server` с подменённым счётчиком (`snapshot._build_snapshot`), число сборок
    при трёх подряд открытиях `/api/events`; повтор 2–3 раза, в JSON — лучшее/типичное;
  - JSON: `cold_snapshot_ms`, `warm_snapshot_ms`, `fingerprint_ms`, `step_ms`,
    `dispatcher_ms`, `projects_ms`, `stats_ms`, `html_bytes`, `snapshot_bytes`,
    `idle_builds_per_min`, `idle_engine_runs_per_min`, `reconnect_builds`; markdown-отчёт —
    таблица «до» этими же числами, дата, хост, команда и `git rev-parse --short HEAD`;
  - тест на временном проекте строит сервер через `ui_server.make_server` и проверяет форму
    JSON и что bench завершается без исключений; порогов по миллисекундам в тесте нет (флак
    на нагруженном хосте), проверяется только что `reconnect_builds >= 0`: «до» фиксирует
    отчёт S1, «после» — тест `tests/test_panel_perf.py` S6.
- Тесты/гейты: `python -m pytest tests/test_panel_bench.py -q` → 0 failed (три случая: JSON
  содержит все ключи и числа ≥ 0; `reconnect_builds` — целое ≥ 0; повторный запуск даёт
  те же ключи); `python -m pytest tests/test_stats.py tests/test_dispatcher.py -q` → 0 failed;
  `ruff check .` → clean.
- Прогон: `python tools/panel_bench.py --root . --out docs/reports/2026-12-15_panel-baseline.json` → exit 0
- Готово = скрипт замера лежит в `tools/`, отчёт «до» фиксирует цифры на этом хосте, JSON
  сохранён, тест проверяет форму JSON и ключи и остаётся зелёным после S2.
- Риск: low
- Стоп, если замер расходится с аудитом больше чем в два раза: в отчёт пишутся фактические
  цифры и причина расхождения, под отчёт ничего не подгоняется.

### S2. SSE: первый кадр из кэша снимка, один watcher отпечатка, поток закрывается в скрытой вкладке (1.5 дн) `pipeline`

- Цель: переподключение EventSource не пересобирает снимок и не запускает движок; все
  подписчики делят один фоновый watcher отпечатка; поток живёт 5 минут и закрывается, когда
  вкладка скрыта.
- Замер основания: первый кадр и пересборка в `_events` идут с `ttl=None`
  (`ui_server.py:2946`, `ui_server.py:2969`), а `snapshot()` при `max_age=None` берёт
  `CACHE_TTL = 2.5 с` (`snapshot.py:2503`, `snapshot.py:82`); поток живёт 25 с
  (`ui_server.py:209`) — каждый reconnect стоит три процесса движка; в цикле каждого
  соединения свой `snap.fingerprint` раз в 0,5 с (`ui_server.py:2962`);
  `visibilitychange` в `ui/index.html:4434` гасит только таймер, EventSource не закрывается.
- Файлы: `step_pipeline/ui_server.py`, `step_pipeline/ui/index.html`,
  `tests/test_ui_events_lifecycle.py`, `tests/test_ui_server.py`, `docs/CONTEXT.md`,
  `CHANGELOG.md`.
- Что сделать:
  - `_events`: первый кадр и кадр по изменению собирать через
    `_snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)` — кэш снимка сам
    инвалидируется отпечатком, поэтому реальное изменение приходит кадром, а reconnect в
    пределах 60 с движок не запускает;
  - один watcher на сервер (`_FingerprintWatcher` в `ui_server.py`): раз в 1 с считает
    отпечаток по активным ключам `(проект, план, предпросмотр, борда)` через
    `snap.fingerprint`, будит подписчиков `threading.Condition`; SSE-соединения отпечаток
    сами не считают, ждут сигнала и сравнивают отпечаток ключа; watcher стартует лениво при
    первом подписчике, останавливается при `close_server` и когда подписчиков нет;
  - `EVENTS_MAX_SECONDS` поднять до 300 с, `EVENTS_PING_SECONDS` оставить 10 с; пересборка на
    изменение — не чаще `EVENTS_MIN_BUILD`;
  - `ui/index.html`: при `document.hidden` закрывать поток (`stream.close(); stream = null`),
    на возврате — `startEvents()`; пока вкладка скрыта, поток не переоткрывается;
  - тесты `tests/test_ui_server.py` не удаляются: проверка «изменение на диске приходит
    кадром» остаётся, `open_events` ждёт кадр от watcher.
- Тесты/гейты: `python -m pytest tests/test_ui_events_lifecycle.py -q` → 0 failed (пять
  случаев: два последовательных открытия `/api/events` в пределах TTL дают один
  `_build_snapshot`; изменение файла приходит кадром в пределах 5 с; два подписчика не
  увеличивают число вызовов `snap.fingerprint` сверх одного на тик watcher;
  `EVENTS_MAX_SECONDS >= 300`; на скрытой вкладке поток закрывается); `python -m pytest
  tests/test_ui_server.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_ui_events_lifecycle.py -q` → exit 0
- Готово = reconnect EventSource в пределах `SNAPSHOT_MAX_AGE` не запускает движок; watcher
  один на сервер; поток живёт 5 минут; скрытая вкладка закрывает поток; событие изменения
  приходит кадром.
- Риск: normal
- Стоп, если тест `test_tick_pushes_event_with_new_card` или любой тест об изменении на диске
  падает: чинится watcher, ослабление проверки запрещено; в отчёт шага — тайминги получения
  кадра.

### S3. Фоновые задания: долгие действия отвечают 202 и `job_id`, лог и прогресс видны в снимке (2 дн) `pipeline`

- Цель: «Тик», операции диспетчера, обновление плагина и тяжёлые шаги мастера отвечают
  немедленно и выполняются в фоне; страница гасит только свою кнопку и видит статус, прогресс
  и хвост лога; старые клиенты без `async` работают по-прежнему.
- Замер основания: `act_tick` держит HTTP до конца `gate.py --run` с `timeout=900`
  (`ui_server.py:360`, `ui_server.py:347`) и затем ещё собирает снимок (`ui_server.py:376`);
  `act_dispatcher` синхронно зовёт движок и `hermes kanban` с таймаутами 180–900 с
  (`ui_server.py:467`); `act_update` — сеть и установка (`ui_server.py:1432`); `_post_setup`
  — шаг мастера (`ui_server.py:3207`); в браузере `panelBusy` гасит все кнопки
  (`ui/index.html:1081`, `1962`). Образец фонового жеста — `_start_gesture`
  (`ui_server.py:569`).
- Файлы: `step_pipeline/ui_server.py`, `step_pipeline/ui/index.html`, `tests/test_ui_jobs.py`,
  `tests/test_ui_server.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `State.jobs: dict[str, dict]` и `start_job(state, action, label, fn) -> dict`: поля задания
    `id`, `action`, `label`, `started_at`, `status` (`running`/`done`/`failed`), `progress`
    (строка «какой шаг идёт»), `log` (хвост ≤ 50 строк), `result` (краткий итог), `error`;
    задание пишет строки хода в лог и удаляется из списка через 10 минут после окончания;
  - `POST /api/action` и `POST /api/setup` при `"async": true` в теле запускают `act_tick`,
    `act_dispatcher`, `act_update` и тяжёлые шаги `_post_setup` (кроме `detect` — он быстрый)
    фоновым заданием и отвечают `202 {"ok": true, "started": true, "job_id": "..."}` до
    вызова движка; без `async` — прежний синхронный путь и прежний ответ;
  - защита от дубля: пока по ключу `(проект, action)` висит задание, второй запуск получает
    `409 {"ok": false, "error": "...", "job_id": "..."}`; `tick` не запускается, пока идёт
    любой `tick` того же проекта;
  - снимок отдаёт `jobs` (активные и недавние задания проекта);
  - `ui/index.html`: долгие действия шлют `async: true`, блокируют только свою кнопку (локальный
    признак вместо общего `panelBusy` на время задания), показывают прогресс и хвост лога из
    `jobs` кадров, после завершения — тост с итогом и сброс ETag; `panelBusy` остаётся для
    коротких действий.
- Тесты/гейты: `python -m pytest tests/test_ui_jobs.py -q` → 0 failed (шесть случаев: `tick` с
  `async` отвечает 202 и `job_id` меньше чем за 2 с на стенде с медленной заглушкой движка;
  задание видно в `/api/snapshot` как `running`, затем `done`; второй `async`-тик того же
  проекта получает 409; `dispatcher` и `update` идут через тот же реестр; шаг мастера с
  `async` отвечает 202 и отдаёт лог; POST без `async` возвращает прежний синхронный ответ с
  `stdout`); `python -m pytest tests/test_ui_server.py tests/test_ui_overview_plans.py
  tests/test_ui_control.py -q` → 0 failed; `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_ui_jobs.py -q` → exit 0
- Готово = клик «Тик» и остальные долгие действия отвечают < 200 мс с `job_id`; прогресс и
  хвост лога видны в панели; двойной запуск одного действия получает 409; POST без `async`
  не изменил контракт.
- Риск: normal
- Стоп, если существующий тест панели приходится менять по смыслу ответа, а не по ожиданию
  фонового завершения: остановиться и вынести несовместимость в отчёт — контракт API ломать
  без шага миграции нельзя.

### S4. Дешёвые запросы: кэш и ETag для `/api/step`, SQL диспетчера, stale-while-revalidate `/api/projects`, gzip и ETag `/` (1.5 дн) `pipeline`

- Цель: экраны панели не ждут тяжёлых сборок: `/api/step` отвечает из кэша и 304 при
  неизменных источниках, `/api/dispatcher` холодно < 300 мс, `/api/projects` не блокируется на
  пересборке, `/` и JSON сжимаются gzip, метрики цикла и хэши UI не пересчитываются на каждый
  вызов.
- Замер основания: `/api/step` (`ui_server.py:3052`) на каждый запрос зовёт `_git_show` с
  двумя `git show` (`snapshot.py:1903`, `snapshot.py:1507–1511`), кэша и ETag нет;
  `/api/dispatcher` (`dispatcher.py:291`, TTL 15 с) читает весь `task_runs`
  (`dispatcher.py:146`) и дважды сканирует `sessions` на профиль (`dispatcher.py:261–270`);
  `/api/projects` (`ui_server.py:2603`) держит кэш 2,5 с (`snapshot.py:82`) и пересобирает
  синхронно; `stats.cycle_metrics` (`stats.py:703`) зовётся в холодной сборке
  (`snapshot.py:2432`) без кэша; `_snapshot_with_version` (`ui_server.py:2835`) делает
  `json.loads` + `json.dumps` 200 КБ; `ui_sha`/`plugin_version` (`ui_server.py:143`, `133`)
  читают файлы на каждый вызов; `/` отдаётся без ETag и gzip (`ui_server.py:2989`).
- Файлы: `step_pipeline/ui_server.py`, `step_pipeline/snapshot.py`, `step_pipeline/stats.py`,
  `step_pipeline/dispatcher.py`, `tests/test_panel_cache.py`, `tests/test_ui_server.py`,
  `tests/test_dispatcher.py`, `tests/test_stats.py`, `docs/CONTEXT.md`, `CHANGELOG.md`.
- Что сделать:
  - `/api/step`: кэш в `State` по ключу `(проект, план, шаг, отпечаток источников)` (плана,
    постановки, отчёта ревью, борды, HEAD) + `ETag`/304; `snapshot._git_show` кэширует
    результат по `(root, sha)` в памяти процесса — при неизменном sha `git show` не
    вызывается;
  - `dispatcher._cards`: одним запросом `task_runs` только по id нетерминальных карточек с
    последней попыткой на карточку (`WHERE task_id IN (...) AND id IN (SELECT MAX(id) ...
    GROUP BY task_id)`), кэш ответа по `mtime` `kanban.db`; `_token_stats` — кэш по `mtime`
    `state.db` профиля;
  - `/api/projects`: stale-while-revalidate — при наличии прошлого ответа он отдаётся сразу,
    обновление идёт одним фоновым потоком (флаг в `State`, без дублей); первый запрос без кэша
    собирает синхронно;
  - `stats.cycle_metrics` кэшируется в `snapshot` по отпечатку — один расчёт на отпечаток;
  - `_snapshot_with_version` собирает словарь один раз: `version`/`ui_sha` подставляются до
    единственной сериализации, повторного `json.loads`+`json.dumps` нет; `ui_sha` и
    `plugin_version` кэшируются по `(mtime, size)`;
  - `/` получает `ETag`/304 и `Cache-Control: no-cache`; для HTML и JSON при
    `Accept-Encoding: gzip` тело сжимается `gzip.compress`, добавляются `Content-Encoding:
    gzip` и `Vary: Accept-Encoding`; без заголовка ответ как раньше; тест-хелпер чтения
    ответов разжимает gzip.
- Тесты/гейты: `python -m pytest tests/test_panel_cache.py -q` → 0 failed (шесть случаев:
  второй запрос `/api/step` без изменения источников даёт 304 и ноль новых `git show`;
  изменение отчёта ревью сбрасывает кэш; `/api/dispatcher` не читает `task_runs` терминальных
  карточек — проверка по SQL и тестовой базе; `/api/projects` со старым кэшем отвечает сразу
  и обновляет в фоне; gzip для `/` и `/api/snapshot` даёт меньшее тело и читается обратно;
  `ui_sha` не перечитывает файл при неизменном `mtime`); `python -m pytest
  tests/test_ui_server.py tests/test_dispatcher.py tests/test_stats.py -q` → 0 failed;
  `ruff check step_pipeline` → clean.
- Прогон: `python -m pytest tests/test_panel_cache.py -q` → exit 0
- Готово = `/api/step` < 80 мс тепло и 304 при неизменных источниках; `/api/dispatcher`
  холодно < 300 мс; `/api/projects` не ждёт пересборку; `/` и JSON отдают gzip; двойной
  сериализации снимка нет.
- Риск: normal
- Стоп, если gzip ломает существующие тесты ответов (тело читают как JSON без учёта
  `Content-Encoding`): чинить тест-хелпер, а не отключать сжатие; в отчёт — список таких мест.

### S5. Единый guard на GET и POST: Host, Origin, Sec-Fetch-Site и отказ стартовать вне петли (1 дн) `pipeline`

- Цель: панель закрыта от DNS-rebinding и чужих страниц на всех маршрутах: чужой
  `Host`/`Origin` не получает ни снимок, ни файл, ни страницу, ни `/api/health`, а `--host` вне
  петли не поднимает сервер.
- Замер основания: `_local_only` смотрит только `client_address` (`ui_server.py:2395`);
  `_guard_post` проверяет Content-Type, `Origin`, `Sec-Fetch-Site` и метку панели
  (`ui_server.py:2398`), но не `Host`; `/api/snapshot` (`ui_server.py:2996`), `/api/health`
  (`ui_server.py:3045`) и `/` (`ui_server.py:2989`) `_local_only` не вызывают вовсе; `--host`
  из `cli.py:131` уходит прямо в `ThreadingHTTPServer` (`ui_server.py:3741`). При
  DNS-rebinding GET с `Host: evil.example:8770` читает `/api/snapshot` и `/api/file` в пределах
  корня проекта.
- Файлы: `step_pipeline/ui_server.py`, `step_pipeline/cli.py`, `tests/test_ui_guard.py`,
  `tests/test_ui_server.py`, `tests/test_cli_ui_port.py`, `README.md`, `docs/CONTEXT.md`,
  `CHANGELOG.md`.
- Что сделать:
  - `_guard_request(method)` один для `do_GET` и `do_POST`: `Host` обязан быть одним из
    `127.0.0.1:<port>`, `localhost:<port>`, `[::1]:<port>` (порт из `server_address`); чужой
    `Host` — `403` с текстом «чужой Host» до любой работы;
  - для GET тоже проверять `Origin` (если есть — только из `_allowed_origins(port)`) и
    `Sec-Fetch-Site` (только `same-origin`/`none`); POST сохраняет прежние проверки
    Content-Type и `X-Pipeline-Panel`;
  - `make_server`/`serve` отказываются поднимать сервер на не-loopback адресе (`ValueError` и
    код 2 с объяснением «UI слушает только петлю; удалённый доступ — через прокси/Tailscale»);
    `port=0` на `127.0.0.1` в тестах не задет;
  - тесты с заголовком `Host` по умолчанию (urllib ставит `127.0.0.1:<port>`) проходят без
    правок; тесты, подменяющие `Host`, — только в новом файле.
- Тесты/гейты: `python -m pytest tests/test_ui_guard.py -q` → 0 failed (семь случаев:
  `/api/snapshot`, `/api/file`, `/`, `/api/health` с `Host: evil.example:port` → 403 и тело не
  содержит данных проекта; три разрешённые формы Host → 200; GET с чужим `Origin` → 403; POST
  без метки панели → прежний 403; `make_server(host="0.0.0.0")` → отказ; `hermes pipeline ui
  --host 0.0.0.0` → код 2 и текст; localhost-запросы целы); `python -m pytest
  tests/test_ui_server.py tests/test_cli_ui_port.py -q` → 0 failed; `ruff check step_pipeline`
  → clean.
- Прогон: `python -m pytest tests/test_ui_guard.py -q` → exit 0
- Готово = GET и POST проходят один guard; чужой Host/Origin не получает ни данных, ни
  страницы; сервер не стартует на не-loopback адресе; документация называет правило.
- Риск: normal
- Стоп, если guard ломает обращение к панели по адресу из автозагрузки или по имени хоста
  машины: остановиться и записать в отчёт, какой `Host` шлёт браузер, чтобы решение (явный
  список Host или отдельный флаг) принял владелец.

### S6. Замер «после» и перф-регрессия: цели P0 проверены на том же стенде (1 дн) `pipeline`

- Цель: те же замеры S1 на том же хосте показывают выигрыш P0 цифрами, а перф-тест в
  `tests/` ловит возврат простого SSE, лишнего `git show` и сжатия; разрыв до цели холодного
  снимка назван и передан плану 27.
- Замер основания: базовые цифры S1 (`docs/reports/2026-12-15_panel-baseline.json`); цели
  брифа: простой вкладки — 0 запусков движка/час и < 2 % CPU, клик «Тик» — < 200 мс,
  `/api/step` < 80 мс тепло, `/api/dispatcher` < 300 мс холодно, холодный снимок < 2,5 с
  (после объединённого запроса движка < 1,5 с), gzip — 255 805 байт → ~50–60 КБ и 199 КБ →
  ~40 КБ.
- Файлы: `tools/panel_bench.py`, `tests/test_panel_perf.py`,
  `docs/reports/2026-12-15_panel-p0-after.md`, `docs/reports/2026-12-15_panel-p0-after.json`,
  `CHANGELOG.md`.
- Что сделать:
  - прогнать `tools/panel_bench.py --root . --out docs/reports/2026-12-15_panel-p0-after.json`
    на том же хосте; отчёт «после» — таблица «до / после / цель» по каждой метрике, отдельной
    строкой — CPU процесса панели при простое (`time.process_time` в скрипте замера за 60 с);
  - перф-тест `tests/test_panel_perf.py` на стенде-заглушке без жёстких миллисекунд: два
    reconnect `/api/events` подряд не вызывают `_build_snapshot` второй раз; повторный
    `/api/step` даёт 304; gzip-ответ меньше исходного и разжимается в тот же JSON;
    `dispatcher.build` на базе с 500 терминальными карточками читает только нетерминальные
    (счётчик строк по трассировке sqlite); `cycle_metrics` вызывается один раз на отпечаток;
  - в отчёт «после» — факт по холодному снимку: если > 2,5 с, зафиксировать остаток (три
    запуска движка) и адрес плана 27 S2 с целью < 1,5 с; если ≤ 2,5 с — отметить цель
    выполненной.
- Тесты/гейты: `python -m pytest tests/test_panel_perf.py -q` → 0 failed (пять случаев выше);
  `python -m pytest tests/test_ui_jobs.py tests/test_panel_cache.py tests/test_ui_guard.py
  tests/test_ui_events_lifecycle.py -q` → 0 failed; `ruff check .` → clean.
- Прогон: `python -m pytest tests/test_panel_perf.py -q` → exit 0
- Прогон: `python tools/panel_bench.py --root . --out docs/reports/2026-12-15_panel-p0-after.json` → exit 0
- Готово = отчёт «после» лежит с таблицей до/после на одном стенде; простой — 0 запусков
  движка/час; «Тик» отвечает < 200 мс; `/api/step` < 80 мс тепло; `/api/dispatcher` < 300 мс
  холодно; перф-тест падает при откате любого из четырёх механизмов (проверено откатом в
  отчёте шага).
- Риск: normal
- Стоп, если хотя бы одна цель P0 не достигнута: шаг не закрывается с зелёным отчётом —
  причина (какой вызов даёт время, файл:строка) идёт в отчёт, а исправление — до выпуска,
  пока это не отдельный шаг плана.

### S7. Выпуск 0.67.0: документация, CHANGELOG, тег, GitHub Release, установленная копия (0.5 дн) `pipeline`

- Цель: версия 0.67.0 выпущена по процедуре репозитория, установленная копия плагина и живая
  панель отдают 0.67.0, а `docs/CONTEXT.md` и `README.md` называют новый контур панели (кэш,
  задания, guard, замер).
- Замер основания: `step_pipeline/plugin.yaml` — 0.66.0; живая панель на 8770 в аудите 15.12
  работала из установленной копии 0.62.0 (`ui_sha 60a87b3cb807`); воспроизводимой команды
  замера и описания кэша/заданий в документации нет.
- Файлы: `step_pipeline/plugin.yaml`, `CHANGELOG.md`, `docs/CONTEXT.md`, `README.md`.
- Что сделать:
  - версия 0.67.0 в `step_pipeline/plugin.yaml`, секция 0.67.0 в `CHANGELOG.md` (кэш снимка и
    watcher, фоновые задания, кэш/ETag/gzip, guard и отказ `--host` вне петли, команда замера);
  - полный прогон `python -m pytest` (на этом хосте 50–65 мин, запускать фоном),
    `ruff check .`, `hermes plugins validate step_pipeline`;
  - коммит по-русски, тег `v0.67.0`, `git push origin v0.67.0`, `gh release create v0.67.0` с
    текстом из CHANGELOG;
  - синхронизировать установленную копию плагина и перезапустить панель; `hermes pipeline
    doctor` в этом проекте — без дрейфа версии; движок проектов не менялся (`git diff --stat`
    выпуска не трогает `step_pipeline/engine/`) — `setup --upgrade` не требуется;
  - `docs/CONTEXT.md`: §7 — как запустить `tools/panel_bench.py`; §8 — грабли (кэш снимка и
    reconnect, watcher, `async: true`, gzip); `README.md` — новые возможности панели кратко.
- Тесты/гейты: `python -m pytest` → 0 failed (полный прогон, ~50–65 мин на этом хосте,
  фоном); `ruff check .` → clean; `hermes plugins validate step_pipeline` → passed.
- Прогон: `ruff check .` → exit 0
- Прогон: `hermes plugins validate step_pipeline` → exit 0, вывод содержит "Validation passed"
- Готово = версия 0.67.0 в `plugin.yaml` и `CHANGELOG.md`, тег `v0.67.0` и GitHub Release
  опубликованы, полный pytest зелёный, установленная копия и живая панель отдают 0.67.0.
- Риск: normal
- Стоп, если полный pytest красный или `hermes plugins validate` не проходит: выпуск не
  делается, тег не ставится, причина — в отчёт шага; если на живой панели видна старая
  `ui_sha` — переустановка не состоялась, панель не считается проверенной.

## Что НЕ входит в план

- UX и адаптивность панели (P1): частичный рендер, доступность, узкий экран, оставшиеся ключи
  конфига, кнопка закрытия находки, дифф коммита, «Требует внимания» — план 26 (после выпуска
  0.67.0).
- Архитектура и качество (P2): объединённый запрос движка `--snapshot` (цель холодного снимка
  < 1,5 с), декомпозиция `gate.py`/`snapshot.py`, бюджет размера, индекс артефактов по mtime,
  `contract.json`, координация `setup --upgrade` с тиком, `/api/metrics`, ветвевое покрытие,
  типизация, property-тесты, e2e UI + axe, актуализация `docs/ARCHITECTURE.md` — план 27.
- Удалённый/мобильный доступ (токен, HTTPS-прокси, Tailscale) и интерактивные кнопки
  Telegram — P3, после P0–P2, отдельным планом-разведкой (в этой волне не создаётся).
- Шаблоны/пресеты процесса, уровни автономии, инлайн-ревью и PR-поток, worktree-изоляция
  ревью, параллельные шаги и граф зависимостей — P3, отдельным планом после P0–P2.
- Второй сканер симптомов, новые роли, смена детерминированного стража на LLM-оркестратор —
  нет (ролей уже девять, страж остаётся скриптом).
- Правка `pipeline.json` (в том числе `driven_plans`, `profiles`) и планов 1–24 — решение
  владельца, этот план их не трогает.

## Журнал выполнения

| Дата | Шаг | Коммиты | Прогоны и доказательства | Статус |
|---|---|---|---|---|
| 15.12.2026 | S1 (Базовая линия панели: скрипт замера и зафиксированные цифры «до») | 4cbad0a2fb711174b4d958a0bb797819174fa4b8 | ревью `reviewer` — APPROVE (`docs/reviews/25-S1.md`, коммит `4cbad0a2fb711174b4d958a0bb797819174fa4b8`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 4 мин 40 с; объём: 5 файлов (вне постановки: 0) | ЗАКРЫТ |
| 16.12.2026 | S2 (SSE: первый кадр из кэша снимка, один watcher отпечатка, поток закрывается в скрытой вкладке) | d1f4254ed36a625d38fa2d175674128faf3657e9 | ревью `reviewer` — APPROVE (`docs/reviews/25-S2.md`, коммит `d1f4254ed36a625d38fa2d175674128faf3657e9`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 2 мин 23 с; объём: 3 файлов (вне постановки: 0) | ЗАКРЫТ |
| 21.12.2026 | S3 (Фоновые задания: долгие действия отвечают 202 и , лог и прогресс видны в снимке) | 146969b059aa27ebbae3723469367f7b12a02597 | ревью `reviewer` — APPROVE (`docs/reviews/25-S3.md`, коммит `146969b059aa27ebbae3723469367f7b12a02597`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 1 мин 36 с; объём: 6 файлов (вне постановки: 0) | ЗАКРЫТ |
| 22.12.2026 | S4 (Дешёвые запросы: кэш и ETag для , SQL диспетчера, stale-while-revalidate , gzip и ETag) | 4847fea9999e102674330cdae79978a97a85da53 | ревью `reviewer` — APPROVE (`docs/reviews/25-S4.md`, коммит `4847fea9999e102674330cdae79978a97a85da53`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 1 мин 5 с; объём: 3 файлов (вне постановки: 0) | ЗАКРЫТ |
| 23.12.2026 | S5 (Единый guard на GET и POST: Host, Origin, Sec-Fetch-Site и отказ стартовать вне петли) | 9a17260d3fb53e32db7711c475387d70cffb4c8f | ревью `reviewer` — APPROVE (`docs/reviews/25-S5.md`, коммит `9a17260d3fb53e32db7711c475387d70cffb4c8f`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 1/1, 37 с; объём: 7 файлов (вне постановки: 1: tests/test_size_budget.py) | ЗАКРЫТ |
| 23.12.2026 | S6 (Замер «после» и перф-регрессия: цели P0 проверены на том же стенде) | 2a05218dbd6c475dde05376b6bc2ea6bf2cab488 | ревью `reviewer` — APPROVE (`docs/reviews/25-S6.md`, коммит `2a05218dbd6c475dde05376b6bc2ea6bf2cab488`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 10 мин 44 с; объём: 6 файлов (вне постановки: 1: tests/test_panel_bench.py) | ЗАКРЫТ |
| 25.12.2026 | S7 (Выпуск 0.67.0: документация, CHANGELOG, тег, GitHub Release, установленная копия) | b82fce2d5626d73e4d1ab8fc19cbd3f1f63dd2b4 | ревью `reviewer` — APPROVE (`docs/reviews/25-S7.md`, коммит `b82fce2d5626d73e4d1ab8fc19cbd3f1f63dd2b4`); гейты шага прогнаны ревьюером самостоятельно; Прогоны: 2/2, 43 с; объём: 2 файлов (вне постановки: 0) | ЗАКРЫТ |
