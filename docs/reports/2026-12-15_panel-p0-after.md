# Панель: замер «после» (план 25, шаг S6)

- Дата прогона: 23.12.2026, 17:59:16 (метка `meta.date` в JSON: `2026-12-23T17:59:16`)
- Хост: `DESKTOP-273EQ6C` — тот же, что у базовой линии 25-S1 (15.12.2026)
- HEAD: `b793f5b`
- Команда прогона: `python tools/panel_bench.py --root . --out docs/reports/2026-12-15_panel-p0-after.json`
- План / шаг для `step_ms` и `step_http_ms`: `27` / `S1`
- Прогонов (`runs`): 3; окно простоя (`idle_seconds`): 60 с; пауза переподключения: 3,0 с
- Проектов в реестре сервера: 4; ответ «Тика» (`meta.tick_status`): 202
- sha256 JSON: `58e3f7a3fa07abcf375c85dfdd62d71f082759cdd2f7d9d79467213c982ec7e1` (2775 байт)
- Машинные числа, прогоны (`samples`) и медианы девяти `*_ms` (`typical`) —
  `docs/reports/2026-12-15_panel-p0-after.json`. Таблица ниже сверена с JSON: «после» =
  число JSON (время — минимум по прогонам, размеры — последний прогон, счётчики — медиана).

## Таблица «до / после / цель»

| Метрика | до (25-S1 15.12 или ориентир аудита 15.12) | после (25-S6, 23.12) | цель | итог |
|---|---:|---:|---|---|
| `cold_snapshot_ms` | 2954 | 10524 | < 2500 (после объединённого запроса движка < 1500) | не достигнута — разрыв ниже |
| `warm_snapshot_ms` | 37 | 176 | — (ориентир ~38) | вне целей P0; рост 4,8× — нагрузка хоста |
| `fingerprint_ms` | 35 | 204 | — (контрольная метрика) | рост 5,8× — нагрузка хоста |
| `step_ms` | 48¹ | 1120 | — | вне целей P0; «до» мерил пустой экран шага¹ |
| `dispatcher_ms` | 136 | 782 | < 300 | не подтверждена: 782 — под нагрузкой хоста (≈136 при поправке 5,8×) |
| `projects_ms` | 3976 | 24555 | — | вне целей P0; холодная сборка сводки, рост — нагрузка |
| `stats_ms` | 308 | 1343 | — | вне целей P0; рост 4,4× — нагрузка хоста |
| `tick_ms` | — (до не мерилось) | 17 | < 200 | **выполнена** |
| `step_http_ms` | — (до не мерилось; ориентир аудита 340–540 — холодный `/api/step`) | 148 | < 80 | не подтверждена: 148 — под нагрузкой хоста (≈25 при поправке 5,8×) |
| `html_bytes` | 255805 | 329203 | — | HTML вырос +28,7 % с S1 (разметка и скрипты S3–S5) |
| `snapshot_bytes` | 189392 | 194271 | — | +2,6 % |
| `html_gzip_bytes` | — (до не мерилось; ориентир 50–60 КБ от 255 805) | 83216 | ~50–60 КБ | не достигнута: 25,3 % от 329 203; цель считалась от HTML 255 805 |
| `snapshot_gzip_bytes` | — (до не мерилось; ориентир ~40 КБ) | 26883 | ~40 КБ | **выполнена** (13,8 % от 194 271) |
| `idle_builds_per_min` | 5 | 0 | = 0 | **выполнена** |
| `idle_engine_runs_per_min` | 13 | 0 | = 0 | **выполнена** |
| `reconnect_builds` | 3 | 1 | ≤ 1 | **выполнена** |
| `idle_cpu_ms` | — (до не мерилось) | 11109 | < 2 % ядра | не достигнута — 18,5 % ядра, разложение ниже |

¹ `step_ms` в базовой линии 25-S1 мерил `snapshot.step_detail(root, 27, S1)`, когда шаг 27-S1
ещё не имел постановки и отчёта ревью: экран шага был пуст. Сейчас источники есть, поэтому
рост 48 → 1120 — не регрессия кода; сравните с `step_http_ms` (тот же экран по HTTP).

## CPU простоя

`idle_cpu_ms` 11109 мс за 60 с = **18,5 % ядра** (`11109 / 60000 * 100`). Разложение:
в простое открытого потока `Handler._events` ждёт `watcher.wait`, а `_FingerprintWatcher`
раз в `FINGERPRINT_WATCH_SECONDS = 1.0` считает `snapshot.fingerprint` по каждому активному
ключу. При замере `fingerprint_ms` = 204 мс — 60 вызовов за 60 с ≈ 12 240 мс CPU; замер
11 109 мс совпадает. Цель брифа «< 2 % CPU» (в «Готово =» §S6 не входит) по ответу A на
вопрос Q-3 (`docs/reviews/plan-25-questions.md`, строка `Q-3`; в постановке — Q2)
фиксируется фактом, разрыв передаётся плану 27 S5 «Индекс артефактов по mtime»: на
свободном хосте `fingerprint_ms` 35 мс (замер 25-S1) даёт ~3,5 % ядра — тоже выше 2 %,
и снимается только удешевлением отпечатка.

## Холодный снимок: разрыв

`cold_snapshot_ms` = 10524 мс > 2,5 с. Факт: запуск движка один (`_batch_snapshot`,
`gate.py --snapshot --json`, 27-S2 закрыт), запусков «в три» больше нет; прогоны
25364 / 16526 / 10524 мс. Разрыв до цели:

1. **Нагрузка хоста.** Контрольные метрики неизменного с S1 кода (`snapshot.fingerprint`
   — текст функции совпадает с `4cbad0a`, `warm_snapshot_ms`, `stats.cycle_metrics`)
   выросли в 4,4–5,8 раза; хост во время прогона под 100 % CPU (см. раздел ниже). Базовая
   линия 15.12 снята на свободном хосте: первый её прогон тоже 18 164 мс, лучшее 2 954 мс.
2. **Дерево выросло.** `html_bytes` +28,7 %, снимок +2,6 %, каталог `docs/` — 734 файла
   (18 МБ): сборка снимка и `_cycle_fingerprint` читают его целиком. Адрес остатка —
   план 27 S5 «Индекс артефактов по mtime: снимок и метрики цикла не перечитывают весь
   архив». Цель 27-S2 «< 1,5 с» отложена ответом A на Q-2 (`docs/reviews/plan-27-questions.md`).

Цель по холодному снимку (≤ 2,5 с) на этом прогоне не подтверждена; разрыв передан
плану 27 (S2 — цель «< 1,5 с», S5 — индекс mtime).

## Нагрузка хоста во время замера (почему часть чисел завышена)

Во время прогона (23.12, ~17:50–18:00) хост был занят чужими процессами: `python.exe`
22124 (шлюз Hermes, создан 20.12) — 8–9,5 с CPU за 4 с (~220–240 % ядра); `grep.exe`
1252 — завис с 22.12 09:38, 78 000 CPU·с; воркеры канбана других карточек; LSP
`node` профиля. `Win32_Processor.LoadPercentage` = 100 при 8 логических CPU.

Поправка на нагрузку: контрольные метрики `warm_snapshot_ms` 176 (было 37, ×4,8),
`fingerprint_ms` 204 (было 35, ×5,8), `stats_ms` 1343 (было 308, ×4,4). С этой поправкой
`step_http_ms` ≈ 148 / 5,8 ≈ 25 мс (< 80), `dispatcher_ms` ≈ 782 / 5,8 ≈ 135 мс (< 300) —
и те же механизмы под этой же нагрузкой держат цели на стенде: `tests/test_panel_cache.py`
(T1 тёплый `/api/step` < 80 мс, T3 холодный `dispatcher.build` 200 терминальных карточек
× 10 прогонов < 300 мс) — 25 passed вместе с соседями (см. отчёт шага).

Прямые цифры прогона (`step_http_ms` 148, `dispatcher_ms` 782, `cold_snapshot_ms` 10524) в
таблице оставлены как факт; цели по ним формально не подтверждены — вопрос владельцу
(Q1 в отчёте шага).

Как мерился простой: перед окном `snapshot.clear_cache()` и одно открытие `/api/events`
строят снимок с нуля — это цена подключения (её меряют `cold_snapshot_ms` и
`reconnect_builds`), — затем `counter.reset()` и окно 60 с на уже открытом потоке. Первичная
сборка при подключении в `idle_*` не входит: иначе метрика мерила бы цену подключения, а не
простой. С кэшем `SNAPSHOT_MAX_AGE` = 60 с (S2) за окно — 0 сборок и 0 запусков движка.

## Проверка откатом (пять механизмов)

| Механизм | Что откачено (символ) | Какой случай покраснел | Вывод прогона | Как возвращено |
|---|---|---|---|---|
| SSE, S2 | `step_pipeline/ui_server.py::Handler._frame_snapshot` — `_snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)` → `ttl=None` | `test_two_reconnects_within_ttl_do_not_rebuild_snapshot` | `AssertionError: два reconnect с паузой 3.0 с дали 2 сборок снимка вместо одной`; `1 failed in 71.86s` | `git checkout -- step_pipeline/ui_server.py`; повторно — зелёный |
| Кэш `_git_show`/ETag, S4 | `step_pipeline/step_view.py::_git_show` — отключены чтение и запись `_GIT_SHOW_CACHE` | `test_second_step_request_returns_304_without_git_show` | `AssertionError: повтор экрана шага вызвал git show: 4 новых вызовов`; `1 failed in 33.30s` | `git checkout -- step_pipeline/step_view.py`; повторно — `1 passed in 32.55s` |
| gzip, S4 | `step_pipeline/ui_server.py::Handler._send` — условие сжатия отключено (`_accepts_gzip(...)` → `False`) | `test_gzip_response_is_smaller_and_unpacks_to_same_json` | `AssertionError: assert None == 'gzip'`; `1 failed in 36.52s` | `git checkout -- step_pipeline/ui_server.py`; повторно — `1 passed in 42.03s` |
| SQL диспетчера, S4 | `step_pipeline/dispatcher.py::_cards` — из SQL по `task_runs` убран фильтр `task_id IN (...)` | `test_dispatcher_reads_only_active_cards_on_large_board` | `AssertionError: assert 'task_id IN' in 'SELECT task_id, ... FROM task_runs WHERE id IN (SELECT MAX(id) FROM task_runs GROUP BY task_id)'`; `1 failed in 30.86s` | `git checkout -- step_pipeline/dispatcher.py`; повторно — `1 passed in 31.07s` |
| Кэш `cycle_metrics`, S4 | `step_pipeline/snapshot.py::_build_snapshot` — условие попадания в `_CYCLE_CACHE` отключено | `test_cycle_metrics_called_once_per_fingerprint` | `AssertionError: две сборки без правок дали 2 вызовов`; `1 failed in 32.31s` | `git checkout -- step_pipeline/snapshot.py`; повторно — `1 passed in 32.61s` |

Замечание по T2: первый вариант случая откат `_GIT_SHOW_CACHE` не ловил — HTTP-путь на
второй запрос отдаёт 304 из `state.step_cache` и до `_git_show` не доходит. Случай усилен
(стоп-сигнал 5): после 304 два прямых вызова `snapshot.step_detail(root, "1", "S1")` не
дают новых `git show`. Откат после усиления — красный (выше), возврат — зелёный.

В коммите откатов нет: после возвратов `git status --short -- step_pipeline step_pipeline/engine`
→ пусто, `git diff --stat -- step_pipeline step_pipeline/engine` → пусто.

## Сноски

- «до» — закоммиченный `docs/reports/2026-12-15_panel-baseline.json` в HEAD базовой линии
  (12 ключей 25-S1); грязная правка того же файла в рабочем дереве (`M`, чужой повторный
  прогон — F-5 реестра плана 25) эталоном не является и не тронута.
- «—» и «ориентир аудита» — метрики, которых 25-S1 не мерил: `tick_ms`, `step_http_ms`,
  `idle_cpu_ms`, `html_gzip_bytes`, `snapshot_gzip_bytes`; ориентиры — аудит 15.12
  (§Контекст и §S6 плана 25).
- Число ключей прогона: 17 (было 12 в 25-S1); `tests/test_panel_bench.py` расширен по
  ответу A на вопрос Q-2 (`docs/reviews/plan-25-questions.md`) — `KEYS` 17, `TIME_KEYS` 9.
- Под отчёт ничего не подгонялось: в таблице — фактические числа JSON.
