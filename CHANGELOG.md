# Changelog

Формат: [Keep a Changelog](https://keepachangelog.com/ru/1.1.0/), версии — semver.
Ломающее изменение поведения движка или формата `pipeline.json` — минимум минор.

## 0.71.0 — не выпущено

**Потолок объёма постановки: линтер `check_task_prompt.py` знает предел 45 000 символов (`MAX_PROMPT_CHARS`, код `C8`), скилл постановщика называет его до написания. Шаг 29-S1, риск `normal`; выпуск оформит S11.**

- `step_pipeline/engine/check_task_prompt.py`: константа `MAX_PROMPT_CHARS = 45000` рядом с `MIN_PROMPT_CHARS` (порог — константа для всех стеков, не ключ `pipeline.json`), код `C8` в `check_prompt` (строка после `C7`, до `W1`): `len(text) > MAX_PROMPT_CHARS` → `FAIL C8 постановка <N> символов, предел 45000`, ровно 45 000 и меньше — `PASS`; длина считается в символах (`len(text)`), а не в байтах; строка в перечне проверок модульного докстринга.
- `step_pipeline/roles/pipeline-prompter/SKILL.md`: абзац о пределе в разделе «## Формат артефакта» — постановка не больше 45 000 символов (`MAX_PROMPT_CHARS`, код `C8`), длинные места — ссылкой на файл и фрагмент, не пересказом.
- Тесты: `tests/engine/test_check_prompt.py` — четыре новых случая (ровно 45 000 символов — `PASS C8` и ни одного `FAIL`; 45 001 — `FAIL C8` с числом `45001` и пределом `45000`; 45 000 кириллических символов — `PASS` при `len(encode) > 45000`; длинная валидная постановка — единственный `FAIL` это `C8`) и учёт новой строки в `test_spec_missing_fails_c7_at_high_risk` (`len(rows) == 9` → `10`).
- Пометка: шаг 29-S1, риск `normal`; выпуск оформит S11.

**Класс находки постановки `владелец`: находка «нужен коммит владельца» несёт класс `владелец`; когда все открытые находки шага этого класса — страж останавливает шаг стопом владельцу с текстом находки, а не заказывает ещё один круг `promptfix`. Шаг 29-S2, риск `normal`; выпуск оформит S11.**

- `step_pipeline/engine/gate.py`: в `PROMPT_FINDING_STATUS` класс `владелец` → статус `открыто` (статус строки по-прежнему выводится из класса, `закрыто` остаётся за ревьюером); отдельный словарь классов постановки `PROMPT_FINDING_KINDS` из шести имён (общий `FINDING_KINDS` реестра плана не расширяется: его состав держит `tests/engine/test_detail_threshold.py`), разбор реестра в `build_ctx` передаёт `kinds=PROMPT_FINDING_KINDS` явно; новая `_prompt_owner_fix(ctx, sid)` — открытых строк нет или среди них есть не класса `владелец` → `None`, все открытые строки класса `владелец` → стоп `kind: owner` с причиной «шаг ждёт владельца: F1: текст; …»; в `_prompt_review_decision` вызов стоит первым в ветке `if active != "APPROVE":` до проверки исчерпанного бюджета и `_prompt_zero_fix`, в автономии (`ctx["autonomy"]`) постановка принимается как есть (`None`); `open_prompt_findings_lines` печатает класс в скобках: `F1 (гейт-исполнение): текст — что сделать`.
- `step_pipeline/engine/card_texts.py`: `prompt_review_card_body` читает реестр постановки с `kinds=gate.PROMPT_FINDING_KINDS`, в памятке `владелец` назван среди держащих классов и отдельным правилом про стоп владельцу вместо круга правок при всех открытых находках этого класса.
- `docs/PLAN-FORMAT.md`: в §5 после абзаца о реестре постановки — таблица классов (шесть строк, `владелец` с маршрутом «стоп `kind: owner` с текстом „шаг ждёт владельца: …“ вместо круга `:promptfix:N`, смешанный реестр — прежний круг» и словарь `PROMPT_FINDING_STATUS`/`PROMPT_FINDING_KINDS`).
- `step_pipeline/roles/pipeline-reviewer/SKILL.md`: раздела «Реестр находок постановки» — `владелец` в перечне держащих классов и пункт «нужен коммит или решение владельца — класс `владелец`, а не `замысел`» (F-7 ревью плана 29).
- Тесты: `tests/engine/test_prompt_findings.py` — шесть новых случаев (`test_owner_only_finding_stops_owner`, `test_owner_with_zamysel_goes_prompt_fix`, `test_closed_owner_finding_is_ordinary_move`, `test_owner_class_in_prompt_kinds_and_unknown_class_still_error`, `test_cards_print_owner_class`, `test_owner_finding_autonomy_accepts_prompt`) и две обновлённые проверки формата строки открытой находки (`F1 (гейт-исполнение): …`); `tests/test_size_budget.py` — потолки по факту (`gate.py` 11824, `build_ctx` 386).
- Пометка: шаг 29-S2, риск `normal`; golden-вердикты не менялись; выпуск оформит S11.

**Форма ответа правок принимает метки в одной строке: ответ карточки правок, где метки `F1:` / `F4:` стоят в одной строке (так приходит `kanban_complete`), признаётся полным; возвратов „без формы“ из-за склейки строк больше нет. Шаг 29-S3, риск `low`; выпуск оформит S11.**

- `step_pipeline/engine/card_texts.py`: помощник `_answer_chunks` режет строку ответа по началу метки формы (lookahead на `F<номер>:` + одна из `gate.FIX_ANSWER_FORMS`, маркер списка снимается с каждого куска, пустые куски отбрасываются); `fix_answer_problems` проверяет каждый кусок; `_answer_line_ok` и правила доказательства (командный токен, реестр плана) не менялись.
- Тесты: `tests/engine/test_fix_card.py` — три новых случая (`test_fix_answer_accepts_labels_in_one_line`, `test_fix_answer_missing_number_in_one_line_returned`, `test_fix_answer_glued_line_passes_form`).
- Пометка: шаг 29-S3, риск `low`; выпуск оформит S11.

**Новый проект одной командой: `hermes pipeline new ПУТЬ --stack python-web|seo-affiliate` доводит пустой каталог до проекта с конвейером за пять шагов — каркас, git init и первый коммит, setup, бриф, при `--plan` карточка автору плана; `--dry-run` печатает шаги и ничего не пишет. Шаг 30-S1, риск `normal`; выпуск оформит S8.**

- `step_pipeline/new_project.py`: новый модуль `run_new(project, *, stack, name, answers, brief, plan, no_git, dry_run, yes, partner, url, email, owner, referral_link)` — проверки до первой записи (два источника брифа, имя, стек, seo-ключи на не-seo стеке, `parse_partners`/`parse_referral_links`), пять шагов (`scaffold.scaffold`/`affiliate.generate` с `dry_run=True`, `git init -b main` + коммит «каркас СТЕК: ИМЯ» + `rev-parse --short HEAD`, `setup_flow.run_setup` в процессе с `no_smoke=True` и `yes`, бриф через `brief.write_brief` с `force=True`, `architect.order`), коды 0/1/2, `--dry-run` без записей.
- `step_pipeline/cli.py`: подкоманда `new` в `build_parser` (позиционный `ПУТЬ`, `--project`, `--stack`, `--name`, `--answers`, `--brief`, `--plan`, `--no-git`, `--dry-run`, `--yes`, seo-ключи `--partner`, `--url`, `--email`, `--owner`, `--referral-link`), `cmd_new` (пустой путь и путь двумя разными записями — код 2), `new` в списке команд `run`.
- Тесты: `tests/test_new_project.py` — шесть случаев (`test_dry_run_prints_steps_and_writes_nothing`, `test_full_path_seo_affiliate_creates_pipeline_commit_and_card`, `test_setup_is_called_with_no_smoke_and_yes`, `test_nonempty_directory_is_refused_without_writes`, `test_no_git_skips_git_step`, `test_seo_keys_on_python_web_are_usage_error`).
- `README.md`: раздел «Новый проект одной командой», строка в «Основные команды», `new_project.py` в дереве «Для разработчика»; `docs/CONTEXT.md`: §4 (дерево) и §6 (запись о шаге).
- Пометка: шаг 30-S1, риск `normal`; `scaffold.py` и `affiliate.py` не менялись; выпуск оформит S8.

**Реестр находок шага не задваивает копию: ключ дедупликации — класс и общий префикс (не короче 20 символов и не меньше 4/5 короткой строки), а не первые 120 символов текста. Шаг 29-S4, риск `normal`; выпуск оформит S11.**

- `step_pipeline/engine/gate.py`: константа `STEP_FINDING_COPY_MIN = 20` и помощник `_step_finding_copy(old, new)` (тот же класс; равенство норм текста или общий префикс ≥ 20 символов и ≥ 4/5 короткой строки); `ensure_step_findings` сверяет строку отчёта со списком строк реестра и уже принятых `fresh` вместо множества норм, докстрока дополнена правилом копии.
- `tests/engine/test_step_findings.py`: четыре новых случая (`test_step_finding_copy_truncated_by_first_line_not_added`, `test_step_finding_other_same_class_is_added`, `test_step_finding_same_text_other_class_is_added`, `test_step_finding_short_prefix_is_not_a_copy`); `tests/test_size_budget.py` — потолок `gate.py` по факту (`11824` → `11857`).
- `docs/PLAN-FORMAT.md`: §5 — правило копии обрезанного текста; строка `П30` §11.2 — сверка по классу и префиксу; `docs/CONTEXT.md`: §8 — первый пункт о шаге.
- Пометка: шаг 29-S4, риск `normal`; golden-вердикты не менялись; выпуск оформит S11.

**Контракт каркаса един для обоих стеков: `python-web` получил заготовку `docs/BRIEF.md` (7 разделов, пометка «заполни: hermes pipeline start»), оба стека — один гейт `scripts/check.py` (`check: ok`, код 0/1) и маркер `.pipeline-scaffold.json`. Шаг 30-S2, риск `normal`; выпуск оформит S8.**

- `step_pipeline/templates/scaffold/python-web/docs/BRIEF.md`: заготовка брифа `python-web` — шапка с именем, пометка «заполни: hermes pipeline start», семь разделов `brief.SECTIONS` с подсказками `# `, строка `Стек: python-web`; `parse_brief` читает семь разделов, `validate_text` ругается на пустые «Замысел», «Пользователи», «Критерии успеха».
- `step_pipeline/templates/scaffold/python-web/scripts/check.py`: единый гейт каркаса `python-web` (stdlib, без сети и pip) — шаги `pytest` (пропуск без `fastapi` или `pytest`) и `ruff` (пропуск `ruff: нет`), вывод `шаг <имя>: ok|пропущен|находки`, итог `check: ok` (код 0) или `check: провал: <шаги>` (код 1).
- `step_pipeline/templates/scaffold/seo-affiliate/scripts/check.py`: тот же каркас и формат вывода — семь шагов по порядку CI (`unittest`, `sitegen --out dist`, `seo_audit`, `check_links`, `check_partner`, `check_content`, `check_legal`).
- `step_pipeline/scaffold.py`: `MARKER_NAME = ".pipeline-scaffold.json"` и `_marker_text(name, stack)` (`name`, `stack`, `version` из `update.local_version()`, отступ 2); `scaffold.scaffold` дописывает маркер к отрендеренным файлам, ветка `dry_run` возвращает те же пути, включая маркер, и ничего не пишет.
- Тесты: `tests/test_scaffold.py` — числа (14 файлов шаблона, 15 путей, 6 `.py`) и новые случаи (`test_template_files_include_brief_and_check_script`, `test_brief_stub_has_seven_sections_and_hints`, `test_marker_lists_name_stack_and_plugin_version`, `test_check_script_is_green_on_generated_project`, `test_check_script_skips_missing_tools_under_dash_s`); `tests/test_scaffold_affiliate.py` — числа (15 путей `python-web`, 44 файла `seo-affiliate`) и новые случаи (`test_template_files_include_check_script`, `test_marker_and_dry_run_for_seo_affiliate`, `test_check_script_green_on_generated_affiliate_project`, `test_check_script_fails_with_step_name_on_broken_project`); `tests/test_manifest_hygiene.py` — число файлов шаблона `python-web` в индексе 12 → 14.
- `docs/CONTEXT.md`: §4 (строка `scaffold.py`) и §6 (запись шага); `README.md`, `step_pipeline/affiliate.py` и `step_pipeline/brief.py` не правились.
- Пометка: шаг 30-S2, риск `normal`; `scripts/check.py` заменяет ручной прогон гейтов, не отменяя пять `seo-affiliate`-скриптов; выпуск оформит S8.

**Тихие часы умеют быть «тихо для уведомлений» без паузы тика: у `quiet_hours` появился `scope` (`pause` — умолчание, окна глушат тик; `notify` — окна глушат только уведомления, тик идёт), панель и `health` показывают режим окон. Шаг 29-S5, риск `normal`; выпуск оформит S11.**

- `step_pipeline/engine/config.py`: константы `QUIET_SCOPES = ("pause", "notify")`, `QUIET_SCOPE_DEFAULT = "pause"`, `QUIET_SCOPE_LINES` и `quiet_scope_line(scope)`; `DEFAULTS["quiet_hours"]["scope"] = "pause"`; `_quiet_hours` разбирает `scope` (иное — `ConfigError` с именем поля); `pause_state` отдаёт `scope`, `scope_line`, `in_window`, `paused = in_window and scope == "pause"`, тексты `reason` для `scope: notify` («тихие часы: окно … действует …, тики идут, уведомления до … не отправляются» / «сейчас не окно …, тики идут, уведомления уходят»); `quiet_notify(cfg, now)` — единственный предикат «окно глушит уведомления».
- `step_pipeline/engine/gate.py`: `notify` в notify-окне печатает `[notify] тихие часы — сообщение не отправлено: …` в stderr и возвращает `False` без сети и строки `notify.jsonl`; отметки не ставятся в `send_digest` (сводка уйдёт после окна в те же сутки), `approval_notice`, `watch_idle` и `attention` (тревога не сгорает на `ATTENTION_GAP`); `report_health` передаёт `paused=bool(pause.get("in_window"))`.
- `step_pipeline/engine/health.py`: `collect` отдаёт секцию `quiet_hours` из `config.pause_state`; `render_text` — отдельная строка `scope_line`; `render_brief` — `…; окна: пауза` / `…; окна: только уведомления`.
- Тесты: `tests/engine/test_quiet_hours.py` — семь новых случаев (`test_bad_scope_is_config_error`, `test_scope_notify_state_fields`, `test_scope_notify_lets_tick_run_in_window`, `test_scope_notify_silences_notify_in_window`, `test_scope_notify_digest_deferred_out_of_window`, `test_scope_notify_health_brief_prints_mode`, `test_scope_notify_snapshot_carries_scope`), ожидание `test_defaults_have_pause_off` дополнено `"scope": "pause"`; `tests/test_size_budget.py` — потолок `gate.py` по факту (`11857` → `11877`).
- `docs/CONTEXT.md`: §6 (абзац о `scope`), §12 (строка `quiet_hours` в таблице «Что читает»), §8 (первый пункт — `paused`/`in_window`, долг UI).
- Пометка: шаг 29-S5, риск `normal`; `pipeline.json` проекта не менялся; выпуск оформит S11.

## 0.70.0 — 01.01.2027

> Примечание: раздел описывает шаги S1–S7 плана 28 «Фабрика реферальных SEO-проектов»; выпуск 0.70.0 (версия в манифесте, тег `v0.70.0`, GitHub-релиз) и раскатка движка на проекты реестра оформлены шагом S8 01.01.2027.

**Фабрика реферальных SEO-проектов: каталог партнёрских программ и CLI `partners`, второй стек каркаса `seo-affiliate` с генератором `affiliate.py` и сборкой `sitegen`, пять машинных гейтов проекта (`seo_audit`, `check_links`, `check_partner`, `check_content`, `check_legal`), контент-кит с юридическими шаблонами, бриф под `seo-affiliate`, демо-приёмка `tests/test_affiliate_e2e.py` и гигиена шаблонов.**

- Каталог партнёрских программ: `step_pipeline/partners.py` (схема, загрузка встроенного и пользовательского файла, `CatalogError`), встроенный `step_pipeline/partners.json` (четыре стартовые карточки: `ozon`, `yandex-market`, `aviasales`, `ostrovok`, у всех статус `no_data`), команды `hermes pipeline partners list|show|check|add|remove` (`cli.py::cmd_partners`); сеть не используется.
- Стек `seo-affiliate`: `scaffold.py` (второй стек каркаса, `STACKS`), `affiliate.py` (генератор проекта: `site.json`, `data/partners.json`, `data/nav.json`, страницы программ, `docs/BRIEF.md`), ключи CLI `--stack`, `--partner`, `--url`, `--email`, `--owner`, `--referral-link ID=URL`, `--dry-run`; шаблон `step_pipeline/templates/scaffold/seo-affiliate/` — `sitegen/`, `scripts/`, `content/`, `docs/`, `tests/`.
- Партнёрские директивы и гейт `check_partner.py`: `rel="sponsored nofollow noopener"`, `target="_blank"`, видимый блок раскрытия `aside`, маркировка 38-ФЗ (`ad_marking.advertiser`, `ad_marking.erid`); активная ссылка без маркировки — код 1, после записи маркировки и пересборки `python -m sitegen --out dist` — зелёный; неактивная директива даёт `span` без `href`.
- SEO-вывод и гейты `seo_audit.py` (canonical, robots, `og:*`, JSON-LD) и `check_links.py` (внутренние ссылки, сироты, битые `href`).
- Контент-кит (страницы, статьи с FAQ, шаблон программы) и юридические страницы с гейтами `check_content.py` и `check_legal.py`.
- Бриф под `seo-affiliate`: `brief.STACKS` включает `seo-affiliate`, `render_brief` печатает `Стек: seo-affiliate` и `Партнёрская программа: <id> — <name>`, генератор пишет `docs/BRIEF.md` (проходит `brief.validate_text`).
- Демо-приёмка и гигиена (шаг S7): новый `tests/test_affiliate_e2e.py` (пять случаев, маркер `slow`: каталог, проект, сборка, пять гейтов, unittest проекта, бриф, `--dry-run`, красная и зелёная активная ссылка) и четыре новых теста `tests/test_manifest_hygiene.py` (раздел README, кэши/байткод шаблонов `seo-affiliate` и `affiliate`, допустимые плейсхолдеры `{{…}}`, упоминание модулей в документах).
- Документация: `README.md` — раздел «Проекты под реферальные партнёрские программы»; `docs/CONTEXT.md` — §6, §7, §9; `docs/ARCHITECTURE.md` — дерево §2.1 (`partners.py`, `partners.json`, `affiliate.py`, `scaffold.py`, `brief.py`, `templates/`).

## 0.69.1 — 31.12.2026

**Полная автономия: ключ `autonomy: true` в `pipeline.json` — страж сам принимает решения владельца и не останавливает конвейер: вопросы шага закрываются сразу, ручной допуск не держит, исчерпанные бюджеты кругов и owner-стопы заменяются решением по умолчанию («принять как есть» или ещё круг без потолка). Ручной `--stop` владельца и инцидентные стопы остаются; полная таблица решений — `docs/PLAN-FORMAT.md` §7b.**

- `step_pipeline/engine/config.py`: ключ `autonomy` (умолчание `false`), строгий JSON-bool (`"true"`, `1`, `null` — `ConfigError` с именем ключа), поле `Config.autonomy` (`_autonomy_flag`).
- `step_pipeline/engine/gate.py`: `ctx["autonomy"]` из конфигурации; `_decide_base` — ручной допуск `hold_steps` и `risk_gate: hold` не держат шаг, повторное ревью закрытого шага снова `REQUEST_CHANGES` идёт дальше, исчерпанные круги правок шага при блокирующих находках закрывают шаг «принято с замечаниями» (находки — строками реестра плана); `_prompt_review_decision` — исчерпанные круги переписывания, правило «0 закрытых», лимит спеки принимают постановку как есть (шаг стартует), пересборки протухшей постановки и повторы ревью без отчёта идут без лимита; `_plan_review_decision` / `_scout_fix_decision` / `_plan_growth_decision` — круги плана без потолка, рост сверх `max_plan_growth` становится замером; `runs_gate_decision` — красные прогоны идут кругом правок без лимита; `_code_findings_decision`, `_step_registry_decision` — принятие как есть; `runtime_guard_decision` — эскалация лимита без потолка; `queue_decision` — ожидание очереди без предела; `_plan_decision` — `needs-clarification` с полными ответами считается `go`; `ensure_approval` — запись утверждения после правки плана обновляется сама (как `plan --accept`); `autonomy_plan_questions` — заполнение вопросов плана перед решением; реэкспорт `sweep_plan_questions` и константа `AUTONOMY_ANSWER_NOTE`.
- `step_pipeline/engine/questions.py`: `sweep_questions` в автономии закрывает вопрос сразу при регистрации (рекомендация; без неё — первый вариант `A`; без вариантов — «продолжать», `answer_timeout: 0` не мешает), пометка «авто: полная автономия …»; `answer_question(..., note=...)` — готовая пометка автоответа; новая `sweep_plan_questions` заполняет пустой «Ответ» в таблице вопросов плана `docs/research/N-questions.md` (рекомендация → первый вариант → «продолжать»).
- `step_pipeline/setup_flow.py`: `_enable_plugin` и `_plugin_cli_answers` идут через `proj.run_hermes` (а не сырой `subprocess.run(capture_output=True)`): на Windows `hermes plugins enable` оставляет дочерний процесс с открытыми пайпами, и чтение его вывода висло бесконечно (полный прогон вставал на `test_tick.py::test_upgrade_creates_jobs_for_project_without_cron` — 12 мин без движения); `proj.run` ограничивает ожидание пайпов после kill. Тест `tests/test_setup_flow.py::test_plugin_cli_reads_output_as_utf8_with_replacement` переведён на подмену `proj.run` (проверяет те же `text`/`encoding`/`errors`); `tests/test_setup_flow.py` — 66 passed, 1 skipped; `tests/engine/test_tick.py` — 20 passed.
- Тесты: новый `tests/engine/test_autonomy.py` — 10 passed (строгость ключа; вопросы шага — сразу, без рекомендации первый вариант, без вариантов «продолжать», `answer_timeout: 0`; `--hold` и `risk_gate: hold` не держат; принятие постановки как есть при исчерпанном лимите кругов и при правиле «0 закрытых»; эскалация `runtime_guard` без потолка; вопросы плана и `needs-clarification` → `go`; автообновление записи утверждения после правки плана). `tests/engine/test_question_auto_idle.py tests/engine/test_golden_verdicts.py tests/engine/test_prompt_findings.py` — 37 passed (поведение при `autonomy: false` и golden-вердикты не изменились); `tests/test_size_budget.py` — потолки по факту (`gate.py` 11789, `run_gate` 408, `build_ctx` 385, `_decide_base` 371). Полный прогон перед тегом: `python -m pytest` — **2501 passed, 4 skipped** за 26 мин (лог `pytest_0691_full.log`); `ruff check .` — clean; `hermes plugins validate step_pipeline` — passed.
- Документы: `docs/PLAN-FORMAT.md` — строка в §7, абзац в §5c, новый раздел §7b «Полная автономия» с таблицей решений по умолчанию и границами (что не отменяется: ручной `--stop`, инцидентные стопы, `budget`, `step_runs.budget`, принятие плана и `kill`); `docs/CONTEXT.md` §6, §9.
- Пометка: выпуск 0.69.1 (патч: ключ обратно совместим, умолчание `false` — поведение прежнее); план 28 не затронут.

## 0.69.0 — 26.12.2026

**Витрина панели: `GET /api/metrics` со счётчиками по маршрутам, четырём кэшам, запускам движка, SSE-клиентам и заданиям; медленный запрос дольше 500 мс пишется в журнал сервера и считается в метриках. Шаг 27-S1, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/ui_server.py`: потокобезопасный класс `Metrics` (один объект на сервер), константа `METRICS_SLOW_MS = 500`, маршрут `GET /api/metrics` (схема ответа: `ok`, `slow_threshold_ms`, `routes` с `count`/`total_ms`/`max_ms`/`last_ms`, `cache_hits`/`cache_misses`, `caches` по четырём видам `snapshot`/`step`/`projects`/`dispatcher`, `engine_runs`, `sse_clients`/`sse_clients_peak`, `jobs_active`/`jobs_total`, `slow_requests`), обёртка `_measure` над `do_GET`/`do_POST` (все маршруты кроме `/api/events`; запрос дольше порога — строка «медленный запрос: МЕТОД путь N мс» в журнале состояния), локальная проверка `Host` у `/api/metrics` (`_host_allowed`: только `127.0.0.1:порт`, `localhost:порт`, `[::1]:порт`, иначе 403 «чужой Host»), TTL-кэш `/api/step` `State.step_cache` (2,5 с, ключ с проектом, планом, шагом, лимитом строк и бордой; кэшируются только успешные ответы), счётчики SSE-клиентов в `_events`, счётчики кэшей `projects`/`step`, `engine_runs` на вызовы `_run_engine`.
- `step_pipeline/snapshot.py`: модульные счётчики попаданий/промахов `_CACHE` и накопитель `engine_runs` (запуски движка сборкой по `proj.calls()`) под существующим `_CACHE_LOCK`; `cache_stats()` отдаёт копию под замком; поведение и ключи снимка не изменены.
- `step_pipeline/dispatcher.py`: счётчики попаданий/промахов `_CACHE` под своим замком и `cache_stats()`; ответ `build()` не изменён.
- Тесты: новый `tests/test_ui_metrics.py` — пять случаев T1–T5 (состав витрины и рост `count`, попадания TTL-кэша `/api/step`, рост `engine_runs` на тик, медленный запрос в метриках и журнале через подмену `ui_server.perf_counter`, чужой `Host` → 403); `tests/test_ui_metrics.py` — 5 passed; `tests/test_ui_server.py tests/test_dispatcher.py` — 255 passed, 1 skipped; `ruff check step_pipeline` — clean. Переведены две существующие проверки панели: `test_step_screen_cards_results_and_hold` (`tail()[-1]` → `any(...)`, медленный POST дописывает строку в журнал), `test_snapshot_etag_and_304_do_not_touch_engine` (тёплый повтор снимка перед 304: медленный первый GET пишет в журнал строку «медленный запрос», а журнал входит в тело снимка и его ETag).
- Пометка: шаг 27-S1, риск `normal`; вышло в 0.69.0.

**Батч-снимок панели: `gate.py --snapshot --json` — планы, статус, следующий шаг, пауза и `plan_mode` одним процессом движка; `snapshot.py` зовёт его, а при старой копии движка в проекте откатывается на прежние три вызова.**

- `step_pipeline/engine/gate.py`: флаг `--snapshot` в `main` (ветка после загрузки конфига, до `--run` и `resolve_paths`, только чтение); `snapshot_batch(cfg, plan)` — шесть ключей верхнего уровня (`ok`, `plans`, `status`, `next`, `pause`, `plan_mode`), выбор плана по правилу панели (`--plan N` явно, иначе первый с открытым шагом, иначе первый; пустой проект — `status`/`next` равны `null`; несуществующий `--plan N` — код 2 и `ошибка:` в stderr), `next` — `next_step.build_package`, `pause` — `config_mod.pause_state(cfg, _now())`, `plan_mode` — `state_io.read_plan_mode`; без `--json` — таблица планов, строка следующего шага и причина паузы. Одна сборка контекста: `plans_rows(cfg, contexts)` кладёт контекст каждого открытого плана в `contexts`, `plan_view(..., ctx=...)` его переиспользует, `run_gate(..., execute=False, ctx=ctx)` берёт готовый контекст выбранного плана.
- `step_pipeline/engine/state_io.py`: `read_plan_mode(state_dir)` — `{"plan_mode": bool, "changed_at": str}` из `plan_mode.json` (файла нет / битый / поле не bool — умолчание `{"plan_mode": true, "changed_at": ""}`), только чтение, каталог и файл не создаются.
- `step_pipeline/snapshot.py`: `_batch_snapshot` — дешёвая проверка литерала `--snapshot` в тексте установленной копии `gate.py` (кэш по `(mtime_ns, size)`), проба `gate.py --snapshot --json` (с `--plan`, если задан), сбой пробы — признак «старый движок» в кэше процесса (ключ: проект, предпросмотр, каталог движка) и откат на прежние три вызова; `_apply_batch` раскладывает ответ по ключам снимка (`null` в `status`/`next` не роняет); `clear_cache()` сбрасывает признак и кэш проверки (счётчики S1 не трогает); прежний путь и `_plans_rows` сохранены, докстринги обновлены.
- Тесты: новый `tests/engine/test_gate_snapshot.py` — T1–T4 (совпадение с `--plans`, `--status`, `next_step.py`, `--pause` и `plan_mode`, одна сборка контекста; `--snapshot --plan 2` и выбор плана без `--plan`; пустой проект и ошибка `--plan 1`; человеческий текст без `--json`) — 4 passed; новый `tests/test_snapshot_batch.py` — B1–B4 (новый движок: 1 вызов и `engine_calls == 1`; старая копия: 3 вызова и тот же снимок; сбойная проба: 4 вызова, затем без пробы; `clear_cache()` снимает признак, счётчики S1 целы) — 4 passed; `tests/engine/test_golden_verdicts.py tests/engine/test_gate_decide.py tests/engine/test_next_step.py` — 58 passed; `tests/test_preview.py tests/test_panel_pause.py tests/test_ui_metrics.py tests/engine/test_lock.py` — 37 passed (в одном общем прогоне `test_slow_request_counted_and_logged` упал гонкой часов под нагрузкой хоста, в отдельном и повторном — 5 passed и 37 passed); `ruff check step_pipeline` и новые тесты — clean.
- Замер `tools/panel_bench.py` на стенд-копии дерева (движок стенда: «до» — установленная копия 0.66.0, «после» — `step_pipeline/engine/*.py`): «до» — `cold_snapshot_ms` 38893 / 49617 / 192113 (типичное 49617) и повтор 57906 / 49158 / 27780 (типичное 49158); «после» — 294819 / 29320 / 12942 (типичное 29320), `idle_engine_runs_per_min` 6. Хост в момент замера не тихий: пустой `.venv`-скрипт 0.75–2.25 с, `gate.py --pause --json` на стенде 2.4–11 с (в базовой линии 15.12 `gate.py --help` 0.80–1.07 с), поэтому цель 1500 мс на этом хосте не подтверждена; разложение «после»: `gate.py --snapshot --json` на стенде 7.0–14.5 с, в снимке вызов движка 8.3 с, остальное (fingerprint 0.2 с, карточки 0.2 с, шаги/обзор/события/роли ~0.4 с). На одном стенде и хосте лучшее «после» 12942 против 27780 у «до» (2,1 раза).
- Документы: пункт в `docs/CONTEXT.md` §8 первым (батч-снимок, выбор плана, признак старого движка, `plan_mode`, замер на стенде).
- Пометка: шаг 27-S2, риск `normal`; вышло в 0.69.0.

**Бюджет размера файлов и функций в CI и таблица переходов состояния движка: `tests/test_size_budget.py` (AST-проверка потолков четырёх файлов и функций, T1–T5), `ruff check .` в обеих джобах CI, подраздел «3.1 Переходы состояния» в `docs/ARCHITECTURE.md` на 13 строк. Шаг 27-S3, риск `normal`; вышло в 0.69.0.**

- `tests/test_size_budget.py` (новый): константы `FILE_BUDGETS` (замер на начало шага: `step_pipeline/engine/gate.py` 11919, `step_pipeline/ui_server.py` 5197, `step_pipeline/snapshot.py` 2868, `step_pipeline/engine/keeper_heal.py` 2104), `FUNCTION_BUDGETS` (пять личных потолков по факту: `gate.py::run_gate` 407, `gate.py::build_ctx` 382, `gate.py::main` 392, `gate.py::_decide_base` 358, `ui_server.py::_validate_patch` 632 — исключение до декомпозиции), `FUNCTION_MAX_LINES = 450` для остальных функций; функция `budget_violations(path, text, …)` возвращает нарушения с именем объекта и двумя числами (факт и потолок), длины функций считаются `ast.walk` по `FunctionDef`/`AsyncFunctionDef` (`end_lineno - lineno + 1`), строки файла — `len(text.splitlines())`. Пять случаев: T1 — текущие файлы и функции в бюджете; T2 — превышение строки файла ловится на временном файле `tmp_path`; T3 — превышение длины функции (личный потолок и общий предел) ловится на `tmp_path`; T4 — бюджет не выше фактического размера; T5 — заголовок «Переходы состояния», пять колонок, ≥ 10 строк данных и все 13 артефактов в `docs/ARCHITECTURE.md`.
- `.github/workflows/ci.yml`: в обеих джобах (`tests` и `tests-matrix`) в шаг «Зависимости» добавлен `ruff==0.17.4` и отдельный шаг «Линтер (ruff check .)»; тест бюджета бежит внутри существующего `coverage run --parallel-mode -m pytest`, новых шагов под него нет; триггеры, `paths-ignore`, `concurrency` и шаги покрытия не изменены.
- `docs/ARCHITECTURE.md`: подраздел `### 3.1 Переходы состояния (кто пишет и кто читает)` внутри §3 после таблицы артефактов и до разделителя перед §4 — таблица из 13 строк данных (13 артефактов плана: `pipeline.json`, `plan_N_state.json`, `plan_N_stop.json`, `queue.json`, `tick.lock`, `.pipeline/state/runs/`, `metrics.jsonl`, `notify.jsonl`, `health.json`, реестры находок `docs/reviews/`, `kanban.db`, `projects.json`, снимок панели), ячейки — адреса-символы кода без номеров строк. Существующие разделы не тронуты.
- `docs/CONTEXT.md`: один новый пункт первым в §8 (бюджет равен факту, T1 ловит рост, T4 запрещает поднимать потолок, `ruff check .` в CI, таблица 3.1 на 13 строк); шапка и прочие разделы не тронуты.
- Тесты: `tests/test_size_budget.py` — 5 passed, 0 failed (T1–T5); `ruff check .` — `All checks passed!`. Функций длиннее 450 без личного потолка — 0 (самая длинная без личного потолка — `gate.py::_prompt_review_decision`, 212 строк). Вне бюджета шага (кандидаты следующего плана): `setup_flow.py` 2843, `stats.py` 1290, `step_pipeline/ui/index.html` 5709 строк.
- Пометка: шаг 27-S3, риск `normal`; вышло в 0.69.0. Код плагина и `plugin.yaml` шаг не менял, версия — та, что в дереве на исполнении (0.68.1).

**Декомпозиция срезами: журнал и git-хелперы вынесены из `gate.py` в новый `engine/journal.py`, экран «Шаг» и `git show` — из `snapshot.py` в новый `step_view.py`; `gate.py` остаётся точкой входа с реэкспортом, поверхность `snapshot.*` не сужена, поведение и тексты не изменены. Шаг 27-S4, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/engine/journal.py` (новый, 264 строки): перенесены 10 функций и 2 константы из `gate.py` — `_journal_rows`, `journal_closed`, `journal_closed_with_remarks`, `append_journal_row`, `_git_ignored`, `commit_and_push`, `head_commit`, `commit_files`, `_declared_covers`, `journal_scope_tail`, `REMARKS_EVIDENCE`, `JOURNAL_SCOPE_NAMES`; плоские импорты движка (`registry`, `state_io`), `_run`/`_text_of`/`_f01_declared` берутся у `gate` в момент вызова (`import gate` внутри функции, проводка по Д1), тела функций не переписаны.
- `step_pipeline/engine/gate.py` (11919 → 11704 строки): `from journal import commit_and_push` наверху (нужен до `run_gate` — значение по умолчанию), остальные имена — блоком реэкспорта в конце рядом с `card_texts`/`questions`; `gate.X is journal.X` для всех 12 имён, `run_gate` (407 строк) не тронут.
- `step_pipeline/step_view.py` (новый, 1245 строк): транзитивное замыкание `step_detail` и `_git_show` из `snapshot.py` — 48 функций и 29 констант; здесь же кэш `git show` (`_GIT_SHOW_CACHE`, `GIT_SHOW_CACHE_LIMIT = 32`, собственный замок `_GIT_SHOW_LOCK = threading.RLock()`, ключ `(root, sha, limit)`, только успешные ответы, `deepcopy` наружу) и новая `clear_git_show_cache()` (Д4); в `snapshot` не импортирует.
- `step_pipeline/snapshot.py` (2868 → 1875 строк): определения и константы вынесены, импорт из `step_view` одним блоком в `try/except ImportError` (все 77 имён — поверхность `snapshot.имя` не сузилась); `clear_cache()` зовёт `step_view.clear_git_show_cache()` вместо `_GIT_SHOW_CACHE.clear()`, порядок очистки прежний; `_CACHE_LOCK` и кэши снимка остались на месте.
- `step_pipeline/engine/config.py`: `ENGINE_FILES_LEGACY` дополнен `journal.py` (Д6 — файла нет в «Файлы:» плана; легаси-копия без перечня читает только этот кортеж, без записи красный `tests/test_engine_e2e.py::test_legacy_copy_with_marker_reads_fallback`; ожидаемая находка F01 по `config.py` не блокирует).
- Таблица «до → после» (строки, AST-замер): `gate.py` 11919 → 11704, `snapshot.py` 2868 → 1875, `journal.py` — → 264, `step_view.py` — → 1245, `config.py` 1291 → 1291; `run_gate` 407 → 407.
- Бюджеты `tests/test_size_budget.py` понижены по факту: `gate.py` 11919 → 11704, `snapshot.py` 2868 → 1875; `ui_server.py` 5228, `keeper_heal.py` 2104 и потолки функций (`run_gate` 407, `build_ctx` 382, `main` 392, `_decide_base` 358, `_validate_patch` 632) не тронуты; новые `journal.py` и `step_view.py` в бюджет не входят (кандидаты следующего плана).
- Пометка о правке прежнего теста (Д5): одна строка в `tests/test_ui_server.py::test_roles_snapshot_has_six_rows` — путь чтения исходника `snapshot.py` → `step_view.py` (литерал `"roles": _plan_roles` переехал вместе с `step_detail`), проверка `source.count(...) == 1` не изменена; других правок прежних тестов нет.
- Тесты: новые `tests/engine/test_journal_module.py` (T1–T4: импорт `journal` без `gate`, строка журнала и `объём:`, повторное закрытие — no-op, имена `gate.*` — те же объекты) — `4 passed`; `tests/test_step_view.py` (T1–T4: тот же контракт полей `step_detail`, кэш `git show` по `(root, sha, limit)` и `deepcopy`, поверхность `snapshot` не сужена, `clear_cache` сбрасывает кэш) — `4 passed`; вместе с `tests/test_size_budget.py` (T1–T5) — `13 passed`. Гейты: `tests/engine/test_journal_scope.py tests/engine/test_commit.py tests/engine/test_next_step.py tests/test_ui_server.py tests/test_preview.py tests/engine/test_golden_verdicts.py tests/test_engine_e2e.py tests/engine/test_engine_integrity.py tests/test_panel_cache.py tests/test_findings_view.py tests/test_ui_plan_review_block.py tests/engine/test_runs_exec.py tests/engine/test_gate_e2e.py tests/engine/test_gate_decide.py tests/engine/test_max_actions.py tests/engine/test_finding_codes.py` — `414 passed, 1 skipped`; golden-эталоны (`tests/engine/golden/`) не менялись; `ruff check step_pipeline` — `All checks passed!`.
- Документы: `docs/ARCHITECTURE.md` (§2.1 дерево — строка `step_view.py`, §2.2 — строка `journal.py` и правка зоны `gate.py`, §3.1 — адреса `step_view.py::_GIT_SHOW_CACHE`, `_metrics_by_card`, `_plan_findings`, `_plan_state`, `_plan_stop`, `_step_runs`, `cards`), `docs/CONTEXT.md` (§4 дерево — `step_view.py` и `journal.py`, §8 — новый пункт первым), `CHANGELOG.md`.
- Пометка: шаг 27-S4, риск `normal`; вышло в 0.69.0. Код плагина и `step_pipeline/plugin.yaml` шаг не менял, версия — 0.68.1.

**Индекс артефактов по mtime: `stats.ArtifactIndex` и `cycle_metrics(..., index=None)` переразбирают только изменившиеся файлы, `snapshot.fingerprint` обходит каталоги через `os.scandir` и берёт конфиг из `_cached_config`; состав отпечатка и набор ключей метрик прежние. Шаг 27-S5, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/stats.py` (1290 → 1532 строки): класс `ArtifactIndex` (`len`, `in`, `lookup`, `store`, `drop`, `sync`; запись `Path → (mtime_ns, size, группа, разобранное, ошибки разбора)`), `cycle_metrics(root, cfg=None, index=None)` (сигнатура обратно совместимая), `_scan_dir` на `os.scandir` (`fnmatch` по прежним шаблонам, сортировка по имени), `_read_bytes` — единственное место чтения в модуле (`errors=None` — молча, как у отчёта ревью), `_read` — декодирование его результата; разбор плана, артефакта разведки, реестра находок, доказательства прогонов, пакета и истории вынесен в `_parse_*` с `(parsed, errors, cacheable)`, ошибки разбора хранятся в записи индекса и повторяются в том же порядке; отчёт ревью (`docs/reviews/plan-N.md`) и `sha256`/версия плана берутся из записи (`_review_state_parts`, `_review_state_indexed`), на неизменённых файлах `_review_state` не открывает ни отчёт, ни план; R18 дописан в docstring. `_autonomy_runs` читает доказательство один раз (было два на первый файл пары), `_packages_counts` — вынос файлов пакетов. `_autonomy_git`, `step_round_causes`, рендеры и плитки не менялись.
- `step_pipeline/snapshot.py` (1875 → 1916 строк): `_dir_entries`/`_dir_stat` на `os.scandir` (`entry.stat()` — на Windows из данных листинга), `fingerprint` и `_cycle_fingerprint` используют их и `_cached_config(root)` вместо `proj.read_config`; метки `config`/`plan:`/`draft:`/`state:`/`review:`/`research:`/`board`/`registry`/`profile:`/`key:*`, состав троек и сортировка прежние; временного кэша результата `fingerprint` нет (Д4: `tests/test_ui_server.py::test_panel_snapshot_lives_by_fingerprint_not_by_ttl`, `::test_snapshot_cache_rebuilds_after_review_appears`, `::test_snapshot_serves_stale_while_another_build_is_in_flight`, `tests/test_panel_cache.py::test_review_change_resets_step_cache_and_cycle_metrics`); `_ARTIFACT_INDEX` под `_CACHE_LOCK`, `_artifact_index(root)`, `_build_snapshot` передаёт `index=`, `clear_cache()` очищает словарь; `step_fingerprint` не тронут.
- `tests/test_stats_index.py` (новый): T1–T5 по Д6 — повторный вызов не открывает `_read_bytes` и правка плана читает один файл, проводка `_artifact_index` и сброс `clear_cache`; удалённый реестр уходит из индекса и чисел, возврат возвращает числа; равенство `cycle_metrics` с индексом и без индекса (все ключи, `by_plan`, `errors`, включая реестр без шапки и правку плана с отчётом); `fingerprint` равен без правок и меняется после правки плана/нового отчёта/нового файла состояния и при другом `key:plan`, состав меток прежний; исчезнувший во время чтения и между листингом и `stat` файл доказательства — строка в `errors`, а не исключение.
- `tests/test_size_budget.py`: потолок `step_pipeline/snapshot.py` 1875 → 1916 (факт после правки, +41 строка); прочие потолки не тронуты.
- Замер (`tools/panel_bench.py --root . --runs 1 --idle-seconds 5`, один стенд подряд): «до» `stats_ms` 1748, `fingerprint_ms` 442, `warm_snapshot_ms` 444; «после» — `stats_ms` 2068 (тот же путь без индекса, Д7; хост шумный), `fingerprint_ms` 39, `warm_snapshot_ms` 63. Отдельный замер Д7: `cycle_metrics(root, cfg, index=...)` на прогретом индексе — 0 открытий `_read_bytes`, после правки одного плана — 1 файл; без индекса — 396; `git show` (~1,0 с, 107 sha) в индекс не входит (R17). `tools/panel_bench.py` не менялся: его `stats_ms` меряет путь без индекса (Д7).
- Документы: `docs/CONTEXT.md` §8 (пункт первым) и §11 (фраза про индекс), `CHANGELOG.md`.
- Пометка: шаг 27-S5, риск `normal`; вышло в 0.69.0. Код плагина и `step_pipeline/plugin.yaml` шаг не менял, версия — 0.68.1.

**Один машинный контракт плагин↔движок: `step_pipeline/contract.json` (протокол 1 и девять словарей) читают движок, панель и doctor; `setup --upgrade` ждёт живой `tick.lock` и подменяет файлы движка через staging и `os.replace`. Шаг 27-S6, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/contract.json` (новый): десять ключей в порядке плана — `protocol` (целое 1), `roles` (= `engine/config.py::DEFAULTS["profiles"]`), `runtimes_defaults` (= `DEFAULTS["runtimes"]`), `risk_gate_modes`, `prompt_review_modes`, `budget_roles`, `budget_fields` (массивы строк = одноимённые кортежи движка), `config_keys` (14 имён = `ui_server.CONFIG_KEYS`), `role_defaults` (= `dispatcher.py::ROLE_DEFAULTS`, шесть ролей), `status_labels` (= `engine/gate.py::STATE_LABELS`); UTF-8, отступ 2, один завершающий перевод строки.
- `step_pipeline/engine/config.py`: `CONTRACT_NAME = "contract.json"`, `PROTOCOL = 1`, `_load_contract(folder=None)` (файла нет — `{}`; не JSON-объект или `protocol` не целое — `ConfigError`), `_apply_contract()` переприсваивает `PROMPT_REVIEW_MODES`, `RISK_GATE_MODES`, `BUDGET_ROLES`, `BUDGET_FIELDS`, `DEFAULTS["profiles"]`, `DEFAULTS["runtimes"]` значениями контракта (строки-литералы остались в тексте как умолчание — их находит регулярка прежнего теста паритета); в начале `load()` — проверка протокола: чужой целый → `ConfigError(f"протокол {got}, ожидался {PROTOCOL}")`.
- `step_pipeline/ui_server.py`: `CONTRACT_PATH`, `load_contract(path=None)` (битый файл — `RuntimeError`), `CONTRACT = load_contract()`; `CONFIG_KEYS`, `RUNTIME_KEYS` (ключи `runtimes_defaults`), `RISK_GATE_MODES`, `PROMPT_REVIEW_MODES`, `BUDGET_ROLES`, `BUDGET_FIELDS` собираются из контракта; `state_contract(project)` → словарь `plugin_protocol`/`project_protocol`/`status` (`ok`/`mismatch`/`absent`/`invalid`)/`read_only`/`message`; `State.__init__` кладёт `self.contract` и при `read_only` пишет строку в журнал панели; `Handler._snapshot_body` отдаёт `data["contract"]` рядом с `version`/`ui_sha`; `Handler._contract_refusal(state)` отвечает 409 `{"ok": False, "error": …, "contract": …}` и вызывается в `_dispatch_post` (`/api/action` после `_choose_project`) и в `_post_plan_accept`, `_post_plan_command`, `_post_plan_add`, `_post_plan_mode`. `ui/index.html` не менялся (вне файлов шага), прочие константы панели — прежние литералы.
- `step_pipeline/setup_flow.py`: `UPGRADE_WAIT_SECONDS = 60.0`, `UPGRADE_POLL_SECONDS = 2.0`, импорт `engine.state_io` (в `try/except ImportError`, как в `rollout.py`); `copy_engine` добавляет пару `<plugin>/contract.json → .pipeline/contract.json`, изменившиеся файлы кладёт во временный каталог `.pipeline/.upgrade-tmp-<PID>`, затем подменяет цели `os.replace` по одному (повтор `PermissionError` 40×50 мс), временный каталог удаляется в `finally`; `upgrade(project, log, *, trust=True, upgrade_wait_seconds=…, upgrade_poll_seconds=…, sleep=time.sleep)` перед копированием ждёт живого `tick.lock` (бюджет уменьшается на запрошенный `sleep`), протухший замок не ждёт, живой по истечении — отказ кодом 2 с «идёт тик (PID N, начат HH:MM), повторите позже». `ENGINE_FILES`, `engine_source_files`, `engine_digest`, `write_engine_marker`, `engine_drift`, `engine_extra`, `copy_roles` контракт не видят.
- `step_pipeline/doctor.py`: `_contract_rows(project, notes, problems)` внутри ветки дрейфа движка — пять исходов (нет файла — заметка; нечитаем/протокол не целое — проблема; протоколы разные — проблема с числами; равны, байты разошлись — проблема; равны и байты — заметка), протокол плагина читается из `proj.PLUGIN_DIR / "contract.json"`.
- Тесты: новые `tests/test_contract.py` — T1–T4 (совпадение контракта со словарями движка/панели/проекта, дрейф одного словаря ловится, чужой протокол → код 2 и только чтение панели с 409, проект без контракта работает как прежде), `tests/test_setup_upgrade_lock.py` — L1–L4 (живой замок ждут и отказывают с PID, протухший не ждёт, без замка обновление идёт, staging + `os.replace` и сбой staging цели не меняет). Прогоны: `tests/test_contract.py tests/test_setup_upgrade_lock.py` — 8 passed; `tests/test_setup_flow.py tests/test_setup_engine_files.py tests/test_doctor_drift.py tests/test_ui_server.py` — 341 passed, 2 skipped; `tests/test_size_budget.py tests/test_engine_e2e.py tests/test_ui_control_extra.py tests/test_ui_plans_tab.py tests/test_doctor_cron.py tests/engine/test_tick.py tests/test_manifest_hygiene.py` — 60 passed; `ruff check step_pipeline` и новые тесты — clean. Потолок `step_pipeline/ui_server.py` в `tests/test_size_budget.py` 5228 → 5301 (факт после правки).
- Документы: `docs/CONTEXT.md` §4 (строка `contract.json` в дереве пакета) и §8 (пункт первым), `CHANGELOG.md`.
- Пометка: шаг 27-S6, риск `normal`; вышло в 0.69.0. `step_pipeline/plugin.yaml` шаг не менял, версия — 0.68.1.

**Качество: ветвевое покрытие с порогами по модулям, типизация (dev), property-тесты парсера/`safe_path`/конфига, контрактные тесты HTTP API и аудит доступности UI. Шаг 27-S7, риск `normal`; вышло в 0.69.0.**

- `.coveragerc`: `branch = True` в `[run]` (ветвевое покрытие считается наравне со строковым); в `[report]` добавлен `omit` для `**/.pipeline/gate_full.py` (временные копии движка из фикстуры `tests/test_snapshot_batch.py` больше не тянут `TOTAL` вниз, сам `gate.py` меряется на месте) и для временных стендов `**/pytest-step-pipeline/**`, `**/pytest-of-*/**` (их исходники попадают в `.coverage` по `include`, а стенды удаляет `tests/conftest.py::pytest_sessionfinish` — без `omit` отчёт падал `No source for code`, EXIT=1); `fail_under = 78`, `include` и `[paths] engine` не тронуты, комментарий шапки объясняет ветви.
- `requirements-dev.txt`: пин `mypy==2.5.0` с комментарием «только проверка типов, в рантайм не входит» (движок и плагин остаются stdlib-only).
- `mypy.ini` (новый): `[mypy]` (`python_version = 3.11`, `ignore_missing_imports = True`, `follow_imports = silent`) и узкие послабления по коду ошибки на модуль — `snapshot` (`no-redef`, `union-attr`, `arg-type`, `assignment`, `call-overload`), `stats` (`union-attr`, `index`), `ui_server` (`assignment`, `arg-type`, `index`); `dispatcher` — без послаблений. Гейт: `mypy --config-file mypy.ini step_pipeline/ui_server.py step_pipeline/snapshot.py step_pipeline/stats.py step_pipeline/dispatcher.py` → `Success: no issues found in 4 source files`.
- `.github/workflows/ci.yml`: в обеих джобах (`tests`, `tests-matrix`) в «Зависимости» добавлен `mypy==2.5.0`, новый шаг «Типизация (mypy)» и три шага «Порог ветвевого покрытия …» после гейта `gate.py` — `ui_server.py` `--fail-under=76` (факт 78), `snapshot.py` `84` (факт 86), `stats.py` `88` (факт 90); существующие шаги, триггеры и `hermes plugins validate` не менялись.
- `tests/test_property_plan.py` (новый, 5 случаев): случайный markdown (seed 20261225, 80 текстов) не роняет `next_step.plan_steps` и `plan_lint.lint_file`; валидный план из 1–5 шагов разбирается в ровно `S1..Sk` и даёт `build_package(...)["steps_total"] == k`; тот же план в случайном мусорном окружении; `itertools`-пары мусорных строк; отсутствующий файл — пустой список.
- `tests/test_property_paths.py` (новый, 5 случаев + 1 skip): 400 случайных путей (seed 20261225) — только `UnsafePath` или путь строго внутри корня; классы «точно наружу» (`..`, абсолютные пути, пустая строка, dot-файлы) — всегда `UnsafePath`; юникод-имя и путь с пробелом внутри; симлинк наружу (skip на Windows без права на симлинки); `read_text_safe` по пути наружу.
- `tests/test_property_config.py` (новый, 3 случая): 80 классов отвергаемого мусора по 17 ключам со строгими валидаторами — `ConfigError` с именем ключа в тексте, не `KeyError`/`TypeError`/`AttributeError`; случайный микс мусора (120 конфигов) — только `ConfigError`; базовый `{"board": "testboard"}` грузится.
- `tests/test_api_contract.py` (новый, 4 случая): `SCHEMAS` — наборы ключей верхнего уровня десяти GET-маршрутов (`/api/snapshot` 47 ключей, `/api/step` 20, `/api/projects` 4, `/api/dispatcher` 7, `/api/metrics` 12, `/api/health` 4, `/api/notify` 7, `/api/config` 8, `/api/checks` 7, `/api/setup` 7), снятые фактическими ответами; лишний или пропавший ключ — падение с диффом (`missing=… extra=…`); `/api/step` без параметров — 400; неизвестный маршрут — 404 JSON.
- `tests/test_ui_a11y_e2e.py` (новый, 7 случаев, 13 правил; ответ Q1 = B — статический аудит разметки без Playwright и axe-core): `nav#tabs-nav[role=tablist]` и девять вкладок `role=tab` с `aria-selected`/`aria-controls`, `tabsKeydown` с `ArrowRight`/`ArrowLeft` и `showTab`, `focusableIn`/`trapFocus`/`showDialog`/`restoreDialogFocus` и глобальный `keydown` с `dialog[open]`, `aria-label` у пяти диалогов, пять вхождений `aria-live`, ноль дублей `id`, у всех 93 полей есть доступное имя (`label`, `aria-label`/`aria-labelledby`/`aria-describedby`, `title`), у 42 кнопок — текст или `aria-label`, `img` — 0.
- Замер ветвевого покрытия (полный прогон, `branch = True`, с `omit` в `[report]`: `**/.pipeline/gate_full.py`, `**/pytest-step-pipeline/**`, `**/pytest-of-*/**`): «до» → «после» — `ui_server.py` 78 → 78, `snapshot.py` 86 → 86, `stats.py` 90 → 90, `dispatcher.py` 92 → 92 (порога нет); `TOTAL` 85 % (без трёх временных копий `gate_full.py` из фикстуры `tests/test_snapshot_batch.py`, которые `include` считал отдельно, а `[paths] engine` к `gate.py` не сводит). Порог `fail_under = 78` не снижен, гейт `coverage report -m --fail-under=78` → EXIT=0 (`No source for code` 0 строк).
- Мутационная проверка контракта: убран ключ `ui_sha` из `SCHEMAS["/api/health"]` → `AssertionError: /api/health: missing=[] extra=['ui_sha']`; добавлен несуществующий `no_such_key` → `missing=['no_such_key'] extra=[]`; ключ возвращён → `4 passed`.
- Тесты: новые файлы — `23 passed, 1 skipped`; соседи (`test_ui_a11y.py`, `test_plan_lint.py`, `test_size_budget.py`, `test_markers.py`, `tests/engine/test_next_step.py`, `tests/engine/test_config_registry.py`) — зелёные, включая `tests/test_plan_lint.py` (9 предупреждений: четыре legacy-плана без строки «Конституция:» и пять шагов плана 12 с прозой в «Риск:»); полный прогон — `2344 passed, 4 skipped`; `ruff check .` — `All checks passed!`; `mypy` — `Success: no issues found in 4 source files`.
- Документы: пункт первым в `docs/CONTEXT.md` §8 (что введено, послабления `mypy.ini`, грабли Д2/`--fail-under=0`/NUL/`update`, итог замера) и `CHANGELOG.md`.
- Пометка: шаг 27-S7, риск `normal`; вышло в 0.69.0. `step_pipeline/plugin.yaml` шаг не менял, версия — 0.68.1.

## 0.68.1 — 21.12.2026

**Исправлен горизонтальный скролл панели на 360–1920 px: шапка переносится на любой ширине, grid-дети `.cols` сжимаются по контейнеру. Дефекты D1/D2 живой проверки 0.68.0.**

- `step_pipeline/ui/index.html`: D1 — `header` получил `flex-wrap: wrap` и `gap: 8px 16px` в базовом правиле (раньше перенос включался только в `@media (max-width: 380px)`, и при 400–1920 px шапка шириной ~2054–2258 px уводила кнопки действий за экран); `header > * { min-width: 0; }`. D2 — в `@media (max-width: 900px)` добавлены `.cols > *, .flow > *, .ov-grid > *, .events-filters > *, .step-times > * { min-width: 0; }` и `section { overflow-x: auto; }` (grid-дети без `min-width: 0` растягивались по min-content таблиц: секции 468 px при окне 400 и 1023 px при 768).
- Тесты: `tests/test_ui_responsive.py` — новый статический случай T6 `test_header_wraps_and_grid_children_shrink` (перенос шапки, `min-width: 0` у детей, `overflow-x: auto` в блоке 900).
- Проверка: живая панель на 360/400/480/768/1280/1440/1920 px — `documentElement.scrollWidth <= innerWidth` на всех ширинах.
- Пометка: выпуск 0.68.0 оставлен как есть, дефект D1/D2 исправлен патчем 0.68.1.

## 0.68.0 — 21.12.2026

> Примечание: в выпуске 0.68.0 панель давала горизонтальный скролл на 360–1920 px (дефекты D1/D2 живой проверки); исправлено в 0.68.1.

**Частичный рендер секций панели: неизменённые блоки не перезаписываются, фокус/выделение/скролл/открытые `<details>` сохраняются, скрытая вкладка копит данные, клики в перерисовываемых списках делегированы по `data-action`. Шаг 26-S1, риск `normal`.**

- `step_pipeline/ui/index.html`: блок `// ── частичный рендер секций (план 26 S1)` — `sectionHash` (FNV-1a 32 бита), `sectionHashes`, `paintSection(id, html)` (сравнение хэша до записи `innerHTML`, возврат `true` только при записи), `saveSectionState`/`restoreSectionState`/`focusSelector` (фокус по id или селектору с индексом совпадения, выделение поля, скролл окна и узлов, открытые `details` по `data-key`/`id`), `scheduleRender` (один `requestAnimationFrame`-колбэк, `frameQueued`), `flushPendingRender` (`document.hidden` + `pendingData`), `ACTION_HANDLERS` и `bindActionDelegation`. Через `paintSection` идут шестнадцать секций: `plans`, `steps`, `flow-summary`, `flow`, `cards`, `journal`, `ov-bars`, `roles-rows`, `cy-grid`, `au-grid`, `load-grid`, `health-grid`, `rollout-rows`, `events-rows`, `step-cards`, `step-questions`; мёртвая запись `events-rows` в `renderEvents` убрана; у `details` в `renderStep` появился `data-key`; оба входа кадра (`onFrame`, `refresh`) идут через `scheduleRender`, `visibilitychange` при возврате зовёт `flushPendingRender()` до `startEvents()`.
- Делегирование `data-action` на десять действий (`plan-select`, `plan-approve`, `event-open`, `event-goto`, `event-file`, `copy-trust`, `step-output`, `step-comments`, `project-select`, `project-remove`): сняты `bindApprove` и её вызовы, перевешивания `onclick` в `drawEvents`, `render(data)`, `renderRoles`, `renderStep`, `renderProjects`, лишний `bindPlanActionsFor(box)` в `renderClosedPlans`; слушатель один на `document` (по образцу `[data-disp-op]`).
- Тесты: новый `tests/test_ui_render.py` (5 случаев T1–T5: хэш секции и `paintSection`, rAF-схлопывание, скрытая вкладка, сохранение `details`/фокуса/скролла, делегирование `data-action`); `tests/test_ui_plans_tab.py`, `tests/test_ui_plans_filter.py`, `tests/test_ui_overview_plans.py`, `tests/test_ui_server.py` — 261 passed, 1 skipped; соседние UI-тесты (гейт 3) — 156 passed; `ruff check step_pipeline` — clean.
- Документы: пункт в `docs/CONTEXT.md` §8 о `paintSection`, `data-key` и `data-action`.

**Состояние связи и доступность панели: бейдж потока и возраст снимка в шапке, скелетоны с `aria-busy`, `aria-live` у тоста и строки статуса, ошибки формы у поля, блок «Задания» с хвостом лога. Шаг 26-S2, риск `normal`.**

- `step_pipeline/ui/index.html`: в шапке `#conn` (бейдж потока: «онлайн» / «переподключение» / «нет связи», `setConn`/`renderConn`, `stream.onopen`/`stream.onerror`, успешный и упавший `refresh()`) и `#fresh` («обновлено N сек назад» от `last_build_at` снимка, `tickFresh` в `tickTimes`); скелетоны класса `skeleton` и `aria-busy="true"` у `#overview`/`#plans-rows`/`#events-rows` (`markLoaded` зовётся из `render(data)`, `renderPlansTab`, `drawEvents`); `#toast` — live-регион (`role`/`aria-live` переключаются в `toast`), тост живёт 8 с и закрывается кнопкой `#toast-close` (`.toast.show` включает `pointer-events: auto`); `#plans-status` — `role="status"`/`aria-live="polite"` (отказ — `alert`/`assertive` в `planStatus`); ошибки у поля — `fieldForError`/`showFieldErrors`/`clearFieldErrors`, разметка `err-поле` с `aria-describedby`/`aria-invalid` для формы настроек, мастера и Telegram (общая сводка `#config-error`, карточка шага и тост остаются); секция `#jobs` и `renderJobs` по `data.jobs` (статус-pill, `progress`, итог, хвост лога `.slice(-20)` в `pre.job-log` со скроллом, пусто — «заданий нет»).
- `step_pipeline/snapshot.py`: `_build_snapshot` пишет `last_build_at = int(time.time())` — поле едет в кэше снимка и переживает переподключение; существующие ключи снимка не изменены.
- Тесты: новый `tests/test_ui_a11y.py` — пять случаев T1–T5 (`test_connection_badge_and_fresh_age`, `test_live_regions_for_toast_and_status`, `test_skeletons_and_aria_busy`, `test_field_errors_have_aria_attributes`, `test_snapshot_last_build_at_and_jobs_block`); переведён один литерал в `tests/test_ui_plans_buttons.py` (строка `#plans-status` — id + класс + `role`/`aria-live`, проверка не удалена); `tests/test_ui_a11y.py` — 5 passed; `tests/test_ui_server.py tests/test_ui_novice.py tests/test_setup_ui.py` — 281 passed, 1 skipped; соседние UI-тесты (гейт 3) — 89 passed; `ruff check step_pipeline` — clean.
- Документы: пункт в `docs/CONTEXT.md` §8 о связи и возрасте данных в шапке, live-регионах и ошибках у поля.

**Адаптивная вёрстка и клавиатура панели: брейкпоинты 1200/900/600, `.tabs` со скроллом и кнопкой «Разделы», таблицы-карточки с `data-label`, touch-цели ≥ 44 px, `prefers-reduced-motion`, стрелки и roving `tabindex` у вкладок, focus-trap и возврат фокуса в диалогах. Шаг 26-S3, риск `normal`.**

- `step_pipeline/ui/index.html`: CSS — прежний блок `@media (max-width: 980px)` заменён брейкпоинтами 1200 (`.ov-grid` три колонки), 900 (`.cols` одна, `.flow` и `.ov-grid` две) и 600 (одна колонка у сеток, `.plan-card` одна колонка); блок 380 остался последним из блоков ширины, после него — `@media (prefers-reduced-motion: reduce)` (`animation/transition: none`, `scroll-behavior: auto`); в блоке 600 — `.tabs` с `overflow-x: auto` и `flex-wrap: nowrap`, `.tab { flex: 0 0 auto; }`, `.tabs.collapsed { display: none; }`, `#tabs-toggle { display: inline-block; }`, `button, .tab, select, input:not([type=checkbox]) { min-height: 44px; }`, таблицы-карточки (`table`/`tr`/`td` — `display: block`, `thead` скрыта, `td::before` с `attr(data-label)`, `td:first-child` — заголовок строки). Разметка: кнопка `#tabs-toggle` «Разделы» (`aria-controls="tabs-nav"`, `aria-expanded="true"`) вне `role="tablist"`, у `nav` появился `id="tabs-nav"`, у вкладок roving `tabindex` (`0` у активной, `-1` у остальных). JS: `toggleTabs` (класс `collapsed` и `aria-expanded`), `showTab` держит подпись кнопки «Разделы: <активная вкладка>» и прокручивает активную вкладку в видимую область (`scrollIntoView`), `tabsKeydown` (стрелки `←/→`, `Home`/`End`, перенос фокуса), `labelTables(root)` (текст `thead th` по индексу → `data-label` каждой `td`; вызов из `paintSection` после `restoreSectionState` и после прямых записей таблиц в `renderProjects`, `renderRunning`, `renderDispatcher`, `renderNovice`, `renderNotify`), диалоги — `focusableIn`, `trapFocus` (вызов в глобальном `keydown` до выхода по `typing`), `showDialog` (запоминает `_opener`, единственный `showModal()` в странице), `restoreDialogFocus` на событии `close`.
- Тесты: новый `tests/test_ui_responsive.py` — пять статических случаев T1–T5 (`test_breakpoints_600_900_1200_present`, `test_tabs_scroll_and_collapse`, `test_tables_become_cards_with_data_label`, `test_touch_targets_and_reduced_motion`, `test_tabs_keyboard_and_dialog_focus_trap`); `tests/test_ui_responsive.py` — 5 passed; `tests/test_ui_plans_tab.py tests/test_ui_server.py` — 255 passed, 1 skipped; остальные UI-тесты разметки (гейт 3) — 107 passed; `ruff check step_pipeline tests/test_ui_responsive.py` — clean. Проверки соседних тестов не переводились.
- Документы: пункт в `docs/CONTEXT.md` §8 об адаптивности, `labelTables`, вкладках и диалогах.

**Панель управляет конвейером: остальные ключи `pipeline.json`, owner-подтверждение, закрытие находки шага фактом, дифф коммита и «Требует внимания».** (Шаг 26-S4, риск `high`.)

- `step_pipeline/ui_server.py`: валидация `_validate_patch` для `routing`, `skills`, `profiles`, `max_plan_growth`, `tools`, `runtime_guard`, `step_runs`, `plans.legacy` и всех полей `notify` (вложенные `commands`/`dialog` сливаются по полям, чужие поля — отказ с именем ключа); константы `ROUTING_KEY_RE`, `TRUST_CHECK_MODES`, `OWNER_KEYS` — зеркала движка (`engine/config.py`), паритет стережётся тестом; owner-ключи (`driven_plans`, `profiles`): `act_preview_config` отдаёт `owner` и заметку, `act_save_config` при изменённом owner-ключе без `confirm: true` отвечает 409 `confirm_required` с диффом и ничего не пишет (`_dispatch_post` отдаёт 409 по `confirm_required`); `act_close_finding` + `ACTIONS["close_finding"]` (пустой факт — 400, вывод `plan_accept.close_step_finding` перехвачен, код 2 → 400, в предпросмотре — 403, прочие действия по-прежнему 400); `_step_findings_view` и ключ `step_findings` в `/api/step` (до кэша шага); `attention_block` и ключ `attention` в теле снимка (проблемы диспетчера + стопы `health.json`, дедуп по `(проект, план)`, сбой диспетчера — `available: false` без падения снимка).
- `step_pipeline/ui/index.html`: `details#cfg-extra` с JSON-полями `routing`/`skills`/`profiles`/`tools`/`runtime_guard` и полями `max_plan_growth`, `step_runs`, `plans.legacy`, всех `notify.*`; `parseJsonField`, `configPatch` шлёт только изменённое (JSON-ошибка `ключ: не JSON — …` у поля), `loadConfigForm` заполняет поля и `configLoaded`, `CONFIG_ERROR_FIELDS` + `#config-owner`, обработчик `save-config` показывает `window.confirm` с диффом и повторяет POST с `confirm: true`; блок находок шага `#step-findings-registry`, `stepFindingsHtml`, кнопка «Закрыть фактом» (`data-action="finding-close"`), диалог `#finding-dialog` и обработчик `finding-submit`; `diffHtml` и CSS `.diff-add`/`.diff-del`/`.diff-hunk`/`.diff-plain`, дифф коммита через `innerHTML`; секция `#attention` и `renderAttention` (через `paintSection`, ссылка на карточку для `kind: "card"`); `dispCardLinks`, колонка карточек `profiles[].current` со ссылками `#dispatcher?card=…`, `dispCardFilter`, подсветка `disp-card-current`, заметка `#disp-card-note` со сбросом, `showCard`/`clearCardFilter`/`routeDispatcherHash` и `hashchange`; `#plans-sort`, `sortPlansTab` (вне блока `filterPlansTab`), `data-closed` в `planCard`.
- Тесты: новый `tests/test_ui_control_extra.py` (T1–T7: валидация ключей + паритет констант и статика формы; owner-подтверждение 409/200 и неизменённый owner; `close_finding` факт/статус/реестр и `/api/step`; 403 в предпросмотре; «Требует внимания» по двум проектам и отказ диспетчера; классы диффа; ссылка на карточку и сортировка); `tests/test_ui_server.py::test_save_config` — добавлена одна строка `"confirm": True`; `tests/test_ui_plan_findings.py` — новый случай `test_step_findings_block_has_close_fact_button`.
- Документы: пункт в `docs/CONTEXT.md` §8 о панели над `pipeline.json`, owner-ключах, `close_finding`, `diffHtml` и `sortPlansTab`.

## 0.67.0 — не выпущено

> Примечание: раздел 0.67.0 отдельным релизом не выпускался — записи 25-S1–25-S3 вышли в 0.68.0 (21.12.2026), записи 25-S4–25-S6 вышли в 0.69.0 (26.12.2026).

**Замер «после» панели и перф-регрессия: цели P0 проверены на том же стенде цифрами, пять случаев `tests/test_panel_perf.py` ловят откат SSE-кэша, кэша `git show`, gzip, SQL диспетчера и кэша `cycle_metrics`. Шаг 25-S6, риск `normal`; вышло в 0.69.0.**

- `tools/panel_bench.py`: контракт JSON вырос с 12 до 17 ключей — `tick_ms` (ответ `202` на `POST /api/action` `tick` с `async`, ожидание задания через `ui_server.jobs_view`, заглушка движка для `--run`/`--stop`/`--resume` — `_install_engine_stub`), `step_http_ms` (второй, тёплый `GET /api/step`), `idle_cpu_ms` (`time.process_time` за окно простоя), `html_gzip_bytes` и `snapshot_gzip_bytes` (длины тел `/` и `/api/snapshot` с `Accept-Encoding: gzip`); `CONTRACT_KEYS` 17, `TIME_KEYS` 9 (`typical` по девяти `*_ms`), `SIZE_KEYS` 4, `COUNTER_KEYS` 4, `meta.tick_status`. Окно простоя считает пересборки уже открытого потока: перед `counter.reset()` — `snapshot.clear_cache()` и одно открытие `/api/events` (цена подключения — `cold_snapshot_ms` и `reconnect_builds`), поэтому с `SNAPSHOT_MAX_AGE` = 60 с в простое 0 сборок и 0 запусков движка.
- `tests/test_panel_perf.py` (новый, 5 случаев, порогов по миллисекундам нет): T1 — два reconnect `/api/events` с паузой 3,0 с (`CACHE_TTL` < 3,0 < `SNAPSHOT_MAX_AGE`) дают одну сборку снимка; T2 — повторный `GET /api/step` с `If-None-Match` даёт 304 и ноль новых `git show`, плюс прямой повтор `snapshot.step_detail` дважды без новых `git show` (кэш `_GIT_SHOW_CACHE`); T3 — gzip `/` и `/api/snapshot` меньше и разжимается в то же тело, `/api/health` не сжимается; T4 — `dispatcher.build` на базе 500 терминальных карточек × 5 прогонов и 2 активных читает `task_runs` только активных (`task_id IN`, `MAX(id)`, строк ≤ 3); T5 — `cycle_metrics` один раз на отпечаток, правка отчёта ревью даёт второй вызов. Окружение изолировано (`LOCALAPPDATA` → `tmp_path`, сняты `PIPELINE_KANBAN_DB`/`HERMES_KANBAN_DB`, кэши чистятся до и после случая).
- `tests/test_panel_bench.py`: `KEYS` 17, `TIME_KEYS` 9 (ответ A на Q-2 реестра вопросов плана 25).
- Отчёт «после»: `docs/reports/2026-12-15_panel-p0-after.json` (17 ключей, `runs` 3, `idle_seconds` 60, sha256 `58e3f7a3fa07abcf375c85dfdd62d71f082759cdd2f7d9d79467213c982ec7e1`) и `docs/reports/2026-12-15_panel-p0-after.md` (таблица до/после/цель по 17 метрикам, CPU простоя, разрыв холодного снимка, проверка откатом пяти механизмов, раздел о нагрузке хоста). Факт: «Тик» 17 мс (< 200), простой 0 сборок и 0 запусков движка/мин, `reconnect_builds` 1, `snapshot_gzip_bytes` 26 883 (< 40 КБ); под нагрузкой хоста (контрольные метрики неизменного кода хуже в 4,4–5,8 раза) не подтверждены `step_http_ms` 148 (< 80) и `dispatcher_ms` 782 (< 300), холодный снимок 10 524 мс (разрыв — план 27 S5), CPU простоя 18,5 % ядра (watcher отпечатка, план 27 S5 по ответу A на Q-3), `html_gzip_bytes` 83 216 байт (HTML вырос до 329 203, +28,7 %).
- Тесты: `tests/test_panel_perf.py` — `5 passed` три прогона подряд (72,29 / 68,66 / 68,75 с); `tests/test_panel_bench.py tests/test_size_budget.py` — `8 passed`; соседи (`tests/test_ui_jobs.py tests/test_panel_cache.py tests/test_ui_guard.py tests/test_ui_events_lifecycle.py`) — `25 passed`; `ruff check .` — clean. Версия `step_pipeline/plugin.yaml` шагом не менялась (`0.68.1`).

**Панель закрыта от DNS-rebinding и чужих страниц: единый guard `Host`/`Origin`/`Sec-Fetch-Site` на GET и POST, `--host` вне петли не поднимает сервер. Шаг 25-S5, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/ui_server.py`: `Handler._guard_request(method)` — один guard для `do_GET` и `do_POST` (зовётся до `_measure` и маршрута): только петля, `Host` из трёх форм (`127.0.0.1:порт`, `localhost:порт`, `[::1]:порт`; порт из `server_address`), иначе `403` «чужой Host» до чтения файлов и сборки снимка; `Origin` и `Sec-Fetch-Site`, если переданы, — только из панели (`Handler._guard_origin_site`, общий с `_guard_post`); `_guard_post` сохраняет `415` на Content-Type и `403` без метки `X-Pipeline-Panel`; локальный дубль проверки `Host` из `_get_metrics` снят. `LOOPBACK_HOSTS`/`_is_loopback_host` — `make_server` и `serve` бросают `ValueError` «UI слушает только петлю; удалённый доступ — через прокси/Tailscale» до `State`, сокета и `busy_version`.
- `step_pipeline/cli.py`: `cmd_ui` после ветки `--stop` и до `--detach` проверяет `args.host`; адрес вне петли → `ошибка: …` в stderr и код 2, `ui_control.start`/`ui_server.serve` не зовутся.
- Тесты: новый `tests/test_ui_guard.py` (T1–T7) → `7 passed` (три прогона подряд); `tests/test_ui_server.py` и `tests/test_cli_ui_port.py` — без правок; `ruff check step_pipeline` — clean. Потолок `step_pipeline/ui_server.py` в `tests/test_size_budget.py::FILE_BUDGETS` пересчитан по факту (5197 → 5228).
- Документы: `README.md` (правило guard и `--host` вне петли), `docs/CONTEXT.md` §8 (пункт «план 25 S5», снята устаревшая фраза 27-S1). Версия `step_pipeline/plugin.yaml` шагом не менялась.

**Дешёвые запросы панели: `/api/step` из кэша по отпечатку с ETag/304, SQL диспетчера по активным карточкам, stale-while-revalidate `/api/projects`, gzip и ETag `/`. Шаг 25-S4, риск `normal`; вышло в 0.69.0.**

- `step_pipeline/snapshot.py`: `_GIT_SHOW_CACHE` (ключ `(root, sha, limit)`, только успешные ответы, `deepcopy` наружу, потолок 32), `step_fingerprint(root, plan_id, step_id, board)` (только `stat` источников экрана шага — включая реестр находок шага `step-{план}-{ШАГ}-findings.md`, прогоны, борду — и строку HEAD из `.git` через `_git_head`, без запуска git; содержимое `pipeline.json` для путей `paths.*` — из `_CONFIG_CACHE` по `(root, mtime_ns, size)`), `_CYCLE_CACHE` и `_cycle_fingerprint` (отпечаток снимка плюс `docs/research/*.md`), `clear_cache()` чистит все три кэша; `_build_snapshot(root, plan, preview, board)` — прежняя сигнатура, `stats.cycle_metrics` один раз на отпечаток, наружу копия.
- `step_pipeline/dispatcher.py`: `_cards` читает `task_runs` одним SQL только по активным карточкам (`task_id IN (...) AND id IN (SELECT MAX(id) FROM task_runs GROUP BY task_id)`, пачки по 500; пустой список — без запроса), кэши `_CARDS_CACHE` по `(путь, mtime_ns, size)` и `_TOKENS_CACHE` по `(profile, root, mtime_ns, size, int(now // 60))`, наружу копии, `clear_cache()` чистит оба; в строку процесса `build` добавлены `run_status`/`run_outcome`.
- `step_pipeline/ui_server.py`: `Handler._get_step` — `State.step_cache` хранит `(тело, ETag)` по ключу с отпечатком, `304` при `If-None-Match`, `Cache-Control: no-cache`, `step_findings` в теле и ETag, ошибки 400/404 не кэшируются; `_projects_payload` — stale-while-revalidate с одним daemon-потоком `pipeline-projects` (`State.projects_lock`/`projects_refreshing`, ошибка в `state.note`), сборка вынесена в `_projects_build`, запись кэша несёт отпечаток досок `_projects_stamp` — изменилась доска, синхронно пересчитывается только дешёвая занятость слотов (`_projects_fresh_capacity`, один SQL борды), полную сводку догоняет фоновый поток; `_snapshot_with_version` возвращает `_snapshot_body`, `version`/`ui_sha` кладутся в `_snapshot_body` до единственного `_json_bytes`; `ui_sha`/`plugin_version` кэшируются по `(путь, mtime_ns, size)`; `Handler._send` — `GZIP_MIN_BYTES = 1024`, gzip для JSON/HTML при `Accept-Encoding: gzip`, `Vary: Accept-Encoding` всегда, ветка `/` — ETag/304 и `no-cache`; `_measure` фиксирует `perf_counter` один раз на запрос (замер по-прежнему в `finally` после ответа: подмена часов в `test_ui_metrics.py` не разрывает пару чтений).
- Тесты: новый `tests/test_panel_cache.py` (T1–T6) → `6 passed` (три прогона подряд); в `tests/test_ui_server.py` хелперы `get`/`post`/`get_raw` разжимают `Content-Encoding: gzip`, проверяемые значения не менялись; `tests/test_ui_server.py tests/test_dispatcher.py tests/test_stats.py` → `268 passed, 1 skipped`; `tests/test_ui_metrics.py tests/test_ui_events_lifecycle.py tests/test_snapshot_batch.py tests/test_panel_bench.py tests/test_ui_jobs.py tests/test_ui_control_extra.py tests/test_ui_plan_findings.py` → `37 passed`; `ruff check step_pipeline` — clean. Замеры: тёплый `/api/step` 4.74–5.91 мс (минимум 4.74 < 80), холодный `dispatcher.build` на стенде 200 терминальных карточек × 10 прогонов + 2 активных — 2.41–3.17 мс (минимум 2.41 < 300). Круг правок 2: T4 не зависит от часов машины — фоновая сборка в тесте не поднимает движок (`panel_pause.plans` → `[]`); `tests/test_panel_cache.py` — `6 passed`, T4 трижды `1 passed`. Версия `plugin.yaml` шагом не менялась.

**Фоновые задания панели: долгие действия отвечают `202`/`job_id`, прогресс и хвост лога видны в снимке. Шаг 25-S3, риск `normal`; вышло в 0.68.0.**

- `step_pipeline/ui_server.py`: реестр заданий `State.jobs`/`jobs_lock`, `start_job`, `jobs_signature`, `jobs_view`, константы `JOB_TTL_SECONDS = 600`, `JOB_LOG_LINES = 50`, `JOB_ACTIONS`; просроченные записи снимаются лениво (при старте задания и чтении снимка), поток `pipeline-job-<action>` — daemon, исключение внутри `fn` становится `failed` с текстом `Тип: сообщение`, в `finally` сбрасываются кэши (`snap.clear_cache`, `projects_cache`, `panel_pause`, `step_cache` у всех состояний).
- `Handler._dispatch_post`: `async: true` для `tick`/`dispatcher`/`update` → `202 {ok, started, job_id}`, дубль по `(State, action)` → `409` с `job_id` активного задания, отказ тика по плану вне ведения — `400` до старта; синхронный путь без флага не изменил контракт (`stdout`, коды, тело). `Handler._post_setup`: тяжёлые шаги мастера идут заданием `setup:<шаг>`, `detect` остаётся синхронным; общий помощник `Handler._run_setup_step` с редакцией токена.
- `Handler._snapshot_body` отдаёт `jobs` (копии, новые сверху); `Handler._events` шлёт кадр при изменении `jobs_signature` только через `Handler._frame_snapshot` и без `_deliver_frame`; на живом кэше кадр прогресса не запускает движок.
- `step_pipeline/ui/index.html`: `LONG_ACTIONS`, `actAsync`, `longBusy`, `trackedJobs`; долгие действия шлют `async: true` и гасят только свою кнопку; блок «Задания» (26-S2) перенесён в `#jobs-panel` после вкладок и расширен: прогресс, хвост лога `.slice(-20)`, тост с итогом по завершении, сброс ETag и `refresh()`, всё через `esc()`; `ui-ver`, `dispAction` и кнопки мастера идут через `actAsync`, `detect` — без `async`.
- Тесты: новый `tests/test_ui_jobs.py` (T1–T6: `202` и `job_id` меньше чем за 2 с на медленной заглушке, задание в снимке `running` → `done`, дубль `409`, `dispatcher`/`update` через реестр, мастер `202` с логом без токена, синхронный `stdout`-контракт) → `6 passed`; в `tests/test_ui_server.py` добавлены `test_index_jobs_markup_and_async_actions` и `test_async_job_progress_arrives_in_events_frame`; гейты S3: `tests/test_ui_jobs.py` → `6 passed`, `tests/test_ui_server.py tests/test_ui_overview_plans.py tests/test_ui_control.py tests/test_ui_events_lifecycle.py` → `0 failed`, `tests/test_setup_ui.py tests/test_ui_plans_buttons.py tests/test_ui_render.py tests/test_ui_a11y.py tests/test_ui_responsive.py` → `0 failed`, `ruff check step_pipeline` — clean. Версия `0.66.0` не менялась.

**Базовая линия панели: воспроизводимый замер «до» и цифры на хосте — `tools/panel_bench.py`, `tests/test_panel_bench.py`, отчёт `docs/reports/2026-12-15_panel-baseline.{md,json}`, команда в `docs/CONTEXT.md`. Шаг 25-S1, риск `low`; вышло в 0.68.0.**

- `tools/panel_bench.py` (stdlib-only, CLI `--root/--out/--runs/--idle-seconds/--reconnect-pause/--plan/--step`): холодный и тёплый снимок (`snapshot.snapshot(max_age=0/60)`), `snapshot.fingerprint`, `snapshot.step_detail`, `dispatcher.build`, `stats.cycle_metrics`, размеры `ui/index.html` и `/api/snapshot`, холодный `GET /api/projects`, три открытия `/api/events` с паузой (`reconnect_builds`) и окно простоя SSE (`idle_builds_per_min`, `idle_engine_runs_per_min`). Счётчики — обёртки над `snapshot._build_snapshot` и `project.run_engine`, сервер закрывается `ui_server.close_server` в `finally`, кэши сбрасываются в начале каждого прогона. JSON: 12 контрактных ключей-чисел ≥ 0, `meta`, `samples` и `typical` (медианы семи `*_ms` по прогонам); без `--out` печатается в stdout.
- `tests/test_panel_bench.py` (3 случая: форма JSON и ключи, `reconnect_builds` — целое ≥ 0, повторный запуск даёт те же ключи; порогов по миллисекундам нет, после S2 тест остаётся зелёным). `tests/test_stats.py tests/test_dispatcher.py` — 16 passed; `ruff check .` — clean.
- Цифры «до» на этом хосте (лучшее из 3 прогонов): `cold_snapshot_ms` 2954, `warm_snapshot_ms` 37, `fingerprint_ms` 35, `step_ms` 48, `dispatcher_ms` 136, `projects_ms` 3976, `stats_ms` 308, `html_bytes` 255805, `snapshot_bytes` 189392, `idle_builds_per_min` 5, `idle_engine_runs_per_min` 13, `reconnect_builds` 3; медианы (`typical`): холодный 3371, тёплый 39, отпечаток 35, шаг 58, диспетчер 291, проекты 4083, метрики 320; план/шаг `27`/`S1`, HEAD `2b292a9`. Расхождения с аудитом больше чем в 2 раза (`projects_ms`, `step_ms`, `idle_builds_per_min`, `idle_engine_runs_per_min`) описаны в отчёте с причиной (C8); под отчёт ничего не подгонялось.
- Код плагина и `step_pipeline/plugin.yaml` шаг не менял: версия остаётся `0.66.0`.

**SSE-путь панели: первый кадр и кадр изменения — из кэша снимка, один watcher отпечатка на сервер, поток живёт 300 с и закрывается в скрытой вкладке. Шаг 25-S2, риск `normal`; вышло в 0.68.0.**

- `step_pipeline/ui_server.py::_FingerprintWatcher` (один объект на сервер, `server.fingerprints`, поле ставит `make_server`): раз в `FINGERPRINT_WATCH_SECONDS = 1.0` считает `snap.fingerprint` по каждому активному ключу `(проект, план, предпросмотр, борда)` и будит подписчиков `threading.Condition`-ом; `subscribe(key)` возвращает первый отпечаток ключа и поднимает поток `pipeline-fingerprint`, `wait(key, timeout)` ждёт сигнал, `unsubscribe(key)` на нуле подписчиков даёт потоку выйти и очищает карту, `stop()` зовётся из `close_server`. Исключение `snap.fingerprint` на тике не роняет поток.
- `Handler._events`: первый кадр и кадр изменения собираются через `_snapshot_with_version(plan, state, ttl=SNAPSHOT_MAX_AGE)` — reconnect EventSource в пределах 60 с не пересобирает снимок и не запускает движок; в простое отпечаток считает только watcher, поток ждёт `wait` и сравнивает отпечаток ключа; `EVENTS_MAX_SECONDS = 300`, пересборка не чаще `EVENTS_MIN_BUILD`, пинг раз в 10 с отдельным условием, `unsubscribe` и `close_connection` в `finally`. Кадры (первый и изменения) отдаёт `Handler._frame_snapshot` и только из записи кэша с отпечатком наблюдённого состояния: при чужой сборке (`snapshot._INFLIGHT`) или записи кэша на другом отпечатке возвращает `None`, `stamp` не сдвигается, и кадр уходит на следующем витке, когда запись дозреет; прошлая запись кэша (stale-while-revalidate) кадром не идёт — иначе отпечаток уже сдвинут, данные старые, и изменение терялось насовсем (F1 реестра 25-S2, круг 1).
- `step_pipeline/ui/index.html`: `startEvents()` выходит сразу при `document.hidden`; `visibilitychange` на скрытой вкладке закрывает поток (`stream.close(); stream = null`) и не переоткрывает его; на возврате — `flushPendingRender(); startEvents(); refresh();` (26-S1 сохранён).
- `tests/test_ui_events_lifecycle.py` — шесть случаев T1–T6: reconnect в пределах TTL даёт одну сборку снимка; изменение файла приходит кадром за 3.48 с (сборка — заглушка); два подписчика делят один watcher и вызовы `snap.fingerprint` в простое идут только из `pipeline-fingerprint`; `EVENTS_MAX_SECONDS >= 300` и пинг 10 с; скрытая вкладка закрывает поток (ветка и срез обработчика ограничены концом слушателя); два подписчика и одно изменение — оба получают кадр с новыми данными, запись кэша на чужом отпечатке кадром не уходит. `tests/test_ui_server.py` — 250 passed, 1 skipped без правок; `ruff check step_pipeline` — clean. План 25, `plugin.yaml` не тронут (`0.66.0`).

## 0.66.1 — не выпущено

**Шаблон установки не несёт чужого маршрута предметок, а doctor проверяет профили владельческих ролей и различает пустой репозиторий.**

- `step_pipeline/templates/pipeline.json.example`: `routing` — пустой объект (было: все пять предметок вели в демо-профиль `myproject`, которого на машине потребителя нет). Предметка без маршрута идёт драйверу (`engine/gate.py`), а оставшееся с установки имя вешало карточку на неизвестном assignee. Тест `tests/test_setup_flow.py::test_template_routing_is_empty`.
- `setup_flow.py::roles_from_config` добавляет в проверку доверия и сохранённого ключа владельческие роли `plan_reviewer`, `plan_fixer`, `keeper`, `auditor`, когда они заданы непустыми в `profiles` (раньше doctor и мастер доверия видели только `driver`/`prompter`/`reviewer`/`scout`); пустые строки шаблона и дубликаты не считаются. Тесты `test_roles_from_config_adds_owner_roles_only_when_set`, `test_doctor_checks_plan_fixer_role_when_configured`.
- `cli.py::render_status`: репозиторий без первого коммита (`git rev-parse --abbrev-ref HEAD` → `HEAD`, `git log` пуст) печатается как «Git: репозиторий без коммитов (HEAD пуст)», «не репозиторий» остался для каталога вне git. Тест `tests/test_status_render.py`.

## 0.66.0 — 14.12.2026

**Дрейф версии движка назван doctor-ом до работы на старом движке, а мастер не плодит сторожей: сверка версий — из `keeper_scan._src_version` с пакетом-чекаутом проекта, `ensure_keeper_cron` узнаёт смотрителя структурно. Шаг 23-S6, риск `low`.**

- `doctor.py::collect` зовёт `keeper_scan._src_version` через обёртку `doctor.py::version_rows` / `doctor.py::_version_check` с адаптером `doctor.py::_VersionAdapter`: своего сравнения версий и текста «старее плагина» в doctor больше нет. Расхождение — проблема `версия движка: проект X, пакет Y — hermes pipeline setup --upgrade`; равенство — замечание `версия движка: X`; нет маркера — прежняя заметка; нет пакета — заметка «не проверена», а не проблема. Пакет для сверки (`doctor.py::_version_plugin_dir`): `project/step_pipeline/plugin.yaml`, если проект его содержит, иначе `proj.PLUGIN_DIR` — закрыто слепое пятно замера 10.12, когда doctor молчал при пакете новее копии.
- `setup_flow.py::ensure_keeper_cron` разбирает `cron list` через `setup_flow.py::parse_cron_jobs` и узнаёт штатного сторожа по имени `KEEPER_JOB` или скрипту `pipeline_keeper.py` (`setup_flow.py::_keeper_job`): второй сторож не заводится ни при повторном прогоне, ни когда джоба смотрителя названа иначе. Не разобрались поля, но имя есть в тексте — предупреждение и никакого `cron create`. Джоба `watchdog_launcher` мастером не создаётся; выключенный дубль `c698999cfa20` снят из живого профиля `pipeline`.
- Тесты: новый `tests/engine/test_doctor_version.py` (6 случаев: расхождение → проблема с обеими версиями; равные версии → замечания нет; пакет проекта важнее установленного; второй прогон мастера без дубля; штатный сторож на месте; сторож под старым именем узнаётся); `tests/test_doctor_drift.py::TestEngineDrift::test_older_version_reports_once` приведён к новой формулировке. `--max` доски описан в `docs/CONTEXT.md` §7.

## 0.65.0 — 14.12.2026

**Молчащий воркер виден через десять минут тишины, а не через таймаут шага: скан получил
источник `worker` и вид `silent_worker` (`high`, без починки). Шаг 23-S5, риск `normal`.**

- Источник `worker` (`keeper_scan.py::_src_worker`) стоит в `SOURCE_NAMES` после `dispatcher`;
  для каждой идущей карточки (`status = running`) читается хвост 200 строк журнала профиля
  `profiles/<профиль>/logs/agent.log` (`keeper_scan.py::WORKER_TAIL_LINES`). Событие воркера —
  строка с меткой времени и `API call #` либо `tool … completed`; метка и время разбираются теми
  же `keeper_scan.py::_log_stamp` и `_tail_lines`, что у журнала шлюза.
- Правило сессии: известная сессия — только непустая строка вида `local-…`; при известной сессии
  чужие теги не считаются, строка без тега считается всегда; при неизвестной (NULL, пусто,
  legacy-вид) считаются все строки профиля.
- Вид `silent_worker` (`keeper_scan.py::KIND_RULES`) — `("high", False)`: поднимается, если
  heartbeat моложе 3 минут, а последнее событие воркера старше 10 минут
  (`keeper_scan.py::SILENT_WORKER_HEARTBEAT_MINUTES`,
  `keeper_scan.py::SILENT_WORKER_SILENCE_MINUTES`); в `evidence` — минуты тишины, профиль, pid и
  момент последнего события, адрес — id карточки. Мёртвый heartbeat остаётся делом `card_stuck`.
  Карточка без единого события в хвосте после фильтра сессии тишиной не измеряется: симптома
  нет, она видна в счётчике «без событий» (`detail` источника).
- `_read_cards` читает `assignee`, `worker_pid`, `session_id` по фактической схеме. Журнал не
  читается (нет файла, отказ) — `worker=skipped` с причиной и путём, скан возвращает результат.
  `keeper_heal.ACTIONS` не расширяется: починки у вида нет.
- Тесты: новый `tests/engine/test_keeper_silent_worker.py` (6 случаев: тишина 11 мин при живом
  heartbeat → симптом; при мёртвом → `card_stuck`; тишина 5 мин → симптома нет; нет журнала →
  `skipped`; правило сессии Д3 на трёх карточках; карточка без событий → «без событий 1» и
  симптома нет). `docs/CONTEXT.md` §8 — грабля; `docs/ARCHITECTURE.md` и `README.md` —
  двенадцать источников и шестнадцать видов.

## 0.64.0 — 14.12.2026

**Ожидание слота видно без отдельной команды диагностики, а карточка-симптом смотрителя
больше не стоит за шаговой карточкой в общей очереди доски. Шаг 23-S4, риск `low`.**

- `--status` последней строкой печатает «Ожидание слота: карточка ИД ждёт слота N мин», если
  карточка конвейера висит в `ready` дольше `watchdog.ready_stranded_minutes`; у нескольких
  голодающих — хвост «; ещё K карточек в ready», при пустом ответе строки нет вовсе
  (`gate.py::starved_ready_cards`, вывод — `gate.py::status_text`). Строка про состояние
  доски, поэтому печатается и для чужого плана.
- Один счёт возраста карточки на движок — `gate.py::card_ready_age` (минуты `// 60` от
  `last_event`, признак простоя выше порога; порог `0` гасит признак, но не минуты). Им же
  считает ветвь ожидания постановки `gate.py::_prompt_wait_decision` (23-S3): минуты в причине
  решения `waiting` и в строке статуса об одной карточке совпадают по построению.
- Карточка-симптом смотрителя создаётся с `--priority 1` (`keeper_heal.KEEPER_CARD_PRIORITY`,
  `keeper_heal.py::create_card`): выше шагового умолчания борды `0` и не выше владельческой
  единицы. Задаётся один раз при создании, `UPDATE tasks SET priority` в движке нет.
- Недоступный канал карточки больше не глушит диагностику: если `hermes kanban create` отказал
  либо борда карточку не знает, владельцу уходит одна строка «смотритель …: симптомов N
  (high M), карточка недоступна — …» тем же `gate.py::notify` (`keeper_heal.py::
  notify_card_channel`), а ответ обхода несёт ключ `card_notify` — список записей, как
  `blocked_notify`. Окно паузы и `dry_run` соблюдаются как у `notify_blocked`; правило «не
  больше одного сообщения за прогон» (как у `escalate`) гасит её, если адресные каналы
  блокированной карточки или инцидента cron уже сказали об этих симптомах.
- Тесты: новый `tests/engine/test_queue_visibility.py` (7 случаев: строка через 40 минут,
  сверка минут с причиной решения S3, молчание через 5 минут и при пороге `0`, приоритет с
  двух границ, отказ канала, «одно сообщение за прогон»); `docs/CONTEXT.md` §8 — грабля.

## 0.63.0 — 14.12.2026

**Живая карточка постановки — ожидание, а не повтор заказа: пока карточка постановки шага
в очереди, страж называет ожидание причиной, не пишет инцидентный стоп и не растит счётчик
повторов. Шаг 23-S3, риск `normal`.**

- Решение `waiting` (`gate.py::_prompt_wait_decision`, вызов в `gate.py::_decide_base` в ветви
  «карточек шага нет» после `_prompt_review_decision`): если файла постановки нет, а карточка
  постановки жива (статус вне `TERMINAL`, включая `ready`), решение несёт `step`, `card`,
  `minutes`, `stranded` и причину «постановка в очереди: карточка ИД, ждёт N мин».
- `gate.py::_apply_prompt_wait` и ветвь `waiting` в `gate.py::run_gate`: ожидание не действие —
  карточка не заказывается, `write_stop` не зовётся, `touch()` не вызывается, файл состояния
  переписывается только при изменении поля `prompt_wait = {"step", "card"}`. Поле снимает
  первое применённое действие (`touch()`).
- `gate.py::tick`: ожидание после `run_gate` даёт причину тика, но не пишет `actions`, не
  зовёт `note_action_streak` и не тратит `max_actions`; флаг снятия инцидентного стопа при этом
  не теряется — второй тик перехода «стоп снят → ожидание» возвращает `incident_cleared: true`.
- Минуты и порог — тем же счётом, что у смотрителя: `gate.py::read_cards` получил поле
  `last_event` (максимум `created_at`, `started_at`, `last_heartbeat_at` и событий борды,
  `gate.py::_card_events`, один проход на борду под кэшем `board_signature`), порог —
  `watchdog.ready_stranded_minutes` (30 по умолчанию, `0` — пометки нет). Выше порога к причине
  добавляется «простой: карточка в ready висит N мин без воркера (порог P мин) — симптом
  смотрителя `ready_stranded`».
- `gate.py::status_text`: строка «Ожидание постановки: карточка ИД, ждёт N мин» с теми же
  числами из решения (при пометке простоя — тот же хвост).
- Почему: замер 10.12.2026 на плане 22 — шесть одинаковых `create_step` с 06:00 до 06:41 и
  стоп-файл, переписанный каждый тик: тик снимал инцидент «нет постановки шага», пересчитывал
  решение и писал стоп заново, а владелец видел повтор вместо ожидания.
- Что не менялось: `create_step` для случая «карточки нет либо она закрытая» вместе с заказом и
  инцидентным стопом `prompt_missing`; правило очереди дерева (`queue_wait`) и порядок шага.
- Тесты: `tests/engine/test_waiting_decision.py` (шесть случаев: восемь тиков по живой
  `ready`-карточке, `crashed`, появившийся файл постановки, 61 мин при пороге 30 и порог 0,
  та же минута в `--status`, переход «карточки нет → заказ → снятие стопа → ожидание»).

## 0.62.0 — 13.12.2026

**Блокировка карточки старше часа доходит до владельца с командой разблокировки, `doctor`
и панель говорят о смотрителе и доставке, а документация описывает контур самоконтроля
одной таблицей. Шаг 24-S5, риск `normal`.**

- Ключ `notify.blocked_age_minutes` (умолчание 60) в `DEFAULTS["notify"]` и в разборе
  `config._notify_limits`: разбор терпимый, как у остальных пределов, — мусор, ноль,
  отрицательное и `bool` дают 60 и одну строку WARNING в stderr. Ноль здесь не
  выключатель: смотритель выключается `keeper.silence_minutes: 0` или файлом `keeper.off`.
- Вид `card_blocked_owner` берёт порог из конфига: константа `BLOCKED_NOTIFY_HOURS = 24`
  удалена, условие, `evidence` и строка источника `board` говорят одно число, а `evidence`
  теперь в минутах — «в blocked 65 мин (порог 60 мин): <заголовок>». Текст доклада не
  переписан: строку по-прежнему собирает `keeper_heal.blocked_text`, а частота и дедуп
  (`notified.json`, раз в календарные сутки на карточку) не изменились.
- `doctor.vitrine_rows` — две новые строки диагностики из `<state>/health.json`:
  «смотритель: последний обход N мин назад» (тишина дольше порога — предупреждение с
  командой `hermes pipeline keeper --scan --now`) и «доставка: жива / недоступна с … (код) /
  нет данных». Выключенный сторож и отказы доставки — замечания и предупреждения, ни одна
  из строк не попадает в `problems`: состояние установки — не её поломка.
- Панель: блок «Здоровье» на вкладке «Обзор» (`snapshot._health_block`, ключ `health` в
  снимке) с плитками «Тик», «Самый старый стоп», «Доставка», «Смотритель» и подписью
  возраста данных витрины в `note`. Витрина в запросе панели не собирается, файла нет —
  «нет данных». Маршрут `/api/health` не тронут: он проверка живости панели.
- `docs/CONTEXT.md` §12: ключ `blocked_age_minutes` в абзаце «Пределы», абзац «Панель и
  `doctor`» и таблица «Контур самоконтроля» — что движок делает сам, что докладывает
  владельцу, что остаётся владельцу.
- `docs/ARCHITECTURE.md` §6: абзац «Витрина здоровья» (кто пишет, кто читает, решение
  принимает не файл) и строка схемы смотрителя — порог `notify.blocked_age_minutes`
  (60 мин) вместо «старше суток».
- Правка круга 1 ревью (`docs/reviews/24-S5.md`, F1/F3): `doctor.keeper_silence_limit`
  берёт порог тишины смотрителя из ключа `keeper.silence_minutes`, а если ключа нет — из
  `config.DEFAULTS["keeper"]["silence_minutes"]` (120, `0` — выключатель, `keeper` не
  объектом — умолчание, как у движка). Прежде порог читался только из `pipeline.json`,
  которого в шаблоне и в конфиге проекта нет, поэтому ветка «молчит дольше порога» была
  недостижима в бою: `doctor` печатал замечание там, где сканер той же тишиной давал
  `keeper_silent`. Тест V1 переписан на боевой вход (фикстура без ключа), добавлены
  границы: 100 мин — замечание, явный ключ 60 — сильнее умолчания, строка вместо объекта
  — умолчание, и проба через `doctor.collect`. Живой проект: `silent_minutes: 220` при
  умолчании 120 → предупреждение с командой `hermes pipeline keeper --scan --now`.

## 0.61.0 — 13.12.2026

**«Смотритель молчит» перестаёт быть догадкой: у каждого обхода есть отметка, а тишина
дольше двух часов сама приходит симптомом с командой обхода. Шаг 24-S4, риск `normal`.**

- `keeper_scan.scan` пишет отметку обхода `<state>/keeper_last_scan.json` ровно из шести
  ключей — `ts`, `at` (`%d.%m.%Y %H:%M:%S`), `symptoms`, `healed`, `version` (из
  `.pipeline/VERSION`, файла нет — пустая строка), `pid`. Запись атомарная
  (`state_io.save_json`), отметку пишет сам скан — пустой прогон тоже, второго места
  записи нет. Инвариант «скан только читает» заменён осознанно (Д9): скан по-прежнему
  ничего не чинит и не переписывает, а `test_scan_does_not_write_state` переписан в
  `test_scan_writes_only_the_walk_mark` — после скана в дереве ровно один новый файл.
- Новый вид `keeper_silent` (`KIND_RULES`: `high`, `healable: false`): прошлая отметка
  старше порога → один симптом на проект (адрес — имя проекта, `evidence` — «последний
  обход N минут назад»). Возраст считается по прошлой отметке ДО её перезаписи.
  Отсутствие отметки симптомом не считается: первый прогон после установки неотличим от
  стёртой отметки, а ложная тревога дороже пропуска (Д4).
- Ключ `keeper.silence_minutes` (умолчание 120) в `DEFAULTS` и `Config.keeper`, разбор
  терпимый (`config._keeper_limits`): приём «принято / не принято» — `number is None`, как
  у `_watchdog`, поэтому `0` и `"0"` сохраняются как `0` и вид выключают, а мусор
  (`bool`, отрицательное, `"abc"`) даёт умолчание 120 и одну строку WARNING в stderr.
  Второй выключатель — файл `<state>/keeper.off`: скан идёт, отметка пишется, тревоги нет.
- Повтор симптома — не чаще раза в 6 часов: метки в своём файле `<state>/keeper_marks.json`
  («адрес → {at, ts}»), записи старше 24 ч выкидываются при записи, метку ставит только
  вид `keeper_silent` — скан без него нового файла не создаёт.
- `keeper_heal`: строка `KIND_HINTS["keeper_silent"]` называет команду обхода
  `hermes pipeline keeper --scan --now`; вид в белый список `ACTIONS` не добавлен
  (`healable: false`). `hourly` после фазы починок дополняет существующую отметку
  (`symptoms` — симптомы прогона, `healed` — починки с исходом `ok`), не подменяя `ts`,
  `at`, `version`, `pid`; отметки нет — обход её не создаёт (скана в прогоне не было).
- `health.keeper` отдаёт `symptoms_last_run` — число из отметки; файла нет или значение
  не целое — `null`. Набор секций и остальные ключи витрины не изменились.
- Описания приведены к факту: docstring `keeper_scan.scan` и `cli.cmd_keeper` больше не
  обещают «только чтение»; `docs/CONTEXT.md` §12 получил абзац «Живость смотрителя».
- Тесты: новый `tests/engine/test_keeper_liveness.py` (T1–T8), случай C6 в
  `tests/engine/test_health.py`, переписанный случай Д9 в `tests/engine/test_keeper_scan.py`.

## 0.60.0 — 13.12.2026

**«Доложил» перестаёт быть словом на веру: у каждой отправки есть исход в журнале
доставки, недоступный канал виден в витрине, а проверка канала (`health --notify`) не
отправляет сообщения. Шаг 24-S3, риск `normal`.**

- `gate.py`: `notify` после каждой отправки пишет строку `{ts, ok, code, text_len, error}`
  в `<state>/notify.jsonl` (имя — `health.NOTIFY_FILE`); код пуст при успехе,
  `notify_rejected` — API ответил отказом (HTTP-ответ, тело ≤ 200 символов, вычищено
  `_scrub` от токена и хвоста `bot…`), `notify_unreachable` — ответа не было (нет
  токена/чата, `URLError`, таймаут, `OSError`). HTTP-ответ не повторяется (повтор не
  меняет ответа), сетевой сбой повторяется трижды с паузой 2 с. Выключенный канал журнал
  не пишет; сбой записи журнала исход доставки не меняет (строка в stderr). Сигнатура
  `notify -> bool` не менялась — двенадцать вызывающих не правились.
- `gate.notify_check(cfg, now=None)` — проверка канала без отправки: один `getMe` (чат не
  нужен), кэш `<state>/notify_check.json` (`{ts, at, ok, code, error, method: "getMe"}`,
  TTL `NOTIFY_CHECK_TTL` = 600 с), возврат `{ok, code, at, cached, error}`; нет токена —
  отказ `notify_unreachable` без обращения к сети. Флаг `--notify` у движка и
  `health --notify` в CLI; ключ `notify.check` заполняет `gate.main` — `health.collect`
  в сеть не ходит (инвариант S1), иначе в `health.json` он всегда `null`.
- `health.py::_notify`: ключ `code` последней строки, `unreachable_since` — начало
  **непрерывной** серии отказов (дефект S1: было время последнего отказа), ключ
  `check: None`, `note` трёх форм («нет журнала» / «жива, последняя успешная …» /
  «недоступна с … (код)»); `render_text` печатает код последней отправки и строку
  «проверка канала (check): getMe, …», `render_brief` остаётся одной строкой.
- `cli.py`: `health --notify` пробрасывается в движок как `--notify`; docstring
  подкоманды называет новый флаг.
- Тест `tests/engine/test_notify_journal.py` — пять случаев: T1 успешная отправка
  (`ok: true`, пустой код, `text_len`), T2 нет чата (`notify_unreachable`, без токена и
  текста в журнале), T3 HTTP 401 (`notify_rejected`, тело обрезано, один вызов), T4
  `unreachable_since` — время первой строки серии, успех её обнуляет, T5 `getMe` без
  `sendMessage` и кэш на 600 секунд.
- `docs/CONTEXT.md` §12: таблица витрины, подраздел «Доставка: журнал и проверка канала».

## 0.59.0 — 13.12.2026

**Стоп с живой причиной старше получаса сам приходит владельцу: первая строка называет
стоп и его возраст, вторая — что именно поменять, третья — где смотреть. Повтор на один
адрес — не чаще раза в час, владельческий стоп молчит всегда. Шаг 24-S2, риск `normal`.**

- `health.py`: правило срока `REPORT_RULE = "stop_owner_action"` и три функции —
  `due_reports(stops, cfg, *, now, marks=None, plan_files=None)` (кто попадает в доклад),
  `report_text(stop, cfg, *, plan_file="")` (три строки, лимит по границам строк) и
  `report(cfg, project=None, *, now=None, dry_run=False, paused=False, send=None)`
  (отправка и метки). Плюс `reportable` (любой стоп, кроме владельческого:
  `REPORT_SILENT_CODES = ("owner",)`), `mark_address` (`plan:step:code`, пустой шаг — `-`),
  `marks_path`/`load_marks`/`save_marks`/`mark_holds`.
- Метки отправки `<state>/notify_marks.json` (`{адрес: {at, ts, code, step, age_minutes}}`),
  запись атомарная `state_io.save_json`, записи старше 24 ч выкидываются. Метка ставится
  только за настоящую доставку (`send` истина **и** `notify.enabled` истинно): сбой канала
  и выключенная доставка метку не ставят, и доклад не теряется. Пауза `quiet_hours` —
  ни отправки, ни метки (`skipped: quiet`).
- `collect` кладёт в `due` результат `due_reports`; `due_line(data, cfg, *, dry_run=True,
  sent=None)` печатает строки флага `--escalate` (`stop_owner_action`, «к докладу: N»,
  строка на каждый доклад с предложением, при отправке — `отправлено`/`сбоев`).
  Слово «к докладу» стоит ровно в одной строке (S1-тест четырёх форм зелёный без правки).
- `gate.py`: `report_health(cfg)` — доклад из общего тика **до** `write_health`, поэтому
  `health.json` показывает остаток к докладу; ветвь витрины расширена до
  `args.health or args.brief or args.escalate` — `gate.py --escalate --dry-run` больше не
  проваливается в адресацию плана, а без `--dry-run` отправляет тем же `health.report`.
- `keeper_heal.py`: `import health`, ключ `reports` в каркасе ответа и доклад в `hourly`
  после предохранителей и **до** раннего возврата «симптомов 0» — стоп 40 минут, ещё не
  симптом смотрителя, доходит до владельца в том же обходе. Режим смотрителя на сообщения
  не влияет, `dry_run` обхода доклад не отменяет.
- `cli.py`: docstring `cmd_health` больше не обещает, что `--escalate` без `--dry-run`
  безопасен — он отправляет.
- Тест `tests/engine/test_health_reports.py` — 8 случаев: T1–T6 правило (возраст, порог,
  владельческий стоп, метка и повтор через час, смена кода, сбой доставки) и T7–T8 места
  вызова (общий тик и часовой обход).
- `docs/CONTEXT.md` §12 дополнен правилом срока, метками и двумя местами вызова.
- Правки круга 1 (ревью `docs/reviews/24-S2.md`, F1–F4, F10–F11): `--escalate` отправляет
  и в режимах `--json`/`--brief` — охрана печати больше не отменяет доклад; `save_marks`
  принимает `now` и считает ужимание по часам вызова, метки читаются один раз за `report`;
  `config.pause_state` в `keeper_heal._health_reports` перенесён внутрь `try`; help
  `--escalate` в `gate.py` называет флаг докладом, а не пробным разбором. Тестов — 10
  (T1–T8 прежние, T9 — отправка под `--json`, T10 — сбой паузы не роняет обход).
- Правки круга 2 (ревью `docs/reviews/24-S2.md`, F18–F20): в `docs/CONTEXT.md` §12 оговорка
  «`--json` не докладывает» уточнена до «`--json` **без `--escalate`**» — иначе она читалась
  как противоречие соседней фразе о режимах вывода; копия движка в проекте приведена к
  репозиторию (`setup --upgrade`: все 21 файл совпадает, `ENGINE.sha256` переписан).

## 0.58.0 — 12.12.2026

**Состояние конвейера читается одной командой: `hermes pipeline health` показывает планы,
стопы с возрастом и предложением, карточки, доставку, смотрителя и последний тик — и
пишет ту же сборку в `.pipeline/state/health.json` для панели. Шаг 24-S1, риск `normal`.**

- Новый модуль движка `step_pipeline/engine/health.py`: единственная читающая сборка
  `collect(project, cfg, now=None)` с ключами `project`, `board`, `collected_at`,
  `collected_ts`, `plans`, `stops`, `cards`, `notify`, `keeper`, `tick`, `due`. В сеть не
  ходит, на диск не пишет, `gate` не импортирует (иначе цикл модулей) и решение стража не
  зовёт: строки планов собираются дешёвым разбором (`next_step.plan_steps` +
  `registry.closed_steps`) — замер 0,33 с на 21 плане против 6,5 с у `--plans`.
- Стоп-файл в витрине: `plan`, `step` (из поля файла, не выдумывается), `code`, `kind`,
  `owner`, `at`, `age_minutes`, `file`, `reason`, `proposal`. Возраст считается **по полю
  `at`**, а не по `mtime`: переписанный сейчас стоп с `at` сорокаминутной давности даёт
  39–41 мин (у смотрителя счёт по `mtime` дал бы ноль). Заявки
  `plan_*_stop_request.json` в стопы не попадают.
- Таблица `PROPOSALS` + `propose(code, reason)`: причина с «находка с кодом шага S4 (F08)» →
  «строку **F08** закрыть фактом или `--status принято`» (код находки берётся из причины —
  сначала после оборота «находка с кодом»; номер шага кодом находки не считается);
  «предел автоматических кругов» →
  «поднять `max_fix_rounds` или закрыть шаг по факту»; «правка вне объявленных файлов» /
  «пункт «Файл»» → сверить объявленные файлы; `needs_input` → команда `unblock`;
  у стопа владельца — «решение владельца: докладывать не о чем»; незнакомый код —
  «предложение не задано, нужен человек».
- Карточки — только конвейера (`idempotency_key LIKE 'planloop:%'`, архив не считается),
  борда открывается одной строкой `mode=ro`, колонки — по `PRAGMA table_info(tasks)`.
  Строка `cards.blocked` несёт `reason` — первый непустой из `last_failure_error` и `result`
  (как `gate.card_failure_detail`), — и `proposal` с готовой командой `unblock` и настоящим
  id карточки: блок виден не только фактом, но и причиной.
  Нет файла, нет таблицы, нет колонки — пустые счётчики, а не исключение.
- Единственный писатель `.pipeline/state/health.json` — общий тик стража:
  `gate.write_health` зовётся из `gate.main` сразу после `tick(...)` (у тика есть ранние
  `return`), адресный тик `--plan N --run` файл не пишет. Запись атомарная
  (`state_io.save_json`), сбой сборки гасится строкой в stderr и тик не валит.
- Флаги движка `--health`, `--brief`, `--escalate --dry-run` и подкоманда плагина
  `hermes pipeline health` (`--json`, `--brief`, `--escalate`, `--dry-run`); `--escalate`
  без `--dry-run` ничего не отправляет и дописывает «нужен --dry-run» — правило срока
  доклада делает шаг S2, в S1 строка честно говорит «к докладу: 0 (правило срока — шаг S2
  плана 24)». Строку печатает только флаг: в `--json` вывод остаётся одним JSON-документом
  (`due` внутри), а `--brief` — одной строкой.
- Новые пределы `notify.stop_age_minutes` (30) и `notify.repeat_minutes` (60) в
  `config.DEFAULTS` с терпимым разбором, как у `watchdog`: мусор, ноль и `bool` дают
  умолчание и одну строку WARNING, а не `ConfigError` (потребитель в S1 — `--brief`,
  `repeat_minutes` читает S2).
- Тесты: `tests/engine/test_health.py` — 14 случаев (пустой стенд; возраст стопа по `at`
  и код находки из живой причины «находка с кодом шага S4 (F08)» → `F08`; стоп владельца;
  карточка `blocked` с возрастом, причиной и командой `unblock`; причина из `result`, когда
  `last_failure_error` пуст; тик пишет `health.json`; `--brief` — одна строка и код 0;
  `--json --escalate` — один JSON с `due`; пределы и мусор; дешёвая строка плана; заявка не
  стоп; нет борды; незнакомый код).
- Документация: `docs/CONTEXT.md` §12 — что читает витрина, где `health.json`, кто его
  пишет, грабля «возраст по `at`, не по `mtime`». Раскатка движка проектам — отдельным
  шагом (`hermes pipeline setup --upgrade`).

## 0.57.0 — 12.12.2026

**Сознательно оставленную находку можно закрыть честно: статус `принято` снимает держание
шага, называет причину, автора и дату и не притворяется правкой; блокирующую так закрыть
нельзя. Шаг 23-S2, риск `normal`.**

- Словарь статусов реестров объявлен одним местом — `registry.py`
  (`FINDING_STATUSES`: `открыто` | `закрыто` | `принято` | `не блокирует`, якорь
  `ANCHOR:статусы_находок`) и подмножество «снимают держание» `FINDING_RELEASING_STATUSES`
  (`закрыто`, `принято`); `gate.FINDING_STATUSES` — алиас, второго списка в движке нет.
  Иначе строка с `принято` роняла чтение всего реестра (`GateError … вне словаря`).
- Держание шага снимают `закрыто` и `принято` (`gate.closed_step_finding_codes`);
  `не блокирует` по-прежнему НЕ снимает (правило 9-S3, регресс 17-S10), а `принято` не
  снимает код строки класса `блокирующая` — блокирующую не принимают, её снимает только
  `закрыто` с фактом, как и до шага.
- Команда закрытия строки получила ключ `--status` (умолчание `закрыто`):
  `hermes pipeline plan --finding ПЛАН-ШАГ ID --fact «…» --status принято` пишет в колонку
  «Что сделать» `Принято (кто, дата): причина` (автор — `plan_accept.finding_author()`,
  дата — `ДД.ММ.ГГГГ`), а колонка статуса остаётся словом словаря. Отказы: без факта —
  `fact_required`, на блокирующей строке — `blocking_waived`, повтор по уже закрытой или
  принятой строке — прежний отказ «уже … и повторно не переписывается».
- Норма зафиксирована в `docs/PLAN-FORMAT.md` §5 и §11.2 П30: четыре слова статусов, что
  снимает держание, где живёт текст принятия (`не блокирует — принято` принятием не
  считается — разбор берёт первое слово ячейки).
- Правка круга 3 ревью 23-S2 (`docs/reviews/23-S2.md`, F1/F6): правило словаря названо
  там, где его читают исполнитель и ревьюер, — §9 шаблона постановки
  (`templates/task-prompt.md`) и поставляемые роли `pipeline-prompter` / `pipeline-reviewer`:
  держание снимают `закрыто` и `принято`, `не блокирует` код не снимает, блокирующую
  не принимают.
- Круг 3 закрыл и две значимые находки: `plan_accept.finding_author` ловит
  `(OSError, ImportError, KeyError)` — на Windows без `LOGNAME`/`USER`/`LNAME`
  `getpass.getuser()` бросает `ModuleNotFoundError`, и подпись «владелец» больше не
  падает трассировкой; отказ на статус вне словаря закреплён восьмым случаем
  `tests/engine/test_finding_waived.py` (файл реестра при отказе байт в байт).
- Тесты: `tests/engine/test_finding_waived.py` — шесть случаев (принятие снимает держание и
  шаг закрывается; `не блокирует` не снимает; отказ без факта; блокирующую принять нельзя в
  обеих точках; запись автора и даты; прежнее `закрыто` работает как раньше).
- Раскатка движка проектам и `.pipeline/VERSION` — отдельный шаг плана, не этот выпуск.

## 0.56.0 — 11.12.2026

**Реестр находок читается, даже если исполнитель дописал в строку лишнюю колонку:
лишние ячейки склеиваются в «Что сделать», статус берётся из ячейки-статуса, отказ
остался только при нехватке ячеек; код находки берётся и по ID строки. Шаг 23-S1,
риск `normal`.**

- Терпимость к лишним ячейкам строки реестра (`gate.parse_findings`,
  `gate._merge_extra_cells`, план 23 S1, решение Д2): колонки левее «Что сделать» берутся
  как есть, статус — ячейка хвоста, точно равная слову словаря статусов (несколько таких —
  последняя), иначе первая ячейка, которую читает `gate._status_of` (`закрыто (круг 1)`),
  иначе последняя; прочие ячейки хвоста в исходном порядке склеиваются в «Что сделать»
  через ` — `. Причина: 09.12.2026 шаг 17-S8 стоял на десяти строках с шестой ячейкой
  `Закрыто: …факт…`, 10.12.2026 шаг 17-S10 — на четырёх; данные были целы, не читался
  только формат. Терпимость работает в обе стороны — лишняя ячейка и перед статусом, и
  после него (случай находки F-5 реестра плана), — и ни один текст ячейки не теряется. На
  склейку страж печатает в stderr `[registry] строка N: ячеек k, шапка n — лишние склеены`.
- Отказ остался только при числе ячеек меньше шапки (там текст теряется), и его текст
  теперь несёт и саму строку: `… ячеек 4, нужно 5: <путь>; строка: | F2 | … |`. Шапка
  изменённого размера по-прежнему не читается ни одной строкой. Файл вопросов остался
  строгим: его последняя колонка — «Ответ», склейка туда не включается (решение Д3).
- Второй источник кода находки (`registry.finding_code(text, row_id="")`, Д4): кода в
  тексте нет — код берётся по ID строки (`F3` → `F03`, `F10` и `F0X` — кода нет). Передаёт
  его только держание шага (`gate.closed_step_finding_codes`); печать строки карточки
  (`gate._step_registry_line`) и статус новой строки из отчёта (`gate.step_finding_rows`)
  работают без ID — ID это номер строки, а не авторский код. Правило держания не изменилось:
  снимает только `закрыто`, `не блокирует` держит.
- `docs/PLAN-FORMAT.md` §5: шаблон строки реестров постановки и шага — ровно пять колонок,
  шестой колонки не бывает, `Закрыто: …факт…` пишется внутри «Что сделать»; у реестра плана
  шапка из шести объявленных колонок, и колонки-факта «Закрыто» нет ни в одном из трёх
  реестров. §11.2 П30 называет второй источник кода — ID строки.
- Тесты: новый `tests/engine/test_findings_tolerant.py` (7 случаев: шесть ячеек и закрытие
  шага, четыре ячейки и отказ с образцом строки, код по ID для `закрыто`/`не блокирует`,
  строка без ID, чужая шапка, лишняя ячейка после статуса, файл вопросов без терпимости);
  прежние ожидания отказа на лишнюю ячейку в `tests/engine/test_finding_cells.py` и
  `tests/engine/test_prompt_findings.py` переадресованы новому поведению.
- Тот же дефект закрыт у второго читателя реестра (круг 2 ревью шага): ручная команда
  `hermes pipeline plan --finding … --fact …` (`plan_accept.close_step_finding`) больше не
  отказывает «ячеек 6, нужно 5» на строке с дописанной шестой колонкой — склеивает тем же
  `gate._merge_extra_cells`, а отказ остался только при нехватке ячеек и называет саму строку.
  Смотритель (`keeper_heal.parse_registry`) читает реестр плана теми же глазами, что страж:
  лишняя ячейка не валит починку. Причина: на живом реестре 17-S10 страж такую строку уже
  читал, а команда и смотритель — нет, и строку правили руками.
- Тесты: `tests/test_findings_cli.py` — закрытие строки с шестой ячейкой (факт и текст лишней
  ячейки целы) и прежний отказ при нехватке; `tests/engine/test_findings_tolerant.py` — склейка
  на шапке реестра плана (шесть колонок, семь ячеек) и чтение того же реестра смотрителем.
- Докстринг `gate.closed_step_finding_codes` называет оба источника кода и оговорку Д4:
  ID строки передаёт только держание шага, печать строки карточки и статус новой строки — нет.
- Раскатки проектам запись не обещает: движок доезжает `hermes pipeline setup --upgrade`
  отдельным шагом выпуска.

## 0.55.0 — 11.12.2026

**Прогон шага исполняется в окружении проекта: первый токен пункта «Прогон» ищется
сначала в `.venv` проекта, затем в `PATH`; отсутствие инструмента — красный прогон с его
именем, а не трассировка. Новый ключ `step_runs.path`. Шаг 17-S10, риск `normal`.**
**Приём команд бота больше не плодит 1440 процессов в сутки: один длинный опрос внутри окна
джобы. Шаг 19-S9, риск `normal`.**

- Резолв первого токена прогона (`gate.runs_argv`/`run_step_runs`): имя без разделителя
  пути ищется сначала в `.venv/Scripts` проекта (POSIX — `.venv/bin`), по правилам
  `shutil.which` (на Windows — расширения `PATHEXT`), и только затем в `PATH`. Причина:
  прогон `ruff check .` шага 14-S3 падал `FileNotFoundError`, хотя ruff лежал в venv
  репозитория, а `pytest` из чужого venv в `PATH` исполнялся молча — «тихий» случай той же
  болезни. Токен `python`/`python3` по-прежнему заменяется интерпретатором движка, токен с
  разделителем пути (`./x`, `sub/y`) уходит как есть.
- Что видит владелец при сбое: вместо `FileNotFoundError: [WinError 2] …` в хвосте
  доказательства — строка «инструмент X не найден ни в venv проекта, ни в PATH», исход
  `red`, `code: null`; причина строки («прогон не запустился») прежняя.
- Новый ключ формата `step_runs.path`: `venv` (по умолчанию) — проба включена, `off` —
  только `PATH`, прежнее поведение. Ключ не обязателен, умолчание живёт в коде; значение
  нормализуется, мусор — `ConfigError` с полным именем ключа. Описан в §5 и §7
  `docs/PLAN-FORMAT.md`.
- Раскатки проектам запись не обещает: движок доезжает `hermes pipeline setup --upgrade`
  отдельным шагом выпуска.
- Приём команд бота (`setup_flow.py::COMMANDS_SCRIPT`, шаг 19-S9): скрипт больше не выходит
  после одного `getUpdates` — опрос ждёт `PIPELINE_COMMANDS_WAIT` секунд (умолчание 25) и
  повторяется, пока не кончится окно `PIPELINE_COMMANDS_WINDOW` (умолчание 1500); значение вне
  1…1500 заменяется умолчанием со строкой в stderr, а не падением джобы. Мастер переписывает
  скрипт при каждом прогоне (`install_commands_script` до проверки `cron list`), текст джобы не
  меняется. Причина: прежний скрипт запускал движок 1440 раз в сутки; на обрыве сети это давало
  77 витков за окно и статус `ok` в `cron list` при мёртвом канале. Тесты: 21 passed в
  `tests/test_keeper_cron.py` (длинный опрос, мусор в окне, окно без успешных витков).
- Чистка: неиспользуемый `import helpers` в `tests/test_observer.py` (F401) убран — файл
  пришёл с 17-S9 и держал `ruff check .` красным.

## 0.54.1 — 10.12.2026

**Выпуск: документация называет оба новых действия смотрителя и команду владельца, движок
раскатан проектам плана. Поведение движка не менялось — это запись шагов S1–S3 плана 22
в документацию и раскатка.**

- `README.md`: белый список починок приведён к коду — восемь видов и шесть действий
  (`lock_clear`, `panel_restart`, `engine_upgrade`, `reclaim_card`, `queue_nudge`,
  `stop_clear`); у новых сказано, что именно лечат: `ready_stranded` → `queue_nudge` поднимает
  карточку штатным диспетчером, `stop_stale` → `stop_clear` снимает только инцидентный флаг
  с ушедшей причиной, владельческий стоп не трогает. Команда владельца
  `hermes pipeline plan --finding 19-S1 F1 --fact "…"` (и список
  `hermes pipeline plan --list-findings 19-S1`) встала в «Реестр находок плана» и в
  «Основные команды».
- `docs/ARCHITECTURE.md`: в таблице «Артефакты как протокол между ролями» появилась строка
  реестра находок **шага** (`docs/reviews/step-НОМЕР-ШАГ-findings.md`) — пишет ревьюер шага,
  статус `закрыто` ставит владелец командой `plan --finding`, читает страж; §8.1 CLI называет
  новые флаги подкоманды `plan`.
- `docs/CONTEXT.md` §6 — строка выпуска, §9 — остаток (план 22 закрыт, тег `v0.54.0` не
  поставлен, реестр хоста не знает `gapaudit`).
- Движок раскатан трём проектам плана (`setup --upgrade`: `gapaudit` `0.50.0`, `DoorSystem` и
  `self-analyzer` `0.52.0` → `0.54.1`). «Чистый `doctor`» в вопросе Q1 плана 22 — движковая
  часть: у всех четырёх копий `· версия движка` совпадает с плагином, строка `· движок: копия
  совпадает с плагином` есть, digest `.pipeline/ENGINE.sha256` у копий один. Итог `doctor`
  целиком (замер 12.12.2026): `ИТОГ: OK` у `gapaudit` и у копии репозитория; у `DoorSystem`
  красное — его собственный линт планов в `docs/plans/` (заголовки не по формату «### S1.
  Название», строки журнала без пяти колонок) и пять выключенных cron-джоб профиля
  `doorsystem`; у `self-analyzer` — `Telegram: Unauthorized` и выключенные джобы его профиля.
  Причины у обоих чужие движку и раскаткой не лечатся. Копия самого репозитория раскатывается,
  если её окно свободно, — иначе уходит строкой очереди в отчёт шага (держит чужой шаг).

## 0.54.0 — 09.12.2026

**Строка журнала называет объём шага: закрытие несёт `объём: N файлов (вне постановки: k)`,
и находка «правка вне объявленных файлов» закрывается фактом, а не спором в отчёте.**

- Новый символ движка `gate.py::journal_scope_tail` (и помощник `_declared_covers`,
  константа `JOURNAL_SCOPE_NAMES = 5`): считает файлы коммита шага (`commit_files`) и
  перечисляет до пяти путей вне пункта «Файл:» (объявленных файлов — `_f01_declared`).
  Счёт строгий: белый список правила F01 (`docs/`, `tests/`, `CHANGELOG.md`,
  `step_pipeline/plugin.yaml`) здесь не действует — иначе хвост всегда печатал бы ноль.
- Хвост встаёт в четвёртую колонку при закрытии шага (`run_gate`, блок `close_step`) после
  текста `_evidence`: все три ветви закрытия (APPROVE, принято с замечаниями, прогоны без
  вердикта) получают его одинаково. Текст `_evidence` не изменён.
- Нечитаемый коммит, пустой `sha` и шаг без объявленных файлов дают `объём: неизвестен`:
  закрытие шага от этого не падает.
- Карточка ревью (`review_card_body`) называет объём одной строкой: F01 заводится только по
  файлам вне объявленных и вне белого списка D7 (`step_file_offenders`), по объёму — нет.
- Формат описан в `docs/PLAN-FORMAT.md` §6 и в решении П20; границы, число имён и случай
  `неизвестен` держат 8 тестов `tests/engine/test_journal_scope.py`. Эталоны закрытия
  (04/09/11) получили маску хвоста `JOURNAL_SCOPE_RE` в `golden_kit._normalize`: числа
  зависят от состава `ENGINE_FILES` и в эталоне не замораживаются.
- Режим наблюдения (S9) доделан по ревью: профиль исполнителя карточки читается своим
  запросом `observer.py::_assignees` (`keeper_scan._read_cards` колонку не отдаёт), поэтому
  источник «хвосты ошибок из логов ролей» перестал быть мёртвым, а строка карточки называет
  профиль; пустая причина заменена точной («у карточек нет профиля-исполнителя» либо
  «карточек running/blocked нет»). Свежесть cron (Д6) мерится возрастом последней записи
  истории: `observer.py::_history_age`, а мера молчания — период джобы смотрителя (час) плюс
  запас 15 мин, а не `interval_minutes`: история обновляется самим проходом, и при интервале
  45 мин живой часовой cron объявлялся мёртвым каждый тихий проход (правки ревью). Молчание
  сверх меры даёт строку «cron молчит N» с меткой `решение`, отсутствие истории — честный
  `skipped`, а не мнимое спокойствие.

## 0.53.0 — 09.12.2026

**Смотритель получил режим наблюдения: раз в интервал он собирает разбор всех конвейеров
списка — что идёт, что встало и почему, что снимется само и что требует решения владельца.**
Раньше наблюдение вёл руками помощник (ночные снимки каждые 45 минут, 12 снимков за ночь
21–22.11.2026) и после закрытия сессии оно прекращалось; теперь режим живёт в движке.

- Новый модуль движка `observer.py` (в `config.ENGINE_FILES`, довозится
  `setup --upgrade`). Включается блоком `observer` корневого реестра проектов:
  `enabled` (умолчание `false`), `interval_minutes` (45), `projects` (`["*"]` — все записи
  с `pipeline.json`), `notify` (`decisions`|`off`), `notify_min_gap_hours` (6). Значение не
  того типа — `bad_config` с названием ключа, а не тихое выключение.
- Артефакты в каталоге состояния хоста: вход `state/observer/input-<метка>.json`, отчёт
  `state/observer/report-<метка>.md` (шапка и три раздела по каждому проекту),
  отметка интервала `state/observer/last.json` (`ts`, `notified_ts`).
- Строка `observer_report` в истории хоста: ярлык «разбор» в «Ленте действий», кнопка
  «разбор» открывает файл через существующий `GET /api/file` (правка `snapshot.py` и
  `ui/index.html`; сервер не менялся).
- Одна карточка наблюдения `observer:ПРОЕКТ:МЕТКА` на профиле смотрителя со скиллом
  `pipeline-keeper`; вызов — из часового обхода сразу после своего замка (ключ `observe`
  в результате обхода) либо `hermes pipeline keeper --observe [--now]`.
- Пауза по расписанию уважается: проект на паузе остаётся в отчёте строкой, карточку не
  заказывает; все проекты на паузе — проход выходит молча. Действий режим не делает
  (ни карточек шагов, ни тика, ни снятия стопов, ни починок, ни коммитов) — запрет закреплён
  `tests/test_observer.py` (Т1–Т11). Ролей по-прежнему десять.

## 0.52.0 — 09.12.2026

**Владельцу больше не нужно править Markdown руками: находка шага закрывается одной
командой с фактом, строка получает статус `закрыто`, и движок снимает её код с держания
шага.** Выпуск закрывает шаг S2 плана 22 «Для разработчика». Замер основания — 06.12.2026,
план 19, шаг S1: в реестре `docs/reviews/step-19-S1-findings.md` 24 строки, пять стоят
`не блокирует` и адресованы владельцу, семь закрыты рукой с фактом прямо в ячейке статуса,
а закрыть строку из CLI было нечем.

- **`hermes pipeline plan --list-findings ПЛАН-ШАГ [--json]`** — путь реестра шага и его
  строки: ID, класс, статус и первые 80 символов находки; `--json` отдаёт `path`, `total`
  и `rows`. Команда файл не меняет.
- **`hermes pipeline plan --finding ПЛАН-ШАГ ID --fact "…"`** — статус `закрыто` и факт в
  колонке «Что сделать» одной и той же строкой; прочие ячейки, преамбула, шапка и соседние
  строки остаются байт в байт, переводы строк (`LF` и `CRLF`) не меняются, запись атомарная.
- **Отказы — код `2` и текст:** пустой факт, неизвестный id, неизвестный адрес плана, нет
  реестра, строка уже `закрыто` (второй запуск не перезаписывает первый факт владельца),
  разбор строки не сошёлся. После успеха команда тик не запускает: держание снимает
  ближайший обход стража.
- **Формат реестра и движок не менялись** (`gate.load_findings`,
  `gate.step_findings_path` — прежние), поэтому второго носителя статуса не появляется,
  а `hermes pipeline setup --upgrade` в проектах нужен только за версией плагина: файлы
  `.pipeline/**` этот шаг не трогал.
- Тест-сторож: `tests/test_findings_cli.py` (случаи Т1–Т6 постановки шага).

## 0.51.0 — 08.12.2026

**Два ведомых плана одного репозитория больше не съедают друг другу постановки: пока
в дереве идёт шаг одного плана, шаги другого ждут очереди.** Выпуск закрывает шаг S8
плана 17 «Саморазвитие плагина» (замер основания — 21.11.2026, план 9, шаг S3: восемь
карточек на один шаг и стоп владельцу, потому что планы 10 и 14 правили общий вход его
постановки).

- **Очередь одного дерева — один шаг (`gate.queue_decision`).** Базовое решение
  `create_step` подменяется на `queue_wait`, пока в борде жива карточка шага другого
  ведомого плана (ключ `planloop:<план>:<шаг>:step`, статус вне `done`/`blocked`/`crashed`/
  `timed_out`/`gave_up`; `ready` держит наравне с `running` — ответ владельца Q-2).
  Постановка при ожидании не заказывается вовсе: ждём дешевле, чем пересобирать.
- **Ключи конфигурации.** `one_step_per_repo` (умолчание `true`) выключает правило целиком;
  `queue_wait_limit` (умолчание `12h`, `0h` — предела нет) — сколько можно ждать. Оба
  строгие: не-`bool` и не-длительность дают `ConfigError` с полным именем ключа.
- **Файл очереди `.pipeline/state/queue.json`.** Объект, ключ — номер плана, запись из пяти
  полей: `step`, `waits_for`, `holder_plan`, `holder_card`, `since`. Пишется атомарно,
  `since` не сдвигается, пока держатель тот же; снимается само на тике, где решение плана
  перестало быть ожиданием, пустой файл удаляется.
- **Ожидание дольше предела — стоп владельцу** (`kind: owner`, `code: queue_stuck`): причина
  «очередь не движется» называет чужой шаг, его возраст и предел — зависший чужой шаг не
  прячется за очередью. Ожидание не действие тика: `max_actions` не тратит, счётчик
  зависания не растит, уведомлений не шлёт; `--status` печатает строку «Очередь дерева».
- Тест-сторож: `tests/engine/test_queue_per_repo.py` (Т1–Т9 постановки шага и случай `0h`).

## 0.50.0 — 06.12.2026

**Долгий шаг перестало быть принято списывать на модель: попытка измеряется по фазам,
залипший инструмент называется вслух, убитая по лимиту попытка возвращается только
с поднятым лимитом, а второй такой повтор останавливает шаг у владельца.** Выпуск закрывает
шаги S1–S7 плана 17 «Саморазвитие плагина».

- **Метрика попытки шага (S1).** Каждая попытка пишет одну строку JSON в
  `.pipeline/state/metrics.jsonl` — 30 ключей: `ts`, `at`, `plan`, `step`, `card`, `card_kind`,
  `attempt`, `run_id`, `role`, `model`, `calls`, `in`, `out`, `model_ms`, `tools_ms`,
  `tools_total_ms`, `tool_timeouts`, `stall`, `stall_tool`, `stall_calls`, `stall_s`,
  `stall_timeouts`, `wall_ms`, `killed_by`, `limit_s`, `source`, `log`, а также `body_sha`,
  `method`, `escalated` (последние три пишутся не во всех строках — 27 ключей есть всегда).
  `tools_ms` — объект «инструмент → миллисекунды», а не число: суммировать надо по значениям,
  иначе `terminal` и `patch` сливаются в ноль. Источник — `agent.log` профиля; пишут
  `step_metrics.attempt_row` (строка по карточке и логу), `step_metrics.record` (дозапись
  недостающих строк на тике) и `step_metrics.live_row` (живой счёт идущей попытки без записи
  в файл). Файл принадлежит движку: из отпечатка входа постановки он выведен (0.48.6),
  руками не правится.

- **Залипание инструмента (S2).** Один инструмент, шедший 300 секунд в двух вызовах подряд
  (`tools.stall_seconds`, `tools.stall_repeats`) или упавший по таймауту, помечает попытку
  (`step_metrics.stall_of`, поля `stall`/`stall_tool`/`stall_calls`), приносит комментарий
  в карточку и строку «ПРАВИЛО МЕТОДА» (`gate.method_rule_lines`) следующей карточке шага.
  Шаг при этом не останавливается: назвать метод дешевле, чем ждать.

- **Снимок убитой попытки (S3).** Убийство по лимиту (`gate.kill_snapshot_hook`) пишет
  `.pipeline/state/kill_snapshot.json` — что успело появиться на диске, — а следующая карточка
  получает блок «Продолжай с этого» (`gate.continuation_block_lines`): работа не начинается
  с нуля.

- **Защита от цикла (S4).** Решение — `gate.runtime_guard_decision`, умолчания —
  `runtime_guard: {enabled: true, escalations: 2, factor: 1.5}`, метка шага —
  `.pipeline/state/runtime_guard.json`. Правило дословно: убит по лимиту → эскалация → стоп владельцу.
  Первый повтор получает лимит в `factor` раз больше убитого, второй при тех
  же условиях — остановка с причиной «дважды убит по лимиту, условия не менялись»: конвейер
  не крутит одну и ту же попытку. `enabled: false` в проекте выключает подъёмы (замер: 6 из 7
  убийств по лимиту — первые для своих шагов). Тесты — `tests/engine/test_runtime_loop_guard.py`.

- **Бюджет шага и вызовов модели (S5).** Потолки попытки — `budgets` в `pipeline.json` (пустой
  объект — потолка нет), проверка — `gate.budget_probe`, строка стопа — `gate.budget_over_line`.
  Бюджет прогонов шага — `step_runs: {timeout: 120, budget: null}`: `null` значит «авто» —
  полтора объявленных таймаута, число — потолок владельца (`gate.runs_budget_limit`).

- **Артефакт первым (S6).** Страж проверяет объявленный в постановке путь
  (`gate.artifact_first_lines`) и говорит владельцу «артефакта нет», если шаг до сих пор ничего
  не записал; гейт формы постановки получил предупреждение `W2` («Артефакт:» в блоке
  «Роль и цель»), а роль `pipeline-prompter` — раздел «Артефакт шага в постановке».

- **Раскатка обычная.** Потребителям: `hermes pipeline setup --project <путь> --upgrade`.
  Новые ключи (`tools`, `budgets`, `runtime_guard`, `step_runs.budget`) не обязательны: их
  умолчания живут в коде, `pipeline.json` без них работает как раньше.

- **Номер версии — `0.50.0`, а не `0.49.0`.** План 17 писался под `0.49.0`, но этот номер
  занял выпуск смотрителя (план 22, раздел `0.49.0`). S1–S6 дают новое поведение и новые
  ключи конфига — значит минор, то есть `0.50.0`. Тег `v0.50.0` — на коммит этого раздела.

- **Чужие движковые правки без записей.** Между тегом `v0.48.4` и этим выпуском движок меняли
  ещё семь коммитов без записей в CHANGELOG (`d9186b3`, `5447145`, `ad21bcd`, `96aba79`,
  `2a9c704`, `f771dde`, `98ac895` — планы 19–21). Здесь они не расписываются: записи придут
  со своими выпусками.

## 0.49.0 — 06.12.2026

**Смотритель перестаёт быть наблюдателем очереди и стопа: застрявшую готовую карточку
поднимает штатный диспетчер, протухший инцидентный стоп снимается сам.** Оба вида сканер
размечал, но лечить их было нечем — владелец снимал флаг и поднимал карточку руками.

- **`queue_nudge` — подъём застрявшей карточки (`ready_stranded`).** Перед действием борда
  перепроверяется по `claim_lock`/`worker_pid`: карточку уже взяли — `fresh_attempt`,
  статус не `ready` либо карточки нет — `nothing_to_reclaim`, борды нет или в `tasks` нет
  пары `claim_lock`/`worker_pid` — `board_unreadable`. Команда —
  `hermes kanban --board <борд> dispatch` (claim делает диспетчер, а не смотритель), успех —
  изменившаяся борда: карточка ушла из `ready` или у неё появился claim/живой воркер. Код 0
  при карточке в `ready` без claim — `failed` («молчаливый нулевой подъём»), код ≠ 0 —
  `failed` с кодом возврата.
- **`stop_clear` — снятие протухшего стопа (`stop_stale`).** Владельческий флаг не трогается
  никогда: `kind: owner` (или нет `kind`, но `source: owner`) — отказ `owner_stop`, в детали
  команда `python .pipeline/gate.py --plan N --resume`. Условие снятия инцидентного флага —
  последняя строка «Решение:» адресного `--status`: «инцидент ждёт устранения» —
  `reason_alive`, «стоп-причина снята» — удаление файла с проверкой эффекта; нет ни той, ни
  другой строки, вывод пуст или код ≠ 0 — `status_unreadable`. Строка «СТОП-ФЛАГ» и вид
  действия (`idle`/`create_step`) в условие не берутся: они печатаются из того самого файла,
  который удаляется. `gate.py` зовётся тем же интерпретатором, что и смотритель (внешний
  `hermes` действию не нужен).
- **Предохранители прежние:** `keeper.on`/`keeper.off`, `max_actions`, лимит 3 починки в час,
  кулдаун 120 минут на симптом, живой `tick.lock`; dry-run команд не запускает вовсе (у
  `stop_clear` в dry-run `reason_alive` не виден — виден только `owner_stop`, он читается из
  файла). Журнал `keeper.jsonl` и его поля те же.
- Документы: `docs/ARCHITECTURE.md` (восемь видов → шесть действий и инвариант `stop_clear`),
  `docs/CONTEXT.md` §8 (грабля со сканом 06.12.2026). Тесты —
  `tests/engine/test_keeper_heal_queue.py` (девять случаев).

## 0.48.6 — 06.12.2026

**Постановка перестала протухать на живых файлах и на собственной правке — цикл
«переписать → ревью → переписать» больше не съедает неделю.**

- **Служебные файлы выведены из отпечатка входа.** Отпечаток считается по файлам из «Файл:»
  шага, и туда попадал `.pipeline/state/metrics.jsonl` — файл, который растёт на каждом тике.
  Постановка становилась протухшей сразу после заказа ревью: план 17, шаг S7 упирался в лимит
  пересборок трижды (27.11 — 4 из 4, 02.12 и 06.12 — 6 из 6). Теперь `is_generated_input`
  выключает пути состояния (`.pipeline/…`), `*.jsonl` и `*.log`, а старые опоры, где такие
  ключи уже записаны, при сверке пропускаются — ждать ручной чистки не нужно.
- **Правка самой постановки идёт на ревью новой редакции, а не в пересборку.** Промптер
  переписывает файл постановки уже после заказа ревью; отпечаток расходился, страж заказывал
  ещё одно переписывание, и так по кругу: self-analyzer, шаг 4-S8 — 10:51 переписать, 11:07
  ревью, 11:27 переписать, 11:47 ревью, шаг не стартовал с 04.12. Теперь расхождение только
  по файлу постановки даёт повтор ревью (`:promptreview[:K]:r{N}`), а изменение любого другого
  входа по-прежнему пересборка. Защита 12-S1 (правка входа мимо git — тоже изменение) цела.
- **Раскатка обычная.** Потребителям: `hermes pipeline setup --project <путь> --upgrade`.

## 0.48.5 — 06.12.2026

**Два состояния, из которых тик не выходил сам, закрыты.**

- **Закрытая находка снова отпускает шаг.** Код находки из словаря держал шаг при любом
  вердикте и риске — даже когда её строка в реестре шага уже закрыта фактом. На плане 19 шаг
  S1 получил `APPROVE` с нулём блокирующих, но остался в стопе «находка с кодом, круги правок
  исчерпаны» навсегда: закрыть её из CLI было нечем. Теперь `закрыто` в реестре снимает код с
  держания шага (`gate.py::closed_step_finding_codes`), а `не блокирует` — нет: этот статус
  ставится автоматически по классу находки, и правило «находка с кодом держит шаг» (9-S3) не
  ослаблено. Ревьюеру ровно это и обещала карточка ревью.
- **Ревью постановки без отчёта получает повтор, а не вечный стоп.** Если карточка круга
  закрылась, а её отчёт переименовала пересборка постановки (`.stale{N}.md`), тик вставал
  стопом «ревью постановки закрыто, но отчёта нет» на каждом обходе (шаг 17-S7, 05.12.2026).
  Теперь страж ставит повтор ревью той же редакции отдельным ключом
  `planloop:<план>:<шаг>:promptreview[:N]:r{k}`; предел — два повтора, дальше стоп владельцу.
- **Раскатка обычная.** Потребителям: `hermes pipeline setup --project <путь> --upgrade`
  (движок изменился, ключей `pipeline.json` шаг не добавляет).

## 0.48.4 — 03.12.2026

**Раздел «Грабли обхода» вернулся в роль смотрителя отдельным коммитом, вне шагов плана.**

- **Правка роли, приехавшая с чужим выпуском, проведена заново.** Раздел попал в
  `roles/pipeline-keeper/SKILL.md` вместе с выпуском 0.48.3 (коммит `c37fd52`), и ревью шага
  9-S6 признало это файлом вне объявленных шагов (`docs/reviews/9-S6.md`, находка F01).
  Раздел снят из `main` коммитом `84261c8` и внесён отдельным коммитом роли (карточка
  `t_d7f5271a`): окна паузы `quiet_hours`, карточки после bridge-крахов, грязное дерево
  владельца. Поведение движка не менялось, файлов шагов в коммите нет.
- **Раскатка обычная.** Потребителям достаточно `hermes pipeline setup --project <путь>
  --upgrade`: изменился только текст роли, движок байт в байт прежний.

## 0.48.3 — 03.12.2026

**Роль смотрителя знает про окна паузы: висящий стоп-флаг при закрытой карточке — не
простой, а ожидание тика.**

- **Раздел «Грабли обхода» в `roles/pipeline-keeper/SKILL.md`.** Обход 03.12.2026 упёрся
  в ложный простой: `stop_stale` у планов 9, 19, 20 висел 11–33 ч, хотя корневые карточки
  уже `done` — страж стоял в окне `quiet_hours` (09:00–13:00) и не делал тиков
  (`python .pipeline/gate.py --pause` → «окно действует, тики до 13:00»). Теперь роль
  обязана до эскалации стоп-флага проверить окно паузы и статус корневой карточки, а
  «снят по факту» считает законным результатом обхода с доказательством в отчёте.
- **Карточки после bridge-крахов.** Карточки-пробы и старые карточки смотрителя остаются
  `blocked` вечно (`Agent crash x2 … Gateway`); роль называет владельцу команду
  `hermes kanban --board <борда> archive <id>`, а не разбирает крах в отчёте.
- **Грязное дерево как правка владельца.** `M pipeline.json` с `quiet_hours`/`driven_plans`
  не коммитится ролью, но называется в отчёте вместе с влиянием на тики.
- **Раздел снят из `main` и вернётся отдельной карточкой (03.12.2026).** Правка роли вошла
  в коммит шага 9-S6, и ревью признало её файлом вне объявленных шага (F01). Раздел снят
  коммитом `84261c8` и вернётся отдельным коммитом карточки `t_d7f5271a`; в теге `v0.48.3`
  он есть. Подробности — `docs/reviews/9-S6.md`, `docs/reports/2026-12-03_9-S6_report.md`.

## 0.48.2 — 02.12.2026

**`--plans` втрое быстрее: планы собираются потоками, сборщик шага — без процесса,
чтение борды кэшируется.**

- **Строки планов — параллельно.** `plans_rows` собирал открытые планы по очереди, а
  каждый — это сборщик шага плюс свои `git`. Теперь поток на план (`ThreadPoolExecutor`,
  порядок таблицы задаёт `pool.map`). Замер на DoorSystem 02.12.2026 при живой борде:
  15–22 с → 3–5 с; на самом плагине (7 открытых планов): 38–63 с → 12–17 с.
- **Сборщик шага без подпроцесса.** `collector` звал `next_step.py` процессом (старт
  интерпретатора и импорты — секунда на план). Побочных эффектов у сборщика нет, поэтому
  он вызывается функцией; подпроцесс остался фолбэком, `SystemExit` сборщика не
  подменяется.
- **Реестр планов — с отпечатком.** `registry.discover` читал каждый файл плана при
  каждом вызове, а за один `--plans` он зовётся десятки раз. Кэш — по `mtime`/размеру
  файлов каталога планов: дописанный журнал виден сразу.
- **Чтение борды — с кэшем на запуск.** `read_cards` и `_run_summaries` на живой борде
  платят задержку блокировки писателя (0,25–0,5 с вместо 0,005 с), а `--plans` делает
  два десятка одинаковых выборок. Кэш ключуется отпечатком `kanban.db` и `-wal`: любая
  запись (новая карточка, смена статуса) сбрасывает его.
- **`git_state` один на процесс.** Три `git` на план превратились в три на процесс;
  ключ — `mtime` `.git/HEAD` и `.git/index`.
- **Проверка паритета.** Вывод `--plans --json` до и после правок сверен поштучно:
  9 строк, все поля совпали.

## 0.48.1 — 02.12.2026

**Панель снова открывается: расчёт паузы больше не держит порт без ответа.**

- **Первый ответ — сразу.** `serve` поднимал поток сервера только после
  `prime_pause_state`, а тот обходит `gate.py --plans` по всем проектам реестра: на
  холодном кэше это минуты. Порт был уже занят, но никто не отвечал — браузер показывал
  «страница недоступна», и панель считалась нерабочей (проверено 02.12.2026: 72–196 с
  до первого ответа). Теперь поток сервера стартует первым, расчёт паузы идёт отдельным
  потоком, первый кадр показывает ожидание (`pending`), значение уточняет сторож.
  Замер после правки: первый ответ 1,2 с.

## 0.48.0 — 02.12.2026

**Конвейер перестаёт падать через шаг: код остановки, сверка «раздел ↔ журнал»,
инфраструктурный повтор, диспетчер и внешний аудит.** Четыре класса простоев, которые
раньше выглядели одинаково («стоит и молчит»), получили машинную причину и адрес.

- **Код остановки.** `write_stop` пишет ключ `code` из закрытого словаря `STOP_CODES`
  (`card_failed`, `review_failed`, `prompt_missing`, `findings_limit`, `runs_red`,
  `plan_steps_mismatch`, `infra_retry_failed`, `tick_stuck`, …), а пустая причина до
  файла не доходит: живой стоп плана 9 «в статусе blocked: » больше не воспроизводится.
  Причина падения карточки собирается `card_failure_detail`: пустые `error`/`result`
  заменяются её id и командой разбора.
- **Сверка «раздел шагов ↔ журнал».** Заголовок `###S2.` без пробела не считался шагом,
  и тик писал «план закрыт, кладу ретро» при открытой строке журнала — тихая потеря
  шага. Теперь это инцидент `plan_steps_mismatch` с номером шага и файлом; обратное
  расхождение (шаг раздела без строки журнала) тоже стоп.
- **Инфраструктурный сбой карточки (план 19, S4).** `Kanban owner refused`,
  `managed worker lost`, `Gateway starting`, `owner silent` — первый сбой возвращает ту
  же карточку в очередь (`hermes kanban unblock`) без круга правок и инцидента; второй
  по той же карточке — стоп владельцу. Счётчик живёт в состоянии плана (`infra_retries`).
- **Смотритель снимает зависшую попытку (план 20, S2).** Вид `run_no_heartbeat` стал
  healable и получил действие `reclaim_card` (`hermes kanban reclaim <id>`) в том же
  белом списке с кулдауном и лимитом.
- **Диспетчер задач в панели.** Новая вкладка `GET /api/dispatcher`: профили и роли
  всех проектов реестра (кто, какая роль, модель, карточки), процессы (план, шаг,
  статус, возраст, проблема), проблемы (стоп-флаги с кодом, заблокированные карточки,
  непоставленные конвейеры) и токены по ролям — вход, выход и кэш отдельно, за 24 ч и за
  всё время. Действия идут теми же командами, что CLI: пауза и продолжение плана
  (`gate.py --stop/--resume`), пауза процесса (`kanban reclaim`), «продолжить, несмотря
  на предупреждение» (`kanban unblock`), завершение (`kanban archive`).
- **Внешний аудит.** Роль `pipeline-auditor`, команда `hermes pipeline audit` и
  ежедневная cron-джоба (07:17, `--no-agent`): бриф со снимком работы и прошлыми
  отчётами кладётся в `state/`, карточка `[аудит <дата>]` заказывается профилю
  `profiles.auditor` (иначе ревьюеру). Модель поднимает канбан-диспетчер, а не cron и не
  панель; аудитор пишет только `docs/reports/audit-<дата>.md` и ничего не правит.
  Ключ `audit:<проект>:<дата>` не даёт завести две карточки за день.
- Ключи `profiles.auditor`, `skills.audit`, `runtimes.audit` добавлены в шаблон
  `pipeline.json.example`; роль ставится вместе с остальными (`SKILL_CATEGORIES`).
- Проверено: `pytest tests/test_dispatcher.py tests/test_audit.py
  tests/engine/test_stop_codes.py tests/engine/test_infra_retry.py
  tests/engine/test_keeper_heal.py tests/engine/test_keeper_zombie.py` — 79 passed;
  `tests/engine/test_golden_verdicts.py` — 15 passed; полный прогон, `ruff check .`,
  `hermes plugins validate step_pipeline` — в конце шага.

## 0.47.0 — 02.12.2026

**Выпуск не состоялся: тега `v0.47.0` и релиза нет — код метрик вошёл в выпуск `0.48.0`
(тег `v0.48.0`, коммит `6d832ea`).** Раздел оставлен записью работы; отдельного релиза
`0.47.0` не было. Об этом же — `docs/CONTEXT.md` §6 и отчёт шага
`docs/reports/2026-12-03_9-S6_report.md`.

**Метрики автономии: шесть чисел считает машина, а не человек (план 9, S6).** Вопрос «стало
автономнее?» раньше решался на глаз: план 9 предлагал сравнить сильную модель с дешёвой, а
числа автономии не существовало. Теперь `stats.cycle_metrics` считает шесть чисел по готовым
артефактам — истории тиков, доказательствам прогонов, файлам пакета шага и коммитам закрытия —
и отдаёт их в статус и в панель. Ручного ввода нет, движок не импортируется (инвариант
`docs/CONTEXT.md`: плагин говорит с движком через subprocess), git вызывается один раз на
проект. Нет данных — `None` и прочерк «—», а не ноль: у проекта без прогонов, пакетов или
закрытых шагов доля не определена.

- `stats.cycle_metrics` — ключи `closed_without_fix`/`closed_steps`,
  `rounds_per_closed_step`, `first_run_red_steps`/`first_run_steps`,
  `step_minutes_median`/`step_minutes_measured`, `edits_outside_declared`/`edits_measured`,
  `package_full_steps`/`package_steps`; правила R13–R17 дописаны в docstring модуля рядом с
  R1–R12, каждое со ссылкой на источник в движке.
- `stats.autonomy_tiles`, `stats.render_autonomy`, `stats.autonomy_base_text` — шесть плиток
  блока «Автономия», строка статуса и строка базы (6 из 78 шагов, 7,7 %, замер 14.11.2026 —
  точка отсчёта, а не цель).
- `stats.render_cycle` печатает «Автономия: …» второй строкой, когда её положил снимок
  (`cycle.autonomy_line`); первая строка «Цикл: …» не изменилась.
- `snapshot.snapshot` кладёт в `cycle` ключи `autonomy_tiles`, `autonomy_base`,
  `autonomy_line` — статус и панель своих чисел не считают.
- Панель: блок «Автономия» (`#au-grid`, `renderAutonomy`) сразу после «Цикла плана»;
  пустой снимок показывает «данных нет», как соседний блок.
- Замер на дешёвой модели (`deepseek-v4.1-flash`, других профилей на хосте нет) по истории
  этого репозитория: без правок 39 из 67, кругов на шаг 2,0, красных первых прогонов 2 из 12,
  медиана шага 510 мин, правок вне объявленных 0 из 67, пакет целиком 0 из 4.
- Проверено: `pytest tests/test_autonomy_stats.py -m "not slow"` — 7 passed; полный прогон —
  0 failed; `ruff check .` — чисто; `hermes plugins validate step_pipeline` — без ошибок;
  `python -m step_pipeline.stats .` печатает обе строки с шестью числами.

Кампания «сильная модель против дешёвой» в выпуск не входит: на хосте нет сильной модели,
а два прогона по пять шагов в лимит карточки не влезают (Q-6 плана 9, ответ A). Команды
стенда — `docs/CONTEXT.md` §11, сама кампания — отдельная карточка владельца.

## 0.46.2 — 01.12.2026

**Шапка пакета без строки окна — ошибка, а не бюджет из конфига.** `digest_file_summary`
брал объём и «файлов целиком/фрагментами» из шапки файла, а окно и бюджет — из конфига,
когда строка «Окно профиля» не разобралась: блок карточки смешивал два источника и печатал
бюджет, по которому пакет никогда не собирался. Теперь отсутствие строки окна — та же
ошибка, что и отсутствие шапки чисел (реестр круга 2: F14/F16).

- `next_step.digest_file_summary`: окно и бюджет — только из шапки файла; нет строки —
  `ValueError`, и `gate.package_for_card` отдаёт причину в блок «ПАКЕТ ШАГА» вместо чисел
  конфига.
- Тест `test_digest.py::test_file_summary_without_window_line_is_an_error`.

## 0.46.1 — 01.12.2026

**Карточка шага, ревью и правок берут числа пакета из файла, а не из пересборки.** Пакет
собирается на тике `create_step` — до правок исполнителя, а карточка ревью строится после его
коммита, когда объявленные файлы и HEAD уже другие: карточка печатала числа другого входа
(на стенде «файлов целиком: 1, фрагментами: 3; объём 65 071» против файла 57 070 и двух
фрагментов), и инвариант «пакет одинаков для исполнителя и ревьюера» держался файлом, но не
карточкой.

- `next_step.digest_file_summary` читает шапку существующего файла пакета (объём, режим,
  «файлов целиком/фрагментами»); `gate.package_for_card` зовёт его вместо пересборки, а
  `build_digest` остаётся только для случая «файла нет».
- Слово режима карточка тоже берёт из шапки: пакет, где часть объявленных файлов не вошла
  вовсе, остаётся «фрагментами», а не превращается в «целиком» по числу фрагментов.
- Карточка повторной попытки шага (`escalate_attempt`) несёт тот же блок «ПАКЕТ ШАГА».
- Тесты: `test_digest.py` — сверка «объём» и «файлов целиком/фрагментами» карточки с шапкой
  файла, чтение существующего файла без пересборки, режим «фрагменты» при нуле фрагментов;
  проверка бюджета в F09 больше не тавтологична.

## 0.46.0 — 29.11.2026

**`pipeline.json` пишется атомарно, а форма настроек не затирает чужую правку.** Полный
разбор плагина (`docs/reports/2026-11-29_analiz-plagina.md`) назвал две гонки вокруг одного
файла: панель писала конфиг через `write_text` (усечение и запись), а движок, cron и сторожа
читают его без лока; и форма собирала весь файл из снимка, прочитанного до правки, поэтому
правка владельца между проверкой и сохранением исчезала молча.

- `project.write_config` пишет через временный файл рядом, `fsync` и `os.replace`; на
  Windows замена повторяется до 2 с (читатель на миг держит имя файла), а `read_config`
  и `engine/config.load` повторяют чтение 10 × 20 мс на `PermissionError` — окно замены не
  превращается в «конфиг не разбирается».
- `projects.json` пишется тем же помощником (`_atomic_write`), поведение прежнее.
- Панель: `GET /api/config` отдаёт `sha256` файла, предпросмотр — `base_sha256`; сохранение
  сверяет версию и отказывает `stale` с текстом «файл изменился после проверки», а
  «Сохранить» гаснет до новой проверки. Без `base_sha256` (CLI, старые клиенты) — прежнее
  поведение.
- `save_telegram` пишет конфиг под `state.lock` и перечитывает его после проверки канала:
  правка формы, сделанная во время проверки, больше не теряется.
- Тесты: `tests/test_config_atomic.py` (нет временного файла; сбой `fsync` не теряет старый
  файл; параллельный читатель всегда видит целый конфиг) и четыре сценария версии файла в
  `tests/test_ui_server.py`.

## 0.45.1 — 27.11.2026

**Инцидент больше не останавливает конвейер до утра.** Два сбоя движка за неделю
(планы 25 и 31 DoorSystem, план 6 — 20, 24 и 26 ноября) роняли тик стража, стоп-флаг
`kind: incident` оставался на плане, и конвейер стоял до появления владельца. Третий
случай — 27.11: реестр постановки S5 остановил план 36 на строке `F-1`, хотя номер
всего лишь записан с дефисом.

- `create_card`: `hermes kanban create` при занятой борде (`database is locked`) валился
  `TimeoutExpired` и превращался в инцидент. Теперь один повтор через 15 с и таймаут
  240 с; не ответил и повтор — карточка не заказана, тик идёт дальше без стоп-флага.
- Реестр находок: идентификатор `F-1` читается как `F1`. Разделитель после префикса —
  украшение записи (автор пишет по привычке от `Q-1`), канон один, и дедуп идёт по нему:
  `F-1` рядом с `F1` — повтор номера, а не вторая находка. `Q-N` не изменился.
- Паритет со смотрителем: `keeper_heal` читает ту же запись и пишет канон, иначе починка
  не нашла бы строку реестра.
- Тесты: `tests/engine/test_findings_id_canon.py` — дефис, слитная запись, дубль,
  `Q-N`, чтение смотрителем.

## 0.45.0 — 26.11.2026

**Пакет шага: объявленные файлы целиком, лимит — предохранитель (план 9, S5).** Исполнитель
получал контракт шага, а код правил по фрагментам, которых модель целиком не видела. Теперь
карточка шага и карточка ревью несут блок «ПАКЕТ ШАГА» и путь к файлу пакета
`<state_dir>/package-plan-<N>-<ШАГ>.md`: объявленные в пункте «Файл:» файлы целиком,
последние три коммита по ним, тесты по имени и явный список «что не вошло».

- Сборщик — в `next_step.py` под якорем `ANCHOR:дайджест` (`window_tokens`, `digest_budget`,
  `build_digest`): бюджет считается из окна профиля, а не из константы — ключ
  `checks.context_window_tokens` (нет ключа, ноль, дробное или мусор — 128 000 и честный
  источник в шапке пакета), объём ≤ 45 % окна × 1,35 символа на токен: 607 500 символов на
  окне 1 млн и 77 760 на 128k.
- Тихая обрезка запрещена: не влезло целиком — окрестности якорей `ANCHOR:` ±80 строк с
  пометкой «обрезано: строки a–b из N» (файл без якорей — начало файла и «якорей нет»), а в
  пакете появляется находка `F09` с числами «файлов фрагментами M из K». Решение «делить шаг»
  принимает владелец, не исполнитель.
- Пакет одинаков у исполнителя и ревьюера: файл собирается один раз при заказе карточки шага,
  карточка ревью и круг правок переиспользуют его и не пересобирают под выросшее дерево.
- Одна нормализация объявленных файлов (`next_step._digest_declared`) на пакет и на проверку
  F01 — два списка «объявленных» не разойдутся, как когда-то список движка и список копирования.
- Ручной запуск: `python .pipeline/next_step.py --package` пишет пакет и печатает одной строкой
  путь, числа «целиком/фрагментами», бюджет и объём. `--json` и человеческий вывод не изменились:
  панель и предпросмотр остаются только чтением.
- Находки в пакете: `F01` — посторонние файлы коммита шага (существующая проверка S4; пока
  коммита нет — строка «коммита шага нет, проверка в карточке ревью») и `F09` — перебор.
- Роль `pipeline-next-step` 1.2.0: раздел «## Пакет шага» — что означает «фрагментами», почему
  решение о делении принимает владелец.
- Тесты `tests/engine/test_digest.py`: бюджет на окнах 1 млн и 128k, файлы целиком/фрагментами,
  пометки обрезки и «якорей нет», предел бюджета, пустой список файлов, F01 (посторонний файл,
  чистый коммит, документация), идемпотентность, равенство пакетов исполнителя и ревьюера,
  время сборки, наличие сборщика в `next_step.py`.

## 0.44.2 — 26.11.2026

**Пуш паузы — одно сообщение на чат, а не на бота.** Адрес пуша считался парой
(токен, чат), а у каждого проекта в реестре свой бот: три проекта с включёнными
уведомлениями слали в один чат три одинаковых «⏸ Все проекты на паузе» (живой случай —
26.11.2026, 12:12:28: `doorsystem` и `gapaudit` записали один и тот же пуш). Теперь
адрес — пара (чат, префикс): текст собирается из общего `pause_text` и префикса проекта,
поэтому одинаковые сообщения схлопываются, а разные префиксы и разные чаты получают своё.
Токен берётся у первого готового проекта этого чата.

- `pause_channels` (ui_server): ключ дедупликации `(chat, prefix)` вместо `(token, chat)`.
- Тест `tests/test_ui_server.py::test_pause_push_goes_once_per_chat`: три проекта и три
  бота в одном чате дают один пуш; другой чат и другой префикс — свой пуш; неготовый
  канал и выключенный проект молчат.

**Мастер установки сверяет, что запускает cron-джоба стража.** Джоба узнавалась по имени:
проект, заведённый старой обёрткой, оставался на `plan_gate_tick.py` навсегда, хотя мастер
писал «джоба уже есть (тик-скрипт обновлён)». Старая обёртка не читает `.env` профиля,
поэтому тик молчал уведомлениями — все сообщения шли только из панели (doorsystem,
26.11.2026: в каждом запуске `[notify] нет токена/чата`).

- `cron_jobs(driver)` разбирает `cron list` на джобы: id, статус, имя, скрипт, рабочий каталог.
- `tick_job_state(job, project)` говорит, что не так: чужой скрипт или не тот рабочий каталог.
- `ensure_cron` устаревшую джобу перевешивает: `cron edit <id> --script pipeline_tick.py
  --no-agent --workdir <проект>`; при отказе — предупреждение и готовая команда руками.
- Тесты: разбор вывода `cron list`, перевешивание устаревшей джобы, молчание на верной.

## 0.44.1 — 26.11.2026

**Один стоп плана — одно сообщение в Telegram.** Панель строила событие `plan_stopped`
на каждую журнальную строку `stop`, а текст брала из стоп-флага (он один на план).
Ключ дедупликации нёс шаг журнальной строки, поэтому пять строк с разными шагами давали
пять разных ключей с одинаковым текстом: панель слала одно и то же сообщение по разу
в `NOTIFY_GAP` секунд. Живые случаи: doorsystem, план 34 (24 и 26.11.2026) — до пяти
одинаковых «инцидент плана 34: карточка шага … в статусе blocked»; gapaudit, план 1 —
три «стоп плана 1: остановка владельца».

- `_notify_event` принимает `dedupe` — метку вместо шага в ключе для событий, которые
  к шагу не относятся.
- `_stop_dedupe` даёт метку эпохи стопа из стоп-флага (`at`), без неё — из времени файла:
  один стоп — один ключ, новый стоп после снятия — новый ключ и новое сообщение.
- `_notify_candidates` берёт стоп-флаг авторитетом: нет флага (стоп сняли) — события нет,
  дата — самая свежая строка `stop` плана, иначе время файла флага.
- Тест `tests/test_ui_server.py::test_plan_stop_notifies_once_per_stop_flag`: три строки
  `stop` с разными шагами дают одно событие, повторные кадры молчат, снятый стоп молчит,
  новый стоп с новой меткой доставляется снова.

## 0.44.0 — 26.11.2026

**Находка ревью шага получает код из закрытого словаря, адрес и ожидание; гейт говорит
тем же словарём.** Словарь F01–F09 объявлен одним местом — `registry.py`
(`#ANCHOR:коды_находок`) — и оттуда его берут страж, ревьюер и шаблон постановки. Статус
строки реестра шага теперь выводится из класса И кода: `открыто` получает только
блокирующая находка с кодом словаря, блокирующая без кода остаётся в реестре с классом и
текстом, но шаг не держит. Код вне словаря (`F10`, `F00`) кодом не считается и называется
линтером отчёта. Формат файла реестра не менялся: код живёт ведущим в тексте колонки
«Находка», поэтому реестры шага читаются прежним парсером, а реестры плана 7 — без миграции.

- `registry.FINDING_CODES`, `FINDING_CODE_TITLES`, `FINDING_CODE_RE`, `finding_code`,
  `finding_text`, `finding_code_title` — словарь и разбор ведущего кода; второго списка
  кодов в движке нет (`gate.FINDING_CODE_RE` — ссылка на шаблон словаря).
- `gate.step_finding_rows` — статус строки из класса и ведущего кода
  (`STEP_FINDING_STATUS_UNCODED`); `gate._step_registry_line` печатает код и название:
  `- F1 (блокирующая): F04 «нарушение инварианта движка» — текст без ведущего кода → действие`.
- `gate.report_finding_codes` фильтрует найденное словарём (код вне словаря шаг не держит);
  `gate.report_unknown_codes`/`report_unknown_codes_at` — линтер отчёта.
- Машинные проверки кодов: `gate.commit_files`, `gate.step_file_offenders` (F01 по списку
  файлов коммита; белый список — объявленные файлы шага, `docs/`, `tests/`, `CHANGELOG.md`,
  `step_pipeline/plugin.yaml`), `gate.finding_code_checks` (F01, F02, F03; красный прогон
  подтягивает команду, код возврата и хвост вывода) и блок
  `МАШИННЫЕ ПРОВЕРКИ КОДОВ (гейт)` в карточках правок и ревью; режим `gate.mode` = `off`
  в `pipeline.json` заменяет блок одной строкой «отключены». Решение шага проверки не
  меняют: блокирующую силу F01 даёт S5 плана 9.
- Скилл `pipeline-reviewer` (1.7.0) — раздел «Коды находок шага»; `templates/task-prompt.md`
  §9 учит форме пункта находки; `docs/PLAN-FORMAT.md` П30 дополнен статусом из класса и кода.
- Тесты: `tests/engine/test_finding_codes.py` — девять случаев (словарь закрыт и с якорем,
  код в карточке правок, тексты без кода не блокируют, код вне словаря отвергнут, F01 по
  файлам коммита, F03 с хвостом вывода, реестр шага читается парсером плана 7, файл плана 7
  без кодов читается как раньше, пустой реестр не падает).

## 0.43.0 — 26.11.2026

**Закрытие шага держится на прогоне и коммите; вердикт ревью — второе условие.** Шаг с
пунктом «Прогон» закрывается решением `close_policy_decision`: основание — зелёные прогоны
и существующий коммит, а допуск по риску требуется для `normal` и `high` (`APPROVE` или
принятие с замечаниями). У риска `low` отчёта ревью может не быть вовсе — вторые руки там
машинный прогон гейта, а не ревьюер (п.7 конституции в редакции 8a7c036). Находка с кодом
(`F01`…`F09` в тексте пункта раздела находок) держит шаг при любом риске и открывает круг
правок до лимита, после которого — инцидентный стоп с числами.

- `gate.close_policy_decision` (якорь `ANCHOR:закрытие`) — одно место решения о закрытии:
  битый или непустой реестр шага отдаёт решение прежним ветвям, шаг без «Прогона» идёт
  прежним путём слово в слово (legacy-планы не меняются), отсутствие доказательства даёт
  действие `step_runs`, красные прогоны и бюджет — прежние решения `runs_gate_decision`,
  затем предполётная проверка постановки N+1, находки с кодом и допуск по риску.
- `run_gate`: фаза прогонов закрытия — прогоны исполняются в том же тике, решение
  пересчитывается; повторное `step_runs` на том же sha становится стопом, а не вторым
  запуском. Сбой чтения/записи доказательства — тот же инцидентный стоп, что и у S2.
- `run_gate`/`close_step`: коммит закрытия берётся из отчёта ревью, а при закрытии по
  прогонам — из доказательства (sha, на котором прогоны исполнялись); отчёт ревью входит в
  коммит только если он есть (иначе `git add` падал бы 128 и вешал `pending_commit`).
  Строка журнала закрытия по прогонам — счётчик прогона и «вердикта нет — риск low»;
  строки APPROVE и «принято с замечаниями» не изменились.
- `gate.report_finding_codes`/`report_finding_codes_at` — коды находок отчёта тем же
  разбором области, что и классы; закрытый словарь кодов и проверку кода вне словаря
  оставляет за собой шаг S4, здесь коды только блокируют. Метка распознаётся в любом
  регистре (`f06` = `F06`): строчный код держит шаг так же, как верхний.
- Находка с кодом проверяется и в прежних ветвях вердикта: `APPROVE` и «принятие с
  замечаниями» больше не закрывают шаг, если в отчёте есть код.
- `tick`: действие в записи истории — применённое, а не выбранное до `run_gate` (иначе
  запись говорила «step_runs: журнал: добавлена строка» при фактическом `close_step`).
- Golden-вердикты: три новых случая — `11-close-low-no-verdict` (низкий риск закрывается
  без вердикта), `12-normal-no-verdict` (normal без APPROVE стоит), `13-code-finding-blocks-low`
  (находка с кодом держит low и открывает круг правок); прежние десять эталонов не
  перезаписаны. `golden_kit` маскирует длительность прогона в счётчике (`<сек>`): секунды —
  время стенда, а не решение стража.
- Тесты: `tests/engine/test_close_policy.py` — девять случаев (закрытие low, стоп normal,
  legacy без «Прогона», красный прогон, отсутствие доказательства, открытый реестр,
  AMBIGUOUS у low, находка с кодом, постановка N+1).
- Документы: инвариант 3 в `docs/CONTEXT.md` переписан, в `docs/PLAN-FORMAT.md` §9 добавлено
  отличие линтера от движка по закрытию прогоном.

## 0.42.5 — 25.11.2026

**Плашка «Пауза запрошена, но остановлены не все планы: нет данных» убрана.** Она врала
дважды. В реестре лежал остаток паузы (`pause` с `requested_at: 0`, пустыми `projects`,
только отметки доставки от 23.11), а `read_pause` считал паузой сам факт ключа. И второе:
снимок читал состояние жеста из состояния вкладки, а жест один на реестр — у соседних
проектов это состояние пусто всегда, поэтому даже при живом расчёте вкладка показывала
`unstopped: []` и подставляла «нет данных».

- `panel_pause.mark` больше не создаёт маркер из ничего: проверка `if not marker` не
  срабатывала никогда (`read_pause` возвращает словарь с полями), и отметка доставки,
  пришедшая после «Запустить всё», оставляла в реестре фальшивый жест. Теперь без
  `active` писать некуда — отметка просто не ставится.
- `project.read_pause`: пауза — это время запроса или остановленные планы, а не ключ в
  файле. Остаток без них читается как «паузы нет», отметки времени при этом не теряются.
- `ui_server._pause_view` берёт жест с состояния сервера (`server.state.pause`), а не с
  выбранного проекта: `hermes pipeline ui --project <чужой>` показывал «нет данных» на
  живой паузе. Признак `pending: True` теперь означает ровно ожидание расчёта.
- Экран (`index.html`): при `pending` плашка говорит «Пауза: состояние ещё считается —
  сторож обходит проекты», а при пустом `unstopped` — «останавливать нечего: открытых
  планов нет». «нет данных» из подписей убрано.
- Тесты: `test_panel_pause.py::test_marker_without_gesture_is_not_pause`,
  `::test_mark_does_not_invent_marker`, `::test_pause_state_is_registry_wide_across_tabs`,
  `::test_banner_waits_for_pause_state_instead_of_no_data`.

## 0.42.4 — 25.11.2026

**Прогон с цепочкой `&&` и `*.cmd`-обёрткой запускается.** Строка «- Прогон: `npm --prefix
web ci && npm --prefix web run build`» плана 4 проекта self-analyzer не запускалась вовсе:
красный прогон за 0.4 с, `FileNotFoundError [WinError 2]`. Причин две, и обе в движке.

- `runs_argv` разворачивает первый токен через `shutil.which` (`PATH` и `PATHEXT`):
  `CreateProcess` дописывает к имени только `.exe`, поэтому `npm`/`npx`/`yarn` на Windows
  (`*.cmd`) не находились, хотя человек ту же строку в `cmd` исполняет. Оболочки это не
  поднимает — D1 в силе.
- `runs_segments`: `a && b` — две команды, вторая идёт только после успеха первой; код
  строки — код последней исполненной, таймаут считается на всю цепочку. Режется по СЛОВАМ
  (`shlex.split`), поэтому `&&` внутри кавычек остаётся аргументом.
- Тесты: `test_runs_exec.py::test_segments_split_on_and_only`,
  `::test_and_chain_runs_both_commands`, `::test_and_chain_stops_after_red`,
  `::test_first_token_resolves_through_path`, `::test_missing_command_is_red_without_code`.

## 0.42.3 — 25.11.2026

**Панель читает реестр установки, а не пустой профильный.** Панель, запущенная из профиля
(например, `hermes pipeline ui --project …` в сессии профиля `pipeline`), брала
`HERMES_HOME/projects.json` — а там `{"projects": []}`. В итоге в таблице проектов оставался
один конвейер: тот, ради которого панель подняли. Корневой реестр при этом знал четыре.

- `project.install_home()` схлопывает профильный путь до корня установки — то же правило,
  что у сторожа (`watchdog._root_home`).
- `project.projects_file()` сначала берёт `<корень>/projects.json`, и только если его нет —
  профильный. `PIPELINE_PROJECTS_FILE` по-прежнему сильнее обоих.
- Поток событий ждёт свежий снимок (`ttl=None`), а не отдаёт прошлый: кадр «изменение»
  обязан нести изменённые данные. Иначе изменение терялось — поток помечал отпечаток
  обработанным, а в кадр попадал кэш (регресс 0.42.2, `test_tick_pushes_event_with_new_card`).
  Запросы страницы (`GET`/`POST`) по-прежнему получают прошлый снимок сразу, чтобы одна
  заклинившая сборка не подвешивала панель.
- Тесты: `test_project_env.py::test_projects_file_prefers_install_root_over_profile`,
  `::test_projects_file_falls_back_to_profile_without_root_registry`,
  `test_ui_server.py::test_tick_pushes_event_with_new_card`.

## 0.42.2 — 25.11.2026

**Панель отвечает: сборка снимка идёт в одиночку, а внешняя команда больше не висит на чужих
пайпах.** Симптом: страница открывается, полоса
обновления висит, `/api/projects` отвечает 80 с, `/api/snapshot` не укладывается в пять минут,
в браузере «панель не работает». Причина не в сети и не в порту: сборка снимка стоит три запуска
движка (17.6 с `gate.py --plans` + 2.2 с `--status` + 1.5 с `next_step.py` на 17 планах), а
кэш жил 2.5 с — меньше, чем интервал опроса страницы (30 с) и переподключения потока событий
(25 с). Каждый вопрос строил снимок заново, запросы вставали в очередь на замке сборки.

- Снимок берёт строки планов из того же кэша, что и сводка реестра (`panel_pause.plans`), а не
  поднимает `gate.py --plans` своим путём: одна сборка на страницу вместо двух. Предпросмотр
  идёт прежним путём — движок плагина и свои переменные окружения.
- У `snapshot()` появился `max_age`: сколько живёт запись с тем же отпечатком источников.
  Панель передаёт `SNAPSHOT_MAX_AGE = 60` (её опрос — 30 с), агент и тесты остаются на 2.5 с.
  Изменение файлов по-прежнему видно сразу — кэш снимается отпечатком, а не только сроком.
- Сборка снимка больше не держит общий замок: одна сборка на ключ (`_INFLIGHT`), остальные
  запросы панели получают прошлый снимок сразу. Живой случай 24.11.2026: `gate.py --plans`
  соседнего проекта провисел двадцать минут, сборка держала замок, и `/api/snapshot`
  перестал отвечать вовсе — при этом `/api/health` отвечал за 0.01 с. Агент (без `max_age`)
  по-прежнему ждёт свежий ответ; `clear_cache` поднимает номер поколения, чтобы сборка,
  начатая до сброса, не легла в кэш.
- «Антидребезг» только у потока событий: `EVENTS_MIN_BUILD = 3` с. Цикл сверяет отпечаток
  раз в 0.5 с, а сборка дольше — на работающем конвейере поток превращался в непрерывную
  очередь сборок. Изменение не теряется: отпечаток не «съедается», кадр уходит на следующем
  витке после паузы. Запросы страницы (`/api/snapshot`, действия) по-прежнему видят правку
  на первом же запросе — контракт «инвалидация отпечатком, а не по TTL» не тронут.
- Дедупликация сборки строк планов (`panel_pause.plans`, `_INFLIGHT`): сторож паузы
  (сверка раз в 10 с) и вкладки панели просили строки одновременно и поднимали каждая свой
  `gate.py --plans`. Кто пришёл вторым — получает прошлые строки, если они есть, иначе ждёт
  чужую сборку.
- Таймаут внешней команды больше не ждёт чужие пайпы: `project.run` и `gate._run` убивают
  процесс и ждут его вывод не дольше `KILL_WAIT_SECONDS = 5` с. На Windows
  `subprocess.run(timeout=…)` после убийства ждёт читающие потоки бесконечно, если дескриптор
  остался у потомка (`gate.py` сам поднимает `next_step.py` и `hermes`) — один такой вызов
  держал поток панели двадцать минут. Регресс:
  `test_ui_control.py::test_run_timeout_does_not_wait_for_grandchildren`.
- Замеры на живом репозитории (17 планов): повторный `/api/snapshot` — 0.2–0.7 с вместо 21.4 с,
  `/api/projects` — 0.13 с вместо 17.9 с. Пересборка на реальное изменение файлов — 10–18 с
  (это работа движка) и больше не подвешивает панель: `/api/health` — 0.01 с в любом случае,
  остальные запросы отвечают прошлым снимком. Холодная сборка осталась дорогой — её снимает
  отдельный шаг по `gate.py --plans` (15 вызовов `build_ctx`).
- Тесты: `test_snapshot_shares_plans_cache_with_projects`,
  `test_panel_snapshot_lives_by_fingerprint_not_by_ttl`,
  `test_snapshot_serves_stale_while_another_build_is_in_flight`,
  `test_plans_build_is_single_flight_per_project`,
  `test_events_stream_rebuilds_at_most_once_per_window`.

## 0.42.1 — 23.11.2026

**Отчёт сторожа больше не уходит в профиль.** В кроне `HERMES_HOME` привязан к профилю
(`<корень>/profiles/<имя>`), и 0.42.0 писала `pipeline_status.md` туда — сторож снова
оказывался привязан к тому профилю, чей крон его запустил. Теперь профильный путь схлопывается
до корня установки, а реестр `projects.json` читается из корня (профильный — только если в
корне его нет). Проверка: `tests/test_watchdog_select.py::test_root_home_collapses_profile`.

## 0.42.0 — 23.11.2026

**Сторож конвейеров переехал в плагин: `hermes pipeline watchdog` — один проход по всем
конвейерам реестра, без скрипта в профиле.**

Раньше сторож жил файлом в `profiles/doorsystem/scripts/`: он умирал вместе с профилем, его
нельзя было запустить руками, а список проектов был вписан в код. Правило владельца 23.11.2026:
скрипт должен жить в плагине.

- `step_pipeline/watchdog.py` — модуль сторожа: тик каждого проекта реестра, снятие зависшего
  замка тика, переустановка движка при расхождении, починки (бюджет прогонов меньше
  объявленного таймаута, лимит живого прогона перед убийством, шапка реестра находок не по
  шаблону) и предупреждение «открытых планов нет — конвейер простаивает».
- Список конвейеров — из `projects.json` (тот же реестр, что у панели и ролей). Проект
  выводится из-под сторожа флагом в его `pipeline.json`: `"watchdog": {"enabled": false}` —
  так остаётся погашенным конвейер, который владелец остановил сам.
- Отчёт и лог больше не принадлежат профилю: `<HOME>/logs/pipeline_status.md` и
  `<HOME>/logs/pipeline_watchdog.log`.
- CLI: `hermes pipeline watchdog [--json]`; крон запускает сам файл плагина (`--script` на
  `step_pipeline/watchdog.py`), профиль-скрипт больше не нужен.
- Проверка: `tests/test_watchdog_select.py` — список из реестра, пропуск погашенного проекта,
  запасной список без реестра, пути отчёта вне профиля.

## 0.41.0 — 23.11.2026

**Обновление движка больше не сбрасывает паузы работы: своё `quiet_hours` проекта остаётся
как есть, а проект без окон получает текущие значения владельца из реестра.**

Замер: в шаблоне плагина пауз нет (`enabled: false`, окон ноль). Любое обновление, которое
пересобирает `pipeline.json` из шаблона, молча возвращало проект к «работать круглосуточно» —
и наоборот, проект с окнами после смены шаблона терял их. Правило владельца 23.11.2026:
паузы не сбрасываются к умолчаниям, а выставляются в текущие значения.

- `project.registry_pause()` — общие паузы из `projects.json` → `pause: {enabled, windows}`;
  окна проверяются по `HH:MM`, мусор и пустые границы отбрасываются, окон не больше двух.
- `setup_flow.build_config()` — своё `quiet_hours` проекта не переписывается никогда;
  проект без окон наследует значения реестра, шаблон остаётся последним средством.
  `enabled: false` с непустыми окнами — осознанное «паузы выключены», его не трогаем.
- `upgrade` печатает исход: «паузы работы сохранены как есть: включены (04:00–07:00, …)»
  либо «выставлены по текущим значениям владельца: …» — видно глазами, а не предполагается.
- Проверка: `tests/test_pause_inherit.py` (5 тестов) — своё значение переживает пересборку,
  наследование из реестра, шаблон без реестра, мусор в окнах, `upgrade` на проекте без окон.

## 0.40.0 — 22.11.2026

**Один профиль — один проект: умолчание роли считается от имени проекта, а чужой профиль
`setup` не принимает. Панель и `doctor` называют дележ вслух.**

До выпуска умолчаниями были общие слова (`prompter`, `reviewer`, `scout`). Замер 22.11.2026:
конвейер DoorSystem и конвейер плагина делили профиль `prompter`, а замок
`kanban.max_in_progress_per_profile: 1` держится на профиль — постановка второго проекта
стояла в очереди 60–110 минут на каждой карточке. Смешивания скиллов при этом не было никогда
(роли приходят из `<проект>/.hermes/skills`, карточка несёт рабочее дерево), поэтому правило
введено не ради чистоты, а ради очереди: делится только то, что меняют осознанно.

**Адресный тик слушается ведения: план вне `driven_plans` получает отказ с готовой командой
включения, а не молчаливую работу; панель гасит у такого плана кнопку «Тик».**

До выпуска ведение сверял только тик по расписанию. Ветка `--run --plan N` (её зовут панель
и бот) `driven_plans` не проверяла: 15.11.2026 так отработал план, которого в списке нет, и
завёл карточку; фолбэк без адреса при `default_plan: null` брал наименьший номер среди всех
планов, а не первый ведомый. Теперь правило одно на движок и на панель, и оно называет
владельцу команду, которая включает план.

### Изменено

- `setup_flow.role_profile_default(проект, роль)` — умолчание `<проект>-<роль>`
  (`DoorSystem` → `doorsystem-prompter`), а не общее слово. Используется в
  `setup_defaults`, в CLI-ветке `setup` и в шагах мастера панели.
- `setup_flow.role_profile_conflicts(проект, profiles)` — ищет профиль роли у других проектов
  (реестр `PIPELINE_PROJECTS_FILE`, запасной источник — соседние каталоги с `pipeline.json`)
  и возвращает `(роль, профиль, чужой проект)`.
- `setup` с явно указанным чужим профилем роли завершается кодом 2 с рецептом: имя своего
  профиля и флаг `--<роль>`; шаг мастера возвращает `ok: false` с той же причиной. Проверка
  идёт до записи `pipeline.json` — следов не остаётся.
- `doctor`: дележ профиля роли — предупреждение с именем соседа и именем своего профиля;
  при своих профилях строка «профили ролей: у проекта свои (…)».
- `engine/gate.py`: адресный тик плана вне `driven_plans` (или `PIPELINE_PLANS`) отказывает
  кодом 2 текстом `not_driven_refusal` — причина «не в driven_plans — конвейер его не ведёт»
  и команда включения; при `--json` — объект с `ok: false`, `error` и `driven: false`.
  Состояние плана не меняется, стоп-флаг не ставится, уведомление не уходит.
- `engine/gate.py`: `driven_command` — одна форма команды включения на двух потребителей
  (текст отказа и подсказка строки плана), чтобы копии не разошлись молча.
- `engine/registry.py`: `driven_default_id` — фолбэк безадресного тика и инцидентного стопа
  идёт в первый **ведомый** план, а не в первый по номеру; пустое ведение даёт
  `PlanNotFound` вместо работы по чужому плану.
- Панель: `snapshot.tick_refusal` и `ui_server.act_tick` спрашивают то же ведение и
  отказывают до запуска движка (400 с причиной и командой), кнопка «Тик» у плана вне
  ведения погашена; жесты `--status`, `--stop`, `--resume`, `--hold` работают как раньше.
- Документация: правило записано там, где его читают, — `README.md` (ключ `driven_plans`,
  граница «тик, а не управление», погашенная кнопка), `docs/ARCHITECTURE.md` (§6, строка
  ключа в §7, инвариант 16) и `docs/CONTEXT.md` (§8 — грабля с прецедентом, §9 — состояние
  очереди).
- В выпуск входят шаги 14-S1, 14-S2 и 14-S3.

### Исправлено

- Тест-сторож реестров плана падал в чистом клоне: он читал gitignored-файлы
  `docs/reviews/plan-*-findings.md` и без них утверждал «реестры не найдены». Теперь
  отсутствие файлов — неприменимость проверки (`pytest.skip` с причиной), а не провал;
  там, где файлы есть, тест по-прежнему их читает. `main` был красным с `0.37.4`
  (12 прогонов подряд).
- Просроченный вопрос без рекомендации больше не молчит: автовыбор по таймауту срабатывает
  только по букве варианта, поэтому такой вопрос теперь поднимает тревогу (`attention`) и
  пишет строку в stderr не чаще раза в 6 часов. За владельца ничего не выбирается — вопрос
  ждёт ответа.

### Тесты

`tests/test_role_profiles.py` (5): умолчание от имени проекта, дележ найден, после разведения
пусто, проект не конфликтует сам с собой.

## 0.38.0 — 21.11.2026

**Смотритель сессий: раз в час конвейер сам смотрит, не встал ли проект, чинит только
безопасные поломки из белого списка и приносит находку вместо правки.**

До этого выпуска простой видел только человек: страж останавливался, карточка висела в
работе, панель лежала — и всё это обнаруживалось, когда владелец сам заглядывал на борду.
Смотритель закрывает этот разрыв, оставляя право менять код человеку: правку движка он не
делает никогда, а кодовый дефект становится находкой с адресом и доказательством.

- `engine/keeper_scan.py`: детерминированный скан девяти видов симптомов из девяти
  источников (`cron`, `board`, `stop_flags`, `tick_lock`, `panel`, `git`, `engine`,
  `version`, `skills`); у каждого вида важность и признак «лечится ли»; скан только читает.
- `engine/keeper_heal.py`: белый список пяти видов и три действия (`tick_lock_dead` →
  `lock_clear`, `panel_down` → `panel_restart`, `engine_drift`/`version_skew`/`skills_drift`
  → `engine_upgrade`, одна команда на прогон). Предохранители: dry-run по умолчанию
  (разрешение — маркер владельца `state/keeper.on`), выключатель `state/keeper.off`, живой
  тик блокирует починку, не больше 3 действий в час, кулдаун 120 минут на тот же симптом,
  свой замок против двух обходов разом.
- Часовая cron-джоба «План: смотритель (конвейер)» (`5 * * * *`, `--no-agent`, доставка
  `local`) заводится мастером установки; карточка обхода идёт на `profiles.keeper`
  (умолчание — драйвер) со скиллом `pipeline-keeper`, потолок времени — `runtimes.keeper`;
  журнал `state/keeper.jsonl`, при `severity=high` — одно сообщение владельцу в Telegram,
  в тихие часы оно ждёт.
- Кодовый дефект — находка, а не правка: симптом `kind=code` даёт строку реестра
  `state/keeper-findings.md` с адресом `путь:строка` и доказательством, повторный тот же
  дефект второй находки не создаёт (дедуп по `symptom_id`).
- Документация: раздел «Смотритель» в `README.md` (что делает, чего не делает, как
  включить и выключить) и схема обхода в `docs/ARCHITECTURE.md`; подраздел «Профиль
  смотрителя» больше не утверждает, что cron-обхода в движке нет.
- В выпуск входят шаги 10-S3, 10-S4, 10-S5, 10-S6.

## 0.37.4 — 21.11.2026

**Рекомендация вопроса читается в любом регистре: «Рекомендация A» с большой буквы не теряется,
автовыбор по таймауту снова срабатывает.**

Дефект живой. `parse_question_line` ищет маркер `рекомендаци\w*` с `re.IGNORECASE`, а
`QUESTION_RECOMMEND_RE` был написан строчными без флага: маркер находился, хвост строки
отрезался, а буквы из хвоста страж не читал. Итог: `recommend` пустой, `sweep_questions` не
находит рекомендации, `ANSWER_TIMEOUT_DEFAULT` не срабатывает, вопрос стоит до ручного ответа.
В файле вопросов живого проекта так вышло с Q-1: автор рекомендацию написал, колонка
«Рекомендация» пуста, шаг ждал человека.

- `gate.QUESTION_RECOMMEND_RE`: флаг `re.I`, как у соседнего `QUESTION_NO_RECOMMEND_RE`. Форма
  `— Рекомендация: B.` даёт `B`, `— рекомендации нет` по-прежнему даёт пустую рекомендацию.
- Тест `tests/engine/test_question_recommend_case.py`: пять форм хвоста вопроса
  (`— рекомендация A`, `— Рекомендация A`, `— Рекомендация: B.`, `. Рекомендация A.`,
  `— рекомендации нет`) → `A`, `A`, `B`, `A`, ``.
- В выпуск входит шаг 10-S2B, доехавший без смены версии: порог подробности в вердикте
  (стиль и формат-стража вердикт не держат) и замер вместо вопроса с командой в кавычках.

## 0.37.3 — 20.11.2026

**Автовыбор рекомендации по таймауту работает и для простаивающего плана: просроченный
вопрос шага больше не держит конвейер до ответа владельца.**

Дефект живой: `sweep_questions` вызывался только внутри `run_gate`, а `tick()` простаивающий
план до него не доводит (`idle` → `continue`). Вопрос делает решение `idle` — значит
просроченный вопрос не снимался ни одним тиком: автовыбор срабатывал только «прицепом»,
когда в том же тике было другое живое действие. 20.11.2026 так встали два плана сразу
(шаги S9 и S10) при истёкших дедлайнах 21:10 и 21:20.

- `tick()`: `sweep_questions` вызывается для каждого ведомого плана до `decide`. Закрытый
  по таймауту вопрос — действие тика (`question_auto`, запись в состояние и историю), тик
  на этом заканчивается, карточка шага заказывается следующим тиком — та же семантика
  «один тик — одно действие», что в `run_gate`.
- Тест `tests/engine/test_question_auto_idle.py`: постановка с вопросом → ожидание →
  истёкший дедлайн → `gate.tick` принимает рекомендацию «авто», карточки шага в этом тике
  нет, следующим тиком — есть.

## 0.37.2 — 19.11.2026

**Статус находки постановки выводится из класса, а не ставится подписью ревьюера; в §4
постановки — поведение и приёмка вместо хореографии кода.**

Причина не гипотетическая: постановка 9-S2 отдала все три круга правок из трёх, и обе
открытые находки (F19, F20) — настоящие расхождения текста с кодом: постановка описывала,
в какую ветвь `_decide_base` вставлять проверку прогонов, и каждый раз описывала неполно.
Рядом в том же реестре лежали находки класса «стиль», шаг не державшие, — значит вес находки
решался подписью, а не существом.

- `gate.PROMPT_FINDING_STATUS`: `замысел`, `двусмысленность` и `гейт-исполнение` (неисполнимый
  гейт — тот же дефект) держат старт шага; `формат-стража` и `стиль` — нет. `закрыто` остаётся
  за ревьюером: это факт правки, а не степень важности. В карточку реестр печатается с
  выведенным статусом — посчитанное и показанное не расходятся.
- Карточка ревью постановки несёт рубрику: `двусмысленность` обязана назвать два чтения и
  наблюдаемую разницу, иначе это `стиль`; находка «не сказано, в какой ветви вставлять код» —
  тоже `стиль`: постановка задаёт поведение и приёмку, место вставки выбирает исполнитель,
  если гейты зелены.
- Роль `pipeline-prompter`: новый раздел «§4: поведение и приёмка, а не хореография кода» —
  результат и проверка в каждом пункте, адрес-символ вместо «в этой ветви», ориентиры по коду
  помечаются необязательными.
- Роль `pipeline-reviewer`: класс выбирается по разнице между чтениями, а не по весу;
  колонка «Статус» заполняется по классу.
- Тест `test_status_derived_from_class`: подпись «открыто» у стиля шаг не держит,
  «не блокирует» у двусмысленности — держит, `закрыто` не переписывается.

## 0.37.1 — 19.11.2026

**Два дефекта, каждый из которых останавливал шаг при живом APPROVE: реестр находок с
экранированным `\|` читается, а разбор номера плана больше не принимает «²».**

Первый — живой случай 9-S1 этого репозитория: ревью APPROVE, коммит есть, а шаг не
закрывался — «реестр находок шага S1 не читается: ячеек 6, нужно 5». Ревьюер экранировал `|`
внутри команды в ячейке (`ls docs/reports \| grep 9-S1`), как учит markdown, а разбор
таблицы резал строку по любому `|` и считал реестр битым.

Второй — класс находки 6-S1, вынесенный владельцем в отдельную карточку: `str.isdigit()`
истинно для символов категории No («²»), а `int()` их не принимает. «²» проходил как номер
плана в `driven_plans`, а панель на `plan --accept` отвечала HTTP 500 вместо «план не найден».

### Исправлено

- `gate._finding_cells` делит строку по неэкранированному `|`, а `\|` отдаёт литералом;
  внешние `|` снимаются, только если они не экранированы. Тест
  `test_escaped_pipe_in_cell_is_text_not_separator` (реестр шага с командой в ячейке).
- `isdigit()` → `isdecimal()` в разборе номера плана: `cli`, `engine/plan_lint`,
  `engine/registry`, `plans_api`, `plan_accept`, `snapshot`, `stats`, `ui_server`.
  `isdecimal()` истинен ровно для цифр категории Nd — тех, что принимает `int()`.

### Изменено

- Репозиторий: имена проектов-потребителей заменены псевдонимами (`DemoApp`, `second-demo`,
  `demoapp`) в документах, комментариях и тестах — правило «имён потребителей в общем
  репозитории нет» (AGENTS.md).
- Конституция п.8: ролей не больше девяти; девятая — `keeper` (смотритель), её вход,
  артефакт, запрет и снятая с `pipeline-orchestrator` работа названы в тексте пункта.
- План 14 «Тик по адресу» утверждён вторым шагом очереди и поставлен вне её (стоп-флаг до
  закрытия 9, 10 и 15); в его шаги дописан пункт «Прогон» — правило 9-S1.

## 0.37.0 — 19.11.2026

**Рост плана после правки по ревью больше не останавливает конвейер: правило понижено до
замера, а допуск считается по находкам, ради которых правку заказывали. Решение владельца:
«ревью и проводится для утверждения либо внесения изменений, а изменения предполагают
изменение размера».** Живой случай — план 2 проекта second-demo встал на росте 13 %
(1351 символ: было 10371, стало 11722) при допуске 0.

Причина была в счёте: бюджет допуска = `chars_per_finding × закрытых находок`, а на первом
круге статусы в реестре ещё `открыто` — их меняет сама правка. Допуск выходил нулевым, и
стоп срабатывал ровно там, ради чего ревью и существует.

- `max_plan_growth.enforce` переведён в `false` по умолчанию (`config.DEFAULTS`,
  `gate._plan_growth_limits`). Замер при этом не пропал: превышение даёт решение
  `note_growth` — цифры пишутся в состояние плана (`plan_growth_report`) и в журнал тика,
  шаги идут дальше; ранняя метка версии не даёт повторять замер каждый тик.
- Допуск считается по `max(закрыто, заказано)`: третье число `_closed_findings` берётся из
  снимка версии до правки (`open_ids`), поэтому находки, ещё не отмеченные закрытыми,
  дают бюджет. План без реестра считается как раньше — по числу находок карточки.
- `enforce: true` остаётся рабочим: owner-стоп с теми же цифрами и комментарием в карточку.
- Тесты: `test_growth_enforce_off_measures_not_stops` (замер вместо стопа и умолчание
  конфига), `test_growth_allowance_counts_findings_ordered_by_fix` (тот же рост при
  «закрыто 0, заказано 4»), `test_growth_without_any_findings_still_stops` (роста без
  основания нет), переведены на замер два теста кругов ревью. ARCHITECTURE.md — формулы и
  умолчание ключа.

## 0.36.0 — 18.11.2026

**Утверждение плана ставит его в ведение само: `--accept` и кнопка «Утвердить» пишут номер в
`driven_plans`. Решение владельца 18.11.2026: «после утверждения план должен автоматически
попадать в driven_plans» — до него утверждение переносило файл и писало запись sha256, а
ведение оставалось отдельным жестом, и владелец правил список руками. Вместе с этим
выпуском уходят две правки панели, найденные в тот же день (F1 и F2 плана 15).**

### Добавлено

- `plan_accept.drive_plan` — добавление номера в `driven_plans` после успешного утверждения.
  Границы: `*` и отсутствующий ключ не переписываются (движок читает их как «все планы
  ведомы»), повтор не плодит дублей, список хранится в числовом порядке. Ключ остаётся
  ключом владельца: его пишет жест владельца (панель или `--accept`), а не страж.
- Ответ утверждения получил поле `driven` (`added` / `already` / `all` / `no-config`) и
  строку в `message`; панель говорит «утверждён и добавлен в driven_plans».

### Исправлено

- Фильтр вкладки «Планы»: строки скрываются атрибутом `hidden`, но авторское правило
  `.plan-card { display: grid }` сильнее встроенного `[hidden] { display: none }` — элемент
  оставался видимым, и выбор проекта или состояния не давал никакой реакции. Добавлено
  правило скрытия для трёх видов строк (карточка плана, строка плана, карточка черновика).
- «Обзор»: закрытые планы видны дважды — в свёрнутом блоке «Исполненные планы» и в общем
  списке строк планов. Общий список теперь отбрасывает состояние «закрыт»; свёрнутый блок
  остаётся единственным местом для исполненных.

### Тесты

- `tests/test_plan_accept_driven.py` — шесть случаев ведения: добавление по возрастанию,
  `*`, отсутствующий ключ, повтор, отказ по форме, список строкой.
- `tests/test_ui_plans_filter.py` — правило скрытия для трёх классов строк, фильтр ставит
  именно атрибут, и причина (авторский `display: grid` у карточки) зафиксирована тестом.
- `tests/test_ui_overview_plans.py` — общий список отбрасывает закрытые, свёрнутый блок
  питается прежним источником и второго запроса не появляется.

## 0.35.1 — 18.11.2026

**Раскатка движка на Windows больше не помечает проект `failed` вместо `skipped`: путь к
`hermes` разрешается по PATH с учётом `PATHEXT`. Основание — красная нога windows-latest на
тегах `v0.34.0` и `v0.35.0`: один и тот же тест падал (assert `'failed' == 'skipped'`),
ubuntu-ноги при этом были зелёными.**

### Исправлено

- `project.hermes_bin` отдаёт путь, найденный `shutil.which`, а не голое имя «hermes»
  (если `HERMES_BIN` не задан). `subprocess.run` на Windows передаёт имя в `CreateProcess`,
  а тот дописывает только `.exe` и `PATHEXT` не читает: установка или заглушка `hermes.cmd`
  из PATH не находилась вовсе, вызов падал `FileNotFoundError`, и `rollout.run_engine`
  писал проекту `status: failed` с пустой причиной вместо `skipped` — раскатка снаружи
  выглядела как поломка. На linux шим лежит файлом без расширения, его находит `execvp`,
  поэтому дефект был виден только на windows-ноге.
  `setup_flow._enable_plugin` и `setup_flow._plugin_cli_answers` переведены на тот же шов:
  вопроса «где hermes» теперь один ответ, а не три.
- Тест раскатки печатает строку реестра в тексте отказа: CI-лог говорил только
  «`'failed'` != `'skipped'`», а `error`/`reason` — то, ради чего пишется строка, — в лог не
  попадали (это и стоит диагностики для будущих падений).

### Тесты

- Сторож на сам шов: `tests/test_project_env.py::test_hermes_bin_resolves_the_shim_it_can_actually_run`
  требует, чтобы `hermes_bin()` отдавал то, что действительно запускается (на Windows —
  `hermes.cmd` из PATH), и `test_hermes_bin_honours_override` держит приоритет `HERMES_BIN`.
  На старом коде первый красный (`assert 'hermes' == 'hermes.cmd'`), на новом — зелёный.
- Воспроизведение без windows-раннера: `PATH=/c/Windows/system32:/c/Windows python -m pytest
  tests/test_rollout_window.py` — до правки красный с
  `error: 'FileNotFoundError: [WinError 2] Не удается найти указанный файл'`, после правки
  весь файл зелёный. Локальный прогон до правки был ложнозелёным: на хосте в PATH лежит
  настоящий `hermes.exe`, и тест гонял живую команду вместо заглушки.
- Полный прогон на выпуске — 1158 passed, 2 skipped (1275,02 с), `ruff check .` и
  `hermes plugins validate step_pipeline` чисты.

## 0.35.0 — 18.11.2026

**Круг правок открывается только блокирующей находкой, и у круга появилась память:
замечания без блокирующего класса шаг принимают, находки живут в реестре шага, причина
круга видна в метрике. Основание — замер 15.11.2026: 47 шагов и 27 правок по истории,
520 минут правок из 5 860 минут шагов, 61 % находок в 24 отчётах ревью — стилистические,
а 12-S3 открыл два круга правок (37 и 24 минуты) без блокирующей находки.**

### Добавлено

- Реестр находок шага `docs/reviews/step-<план>-<ШАГ>-findings.md` — память круга: страж
  заводит его из отчёта первого `REQUEST_CHANGES` (строка на пункт с меткой класса), дальше
  ведёт ревьюер. Таблица та же, что у реестра постановки (ID, класс, находка, «что сделать»,
  статус); статус выводится из класса — `блокирующая` даёт `открыто`, `значимая` и
  `стилистическая` шаг не держат. Повторное ревью судит открытые находки и дифф правок, а не
  отчёт заново: текст, уже стоящий в реестре, второй раз не добавляется, битый реестр —
  инцидентный стоп с путём файла (`gate.step_findings_path`, `ensure_step_findings`,
  `open_step_findings`).
- Сверка вердикта с классами находок: `REQUEST_CHANGES` без блокирующей находки круг правок
  не заказывает — шаг закрывается строкой журнала «принято с замечаниями», а замечания
  остаются в реестре находок плана неблокирующими. Блокирующая находка, как и прежде, шаг
  держит (`gate._blocking_findings`, `report_finding_classes_at`).
- Три формы ответа исполнителя по номеру находки в карточке правок — «исправлено»,
  «не находка», «вне объёма шага» — и возврат той же карточки вместо нового круга: ответ
  проверяется чистой функцией по `result` и `task_runs.summary`, немой ответ заказывает
  карточку повторно (`gate.FIX_ANSWER_FORMS`, `fix_answer_block`, `fix_answer_problems`,
  `fix_return_cards`).
- Карточка правок требует три прогона затронутых тестов с тремя итогами в отчёте, запрещает
  лечить недетерминизм повтором (`pytest.fail` в retry-цикле, `--reruns`) и метит находку
  «тест недетерминирован» классом `[блокирующая/тест-недетерминирован]` (`gate.fix_card_body`).
- Метрика кругов по классу: причина круга пишется в `history.jsonl` полем `cause` (старший
  класс находки, по которой круг открыт), `stats.py` считает круги по причине, медиану круга
  и «шагов с первой попытки», на «Обзоре» панели появилась строка под числом кругов
  (`gate.round_cause_counts`, `stats.step_round_causes`, `stats.ROUND_CAUSES`).

### Изменено

- Вердикт ревью кода считается по открытым строкам реестра шага, а не по тексту отчёта:
  реестр сильнее вердикта — `APPROVE` при открытой блокирующей шаг не закрывает.
- У круга правок появилась причина и класс, поэтому «круг без блокирующей находки» перестал
  быть невидимым: он виден в метрике отдельной причиной.

### Тесты

- Девять файлов тестов и два золотых вердикта (`09-review-remarks-only`,
  `10-review-unlabeled`): `tests/engine/test_review_verdict_classes.py` и
  `tests/engine/test_gate_decide.py` (S1), `tests/engine/test_step_findings.py` (S2),
  `tests/engine/test_fix_card.py` (S3 и S4, помощник `tests/engine/engine_kit.py`),
  `tests/engine/test_history.py`, `tests/engine/test_analyze.py`, `tests/test_stats.py`,
  `tests/test_ui_server.py` (S5). Полный прогон на выпуске — 1156 passed, 2 skipped
  (963.66 с), `ruff check .` и `hermes plugins validate step_pipeline` чисты.

**Замер до/после.** «До» (15.11.2026, основание плана): 47 шагов, 72 ревью, 27 правок,
520 мин правок из 5 860 мин шагов, 61 % находок стилистические в 24 отчётах ревью, 12-S3 —
два круга правок (37 и 24 мин) без блокирующей находки. «После» (замер на `67e401c`, отчёт
шага 13-S5): история 563 записи, кругов 96 — причины `постановка` 58, `неизвестно` 38,
блокирующих/значимых/стилистических 0/0/0 (старые круги заведены до метрики и не размечены,
backfill не делали), медиана круга 30 мин, кругов без закрывающего ревью 0, закрытых шагов
40, из них 9 с первой попытки (20 %).

## 0.34.0 — 17.11.2026

**Находки ревью плана стали читаемыми: панель на вкладке «Шаг» и сообщение в бот
показывают сами находки реестра — ID, шаг, класс, текст и «что сделать», — а не только
счётчик «5 находок». Живой случай: план 1 проекта second-demo не прошёл ревью, а что
править, владельцу пришлось искать в файлах.**

### Добавлено

- Панель отдаёт реестр находок плана строками: `snapshot._plan_findings` читает
  `docs/reviews/plan-<N>-findings.md` через новый модуль `findings_view` и кладёт в снимок
  ключом `plan_findings` (и в «Обзор», и в `/api/step`). Разбор нарочно терпимый: панель не
  импортирует движок и не падает на реестре, который правит человек, — счёт вердикта
  по-прежнему за стражем.
- Вкладка «Шаг», блок «Ревью плана»: `planFindingsHtml` рисует находки под подписью «находки
  реестра: открыто N из M · блокирующих K»; открытые идут первыми и помечены, у каждой —
  «что сделать». Строка отчёта осталась отдельной подписью «находки отчёта: …»: счёт реестра
  и счёт отчёта больше не смешиваются в одном месте.
- Сообщение о круге правок (`gate.plan_fix_notice`) несёт открытые находки: первая строка
  прежняя, ниже — по строке на находку с ID, шагом, сутью и «что сделать». Бюджет ограничен
  (`NOTICE_TOTAL_CAP = 3300`), длинные тексты режутся с многоточием, невлезшие называются
  числом в хвосте — лимит Telegram в 4096 символов не пробивается.

### Изменено

- Уведомление о правках плана перестало быть одной строкой: владелец видит, что править, не
  открывая панель. Неблокирующие находки в сообщение не попадают — вердикт держат только
  открытые.

## 0.33.0 — 17.11.2026

**Вопросы шага стали разговором, а не лог-строкой: вариант с последствием и ценой,
обязательная рекомендация, ответ из панели, из бота и из терминала — и вопрос живёт на
вкладке «Шаг», а не только в всплывающем окне. Черновики планов переехали на вкладку
«Планы», исполненные планы собраны в свёрнутый блок на «Обзоре», раскатка движка называет
версии там, где раньше молчала. Ожидание ответа — час и настраивается.**

### Изменено

- Вопрос читается абзацем, а не строкой (`gate.parse_question_lines`): автор вправе
  перенести текст по ширине страницы, переносы склеиваются, конец абзаца — пустая строка
  или начало следующего вопроса (`QUESTION_LINE_START_RE`). Прежний разбор обрезал вопрос
  на первом переносе: варианты и рекомендация терялись, шаг держался без повода
  (`docs/reviews/13-S2-prompt.md`, `6-S9.md` — живые примеры).
- Ожидание ответа на вопрос шага по умолчанию — **час** (`ANSWER_TIMEOUT_DEFAULT = 3600`,
  `notify.answer_timeout` в `engine/config.py`); значение правится в основных настройках
  панели в минутах, `0` — ждать человека всегда. Пять минут не хватало: вопрос приходит,
  когда владелец занят другим.
- Уведомление о вопросе (`gate.question_notice_text`) — сообщение, а не склейка: варианты
  списком, «Рекомендую A.», «Если не ответить за N мин, приму A сам.», строка ответа
  последней. Оно же уходит в проектный бот, и ответ из бота (`/answer Q-1 A`) равноправен
  ответу из панели: путь записи один — `gate.answer_question`.
- Панель: вопросы шага — на вкладке «Шаг» (`#step-questions`) с выбором прямо там; окно
  вопроса рисуется тем же `questionCard`, рекомендация идёт первой и помечена; кнопки
  гаснут на время запроса; отказ движка показывается его словами.
- Экран «Шаг» обновляется сам (`refreshStepScreen`, не чаще 4 с): раньше он перечитывался
  только при смене пары «план + шаг» и врал до перезагрузки страницы.
- Вкладка «Планы» переписана на карточки: проект, номер и название, состояние, следующий
  шаг, полоса прогресса, кнопки. Черновики — там же (`renderDraftsTab` по всем проектам
  реестра, утверждение с указанием проекта). Форма «Добавить план» — за кнопкой.
- «Обзор»: исполненные планы — отдельный свёрнутый блок `#ov-closed` с выбором проекта;
  блок черновиков с «Обзора» убран.
- Раскатка движка называет версии и в пропуске: `from`/`to` и причина «движок уже 0.33.0 —
  обновлять нечего» (`rollout.run_engine`). «Пропущено: 3, ошибок: 0» больше не единственный
  ответ на вопрос «почему ничего не обновилось».
- `gate.py` возвращает код **4** (`EXIT_BUSY`), когда команда владельца не применена
  из-за идущего тика: код 0 читался панелью и `plans_api` как «сделано» — ответ на вопрос
  не записывался, а панель говорила «готово».
- Повторный ответ на уже закрытый вопрос тем же значением — не ошибка («вопрос Q-1 уже
  закрыт тем же ответом»): двойной клик по кнопке больше не пугает владельца.
- `docs/PLAN-FORMAT.md` §5c: рекомендация обязательна, у варианта — следствие и цена,
  вопрос читается абзацем; умолчание `notify.answer_timeout` — 3600.

### Добавлено

- `GET /api/projects`: строки реестра несут `drafts` — вкладка «Планы» видит черновики всех
  проектов без второго запроса.
- `snapshot` отдаёт `answer_timeout` (секунды); форма настроек — поле «Ждать ответа на
  вопрос шага, мин»; сервер принимает `notify` как отдельный ключ патча и не стирает канал.
- `tests/test_ui_step_questions.py` — сторож вкладки «Шаг», карточки вопроса и живого
  обновления; `tests/engine/test_question_hold.py` — абзацный разбор, миграция обрезанного
  вопроса, вопросы всех шагов в `--status`, повтор ответа, уведомление-сообщение.

## 0.32.1 — 17.11.2026

**Раскатка после обновления идёт по всем реестрам хоста, а не по реестру своего профиля.**
`0.32.0` выпустил раскатку, но на живой установке она не находила проектов: у профиля
`pipeline` свой `projects.json` пуст (`{"projects": []}`), а три проекта лежат в корневом
реестре `%LOCALAPPDATA%\hermes\projects.json`, с которым работает панель. `update` честно
печатал «раскатывать нечего», копии `.pipeline/` остались на 0.31.0, `doctor` красный —
исходный дефект 6-S9 не закрывался, хотя код раскатки уже был.

### Добавлено

- `rollout.py::registries` — реестры хоста: корневой `projects.json` и
  `profiles/*/projects.json`; явный `PIPELINE_PROJECTS_FILE` отменяет поиск. Плагин на
  хосте один и общий для всех профилей, поэтому и движок в проектах всех реестров должен
  стать один. Проект, попавший в два реестра, обновляется один раз (сверка по корню).
- `project.read_projects`, `_read_registry_raw`, `_write_registry` и
  `rollout._put_record`/`write_engine`/`run_engine` принимают путь реестра явно: итог
  ложится в тот файл, из которого взяты строки, поэтому каждая панель видит свою раскатку.

### Изменено

- `rollout.after_update()` без аргумента идёт по всем реестрам хоста и печатает заголовок
  на реестр («(хост)», «(pipeline)») плюс строку на проект; ответ держит форму `run_engine`
  (`running`, `at`, `finished`).
- Сгенерированный cron-скрипт зовёт `after_update()` без аргументов: где реестры, решает
  пакет, а не `HERMES_HOME` джобы (у джобы он указывает на профиль-владельца).

Проверки: `tests/test_rollout_after_update.py` — 11 тестов, среди них два реестра с общим
проектом; полный `pytest` — 1093 passed, 2 skipped. Он же вскрыл побочное: `proj.profile_dir()`
читает `LOCALAPPDATA`, а не `HERMES_HOME`, поэтому тесты писали скрипты автообновления в
живые `profiles/<имя>/scripts/`. Подмена `profile_dir` переехала в autouse-фикстуру
`tests/conftest.py`, живые скрипты перезаписаны текущим шаблоном.

## 0.32.0 — 17.11.2026

**Обновление плагина доводит себя до конца: после замены пакета `hermes pipeline update` и
cron автообновления сами раскатывают движок по реестру и печатают итог по проектам. Раньше
пакет менялся, а копии `.pipeline/` в проектах оставались от прежней версии — `doctor`
печатал «копия расходится с плагином при равной версии» при одинаковом коде. Заодно
исправлен сгенерированный cron-скрипт автообновления: у него не было точки входа, поэтому
ежедневная джоба выходила с кодом 0, ничего не делая.**

### Добавлено

- Раскатка движка сразу после замены плагина (`rollout.py::after_update`, `::_row_line`):
  синхронный проход по реестру тем же `run_engine`, что у панели, плюс готовые строки
  итога (`lines`) — заголовок со счётом по статусам и строка на проект («имя: обновлено
  0.31.0 → 0.32.0»). Пустой реестр — «раскатывать нечего» (это факт, а не ошибка), занятая
  раскатка второй раз не начинается (`BUSY_NOTE`), запись реестра не затирается.
- Запись итога раскатки после обновления идёт тем же путём, что у панели
  (`rollout.write_engine`): история раскатки одна, второй формы записи нет.

### Изменено

- `hermes pipeline update` (`cli.py::cmd_update`) после успешной замены пакета раскатывает
  движок по реестру и печатает итог по проектам; `--json` кладёт его ключом `rollout`, а не
  строками, чтобы ответ остался разбираемым. Код возврата 1, если раскатка закончилась
  ошибкой хотя бы по одному проекту: молчаливый 0 означал бы «всё хорошо» при красном
  `doctor`. При «уже актуально» раскатка не заказывается — пакет не менялся.
- Текст `restart` в ответе установки (`update.py::install`) больше не отправляет владельца
  к `setup --upgrade` руками: движок раскатывается следом, в панели — кнопка «Обновить
  во всех».

### Исправлено

- Сгенерированный cron-скрипт автообновления (`setup_flow.py::UPDATE_SCRIPT`) не имел точки
  входа: `main()` объявлялась и не вызывалась, поэтому ежедневная джоба «обновление плагина»
  выходила с кодом 0 и ничего не обновляла. Теперь скрипт завершается
  `if __name__ == "__main__"` и после замены пакета раскатывает движок по реестру
  (`rollout_engine`), отвечая кодом 1, если раскатка не удалась.
- Причина дефекта 6-S9 (карточка t_480338fb): раскатка была только у панели, а `update` и
  cron её не заказывали. Лечение — порядок действий, а не ослабление сверки: `doctor`
  по-прежнему сравнивает копию движка с плагином по байтам.

### Тесты

- `tests/test_rollout_after_update.py` — раскатка по реестру после замены пакета, строки
  итога («было → стало», первое обновление без маркера версии), пустой реестр, второй проход
  поверх идущего; CLI (печать, `--json`, код 1 при ошибке проекта, «уже актуально» не
  раскатывает); cron-скрипт целиком в подпроцессе (порядок «плагин → движок», код 1 при
  отказе раскатки).
- `tests/test_update.py::test_install_rewrites_package_and_keeps_backup` — текст `restart`
  больше не обещает ручной `setup --upgrade`.

## 0.31.0 — 17.11.2026

**Панель ведёт планы всех проектов реестра: вкладка «Планы» с фильтрами и действиями в
строке, утверждение и удаление плана, добавление плана файлом, блок «Ревью плана» с ручным
кругом правок; плагин обновляется из GitHub-релиза кнопкой, движок раскатывается по всем
проектам с ожиданием окна. Раздел объявляет весь план 6: версии `0.30.0` и `0.30.1` жили в
манифесте без отдельных выпусков, их содержимое физически входит в архив `0.31.0`, выпущенные
разделы не переписаны.**

### Добавлено

- Вкладка «Планы» (`ui/index.html::tab-plans`): одна таблица на весь реестр — девять колонок
  (проект, план, название, состояние, следующий шаг, «закрыто/всего», утверждение, стоп,
  действие) — и три фильтра: `#plans-project` (проект), `#plans-state` (состояния «идёт»,
  «остановлен», «закрыт», «не ведётся») и `#plans-text` (номер, название, проект, причина
  стопа). Строки отдаёт `GET /api/projects` (`ui_server.py`): строка плана — 13 полей, реестр
  читается один раз на запрос через тот же кэш, что и пауза панели (`panel_pause`).
- Действия в строке плана и форма «Добавить план» (`index.html::plans-add`): кнопки
  запуска, остановки, утверждения и удаления гаснут, пока в плане есть карточка в работе.
- Запуск и остановка плана из панели: `POST /api/plan/start|stop` (`plans_api.py::start`,
  `::stop`) — остановка ставит стоп-флаг плана, а не рвёт текущий шаг.
- Утверждение и удаление плана с защитой от карточек в работе: `POST /api/plan/accept|delete`
  (`plans_api.py::delete`); удаление отвечает `409`, пока в плане есть карточки в работе.
- Добавление плана файлом из проводника: `POST /api/plan/add` (`plans_add.py::pick`,
  `::_taken_numbers`) — номер плана выбирается незанятым в проекте.
- Блок «Планы в работе» в «Обзоре» (`snapshot.py`, ключ `running`): по строке на план вместо
  сводной кучи.
- Блок «Ревью плана» на вкладке «Шаг» (`index.html::step-plan-review`,
  `plan_review_progress.py::build`): этап, круг из бюджета, время ревью и правок по кругам,
  находки по классам.
- Ручной круг правок плана по жесту владельца: маркер `plan_N_rounds.json`
  (`ui/index.html::btn-plan-fix`, `plan_rounds.py::grant`, `::extra_fix_rounds`) — бюджет
  расширяется, пока владелец не истратил ручной круг.
- Кнопка обновления плагина из GitHub-релиза: бейдж версии `#ui-ver` становится кнопкой,
  когда вышел новый релиз (`POST /api/rollout/plugin`, `rollout.py::update_plugin`).
- Раскатка движка по всем проектам реестра: `POST /api/rollout/engine`
  (`rollout.py::run_engine`) с ожиданием окна между проектами, кнопка «Обновить во всех»
  (`index.html::rollout-btn`).
- Статус раскатки в реестре профиля и в панели (`rollout.py::status`, `::_put_record`, ключ
  `rollout` снимка): строка `#rollout-status` и таблица «проект / статус / было → стало /
  причина» (`index.html::renderRollout`).

### Изменено

- Бюджет кругов правок плана складывается из ключа `max_fix_rounds` и ручных кругов по маркеру
  `plan_N_rounds.json` (`engine/gate.py::ROUNDS_FILE`, `::rounds_path`,
  `::load_extra_fix_rounds`): раньше бюджет был ровно ключом. Номер круга разбирается через
  `isdecimal`, поэтому маркер с мусором в имени не расширяет бюджет.

### Тесты

- Вкладка и действия плана: `tests/test_ui_plans_tab.py`, `tests/test_ui_plans_buttons.py`,
  `tests/test_plans_start_stop.py`, `tests/test_plans_approve_delete.py`,
  `tests/test_plans_add.py` — новые файлы планов 6 (S3–S5A).
- «Обзор»: `tests/test_ui_overview_running.py` (S6).
- Ревью плана и ручные круги: `tests/test_plan_review_progress.py` (файл уже назван в разделе
  `0.26.0`), `tests/test_ui_plan_review_block.py`, разбор бюджета — `tests/engine/test_plan_review.py` (S1, S7).
- Раскатка: `tests/test_rollout_plugin.py`, `tests/test_rollout_window.py`,
  `tests/test_rollout_status.py` (S8–S8B); строки планов всех проектов в `GET /api/projects`
  — `tests/test_ui_server.py` (S2).

## 0.30.1 — 16.11.2026

**Уведомления проекта больше не уходят ботом чужого профиля.**

### Исправлено

- Скрипты cron (`pipeline_tick.py`, `pipeline_commands.py`) снимают унаследованный канал
  уведомлений (`STEP_PIPELINE_TELEGRAM_*`, `TELEGRAM_API_BASE_URL`/`_FILE_URL`) до чтения
  `.env` своего профиля. Причина: cron-джоба живёт в процессе многопрофильного шлюза, а
  шлюз держит в своём окружении `.env` того профиля, чей Telegram-адаптер поднялся первым.
  `os.environ.setdefault` при этом оставлял чужой токен, и отчёт проекта уходил от чужого
  имени (наблюдение 16.11.2026: отчёт проекта `pipeline` приходил ботом профиля `writer`).
  Свой канал берётся только из `.env` своего профиля; нет токена — проект молчит, а не
  пишет чужому боту. Правило то же, что у `project.engine_env` для панели.

## 0.30.0 — 16.11.2026

**Вопрос шага перестал быть простоем: вопрос из отчёта попадает в файл вопросов, держит
шаг до ответа, показывается окном в панели и сообщением в Telegram, а без ответа
принимается названная автором рекомендация. Изменение поведения движка — минор.**

### Добавлено

- Вопросы шага (план 8, S5): строка отчёта вида
  `Q<N>: <вопрос> — A) <вариант> (цена) / B) <вариант> (цена) — рекомендация <буква>`
  переносится стражем в `docs/reviews/plan-<N>-questions.md` (шапка
  `| ID | Шаг | Вопрос | Варианты | Рекомендация | Статус | Ответ |`, ID `Q-N`, статусы
  «открыт/закрыт»). Источники строки — постановка шага, отчёт ревью постановки, отчёт ревью
  шага и `result` каждой карточки шага; повтор не дублирует вопрос (пара «шаг + текст»).
  Пока вопрос открыт, шаг не получает ни заказа постановки, ни карточки
  шага, ни ревью, ни круга правок; причина ожидания называет номер вопроса, текст,
  рекомендацию и способ ответить (`gate.py::_question_hold_decision`, `::register_questions`,
  `::step_questions`, `::answer_question`, `::question_hold_reason`).
- Один путь записи ответа: `answer_question(cfg, план, Q-N, вариант)` — его зовут панель
  (`POST /api/action` действие `answer`), команда `/answer Q-1 A` и автовыбор по таймауту.
  Файл вопросов руками больше не правится; ответ на неизвестный номер, чужой шаг или уже
  закрытый вопрос — отказ с перечнем открытых.
- Окно вопроса в панели (`ui/index.html::renderQuestions`): ID, шаг, текст, варианты
  кнопками, поле своего ответа, рекомендация и дедлайн автовыбора. Снимок отдаёт
  `questions` (`snapshot.py`), в предпросмотре кнопки неактивны и окно не открывается.
- `notify.answer_timeout` (`config.py::DEFAULTS`, умолчание `300`): через столько секунд
  без ответа принимается рекомендация — записью через `answer_question` с пометкой
  «авто: рекомендация по таймауту», статусом «закрыт» и строкой владельцу
  «Q-1 принят автоматически». `0` выключает автовыбор. Время вопроса хранится в состоянии
  плана (`questions: {"Q-1": {"asked_at", "notified_at"}}`), шапка файла остаётся нормативной.
- Вопрос — повод ожидания из файла, а не ручной допуск: `hold_steps` и `hold_released` от
  него не меняются, а при `risk_gate: hold` на high-шаге причина называет оба повода.

### Изменено

- `load_findings` принимает правила разбора параметрами (`header`, `keys`, `id_re`,
  `id_prefix`/`id_sep`, `statuses`, `kinds`): файл вопросов и реестр находок читаются одним
  парсером, второго нет. Проверки идентификатора и статуса идут только по тем колонкам,
  которые есть в `keys` (у таблицы без статуса проверять нечего).
- `add_findings` получил те же параметры и присваивает ID по ним (`F<N>` у находок,
  `Q-N` у вопросов); файл вопросов пишется им, а не собственной сборкой строки.
- Шаблон постановки §8 и роли `pipeline-prompter`, `pipeline-reviewer`, `pipeline-next-step`
  описывают форму вопроса с ID и рекомендацией; `docs/PLAN-FORMAT.md` — раздел §5c и ключ
  `notify.answer_timeout` в §7.

### Исправлено

- Вопрос второго и следующих шагов больше не теряется: ID в файле вопросов присваивает страж
  (следующий свободный `Q-N`), а дубликат определяется парой «шаг + текст». Раньше авторский
  номер (`Q1` в каждой постановке) считался планово-уникальным, и вопрос молча отбрасывался —
  без ожидания, без уведомления и без окна в панели.
- Источник вопроса — только карточки шага (`planloop:<план>:<шаг>:…`), а не все карточки
  плана: отчёт чужого шага заводил ложное ожидание текущему.
- Ответ владельца пишется в файл дословно (`findings_table` и так обезвреживает `|` и перевод
  строки), `deadline_at` в снимке панели — `null`, когда автовыбор невозможен.
- `docs/PLAN-FORMAT.md` §5c называет правило ID, дословную запись ответа, форму `deadline_at`
  и инцидентный стоп на нечитаемом файле вопросов.

### Тесты

- `tests/engine/test_question_hold.py` — 16 быстрых тестов и `@pytest.mark.slow` демо-сценарий
  «Готово =» через CLI: перенос строки вопроса, свободный ID второго шага, отсев карточки
  чужого шага, ожидание с
  номером в причине, вердикт при открытом вопросе, `/answer` и его отказы, равенство путей
  записи, автовыбор по таймауту и его отсутствие без рекомендации и при `0`, частота
  напоминаний, вопрос без вариантов, разбор таблицы без колонки статуса. Дополнены
  `tests/engine/test_tg_commands.py`, `tests/test_ui_server.py` (действие `answer`, отказ в
  предпросмотре, `questions` с `deadline_at` в снимке).

## 0.29.0 — 16.11.2026

**Выпуск объявляет то, что физически приехало в линии 0.28.x без записи в этом файле: правило
точечного прогона с маркером `slow`, адрес факта в постановке символом и командой вместо пары
«файл и строка», режим `risk_gate` со спекой по умолчанию и кодировку в мастере установки.
Изменение поведения движка по шапке файла — минимум минор; выпущенные разделы 0.28.5 и ниже
не переписаны.**

### Исправлено

- Мастер установки падал на windows-раннере: два вызова `subprocess.run(..., text=True)` без
  кодировки читали вывод `hermes` в cp1252, и кириллица в нём роняла процесс. Теперь у обоих
  явные `encoding="utf-8"` и `errors="replace"` (`setup_flow.py::_enable_plugin`,
  `::_plugin_cli_answers`).

### Изменено

- Правило точечного прогона и маркер `slow`: медленные тесты помечены `slow`, точечный прогон —
  `pytest -m "not slow"` по затронутым файлам, полный — один раз перед коммитом. Правило стоит в
  текстах карточек (`gate.py::step_card_body`, `::fix_card_body`), в скилле `pipeline-next-step` и в
  шаблоне постановки, маркер зарегистрирован в `pytest.ini`.
- Адрес факта в постановке и в карточках задаётся символом и командой поиска, номер строки остаётся
  только внутри цитаты `git show` (`gate.py::prompt_order_body`, `::prompt_review_card_body`,
  `::prompt_fix_card_body`): сдвиг строки съедал круг правок на пустом месте.
- Режим `risk_gate` (`config.py::DEFAULTS`, `::RISK_GATE_MODES`, `gate.py::prompt_spec_problems`):
  умолчание `spec` — шаг с `Риск: high` без блока «Спека» получает карточку правки постановки, а не
  ручной допуск владельца; `hold` возвращает прежнее поведение. Ключ новый: проекты без
  `risk_gate` получают `spec`. Описан в `docs/PLAN-FORMAT.md` и в
  `templates/pipeline.json.example`.

### Тесты

- `tests/test_markers.py` — маркер `slow` не выкидывает тесты из полного прогона, дополнены
  `tests/test_setup_flow.py` (кодировка) и `tests/engine/test_prompt_review.py` (адрес-символ),
  новый `tests/engine/test_risk.py` и golden `tests/engine/golden/08-risk-spec`.

## 0.28.5 — 16.11.2026

**Настроенную паузу видно в шапке всегда, а не только в момент окна: плашка с интервалами
рядом с бейджем режима. Движок не менялся.**

### Исправлено

- Бейдж `mode` показывает текущее состояние, поэтому настроенная пауза была невидима 23
  часа в сутки: включённые окна выглядели как несработавшая настройка.
  Теперь рядом стоит плашка расписания: вне окна — `пауза 23:00–07:00` (нейтральная), в окне —
  `пауза до 07:00` (красная) с окном и причиной в подсказке; без настроенных окон плашки нет,
  чтобы шапка не обещала паузу, которой нет (`ui/index.html`).
- В предпросмотре плашка тоже видна: она ничего не пишет, а состояние паузы читается из
  снимка.

## 0.28.4 — 16.11.2026

**Пауза видна и там, где страж не отвечает: проект сразу после установки, пока в нём нет
ни одного плана, больше не показывает пустую паузу вместо причины простоя. Движок не
менялся — правка в снимке панели.**

### Исправлено

- `--status` не отдаёт решение, пока в проекте нет плана с распознанным журналом, — и
  снимок панели терял вместе с ним паузу: бейдж и причина пропадали ровно на свежем
  проекте. Теперь, если `--status` паузу не принёс, снимок спрашивает `gate.py --pause`
  один раз; на проектах с планами этот путь не исполняется, лишнего процесса нет
  (`snapshot.py`, рядом с разбором решения).
- Проверено на живом проекте без планов: бейдж «ПАУЗА» с окном в подсказке, причина в
  строке статуса, `tick` в окне не делает действий и печатает «тики до ЧЧ:ММ»; после
  окна — обычный idle.

## 0.28.3 — 16.11.2026

**Патч к 0.28.2: два теста, из-за которых windows-раннер CI был красным. Движок не
менялся — поведение то же.**

### Исправлено

- `tests/test_doctor_drift.py::test_crlf_copy_is_refreshed_by_upgrade`: форма копии теперь
  противоположна источнику, а не «всегда CRLF». На windows-раннере git выкладывает движок
  с CRLF (`core.autocrlf`), и «CRLF-копия» совпадала с источником байт в байт — дрейфа не
  было, и тест падал на форме выкладки, а не на регрессе 0.25.3. Плюс утверждение, что
  копия действительно отличается: тест, который ничего не проверяет, обязан падать вслух.
- `tests/test_markers.py::test_full_run_stays_full`: `configparser.read` читает `pytest.ini`
  с явной `encoding="utf-8"`. На windows-раннере умолчание — `cp1252`, русский текст в
  `pytest.ini` ронял разбор до проверок (`UnicodeDecodeError: 0x81`).

## 0.28.2 — 15.11.2026

**Пауза по расписанию: часы, в которые тики не работают. Новый ключ со старым
умолчанием — проекты без `quiet_hours` ведут себя как раньше.**

### Добавлено

- Ключ `quiet_hours` в `pipeline.json`: `enabled` и до двух интервалов
  `{"from": "23:00", "to": "07:00"}`. Время — локальное время ОС (`time.localtime`, как у
  `notify.digest_at`), формат `ЧЧ:ММ`; окно может идти через полночь, начало включается,
  конец не включается. Мусор в окнах (не тот формат, начало равно концу, дубль, больше
  двух интервалов) — `ConfigError` с именем поля, а не молчаливое умолчание: пауза
  выключает конвейер, и «тихо прочитанное не так» окно означало бы работу не в те часы,
  которых ждёт владелец (`engine/config.py::_quiet_hours`).
- В окне паузы тик выходит с кодом 0 и не делает ни одного действия — ни карточки, ни
  коммита, ни сводки, ни напоминания сторожa простоя; проверка стоит в
  `gate.py::main` до блокировки и разбора плана, поэтому её слушают обе ветки: `--run`
  (cron, `tick.py`) и `--plan N --run` (панель, бот). Код 0 намеренно: иначе cron слал бы
  ошибку за каждый ночной тик.
- `gate.py --pause` — состояние паузы машиночитаемо (`enabled`, `windows`, `paused`,
  `window`, `until`, `at`, `reason`), читается без плана и без блокировки;
  `hermes pipeline run --pause` печатает ту же строку человеку.
- Панель: в диалоге «Настройки» — чекбокс паузы и два интервала (`input type="time"`),
  правка идёт через тот же предпросмотр/сохранение `pipeline.json`; сервер судит окна
  теми же правилами, что движок (`ui_server.PAUSE_TIME_RE`, равенство стережёт
  `test_pause_rules_match_engine`). В шапке — бейдж «ПАУЗА» с окном в подсказке и строка
  причины над решением стража: иначе «конвейер стоит» неотличимо от поломки.
- Снимок отдаёт паузу ключом `quiet_hours`; ключ `pause` остаётся за глобальной паузой
  панели (жест «Остановить после шага» на весь реестр) — две разные вещи в одном ключе
  означали бы, что панель показывает не то.
- Команды владельца (`--stop`, `--resume`, `--hold`, `--unhold`) паузы не слушают: снять
  стоп или допустить шаг можно и ночью.

### Исправлено

- Панель не платит за паузу лишним процессом: состояние окна приходит в том же ответе
  `gate.py --status` (ключ `pause`), своего запуска движка у паузы нет. Промежуточный
  вариант — читать `enabled`/`windows` из `pipeline.json` и поднимать движок только при
  включённой паузе — в выпуск не попал: он всё равно стоил пересборке снимка четвёртого
  запуска, а на счёте запусков падают пять тестов кэша (`tests/test_ui_server.py`).
- Кэш планов панели (`panel_pause.plans`) помечает запись временем **после** запуска
  движка, а не до: на медленной машине разбор плана занимает секунды, метка «до» съедала
  весь `PLANS_TTL` (5 с), и панель поднимала движок дважды на один запрос страницы
  (`test_plans_cache_prevents_second_engine_launch`).

### Изменено

- `templates/pipeline.json.example`: `"quiet_hours": {"enabled": false, "windows": []}` —
  умолчание выключено, поведение новых и старых проектов одинаково.
- `README.md`: строка в таблице настроек и раздел «Пауза по расписанию» (формат, границы
  окна, поведение cron, команды проверки).
- `docs/CONTEXT.md` §3 и §6: решение владельца от 15.11.2026 и состояние 0.28.2.

## 0.28.1 — 15.11.2026

**Патч к 0.28.0: документация и объявление выпуска. Движок не менялся, поведение то же.**
Ревью шага 12-S4 вернуло два круга правок к докам выпуска; заодно закрыт вопрос, из-за
которого автообновление потребителей не видело `0.28.0`: выпуск теперь объявляется тегом
**и** GitHub Release, потому что `update.latest` читает `/releases/latest` и берёт теги
только фолбэком.

### Исправлено

- `docs/PLAN-FORMAT.md` §5: оборот «`high` — единственное значение, которое меняет решения
  стража» заменён на «класс риска меняет два решения стража и только их» — ручной допуск
  (`hold_risk`) и предел автоматических кругов правок: `low`/`normal` получают
  `max_fix_rounds`, `high` — `max_fix_rounds_high`. Там же сказано, что `low` и `normal`
  отличаются от `high`, но не друг от друга, и четвёртой ступени нет.
- `docs/PLAN-FORMAT.md` §11.2: реестр находок постановки описан строкой `П27` (что блокирует,
  почему реестр сильнее отчёта, порядок «свежесть → реестр → бюджет»), предел кругов по
  риску — строкой `П28`; в обеих адреса заданы символами и именами тестов
  (`gate.py::prompt_findings_path`, `::effective_prompt_verdict`, `config.py::DEFAULTS`,
  `test_fix_rounds_risk.py::test_limit_by_risk`), а не номерами строк.
- `docs/ARCHITECTURE.md` §7: строка `max_fix_rounds` уточнена — это база для шагов `low` и
  `normal`, ступень для `high` — `max_fix_rounds_high`. Шапка документа: версия `0.28.1`.
- `README.md:81`: подраздел «Реестр находок постановки» переименован в «Цикл постановки» —
  под этим заголовком описан весь цикл (реестр, пересборка протухшей постановки, лимит
  кругов по риску), а прежний заголовок обещал только реестр.
- `docs/CONTEXT.md` §3: формулировка про реестр исправлена — до 0.28.0 ревьюеры вели реестры
  постановок по скиллу, но страж их не читал, и вердикт брался из текста отчёта.
- `docs/CONTEXT.md` §6 и §9: §6 говорит только состояние (версия, тег, релиз) и ссылается на
  §3, механизм `update.latest` изложен один раз — в §3 (был дословный дубль). §9 называет
  windows-падения поимённо: их два, второе — новое (`test_markers.py::test_full_run_stays_full`,
  `UnicodeDecodeError: 'charmap'` — `ConfigParser.read()` без `encoding` на windows), а не
  «тот же тест»; прежняя запись говорила «тот же тест» и стояла с неверной датой.
- `step_pipeline/plugin.yaml`: версия `0.28.1`.

### Решено

- **Выпуск объявляется тегом и GitHub Release** (`docs/CONTEXT.md` §3). Прежнее «только
  тег» (Д6 постановки 12-S4) опиралось на ложную посылку «плагин находит обновление по
  тегам»: `hermes pipeline update --check` после `v0.28.0` продолжал отвечать «на GitHub
  0.27.1». Правило выведено из кода при выпуске патча и записано в §3 как принятое;
  слово владельца за ним ещё не сказано — вопрос открыт в `docs/CONTEXT.md` §9.

### Выпуск

- `v0.28.1` — тег и GitHub Release на коммите с исправленными доками;
  `hermes pipeline update --check` видит `0.28.1`, раскатка идёт штатным
  `hermes pipeline update` + `hermes pipeline setup --upgrade`.

## 0.28.0 — 15.11.2026

**Цикл постановки стал дешевле: находки ревью живут в реестре, круги правок даются по
риску шага, протухшая постановка пересобирается, а не останавливает план.** До этой версии
замечания к постановке существовали только в тексте отчёта ревью: конвейер не мог отличить
«все находки закрыты» от «отчёт написан до правки», поэтому вердикт брался из строки отчёта,
а круг правок уходил в переписывание уже исправленного. Замер истории на 15.11.2026: 76
ревью постановок и 47 переписываний при 48 шагах — почти одно переписывание на шаг. Три
шага плана 12 закрывают это по отдельности: свежесть (S1), реестр (S2), лимиты по риску
(S3).

### Добавлено

- **Реестр находок постановки** (`engine/gate.py`: `prompt_findings_path`,
  `PROMPT_FINDINGS_HEADER`, `effective_prompt_verdict`, `open_prompt_findings_lines`):
  файл `prompt-<номер плана>-<ШАГ>-findings.md` в каталоге `paths.reviews`, таблица из пяти
  колонок `ID | Класс | Находка | Что сделать | Статус` (без колонки «Шаг»). Блокирует
  только статус `открыто`. Действующий вердикт считается по реестру: `APPROVE` в отчёте при
  открытой находке расходует круги правок так же, как `REQUEST_CHANGES`, а расхождение
  называется вслух в карточке. Переопределяется только распознанный вердикт — `NONE` и
  `AMBIGUOUS` чистым реестром не лечатся. Файла нет — поведение прежнее, по тексту отчёта.
- **Пересборка протухшей постановки** (`engine/gate.py`: `_stale`, карточка серии
  `:promptfix-stale:{N}`): расхождение `recon_commit` отчёта с отметкой постановки и
  изменившийся вход постановки (`prompt_input_changed`) больше не стоп, а пересборка от
  текущего HEAD и повторное ревью. Свой предел — ключ `max_stale_rebuilds` (умолчание 2);
  в `max_fix_rounds` пересборки не входят. После предела — владельческий стоп, а не
  инцидентный: инцидентный снялся бы сам, как только отметки сойдутся.
- **Правило приёмки круга** (`engine/gate.py`: `_prompt_zero_fix`): круг правок, не
  закрывший ни одной находки, нового круга не открывает — владельческий стоп один раз
  (`reported_round`), иначе он повторялся бы каждый тик и после `--resume`. Пропавший
  реестр — инцидент, а не «ноль закрытых».
- **Лимит кругов по риску шага** (`engine/gate.py`: `step_fix_limit`,
  `DEFAULT_FIX_ROUNDS_HIGH`; `engine/config.py`: ключ `max_fix_rounds_high`): `low` и
  `normal` берут `max_fix_rounds` (2), `high` — `max_fix_rounds_high` (6). Обе серии круга
  правок шага (`:fix:{N}`, `:promptfix:{N}`) берут этот предел; `:promptfix-stale:{N}` и
  `:rereview:{N}` — нет (`ANCHOR:rounds_classification`). Бюджет плана в лестнице не
  участвует: у плана класса риска нет.
- **Метрики цикла** (`stats.cycle_metrics`, уже в 0.27.x): `fix_rounds`, `prompt_fix_rounds`,
  `stale_rebuilds`, `rounds_per_step`, `findings_total`, `findings_closed`, `closed_per_round`,
  `zero_close_steps`/`zero_close_base`/`zero_close_share`; пятая плитка панели «кругов правок
  на шаг» и «кругов на шаг …» в `hermes pipeline status`.
- Ключи `max_fix_rounds_high` и `max_stale_rebuilds` в `templates/pipeline.json.example`.

### Изменено

- **Порядок ветвей ревью постановки жёсткий: свежесть → реестр → бюджет**
  (`_prompt_review_decision`). Свежесть выше реестра (протухшая постановка — вердикт о
  другом тексте), реестр выше бюджета (счётчик считает действующий вердикт, и закрытый
  реестр должен уметь открыть шаг).
- Негодное значение `max_fix_rounds_high` (`< 1`, не число) — `ConfigError`, как у
  `max_fix_rounds`; `max_stale_rebuilds` допускает `0` (пересборок нет, первая же протухшая
  идёт владельцу).

### Тесты

- `tests/engine/test_prompt_findings.py` (18 тестов): путь и шапка реестра, действующий
  вердикт, закрытый реестр открывает шаг, битый реестр останавливает и восстанавливается,
  «0 закрытых» один раз, бюджет считает действующий вердикт, реестр переживает переписывание
  постановки;
- `tests/engine/test_fix_rounds_risk.py` (11 тестов): умолчания лестницы, предел по риску,
  пересборка не съедает бюджет правок, `:rereview:` не двигает бюджеты, текст карточки
  называет класс риска;
- `tests/test_stats.py:test_metrics_counts_fix_rounds_and_zero_close_share` — метрики кругов
  и доли кругов без закрытых находок;
- golden-вердикты не менялись: умолчания (`max_fix_rounds: 2`) оставляют прежние сценарии
  на прежних решениях.

### Документация

- `docs/ARCHITECTURE.md` — новый §5.7 «Цикл постановки», §5.3 п.2 (два признака устаревания
  и пересборка), §5.2 (серия `:promptfix-stale:`), §7 (ключи), инвариант 7 (круги конечны,
  пределы названы);
- `docs/PLAN-FORMAT.md` 1.2 — реестр постановки в §5, ключи в §7, решение П27 (лимит по
  риску);
- `README.md` — «Реестр находок постановки», лимит по риску в «Дальше — по шагам», ключи в
  «Настройках проекта»;
- `docs/CONTEXT.md` — решения (§3), состояние (§6), очередь (§10), метрики (§11).

## 0.27.3 — 14.11.2026

**Коммит шага больше не вешается на игнорируемом отчёте.** `close_step` коммитит пару
`[журнал плана, отчёт ревью]`, а `docs/reviews/` проект держит в `.gitignore`. `git add` на
игнорируемый путь возвращает 1, и `commit_and_push` считал это отказом: коммит уходил в
`pending_commit` и не повторялся никогда — журнальные строки трёх шагов (6-S8A, 7-S6, 12-S0)
не попадали в git, а каждый тик печатал «в дереве чужие правки». Диагностика: в
`.pipeline/state/plan_*.json` лежал `pending_commit` с текстом
`git add: The following paths are ignored … docs/reviews`.

### Изменено

- **`gate.commit_and_push`** фильтрует список файлов через `git check-ignore` (`gate._git_ignored`):
  игнорируемые пути не добавляются и не считаются ошибкой; если после фильтра коммитить нечего —
  успех с текстом «нечего коммитить: своих отслеживаемых изменений нет».

### Тесты

- `tests/engine/test_commit.py:test_ignored_report_does_not_block_plan_commit` — журнал шага
  попадает в коммит, отчёт ревью в него не попадает;
- `tests/engine/test_commit.py:test_only_ignored_files_means_nothing_to_commit` — один
  игнорируемый файл в списке даёт успех без нового коммита.

## 0.27.2 — 14.11.2026

**Рост плана при правке после ревью больше не останавливает шаги.** Стоп `max_plan_growth`
срабатывал не на раздувание плана, а на каждую честную правку по находкам: допуск считается
по числу находок, закрытых на том же круге (`_closed_findings` сравнивает `open_ids` снимка с
текущими статусами реестра), а на первом круге правок закрытых ещё ноль — значит допуск 0 и
любой прирост текста даёт owner-стоп. Живой случай: план 12 встал после правки на 365
символов при 10 % версии = 1332. Владелец выключил именно остановку, а не замер.

### Добавлено

- **Ключ `max_plan_growth.enforce`** (`engine/config.py`, `engine/gate.py`): `false` — стоп
  `max_plan_growth` не выставляется, план растёт, шаги идут дальше; замер (`plan_growth_report`)
  и журнал остаются. По умолчанию `true` — поведение прежнее, проекты без ключа его не заметят.

### Тесты

- `tests/test_plan_fix_growth.py:test_growth_enforce_off_keeps_steps_running` — с `enforce: false`
  решение `None` при том же `over: true`, без ключа тот же `ctx` даёт owner-стоп;
  `DEFAULT_LIMIT` в тесте дополнен полем `enforce`, чтобы сверка трёх мест не молчала.

## 0.27.1 — 14.11.2026

**Артефакт сборки — не повод для A7.** Пред-гейт гейтов перестаёт требовать существования
того, что производит сборка: путь, который проект не версионирует (`.gitignore` —
`landing/dist/…`, `node_modules/…`), находкой не становится. Основание — раскатка 0.27.0
на живой проект: на плане 34 остались два ложных предупреждения A7 на
`landing/dist/sitemap-0.xml` (гейты S12 и S14) — файл создаёт `npm run build` в гейте того
же шага, объявить его в «Файл:» шаг не может, а до первой сборки его нет и в дереве.

### Изменено

- **Правило D12 п.6** (`engine/analyze.py:_git_ignored`): A6–A8 не спрашивают путь, который
  проект не версионирует: ответ даёт git одним вызовом `check-ignore -z --stdin`, проверяются
  оба прочтения пути (от корня и от каталога шага: `cd landing` + `dist/…`).
  Байтами и с `-z` не случайно: на Windows текстовый режим подменил бы разделитель строки
  на `CRLF`, а без `-z` git экранирует юникодные имена и путь из плана не совпал бы сам с
  собой. Правило только снимает находки: нет git, нет репозитория, таймаут или ошибка
  вызова — A6–A8 работают как раньше.
- **Замер на живых планах** (плагин 0.27.0 → 0.27.1, A6–A8 по всем планам `docs/plans/`):
  4 → 2, из них план 34 — 2 → 0, план 35 — 0 → 0; остаток — план 33 (закрытые шаги, файлы
  переименованы). План 34: `plan --check` печатает «предупреждений 2» → «предупреждений 0».
- Настоящие находки правило не глушит: отсутствующий файл в версионируемом каталоге
  (`tests/нет_такого.py`) по-прежнему A7 — проверено тестом.

### Тесты

- `tests/test_plan_lint_gates.py` — плюс `test_build_artifact_ignored_by_git_silent`: без
  `.gitignore` тот же гейт даёт A7, с `dist/` в `.gitignore` — молчание, а отсутствующий
  файл в `tests/` после правила — по-прежнему A7. Случаю нужен git-репозиторий
  (`git_init`), без git в PATH тест пропускается.

### Документация

- `README.md`, раздел о реестре находок: маршруты классов названы раздельно — класс не
  блокирует план, `гейт-исполнение` не остаётся в плане, а уходит подсказкой в карточку
  шага; вердикт считается по статусу, а не по маршруту.

## 0.27.0 — 14.11.2026

**Дрейф движка по списку, шум A6–A8.** Целостность копии движка считается по файлам
движка, а не по каталогу `.pipeline/`; пред-гейт гейтов плана перестаёт называть путями
подстановки, флаги и адреса пакетов. Основание — раскатка 0.26.0: в живом проекте
`doctor` был красным из-за трёх вспомогательных `.py` (считались дрейфом, а после их
удаления не сходился маркер), а на живом плане A7 дал 30 предупреждений, из которых
ложными были 28.

### Добавлено

- **Единый список файлов движка** (`engine/config.py:ENGINE_FILES`): по нему копирует
  `setup`, по нему считают хеш, маркер и дрейф страж, мастер установки и `doctor`. Список
  живёт в движке, потому что движок копируется в проект и обязан работать без плагина;
  копии в `gate.py`, `setup_flow.py` и `tests/engine/engine_kit.py` убраны — расходиться
  больше нечему (тест сверяет список с содержимым каталога движка).
- **`setup_flow.engine_extra`** и предупреждение `doctor` «в каталоге движка лежит
  не-движковый файл: <имя>»: вспомогательный скрипт проекта в `.pipeline/` виден, но не
  краснит `doctor` и не мешает `setup --upgrade`.

### Изменено

- **Хеш, маркер и дрейф — только по `ENGINE_FILES`** (`gate.engine_digest`,
  `gate.verify_engine_integrity`, `setup_flow.engine_digest`, `engine_marker_problem`,
  `engine_drift`): лишний `.py` в `.pipeline/` не меняет `ENGINE.sha256` и не считается
  расхождением; пропавший файл списка — ошибка с именем файла (`нет файла движка: <имя>`),
  а не «движок изменён после установки». Легаси-установка без маркера по-прежнему не поломка.
- **Правила A6–A8 против ложных находок** (`engine/analyze.py`): не считаются путями флаги
  CLI, присваивания и подстановки (`X=…`, `${HOME}/dist`), адреса пакетов
  (`@scope/pkg@ver`), плейсхолдеры (`<n>`, `…`); повтор пути на той же строке шага
  печатается один раз; относительный путь разрешается от рабочего каталога шага
  (`cd landing` переносится на следующие сегменты и команды) и одновременно от корня
  проекта — находка только если путь не сошёлся ни в одном прочтении; объявлением
  считается не только «Файл:», но и упоминание в «Работе» и «Готово», а хвост-маска
  (`<n>`, `**`) объявляет свой каталог. Замер на плане 34 живого проекта: A7 30 → 2.

### Тесты

- `tests/test_plan_lint_gates.py` — плюс восемь случаев A6–A8 через `cli.cmd_plan`: дедуп
  пути в строке, токены-не-пути (флаг, `--ключ=значение`, `${HOME}/dist`, `@scope/pkg@ver`),
  каталог шага после `cd`, объявление в «Готово», глоб-префикс `docs/x/**`, объявление
  в «Работе», настоящая находка (`tests/нет_такого.py`) и `cd` в несуществующий каталог.
  Существующие девять не менялись.
- `tests/test_doctor_drift.py` — лишний `.py` не дрейф и не в маркере; пропавший файл
  списка назван в `engine_marker_problem`; `cli.cmd_doctor` на каталоге с лишним `.py`
  возвращает 0 и печатает `ИТОГ: OK`.
- `tests/engine/test_engine_integrity.py` — фикстура `engine_dir` собирает полный набор
  имён `ENGINE_FILES`; `test_new_file_changes_digest` заменён на «лишний `.py` хеш не
  меняет», добавлены «пропавший файл движка назван по имени» и «копия без половины движка
  с маркером — не легаси»; `test_vendored_file_list_matches_engine_dir` сверяет состав
  списка в движке, в `setup_flow` и в `engine_kit` с содержимым каталога движка.
- `tests/engine/engine_kit.py` — третья копия списка убрана, берётся из `engine/config.py`.

## 0.26.0 — 14.11.2026

**Сходимость ревью плана.** Ревью плана перестаёт зависеть от пересказа в отчёте: находки
живут в реестре, вердикт считается по нему, а объём правки плана ограничен.

### Добавлено

- **Реестр находок плана** (`engine/gate.py`): файл `plan-N-findings.md` рядом с отчётом
  ревью плана, путь выводится из `paths.reviews` (`plan_findings_path`), второй раз путь не
  собирается. Шапка таблицы — `ID | Шаг | Класс | Находка | Что сделать | Статус`
  (`FINDINGS_HEADER`), ID вида `F1`, классы — `замысел`, `двусмысленность`,
  `формат-стража`, `гейт-исполнение`, `стиль` (`FINDING_KINDS`), статусы — `открыто`,
  `закрыто`, `не блокирует`. Битый реестр — `GateError` с адресом файла и требованием к
  строке, а не «находок нет»: иначе ревью проходит по пустому списку.
- **Пред-гейт гейтов плана** (`engine/analyze.py`, коды A6–A8): каталог вывода не создан,
  путь не существует и не объявлен, `cd` в несуществующий каталог. Живёт в `plan --check`
  и в `doctor --plan` каналом предупреждений: утверждение плана не блокирует, но автор
  видит невыполнимый гейт до исполнения шага, а не после падения.
- **Требования стража P1–P4 в `plan --check`** (`cli.py`, `doctor.py`): автор плана видит
  ровно те требования, по которым страж заворачивает план до ревью; раньше о них узнавали
  из карточки правок.

### Изменено

- **Вердикт ревью плана считается по реестру** (`gate.py:_plan_review_decision`): блокирует
  только статус `открыто`; класс ничего не блокирует, он выбирает маршрут. Расхождение
  вердикта с открытыми блокирующими находками называется вслух, а не сглаживается. Реестра
  нет (старый проект) — вердикт читается из отчёта, как раньше.
- **Заморозка находок с круга 2**: в теле карточки ревью ревьюеру сказано, что новые
  находки принимаются только по строкам, которые изменила последняя правка плана. Иначе
  каждый круг приносил новые темы, и ревью плана не сходилось.
- **Находки класса `гейт-исполнение` не держат план**: уходят в карточку шага блоком
  «проверить при исполнении» (`step_execution_findings`) — их предмет проверяется на живом
  коде, а не на плане.
- **Лимит расширения плана** (`pipeline.json:max_plan_growth`, умолчания 10 % и 400 знаков
  на закрытую находку; `gate.py:plan_growth_report`): допуск — меньшее из двух границ,
  `allowed = min(percent_cap, per_finding_cap)`. Превышение даёт owner-стоп с цифрой
  «было → стало»; текст плана не урезается молча.

### Тесты

- `tests/test_plan_review_verdict.py` (10) — вердикт по реестру: блокирует только `открыто`,
  расхождение называется, легаси-путь по отчёту.
- `tests/test_plan_review_progress.py` (5) и `tests/test_plan_fix_growth.py` (7) — маркеры
  кругов, бюджет правок, допуск роста и owner-стоп.
- `tests/test_plan_lint_gates.py` (9) и `tests/test_plan_check_cycle.py` (6) — коды A6–A8 и
  требования стража в `plan --check`.
- `tests/engine/test_plan_review.py` (28) — к прежним случаям добавлен вердикт по реестру.

## 0.25.10 — 13.11.2026

### Исправлено

- **Заказ карточки доказывается бордой, а не выводом CLI** (`engine/gate.py`):
  `_create_card` сверяет напечатанный id с базой (`_card_visible`: 6 попыток по 0.25 с) и
  падает `GateError` с ключом, бордой и адресом базы. Раньше id из вывода считался
  доказательством, и при сбое записи план уходил в простой: «карточка в ready»/«работы
  нет» навсегда, а в журнале тиков — «заказано». Живой случай: карточка правок 7-S1
  держала план 72 минуты (13.11.2026).
- **Мигающий `test_prompt_fix_rounds_exhausted_stops`**: помощник `complete()` в тестах
  движка закрывал карточку пустым `UPDATE` и молча терял круг правок — тест падал позже
  и не на том шаге. Теперь пустой апдейт — `AssertionError` с ключом; заглушка борды
  пишет с `busy_timeout` 15 с, а не падает «database is locked» под нагрузкой.

### Изменено

- **Шаблоны карточек не подсказывают `-q` и учат прогонам по частям** (`step_card_body`,
  `fix_card_body`, роль `pipeline-next-step`): сначала точечные тесты затронутых файлов,
  полный прогон — один раз перед коммитом; второй `-q` при `-q` в `pytest.ini` скрывает
  итог. Полный прогон этого репозитория идёт 22 минуты, и круг правок с двумя прогонами
  стоил полутора часов простоя.

### Тесты

- `tests/engine/test_lost_card.py` — заказ без строки на борде даёт `GateError` с ключом
  (заглушка `PIPELINE_STUB_LOST_CREATE=1` печатает id, но не пишет карточку), обычный
  заказ проходит только потому, что карточка видна по ключу, пустой `complete()` — отказ.
- `test_prompt_review.py` и `test_step_card.py` — без изменений текстов, зелёные.

## 0.25.9 — 12.11.2026

### Исправлено

- **Панель не отваливается из-за второго экземпляра** (`autostart._cmd_text`): цикл
  автозагрузки спрашивает `/api/health` и не поднимает второй сервер, если живая панель
  уже отвечает. Раньше каждый повтор давал «порт занят» (код 1), цикл молотил перезапуски
  каждые 10 с, а в браузере это выглядело как `ERR_CONNECTION_REFUSED` вместо пульта.
  Сценарий пишется с CRLF — на одиночных `\n` cmd.exe срывается на разборе
  («'10' is not recognized») и не запускает панель вообще.
- **`install.ps1` не советует удалять ссылку профиля**: `profiles/<профиль>/plugins/step_pipeline`
  обычно junction на общий пакет, через который Hermes как раз и читает плагин. Теперь
  ссылка распознаётся (`ReparsePoint`) и сообщение говорит «удалять не нужно».

### Изменено

- **`--hold`/`--unhold` не принимают шаг, которого нет в плане** (`engine/gate.py`):
  опечатка больше не оседает в состоянии плана. Путь один для CLI и команд бота
  (`hold_state_change`): номер сверяется с шагами плана, отказ — код 2 и причина в stderr
  (панель показывает её тостом). Повторный `--unhold` того же шага остаётся допустимым,
  а план без разобранного раздела шагов проверку пропускает — иначе команда ломалась бы
  там, где проверить нечего.

### Тесты

- `test_hold_refuses_step_absent_from_plan`, `test_cli_hold_refuses_unknown_step`,
  `test_unhold_of_released_step_stays_allowed` — отказ не создаёт состояние, повтор
  идемпотентен.
- `test_windows_enable_creates_task_and_hidden_scripts` проверяет пробу `/api/health`
  в сценарии автозагрузки и CRLF в файле.

## 0.25.8 — 12.11.2026

### Исправлено

- **`act()` в панели снова отдаёт промис** (`ui/index.html`): «Допуск», «Снят допуск» и
  «Сохранить Telegram» ждут окончания действия, а получали `undefined` — кнопки падали с
  `TypeError: Cannot read properties of undefined (reading 'then')`, карточка шага не
  перечитывалась. Отказ движка («план 2 не найден») при этом выглядел как поломка панели,
  хотя это был обычный ответ 400 с причиной в тосте.
- **Карточка шага перечитывается и после отказа** (`.finally` вместо `.then`): причина
  отказа — тоже новость для панели, оставлять её с прежним состоянием нельзя.
- Тест `test_index_act_returns_promise` держит инвариант: `act` возвращает цепочку, а
  `stepAction` перечитывает шаг в любом исходе.

## 0.25.7 — 12.11.2026

### Изменено

- **`hermes pipeline plan --check` показывает предупреждения линтера** (`!`-строки и
  счётчик в итоге): Л21 про уехавший адрес и пропавший анкор не печатался вообще, кроме
  `doctor` и установки. Итог читается как «ошибок нет, предупреждений 2» — план при этом
  утверждается: адрес не держит стоп.

## 0.25.6 — 12.11.2026

### Добавлено

- **Линтер плана ловит уехавшие адреса** (`plan_lint._ref_warnings`, Л21): ссылка
  `файл.py:12-34` в существующем файле не должна выходить за его конец, а `файл.py#ANCHOR`
  — ссылаться на отсутствующий комментарий `# ANCHOR`. Это та дырка, которую закрыло
  грубое ревью плана (0.25.5): раньше адресные расхождения приносил ревьюер — за целый
  круг правок, теперь их показывает линтер на `plan --check`, `plan --accept` и в
  `doctor`. Имя движка без каталога ищется в `.pipeline/`, затем в `step_pipeline/engine/`;
  файл, которого нет, не проверяется — план вправе ссылаться на то, что создаст шаг.

  Канал — **предупреждения**: адрес не повод не утверждать план. Владельцу нужен один
  способ снять стоп, и номер строки в него не входит.

## 0.25.5 — 12.11.2026

### Изменено

- **Ревью плана проверяет замысел, а не текст** (`plan_review_card_body`, роль
  `pipeline-plan-reviewer`, `docs/PLAN-FORMAT.md` §11.1). План 6 сжёг пять кругов ревью на
  придирках, которые не мешают выполнить ни один шаг: номера строк в коде (разъезжаются от
  любой правки движка), арифметика суммы тестов по шагам, имена внутренних функций. Теперь
  в карточке ревью и в роли три блока: чек-лист замысла, «НЕ НАХОДКИ» (номера строк,
  арифметика тестов, имена функций, формулировки — не блокируют и не идут в вердикт) и
  «Блокирует только то, из-за чего шаг нельзя выполнить». Гейт шага требует команду, а
  число названо ориентиром и сверяется при исполнении шага. Находка — номер шага и путь
  файла, без номеров строк; находки, закрытые в прошлом круге, повторно не поднимаются.
- **Карточка правок нумерует круг по эпохе переутверждения** (`gate.py`, `create_plan_fix`):
  заголовок и тело брали номер из ключа, который нумеруется по всем правкам за жизнь
  плана, — после переутверждения карточка читалась как «круг 5 из 4». Ключ остался прежним
  (идемпотентность), а «круг 1 из 4» в заголовке теперь совпадает с решением стража.
- **Правка плана правит только находки**: в карточке правок прямо сказано не переписывать
  план целиком и не пересчитывать номера строк и суммы тестов, если находка не об этом.

## 0.25.4 — 12.11.2026

### Исправлено

- **`plan --accept` снова разблокирует план после исчерпания кругов ревью** (`plan_accept._unchanged`):
  страж подтверждает правленый план наследованием (`gate.inherit_approval`, поле
  `inherited`), сохраняя старую метку `review_reset_at`. Дальше явный `--accept` видел
  совпадение sha и отвечал «уже утверждён — ничего не изменено», метка бюджета кругов не
  обновлялась: владелец получал owner-стоп «круги правок исчерпаны (4 из 4)», из которого
  нет выхода ни одной командой. Теперь утверждение по унаследованной записи переписывает
  её через `_write_approval` (свежий `review_reset_at`, без `inherited`) и отвечает
  «переутверждён владельцем: бюджет кругов ревью начат заново». Живой случай: план 6 —
  правка плана в 16:2x, тик в 16:30 молча подтвердил новую версию, `--accept` был пустышкой.

## 0.25.3 — 12.11.2026

### Исправлено

- **`doctor` больше не требует обновления на ровном месте** (`setup_flow.copy_engine`):
  сверка «файл уже такой же?» шла по тексту, а `read_text` съедает CRLF — копия движка с
  виндовыми переводами строк считалась идентичной и не перезаписывалась, тогда как
  `doctor` сравнивает байты и показывал «движок: копия расходится с плагином при равной
  версии (registry.py, scout_report.py)». Теперь сравнение по байтам: такая копия
  перезаписывается при первом же `setup --upgrade`, и дрейф закрывается навсегда.

## 0.25.2 — 12.11.2026

### Исправлено

- **Каждый `REQUEST_CHANGES` по плану снова даёт карточку правок** (`gate.py`,
  `_plan_review_decision`): правка заказывалась только когда карточек правок в эпохе нет
  вовсе, поэтому второй отказ ревьюера давал не вторую правку, а ещё одно ревью того же
  текста плана. План 6 прожил ровно это: ревью (14:00) → правки (14:09) → ревью (14:30) →
  страж снова заказал ревью, sha плана не менялся. Теперь бюджет считается по карточкам
  правок: `REQUEST_CHANGES` заказывает круг правок, пока не исчерпан `max_fix_rounds`
  (конституция п.4), и только после лимита ставит owner-стоп с находками. Живой проект с
  `max_fix_rounds: 4` получает четыре круга правок, а не четыре ревью одного текста.
- **Номер круга правок виден в карточке**: тело правки пишет «круг 2 из 4» вместо «круг 1»
  в каждой карточке, тело ревью объясняет лимит, а не «второй отказ уходит владельцу».
- **Умолчание `max_fix_rounds` = 2 осталось**, но ключ теперь честно управляет обоими
  бюджетами — правками шага и кругами правок плана.

## 0.25.1 — 12.11.2026

### Исправлено

- **Обновление ролей больше не удаляет файлы проекта внутри роли** (`copy_roles`):
  `setup --upgrade` приводил роль к версии плагина через `rmtree`, поэтому файлы, которые
  проект дописывал сам (шаблон `templates/task-prompt.md`, на него ссылается `SKILL.md`
  роли `agent-prompt-authoring`), исчезали при каждом обновлении — на 0.13.0 их
  восстанавливали из бэкапа руками, на 0.25.0 история повторилась. Теперь вендоринг
  касается только поставленных плагином файлов: свои файлы роль сохраняет, а в выводе
  появляется строка «сохранены файлы проекта».
- **Роль не переписывается, если плагин ничего нового не принёс**: сравнение «до/после»
  шло по всему каталогу, и любой файл проекта вызывал `rmtree` с бэкапом на каждом
  `--upgrade`. Сравнение — только по файлам плагина.

## 0.25.0 — 12.11.2026

### Добавлено

- **Кнопка «Остановить после шага» в шапке панели** (`step_pipeline/panel_pause.py`):
  один жест на весь реестр, а не на проект. Каждому открытому плану каждого проекта
  ставится owner-стоп-флаг движка (`gate.py --stop --plan N`), поэтому текущий шаг
  доводится до конца, а следующий не начинается. Когда флаги стоят у всех планов,
  кнопка становится **«Запустить всё»** и снимает ровно свои флаги (`--resume`);
  флаги инцидента не трогаются — их снимает страж.
- **Жест идёт в фоне**: `gate.py --stop` берёт блокировку тика, а её держит идущий шаг
  (до получаса), поэтому HTTP-ответ возвращается сразу (`started: true`), состояние
  считает воркер, а кнопка показывает «Пауза выполняется…» (`pause.working` в снимке).
  Второй жест во время работы отклоняется с 409: два потока дрались бы за блокировку
  движка. Таймаут ожидания — `STOP_TIMEOUT` (1900 с), иначе стоп убивался бы ровно
  тогда, когда нужен сильнее всего.
- **Состояние кнопки переживает перезагрузку**: жест записывается в реестр панели
  (`projects.json`, ключ `pause`: время, проекты, планы), а подпись считается из
  стоп-флагов и борд. Страница ничего не запоминает сама.
- **Пуш «Все проекты на паузе»**: фоновый сторож панели (`watch_pause`, шаг 10 с) ждёт,
  пока закроется последняя карточка в работе, и отправляет сообщение в Telegram-канал
  проектов (адреса дедуплицируются по токену и чату) плюс всплытие в браузере на
  переходе «не все» → «все на паузе». Отметка доставки лежит в маркере: перезапуск
  панели не повторяет сообщение.
- **Автозагрузка панели** (`step_pipeline/autostart.py`) и чекбокс «запускать панель при
  входе в систему» в настройках: Windows — задача планировщика `Pipeline_Panel` (ONLOGON)
  со скрытым запуском через `wscript` и циклом перезапуска, Linux — запись в
  `~/.config/autostart`, macOS — LaunchAgent. Состояние читается с системы; уже
  включённая автозагрузка не перезаписывается.
- Строка состояния паузы над таблицей проектов: «Все проекты на паузе с ЧЧ:ММ» либо
  «ждём закрытия текущего шага» с перечнем проектов, где ещё идут карточки.
- Тесты: `tests/test_panel_pause.py` (жест, пересчёт состояния, инцидентные флаги,
  снимок и разметка), `tests/test_autostart.py` (linux/macOS-файлы, задача Windows на
  фейковом `schtasks`, идемпотентность, отказ при порте 0).

### Исправлено

- **Простаивающий идущий план наследует утверждение на тике** (`gate.py`):
  `ensure_approval` вызывался только внутри `run_gate`, а план с шагом в работе
  простаивает (`idle`) и до `run_gate` не доходит. Запись утверждения оставалась со
  старым sha, панель вечно показывала «изменён после утверждения», а кнопки «Утвердить»
  не было — у начатого плана нет блокировки утверждения. Наследование перенесено в
  `tick()` перед `decide`; ветка `--plan N --run` по-прежнему проходит через `run_gate`.
  Тест: `tests/engine/test_approval_inherit_idle.py`.

## 0.24.0 — 11.11.2026

### Добавлено

- **Прогресс шага в панели** (`step_pipeline/progress.py`, ключи `progress` в снимке и
  `progress`/`tiles` в `/api/step`): процент шага по каноническому пути
  постановка → исполнение → ревью → журнал, полоса и процент в плитке каждого этапа,
  отдельный отрезок на каждый круг правок. Процент считается из карточек борды, ничего
  нового в состояние не пишется, старые проекты работают без миграции.
- **Веса этапов учатся**: когда в плане набралось `ui.progress.min_samples` (по умолчанию
  3) замеров длительности этапа, веса пересчитываются по медианам, иначе берутся
  умолчания 10/55/25/10 (журнал — из конфигурации). Основа весов видна в подсказке.
- **Счётчик находок ревью на плитке «Ревью»**: `REQUEST_CHANGES · 3 находки · 1 блокир.`
  по разделу «Находки» отчёта шага (классы уже разбирались для экрана «Шаг»). Раздел не
  разобран — на плитке «?», а не ноль: ноль читался бы как «чисто».
- **Остаток времени**: сумма медиан оставшихся этапов плюс открытые круги правок, с вилкой
  по квартилям. Меньше порога замеров — оценка без вилки и с пометкой «грубо»; замеров
  нет — оценки нет вовсе (пустая строка вместо выдуманного числа).
- Колонка «Прогресс» в таблице шагов (полоса, процент, остаток, бейдж находок), сводка
  «план · закрыто/всего · процент · осталось» над потоком, те же плитки на экране «Шаг».

### Изменено

- Плитки этапов больше не собираются на странице (`stageOf` удалён): их отдаёт снимок,
  чтобы правила процентов не жили в двух местах.
- Новая секция `ui.progress` в `pipeline.json` (шаблон дополнен): `learn`, `min_samples`,
  `weights`. Движок её не читает — только панель.
- Тесты: `tests/test_progress.py` (17 проверок формул: веса, доли, круги, ETA, находки,
  очередь карточки) и пять интеграционных проверок снимка/экрана шага в
  `tests/test_ui_server.py`, включая разбор журнала с заголовком после номера шага.

## 0.23.0 — 11.11.2026

### Добавлено

- **Golden-вердикты** (`tests/engine/golden/`): семь зафиксированных состояний проекта
  (шаг без постановки, постановка на месте, шаг выполнен, ревью APPROVE, ревью
  REQUEST_CHANGES, `Риск: high`, план без утверждения) и записанный вердикт стража рядом
  с каждым. Раннер поднимает настоящий `gate.py` на копии движка из репозитория, приводит
  к заглушкам время, пути, sha и идентификаторы карточек и сравнивает результат с эталоном
  по путям (`ticks[0].action`, `cards[1].status`). Перезапись после осознанного изменения
  поведения: `GOLDEN_UPDATE=1 python -m pytest tests/engine/test_golden_verdicts.py`.
  Зачем: у `gate.py` 4907 строк и ~18 % непокрытых ветвей (Telegram-диалог, стопы,
  риск-допуск) — «поведение не меняется» было обещанием, теперь это проверка.
- **Дрейф копии движка видит `doctor`**: сверка `ENGINE.sha256` и — при равной версии —
  побайтовое сравнение `.pipeline/*.py` с движком плагина (`setup_flow.engine_marker_problem`,
  `setup_flow.engine_drift`). Расхождение — проблема с кодом возврата 1 и подсказкой
  `hermes pipeline setup --upgrade`, а не заметка: прецедент 02.11.2026 — копия и плагин
  несли разную логику при одинаковом `VERSION`.
- **Флаг `STEP_PIPELINE_DEBUG=1`**: подавленные исключения говорят в stderr, по умолчанию
  тишина (stdout движка читают cron-лог и панель). Хелперы — `config.debug_note` в движке
  и `project.debug_note` в плагине; предикат продублирован намеренно, плагин не импортирует
  движок, согласие стережёт тест.
- `requirements-dev.txt` (pytest, coverage, ruff) и `ruff.toml` — линтер разработки
  (`ruff check .`), в CI не блокирует. Набор правил узкий: E4/E7/E9 и pyflakes.

### Изменено

- **Пороги покрытия подняты**: `gate.py` в CI — `--fail-under=78` (было 55 при фактических
  83 %), общий `fail_under = 78` в `.coveragerc` (было 75 при фактических 82 %). Прежний
  порог по `gate.py` пропускал падение покрытия на 28 пунктов, то есть не защищал ничего.
  Запас в 4–5 пунктов оставлен на разницу платформ: на Linux часть платформенных ветвей
  не исполняется.
- Тесты: `tests/engine/test_golden_verdicts.py` + `tests/engine/golden_kit.py`,
  `tests/test_doctor_drift.py`, `tests/test_debug_note.py` (включая AST-страховку от
  возврата молчаливых `except`), расширен `tests/engine/test_engine_integrity.py` —
  согласие двух реализаций `engine_digest` и совпадение `ENGINE_FILES` с каталогом движка
  (иначе новый модуль движка не доедет до проекта и cron получит ImportError).

### Исправлено

- Молчаливые `except Exception: pass` в `tg_status`, `prompt_section._session_cwd` и
  `ui_server.act_update` — теперь сообщают о себе в debug-режиме.
- Мёртвый код, найденный ruff: неиспользуемые импорты (`cli`, `snapshot`, `step_card`),
  бесцельные локальные переменные в `gate.py` и `setup_flow.py`, тень `field` в
  `smoke_cause`, однобуквенное `l` в `next_step.git_state`.

## 0.22.1 — 11.11.2026

### Исправлено

- **Закрытие шага больше не сбрасывает утверждение плана и вердикт его ревью.** Журнал
  выполнения живёт внутри файла плана, поэтому запись строки (`открыт` → `ЗАКРЫТ`) меняла
  sha256 файла: страж считал, что план правился после APPROVE, и заказывал новый круг
  ревью плана. У плана 1 проекта `second-demo` так набралось одиннадцать кругов, причём
  большая часть — из-за строки журнала, а не из-за правок. Теперь сравнения идут по
  **версии плана** — `approval.plan_version_sha`: sha256 файла с нормализованным журналом
  (строки таблицы журнала заменены заглушкой, шапка таблицы и остальной текст остаются).
  Запись утверждения получает поле `version_sha256` (`plan_accept._write_approval`,
  наследование — `gate.inherit_approval`), по нему же считается «план изменён после
  утверждения». Сырой `sha256` остаётся в записи, легаси-записи и отчёты с меткой по
  сырому хэшу принимаются, пока файл не правился — обратная совместимость сохранена.
- **Метка версии в отчёте ревью плана считается командой, а не `sha256sum`.** Карточка
  ревью плана теперь требует `python .pipeline/gate.py --plan-version-sha <план>`; флаг
  печатает ту же метку, что ждёт страж. Метрики (`stats.py`) считают свежесть вердикта по
  той же нормализации, без второй копии логики.
- Тесты: `tests/engine/test_plan_version.py` — закрытие шага вердикт не старит, правка
  шага старит, запись с `version_sha256` переживает закрытие, легаси-запись и легаси-метка
  работают как раньше, `--plan-version-sha` печатает метку, карточка называет команду.

## 0.21.2 — 10.11.2026

### Исправлено

- **Формальное расхождение отметки версии больше не роняет конвейер.** Страж принимал
  вердикт ревью постановки только при точном совпадении `recon_commit` отчёта и шапки
  постановки. Ревьюер регулярно пишет в отчёт sha текущего HEAD (иногда короткий) вместо
  sha постановки — страж вставал «не про эту версию» (инцидент 09.11.2026, план 29 шаг
  R1-C: 8.5 часа простоя). Теперь при расхождении отметок вердикт принимается, если:
  текст постановки на коммите из отчёта совпадает с текущим файлом (`prompt_text_same`,
  переводы строк приводятся к LF) или обе отметки указывают на один коммит — короткий
  sha против полного (`prompt_marker_same_commit`). Подмены нет: вердикт, написанный про
  переписанную постановку, находит на своём коммите другой текст и по-прежнему
  останавливает. Обе сверки считаются в `build_ctx` (`prompt_marker_text_same`,
  `prompt_marker_same_commit`) и только при реальном расхождении отметок — на обычном
  тике git не вызывается. Тесты: `tests/engine/test_prompt_marker.py`.

## 0.21.1 — 10.11.2026

### Исправлено

- **Круг правок плана больше не схлопывается в уже закрытую карточку.** Ключ правки
  (`planloop:<план>:planfix:<N>`) считался по номеру круга ревью; после переутверждения
  (0.21.0 сбрасывает бюджет кругов) круг снова 1, ключ `planfix:1` занят выполненной
  карточкой, а `hermes kanban create` идемпотентен и возвращает её как «созданную».
  Страж писал «выполнено» каждые 10 минут, план не правился (живой пример: `second-demo`,
  тики 20:01–20:43, шесть одинаковых записей об одной и той же карточке).
  Теперь номер в ключе — следующий свободный по уже созданным правкам плана.

- **Наследование записи утверждения сохраняет `review_reset_at`.** Правка плана меняет
  файл, и страж переписывает запись утверждения (`inherited`); прежний код собирал её
  заново и терял метку переутверждения. Бюджет кругов ревью снова считался за всю жизнь
  плана, и первая же автоматическая правка давала owner-stop «второй REQUEST_CHANGES»,
  не показав поправленный план ревьюеру (живой пример: `second-demo`, план 1, 21:21:05).
  Теперь прежние поля записи переносятся, обновляются только sha256/время/признак.

### Добавлено

- **Тревога владельцу, когда конвейер завис.** Сообщение начинается с
  «ВНИМАНИЕ!!! Требуется починить конвейер.» и содержит: что случилось, доказательства,
  что сделать и какие команды выполнить. Срабатывает на: повтор одного и того же
  действия N тиков подряд (`notify.stuck_repeats`, по умолчанию 3), заказ, вернувший
  уже закрытую карточку, стоп-флаг (инцидент или решение владельца), сбой тика и
  несовпадение движка с маркером целостности. Раньше последний случай молча выходил
  с кодом 3 — уведомления не отправлялись вовсе. Одна тревога на причину в час
  (отметки в `<state_dir>/attention.json`).
- Уведомление о сбое тика тоже идёт этой формой, а не строкой «⛔ сбой тика».

### Изменено

- Бюджет кругов ревью плана читается из `max_fix_rounds` проекта (умолчание 2):
  владелец может разрешить больше автоматических правок, не трогая код.
- Тестовый `hermes` (stub) дедуплицирует карточки по `idempotency_key`, как настоящее
  ядро: без этого класс ошибок «занятый ключ вернул done-карточку» тестами не ловился.

## 0.22.0 — 10.11.2026

### Исправлено

- **Утверждение плана видно в панели.** Состояния плана (`идёт`, `остановлен`, `закрыт`,
  `не ведётся`) описывают конвейер, а не утверждение, поэтому после нажатия «Утвердить»
  на экране ничего не менялось: бейджа «утверждён» не существовало. `plan_view` теперь
  отдаёт отдельное поле `approval` (`state`, `label`, `approved_at`, `block`, `ok`), а
  строка плана показывает второй бейдж: «утверждён», «изменён после утверждения» или
  «не утверждён». Утверждённый, но ждущий ревью план виден как «идёт + утверждён».
- **Черновик утверждённого плана больше не выглядит вечным черновиком.** `_accept_existing`
  намеренно не переносит черновик (действует файл в каталоге планов), а планировщик пишет
  черновик заново — и в блоке «Черновики планов» он висел с кнопкой «Утвердить», нажатие
  на которую отвечало «уже утверждён — ничего не изменено». Симптом на `second-demo`: план 1
  утверждён, а панель показывает «черновик». Теперь `plan_accept.list_drafts` отдаёт
  `approved`, `approved_at`, `changed`, `draft_differs`, панель рисует «утверждён» без
  кнопки и подсказывает, если текст черновика разошёлся с утверждённым планом.
- Тесты: `test_plan_row_carries_approval_label`, `test_plan_row_marks_changed_plan`,
  `test_list_drafts_marks_approved_draft`, `test_list_drafts_sees_changed_plan`.

## 0.21.0 — 10.11.2026

### Исправлено

- **Джобы конвейера заводятся при обновлении движка, а не только при установке.**
  Мастер ставит три cron-джобы (страж, приём команд бота, автообновление), но
  `setup --upgrade` их не трогал, а признаком «cron есть» считал метку
  `.pipeline/cron.json`. У проекта, поставленного до появления метки или с `--no-cron` в
  старой версии (отказ тогда нигде не записывался), джоб не было — и обновление движка
  это «уважало»: страж заказывает карточки, а исполнять их некому, конвейер стоит при
  полностью «поставленном» проекте.
  Теперь: `--no-cron` пишет отказ в метку (`skipped: true`), `ensure_cron_all` заводит все
  три джобы одним входом, а `setup --upgrade` проверяет джобы каждый раз — кроме случая,
  когда владелец отказался явно. Живой пример: `second-demo` — план утверждён, движок
  0.20.1, джоб нет, шаги не двигаются.
- `refresh_tick_script` убран: его работу делает `ensure_cron_all` (обновляет тик-скрипт и
  проверяет все джобы, а не только страж).
- Тесты: отказ `--no-cron` записывается в метку; обновление заводит джобы проекту без них;
  обновление не отменяет явный `--no-cron`.

### Исправлено (план 1 в second-demo)

- **Переутверждение плана владельцем открывает новый бюджет кругов ревью.** Бюджет
  `PLAN_REVIEW_MAX_ROUNDS` считался по числу карточек ревью за всю жизнь плана, поэтому
  после owner-stop («второй REQUEST_CHANGES — решает владелец») правка плана ничего не
  меняла: следующий тик упирался в те же исчерпанные круги и ставил тот же стоп. Тупик:
  владелец правит план по находкам, а конвейер к нему не возвращается.
  Теперь `plan --accept N` пишет в запись утверждения `review_reset_at` — момент явного
  решения, и бюджет считается только по карточкам, созданным после него. Сброс не
  бесплатный: он требует действия владельца, поэтому цикла «правка → ревью → правка» сам
  по себе не заводит.
- Вердикт ревью, написанный про прежнюю версию плана, больше не превращается в карточку
  правок: если владелец переутвердил план после последней карточки ревью, страж заказывает
  свежий круг ревью (правки относились к старому тексту). Проверка стоит после проверки
  «отчёт обновлён после карточки» — устаревший отчёт по-прежнему даёт стоп, а не круг.
- Тесты: `test_reapproval_after_owner_stop_opens_new_review_round`,
  `test_reapproval_resets_review_budget`; `plan_accept` пишет `review_reset_at`.

## 0.20.1 — 10.11.2026

### Исправлено

- Панель не подставляла `.env` профиля проекта в окружение движка. Движок берёт токен
  уведомлений из окружения процесса (`notify.token_env`), а файл читают только `doctor`
  и сам `hermes -p <профиль> …`; панель запускается задачей планировщика без профиля
  проекта. Симптом: токен лежит в `profiles/<профиль>/.env` и `getMe` по нему отвечает,
  а тик из панели уведомлений не шлёт (`token_set: false` в снимке), и наоборот — чужой
  `STEP_PIPELINE_TELEGRAM_*` из окружения сервера уводит уведомления проекта чужому боту
  (в том числе в основной канал Hermes). Теперь `project.run_engine` кладёт `.env`
  профиля драйвера проекта между окружением процесса и `extra_env`: у каждого проекта в
  одной панели свой бот, а явный `extra_env` остаётся сильнее файла.
- Панель — обычный процесс Hermes (`hermes pipeline ui`), поэтому в её окружении лежит
  `.env` *её* профиля: вместе с токеном туда попадает `STEP_PIPELINE_TELEGRAM_API_BASE` —
  прокси основного бота. Токен проекта, отправленный через чужой прокси, давал
  `HTTP 404 от Telegram`. Теперь `project.engine_env` вычищает переменные канала
  (`STEP_PIPELINE_TELEGRAM_*`, `TELEGRAM_API_BASE_URL`) из окружения и берёт их только из
  `.env` профиля драйвера проекта: у проекта без своего токена уведомления выключены, а не
  уходят чужому боту.
- `telegram.api_template`/`get_me`/`send_message`/`validate_chat` принимают `env` проекта,
  поэтому панель (тест уведомлений, зеркало ленты), `doctor` и `pipeline notify-test`
  ходят каналом проекта, а не каналом оболочки. Проверено на живой панели: тест
  уведомления из UI отдаёт `ok` и приходит от бота проекта.
- Разбор `.env` сведён к одному месту (`project.read_env_file`, кэш по mtime);
  `setup_flow.env_values` и `doctor` читают им же, поведение мастера не менялось.
- Тесты: `tests/test_project_env.py` — файл профиля сильнее окружения, чужие переменные
  канала вычищаются, `extra_env` сильнее файла, профиль без `.env` оставляет проект без
  уведомлений, проект без `profiles.driver` ничего не подставляет, снимок видит токен из
  файла, разбор `export`/кавычек/пустых значений.

## 0.20.0 — 10.11.2026

### Исправлено

- Цикл «план → разведка → правка плана → ревью плана → утверждение» не замыкался.
  Разведка проведена, а план её не учёл — страж каждый тик отвечал `idle` («правка по
  разведке не оформлена»), карточки не заказывались, и владелец правил план руками.
  Теперь в этом месте заказывается карточка правки плана по разведке: пока она не
  закрыта — простой с её id, упавшая карточка — инцидентный стоп с причиной, закрытая —
  следующий тик читает план заново. Бюджет — два круга на план, дальше стоп владельца с
  находками P1-P4; зацикливания нет ни при каком ответе карточки.
- Раздел «Разведка» мог ссылаться на артефакт чужого плана и проходить проверку (план 1
  ссылался на `docs/research/2-prior-art.md`). Новая проверка P4 требует ссылку на
  `docs/research/<план>-prior-art.md`: ссылка на чужой файл или её отсутствие — FAIL с
  текстом «раздел ссылается на <файл>, а артефакт плана — <файл>». P4 входит в
  `can_review` и в тело карточки правки.
- Причина простоя плана, изменённого после утверждения, несёт готовую команду:
  «план изменён после утверждения — переутверди: `hermes pipeline plan --accept N`».
  Утверждение остаётся владельческим: запись после правки карточкой по разведке страж не
  наследует и не подделывает, ревью плана до переутверждения не заказывается.
- `pipeline plan --accept N` отказывал («файл уже есть и отличается содержимым»), если
  рядом с действующим планом лежал черновик прошлого круга: переутвердить правленый план
  было нельзя, и цикл запирался именно на той команде, которую просит страж. Теперь при
  наличии обоих файлов утверждается действующий план из `docs/plans/`, а черновик
  остаётся на месте и план не перезаписывает.

### Добавлено

- Плановое действие стража `create_scout_fix` (без поля `step`, как у ревью плана) —
  карточка правки плана по разведке: ключ `planloop:<план>:scoutfix:<круг>`, профиль
  `profiles.plan_fixer` (иначе драйвер), скиллы `skills.plan_fix` (умолчание
  `pipeline-plan-authoring`), лимит `runtimes.plan_fix` (умолчание `45m`). В теле —
  путь артефакта разведки, проваленные проверки P1-P4, требование вписать строку
  `Правки по разведке: N`, добавить шаг с «Интеграц…» на каждого кандидата «берём» и
  поправить ссылку раздела на свой артефакт; границы — только файл плана, без коммита.
- Тесты: 8 в `tests/engine/test_scout.py` (карточка, идемпотентность, закрытие, падение,
  два круга, старый формат, тело карточки), 4 в `tests/engine/test_plan_cycle.py` (P4),
  1 в `tests/engine/test_approval.py` (переутверждение после правки плана),
  1 в `tests/test_plan_accept.py` (переутверждение при оставшемся черновике).

## 0.19.4 — 10.11.2026

### Исправлено

- Разведка (`scout`) была ролью без профиля: движок и скилл `pipeline-scout` на месте,
  а `profiles.scout` в конфиге не появлялся, мастер заводил только постановщика и
  ревьюера. На машине без одноимённого профиля `create_scout` уходил в профиль,
  которого нет, и разведка молча не шла — установка при этом оставалась зелёной.

  Теперь мастер заводит профиль разведки клоном драйвера (`ensure_profiles`, флаг
  `--scout`, умолчание `scout`), пишет `profiles.scout` в `pipeline.json` и оформляет
  ему доверие; `setup --upgrade` заводит недостающий профиль, не меняя настроек
  существующего и не трогая конфиг проекта. `roles_from_config` знает четвёртую роль
  (когда она задана), поэтому `doctor` проверяет её доверие и сохранённый ключ наравне
  с остальными.

## 0.19.3 — 10.11.2026

### Исправлено

- `hermes pipeline setup` заводит плагин в профиле драйвера, даже если каталога плагина
  в этом профиле ещё нет: на `No plugin named 'step_pipeline'` мастер связывает профиль
  с установленным пакетом (junction на Windows, символьная ссылка на POSIX) и повторяет
  включение. Раньше во втором проекте под другим профилем команда `hermes pipeline`
  просто отсутствовала, и её запускали модулем вручную.

## 0.19.2 — 09.11.2026

### Исправлено

- Telegram и проверка обновлений больше не полагаются на хранилище корней ОС: набор
  корней берётся из `STEP_PIPELINE_CA_BUNDLE` / `HERMES_CA_BUNDLE` / `SSL_CERT_FILE` /
  `REQUESTS_CA_BUNDLE` / `CURL_CA_BUNDLE`, иначе из `certifi`. На Windows в системном
  хранилище лежат просроченные корни (DST Root CA X3 и другие), и OpenSSL строил через
  них просроченный путь для Let's Encrypt: панель показывала «✗ Telegram: сеть
  недоступна: certificate has expired» при живом сертификате сервера, а
  `hermes pipeline update` из окружения без `SSL_CERT_FILE` падал так же на
  `api.github.com`.

## 0.19.1 — 09.11.2026

### Исправлено

- Панель дочитывает тело POST перед любым ранним отказом (чужой Origin, нет метки
  панели, предпросмотр, неизвестный маршрут). Раньше сервер отвечал и закрывал
  соединение, пока браузер ещё писал тело: `WinError 10053` вместо внятного 403.
- `hermes pipeline update --check` при пустом `latest` говорит «выпусков на GitHub не
  видно» и просит `GITHUB_TOKEN`, а не печатает «на GitHub v».

## 0.19.0 — 09.11.2026

Утверждение плана из панели, README для человека и всё из 0.18.0 (отдельным тегом она
не выпускалась): автообновление из GitHub, чистка панели, установка из git без блокировки.

### Добавлено

- Панель: блок «Черновики планов» на вкладке «Обзор» и кнопка «Утвердить» у плана,
  которому нужно утверждение (`action.kind = approve`). Маршрут
  `POST /api/plan/accept` с заголовком `X-Pipeline-Panel`: проверки линтером, перенос
  черновика, запись утверждения с sha256 — тот же код, что у
  `hermes pipeline plan --accept`. Ошибки линтера показываются списком под блоком;
  в предпросмотре кнопок нет.
- `plan_accept.approve()` — исход утверждения без печати (общий путь CLI и панели);
  `plan_accept.list_drafts()` — список черновиков для снимка.
- Снимок: поле `drafts` (номер, файл, заголовок, число шагов); черновики входят в
  отпечаток кэша, поэтому новый черновик виден сразу.

### Изменено

- README переписан для человека: что происходит и зачем, установка «за пять минут»,
  первый план целиком, разбор панели и типовых проблем; технические подробности —
  ссылками на `docs/`.


## 0.18.0 — 09.11.2026

Автообновление из GitHub и чистка панели. Плагин обновляется по релизам сам (cron) или
кнопкой в панели, а установка из git больше не упирается в security-скан.

### Добавлено

- `hermes pipeline update [--check] [--json] [--timeout N]`: сравнение установленной
  версии с последним релизом GitHub, установка архива тега, прежняя копия — в
  `<hermes_home>/plugin-backups/`. Новый модуль `update.py`: сначала
  `releases/latest`, теги — фолбэк; semver-сравнение; из архива берётся только
  `step_pipeline/` (docs/tests в плагин не попадают).
- cron-джоба «План: обновление плагина (конвейер)»: раз в сутки, `--no-agent`,
  скрипт `pipeline_update.py` в профиле драйвера. Заводит мастер установки и
  `setup --upgrade` (там, где cron уже есть); `--no-cron` её не заводит.
- Панель: бейдж версии становится кнопкой «vX → vY», когда вышел релиз. Проверка
  идёт в фоне (старт панели и раз в 6 часов, снимок её не ждёт), действие `update`
  в `/api/action`, после установки — сообщение и перезагрузка страницы.

### Изменено

- Плотный вид таблиц и карточек — стандарт панели: переключатель «Компактный вид»
  убран (он менял только localStorage, а не то, что видно на экране).
- Из шапки убраны подпись «действует со следующей сессии» и отпечаток страницы
  `ui <sha>`: бейдж показывает только версию плагина.
- Фраза «действует со следующей сессии» убрана и из CLI, лога панели и ролей: режим
  читается перед каждым вызовом инструмента, поэтому смена действует сразу.
- Отсутствие cron-джобы (`setup --no-cron`) — предупреждение, а не критичная
  проблема в «Проверках»: ручной режим — осознанный выбор, а не поломка.
- `chr(...)` в `engine/gate.py` заменены на строковые литералы: security-скан читал
  сборку строк из `chr()` как обфускацию и блокировал установку из git. Заодно
  переписаны две фразы, которые скан принимал за дамп окружения.

### Исправлено

- Установка из git: `hermes plugins install <owner>/<repo>/step_pipeline` больше не
  блокируется вердиктом caution (security-скан — safe).


## 0.17.0 — 09.11.2026

Прокси Bot API: уведомления и бот-команды работают там, где `api.telegram.org` недоступен
напрямую. Адрес берётся из окружения, прокси-воркер Cloudflare — в документации.

### Добавлено

- `STEP_PIPELINE_TELEGRAM_API_BASE` — адрес Bot API для конвейера; при отсутствии
  берётся общий ключ Hermes `TELEGRAM_API_BASE_URL` (прокси шлюза подхватывается сам),
  иначе — прямой `api.telegram.org`. Читают `telegram.py` и движок (`gate.py`,
  `tg_api_base()`), чтобы уведомления и бот-команды ходили одним путём.
- `docs/TELEGRAM-PROXY.md`: скрипт воркера-релея с секретным префиксом пути, порядок
  развёртывания и проверки (`notify-test`, `doctor`).
- Раздел про прокси в README.

### Изменено

- Путь к Bot API больше не вшит в двух местах движка и в модуле уведомлений.


## 0.16.0 — 09.11.2026

Бот в Telegram отвечает целиком, показывает «печатает» и защищён от флуда.
Длинные ответы приходят несколькими сообщениями, чужие попытки видны в логе с id.

### Добавлено

- Длинный ответ агента и команды уходит несколькими сообщениями: обрезка снята,
  куски режет `split_message` по `TG_TEXT_LIMIT` (`send_answer`).
- `sendChatAction` «печатает» с обновлением, пока агент думает; сбой action не мешает ответу.
- Защита от флуда для свободного текста: `notify.commands.rate_limit` (`max` 5 за 60 с),
  состояние в `tg_rate.json`, одно предупреждение на окно; команды и `/stop` не ограничены.
- Чужие попытки пишутся в stderr с id отправителя и чата.
- Строка про защиту от флуда в `/help`.

### Изменено

- `ask_agent` больше не обрезает ответ; порог `split_message` — `TG_TEXT_LIMIT` (3900).


## 0.15.2 — 09.11.2026

Мастер первого запуска: бот опционален и по умолчанию выключен. Отказ от бота проходит без
единого предупреждения и сохраняется ключом `notify.skipped`, токен не печатается даже
маской, панель ищет chat id и владельца по `/start`, а повторный запуск предлагает замену
токена.

### Добавлено

- `notify.skipped` в `pipeline.json` — владелец осознанно выбрал «без бота»: мастер больше
  не показывает вечное «следующий шаг: telegram» (`setup_flow._telegram_fact`).
- Шаг Telegram в панели умеет искать chat id и owner id по `/start` (`values.detect`):
  только чтение, результат приходит полем `found`, запись — отдельным нажатием.
- Поле owner id и чекбокс «Подключить бота» в мастере, поле owner в диалоге «Уведомления»;
  на обоих входах пишутся три переменные, включая `STEP_PIPELINE_TELEGRAM_OWNER_ID`.
- Строка про BotFather: вебхук снимается методом Bot API `deleteWebhook`, privacy mode —
  `/setprivacy`, «кто может писать» настраивается только allowlist-ом (owner id).

### Изменено

- Вопрос «Подключить бота?» в CLI получил умолчание «нет»; отказ — допустимый выбор, а не
  предупреждение, в том числе в `ensure_commands_cron` (новый keyword-only `skipped`).
- Повторный запуск мастера предлагает заменить токен (вопрос в CLI, приглашение в панели).
- `_mask` удалён: в логе только путь к `.env`, ни токена, ни его частей.

## 0.15.1 — 09.11.2026

Карточка правки требует закрывать находку классом, а не процитированной строкой: правка
круга N перестаёт рождать находку круга N+1. Патч: меняются тексты карточек и ролевых
скиллов, решения движка те же.

### Изменено

- `gate.prompt_fix_card_body` — блок «Свип класса»: назвать класс дефекта, найти
  `search_files` все места постановки, где он встречается, править одним проходом и
  отчитаться «находка → класс → где ещё нашёл → что стало»; после правки пройти документ
  целиком, а не диффом.
- `gate.fix_card_body` — находка ревью шага тоже класс: проверить соседние вызовы, ветки
  и тесты на тот же дефект, а не только строку из отчёта.
- `pipeline-prompter` 1.2.0 — раздел «Правка постановки по ревью (круг `promptfix`)».
- `pipeline-reviewer` 1.3.0 — находка перечисляет все места одного класса; неполная
  находка закрывается по строке и сжигает бюджет `max_fix_rounds`.

## 0.15.0 — 09.11.2026

Исход идеи и ретроспектива стали частью конвейера: разведка не только «записывается» в
плане, но и решает судьбу работы, а анализатор согласованности видит расхождения плана с
артефактами до первой строки кода. Минор: поведение движка меняется (новые решения
`idle` с `plan_killed` / `plan_clarify`, новое действие `write_retro`, новый модуль в
копии движка).

### Добавлено

- `engine/analyze.py` — анализатор согласованности: A1 шаг без гейтов, A2 файл вне списка
  шага, A3 разведка без вердикта (или исход плана расходится с артефактом), A4 нет
  раздела «Разведка» у плана действующего формата, A5 ссылка на несуществующий файл.
  Запуск `python .pipeline/analyze.py docs/plans/N-x.md`: 0 — расхождений нет, 1 — есть
  находки, 2 — плана или конфигурации нет.
- `analyze.plan_decision` / `analyze.open_questions` — строка исхода из раздела «Разведка»
  и счётчик открытых ответов в `docs/research/N-questions.md`.
- `analyze.retro_text` — черновик `docs/reviews/retro-N.md`: факты закрытых строк журнала
  и три раздела для владельца («Что вышло», «Что мешало», «Что меняем в конвенциях»).
- `engine/gate`: решение `_plan_decision` — `kill` закрывает план (`idle`, `plan_done`,
  `plan_killed`) без карточек шагов и без инцидентного стопа; `needs-clarification`
  держит план (`idle`, `plan_clarify`) до ответов в артефакте уточнений.
- `engine/gate`: действие `write_retro` — после закрытия всех шагов план один раз получает
  черновик ретроспективы (идемпотентность по существованию файла).
- `engine/gate`: в `status_text` строка «Исход разведки: <исход> — <пояснение>» (или «не
  назван»): по ней владелец видит, почему план идёт или стоит.
- `docs/research/TEMPLATE-questions.md` — формат артефакта уточнений (`QUESTIONS_COLUMNS`).
- `docs/PLAN-FORMAT.md`: §5b «Исход идеи и ретроспектива», строка «анализатор» в §8,
  §11.3 «Проверки анализатора» (A1-A5 с адресами и тестами).
- `analyze.py` в `setup_flow.ENGINE_FILES` и `tests/engine/engine_kit.ENGINE_FILES`.

### Изменено

- `engine/gate`: предзаказ постановки следующего шага не заказывается поверх ожидания
  ответов (`plan_clarify`) — иначе тик делал бы работу, которую решение отложило.
- `engine/gate`: `build_ctx` считает исход, вопросы и признак отсутствия ретроспективы;
  ветка сбоя сборщика получает те же ключи пустыми.
- `engine/gate`: план без исхода (`Решение:` нет) идёт прежним порядком — legacy-планы
  поведение не меняют.

## 0.14.0 — 08.11.2026

Ревью плана стало конституционно-зависимым: вердикт обязан назвать номера пунктов
конституции проекта, иначе он не считается свежим и шаги плана не открываются. План без
строки `Конституция:` в шапке остаётся рабочим, но линтер о нём предупреждает.

### Добавлено

- `plan_lint`: канал предупреждений `warnings` в `LintResult` и функция
  `lint_warnings(path, project, settings)` — предупреждение не попадает в `problems`,
  не блокирует `plan --accept` и не меняет код возврата доктора.
- `plan_lint`: Л20 — в шапке плана нет строки `Конституция: docs/CONSTITUTION.md`.
  Строка находки — `# `-заголовок плана, `step` пустой: находка уровня плана.
- `doctor`: `Report.warnings`, в отчёте — третья группа строк «!» и заголовок
  «предупреждения»; «ИТОГ» и код возврата по-прежнему считают только проблемы.
- `setup_flow`: ветка «проблем нет» называет число предупреждений, сами они печатаются
  отдельным списком — иначе итог установки соврал бы о состоянии планов.
- `approval`: состояние ревью плана `unreferenced` — вердикт привязан к версии плана
  (`plan_sha256`), но не сослался на пункты конституции; порядок состояний
  `skipped → missing → invalid → unbound → unreferenced → stale → fresh`.
- `approval.CONSTITUTION_REF_RE`: строка `Конституция: п.N — …` (маркер списка допустим,
  номер пункта в той же строке обязателен).
- `stats`: ключ `plan_reviews_unreferenced`, состояние в `_review_state` и названное в
  подсказке плитки число непригодных вердиктов — паритет с движком.
- `engine/gate`: в карточке ревью плана — абзац об обязательной строке конституции и
  восьмой пункт чек-листа (первым, до связности шагов).
- `roles/pipeline-plan-reviewer`: чек-лист ревью плана 7 → 8 пунктов, ссылка на пункты
  конституции в формате отчёта и в приёмке роли.

### Изменено

- `docs/CONSTITUTION.md`: раздел «Как это применяется» описывает свою проверку — строку
  отчёта, состояние `unreferenced`, предупреждение Л20 и запрет правки файла шагом.
- `docs/PLAN-FORMAT.md`: §5a — обязательная ссылка ревью на конституцию и её регулярка;
  §11.1 — строка Л20; линтер проверяет Л1-Л20.

Тесты: 8 новых — линтер (5), ревью плана (2), метрики цикла (1); полный прогон —
537 passed, 1 skipped.


## 0.13.2 — 08.11.2026

Блок «Карточки ролей» показывает время работы карточки: когда её взяли в работу и когда
она закрылась. У карточки в работе видна только одна метка — начало, потому что окончания
у неё ещё нет. Движок не менялся.

### Добавлено

- `snapshot.cards`: у карточки две готовые метки — `start` (начало работы: `started_at`,
  а у неначинавшейся карточки — `created_at`) и `end` (`completed_at`). Считает сервер,
  страница только рисует; `0` в колонке меткой не считается, иначе в блоке появился бы
  1970 год.
- `ui/index.html`: под строкой «исполнитель · id» — «начало 05.11.2026 12:47 ·
  окончание 05.11.2026 13:20». У карточки в работе строка остаётся с одной меткой.
- `tests/test_ui_server.py`: два теста — закрытая и идущая карточка в снимке (метки и
  разметка блока), пустые метки дают пустые строки.

Тесты: 2 новых в `tests/test_ui_server.py`; полный прогон — 529 passed, 1 skipped.


## 0.13.1 — 08.11.2026

Метрики цикла считаются из файлов проекта: видно, работает ли разведка и ревью плана,
а не только что они заведены. Движок не менялся.

### Добавлено

- `stats.py`: `cycle_metrics` считает планы с разведкой, кандидатов без готового
  решения, правки по разведке на план и ревью плана с первого раза; `cycle_tiles` и
  `render_cycle` — готовые строки для панели и статуса. Только чтение: движок не
  импортируется, правила разбора повторяют `registry`/`plan_cycle`/`scout_report`/
  `approval`, источник назван у каждого правила.
- В снимке (`snapshot.snapshot`) ключ `cycle` с плитками; `hermes pipeline status`
  печатает строку «Цикл: …»; панель показывает блок «Цикл плана» на вкладке «Обзор».
- `tests/test_stats.py`: пять тестов — планы по журналу, вердикты кандидатов, правки
  по разведке, состояния ревью плана, плитки и пустой проект.
- `docs/CONTEXT.md`: §1 (звенья цикла), §4 (`stats.py`), §11 — цикл, ограничения счёта
  и «чего проект не делает».



## 0.13.0 — 08.11.2026

Шаг сам выбирает исполнителя по предметке: карточка уходит профилю из `routing`
(`pipeline.json`), а не всегда драйверу. Опечатка в «Исполнитель:» (`bckend` вместо
`backend`) останавливает конвейер инцидентным стопом вместо тихого перехода к драйверу.

### Добавлено

- `pipeline.json`: ключ `routing` — маршрут «предметка → профиль». Предметки
  `frontend`, `backend`, `devops`, `designer`, `security` знает движок
  (`config.SUBJECT_AREAS`), в конфиге задаётся только профиль. Предметка без записи в
  маршруте ведёт к драйверу — проекты до шага работают как раньше.
- `config.routing_map` / `config.known_profiles`: чтение и валидация маршрута. Ключ —
  `[a-z][a-z0-9_-]{1,30}`, значение — непустая строка; иное — `ConfigError` с именем
  ключа на загрузке конфига, а не молчаливое «маршрута нет».
- `gate.UnknownAssignee` и `gate.assignee_error`: токен «Исполнитель:» разрешается в
  порядке «явный профиль из `profiles` → предметка по `routing` → драйвер». Неизвестный
  токен даёт инцидентный стоп с перечнем предметок и профилей; стоп ставит решение
  (`decide`), поэтому тик не снимает и не переписывает его каждые 10 минут.
- `docs/PLAN-FORMAT.md`: правило выбора исполнителя (§4), ключ `routing` и его валидация
  (§7), строка П11 (§8).
- `step_pipeline/roles/README.md`: по каждой из ролей — что решает, какой артефакт
  закрывает и чего не делает; число ролей прежнее (семь `pipeline-*`).
- `tests/engine/test_assignee_routing.py`: семь тестов — предметка из заголовка идёт по
  маршруту, без маршрута — к драйверу, явный профиль сильнее маршрута (пункт
  «Исполнитель:»), шаг без владельца у драйвера, неизвестный токен — стоп без карточки
  (и во втором тике тоже), токен вне шаблона (`Backend`) тоже стоп, а имя файла в
  кавычках (`pipeline.json`) — нет, README ролей описывает каждую роль.

### Изменено

- Резолвер исполнителя (`gate._step_assignee`): молча пропускаются только токены-пути и
  фразы (есть `.`, `/` или пробел) — разбор заголовка берёт первый токен в обратных
  кавычках, и это бывает имя файла. Любой другой токен, включая заглавную опечатку
  профиля (`Backend`), — инцидентный стоп, а не тихий переход к драйверу.
- `step_card.py` (ручной толчок): неизвестный исполнитель — сообщение `ошибка:` с
  причиной в stderr и код возврата 2; карточка не создаётся.

## 0.12.4 — 08.11.2026

Утверждение и вердикт ревью стали одной проверкой: шаги открывает пара «запись
утверждения плюс APPROVE про ту же версию плана». Правка плана после APPROVE
сбрасывает вердикт и заказывает повторное ревью, отчёт без метки `plan_sha256:`
считается непривязанным.

### Добавлено

- `step_pipeline/engine/approval.py`: `evaluate` (состояния `missing`, `changed`,
  `approved`), `review_status` (состояния `skipped`, `missing`, `invalid`, `unbound`,
  `stale`, `fresh`), `block_kind`, `has_constitution`, `review_path`, `PLAN_SHA_RE`.
  Модуль самодостаточен: только stdlib, импортов движка нет.
- `approval.py` в `ENGINE_FILES` (`setup_flow.py`, `engine_kit.py`): `setup --upgrade`
  копирует проверку утверждения вместе с остальным движком.
- Метка версии в карточке ревью плана: отчёт без `plan_sha256:` — непривязанный.
- `tests/engine/test_approval_order.py`: пять тестов порядка переходов — правка плана
  после APPROVE требует повторного ревью, отчёт без метки не вердикт, план старого
  формата ревью не получает, устаревший вердикт заказывает ровно одну новую карточку,
  отсутствие утверждения блокирует раньше ревью.

### Изменено

- `registry.approval_status` — обёртка над `approval.evaluate`; старые ключи
  `state`, `reason`, `record`, `sha256` и тексты причин сохранены.
- `_plan_review_decision`: дверь к шагам — `APPROVE` про ту же версию плана;
  устаревший или непривязанный вердикт заказывает повторное ревью вместо ожидания.
- `plan_review_verdict_fresh` (проверка по mtime) удалён: его заменила привязка к
  sha256. Разбор вердикта (`VERDICT_RE`, `verdict_at`) переехал в `approval.py`,
  `gate.py` оставляет псевдонимы и обёртки.
- Бюджет отказов ревью плана считается по маркеру круга ревью в ключе карточки правки
  (`planloop:<план>:planfix:<круг>`), а не по числу карточек ревью: круг, заказанный по
  устаревшему `APPROVE`, больше не превращает первый отказ во второй.
- Фикстуры `tests/engine/test_plan_review.py` и `tests/engine/test_scout.py` пишут
  `APPROVE` с меткой версии плана.

Тесты: 5 в `tests/engine/test_approval_order.py`; полный прогон — 515 passed, 1 skipped.

## 0.12.3 — 07.11.2026

Ревью плана стало отдельным шагом конвейера: план действующего формата получает карточку
роли `pipeline-plan-reviewer` до первой строки кода, вердикт читается из
`docs/reviews/plan-{N}.md` существующим разбором, `REQUEST_CHANGES` даёт один круг правок
плана, второй останавливает цикл и уходит владельцу с разбором.

### Добавлено

- Роль `step_pipeline/roles/pipeline-plan-reviewer/SKILL.md`: границы роли, чек-лист ревью
  плана из семи пунктов (связность шагов, размер не больше 1.5 дней, пересечение файлов,
  риски, учтённая разведка, стоп-сигналы, проверяемость гейтов), формат вердикта, круги
  правок, грабли. Зарегистрирована в `SKILL_CATEGORIES` — ролей стало восемь.
- `step_pipeline/engine/gate.py`: `_plan_review_decision` — решение планового уровня
  (без ключа `step`, инвариант «одно действие за тик» не задет) с семью состояниями:
  заказать карточку, ждать, `APPROVE`, отчёта нет, вердикт не распознан, первый
  `REQUEST_CHANGES`, второй (эскалация). Ветки apply `create_plan_review` /
  `create_plan_fix`, тела карточек `plan_review_card_body` / `plan_fix_card_body`,
  пути `plan_review_path` / `plan_review_rel`.
- Эскалация владельцу: второй `REQUEST_CHANGES` пишет стоп-флаг `kind="owner"` с путём
  отчёта и блокирующими находками в `details`; ветка `stop` берёт вид флага из решения.
- Ключи `pipeline.json` (все необязательные, читаются сырым словарём):
  `profiles.plan_reviewer` (умолчание — штатный `reviewer`), `profiles.plan_fixer`
  (умолчание — исполнитель плана), `skills.plan_review`, `skills.plan_fix`,
  `runtimes.plan_review`, `runtimes.plan_fix` (по `45m`). В шаблоне проекта появились
  `skills.plan_review` и `runtimes.plan_review`.

### Изменено

- `_config_text(cfg, section, key=SCOUT_KEY)` — третий параметр: разведка зовёт функцию
  как раньше (поведение не менялось), у ролей плана ключ свой.
- `tests/test_roles.py` — ролей восемь; `tests/engine/test_scout.py` — фикстура
  действующего формата получает `docs/reviews/plan-1.md` с `APPROVE`, ожидания тестов
  про разведку не менялись.

Тесты: 9 в `tests/engine/test_plan_review.py`; полный прогон — 506 passed, 1 skipped,
507 собрано (`tests/engine/test_lock.py`: 6 passed).


## 0.12.2 — 07.11.2026

Разведка меняет план проверяемо: шаг правки обязан сослаться на раздел `## Разведка`,
вердикт «берём» порождает шаг интеграции, а сама правка — дифф и отметку «правок по
разведке: N». План без ссылки на разведку к ревью плана не принимается.

### Добавлено

- `step_pipeline/engine/plan_cycle.py`: `research_section` — якорь раздела (заголовок
  уровня 2–6 с маркером «разведка», не заголовок шага и не внутри раздела шагов),
  `take_candidates` — вердикт «берём» в таблице раздела, а не в прозе, `integration_step`
  — первый заголовок шага с «интеграц», `edits_count` — отметка «Правок по разведке: N»,
  `edit_diff` — unified-дифф плана (до/после).
- Проверки `P1`–`P3` в формате `check_task_prompt.py` (уровень, код, сообщение):
  раздел-якорь на месте; при вердикте «берём» у кандидата в плане есть шаг интеграции;
  правка оформлена отметкой. `can_review` возвращает `(True, "")` либо
  `(False, первая находка)` — готовый вход для ревью плана (S5).
- `plan_cycle.py` в `ENGINE_FILES` (`setup_flow.py`, `engine_kit.py`):
  `setup --upgrade` копирует гейт корректировки вместе с остальным движком.

Тесты: 6 в `tests/engine/test_plan_cycle.py` (полный прогон: 497 passed, 1 skipped,
498 собрано; `tests/engine/test_lock.py`: 6 passed).


## 0.12.1 — 07.11.2026

Разведка получила проверяемый гейт: артефакт `docs/research/<план>-prior-art.md`
разбирается движком, и непринятый артефакт не попадает в план — `summary_for_plan`
на нём падает, а не молча печатает таблицу с пустыми полями.

### Добавлено

- `step_pipeline/engine/scout_report.py`: разбор шаблона разведки — разделы
  «Кандидаты» и «Итог», шапка таблицы из восьми колонок в порядке `COLUMNS`,
  вердикт «берём / форкаем / своё» и дата коммита у каждого кандидата, строка
  «Решение: go / needs-clarification / kill» без заглушек.
- Проверки `R1`–`R5` в формате `check_task_prompt.py` (по одной записи на проверку,
  сводная `нарушений: M` при нескольких находках) и коды возврата `main`:
  0 — принят, 1 — есть нарушения, 2 — файла нет.
- `summary_for_plan(report, artifact)` — блок `## Разведка` для плана: ссылка на
  артефакт, таблица кандидатов и решение; на отклонённом артефакте — `ValueError`.
- Шаблон `docs/research/TEMPLATE.md` — заполняемый образец артефакта с правилами
  полей: пустая ячейка и тире считаются незаполненными, вердикт обязателен,
  дата коммита — `ГГГГ-ММ-ДД`.
- `scout_report.py` в `ENGINE_FILES` (`setup_flow.py`, `engine_kit.py`):
  `setup --upgrade` копирует гейт разведки вместе с остальным движком.

Тесты: 7 в `tests/engine/test_scout_report.py` (полный прогон: 491 passed,
1 skipped).

## 0.12.0 — 06.11.2026

«Обзор» панели отвечает на вопрос владельца: какой план идёт, какой остановлен, почему и
что вернёт его в работу. Статус плана считает решение стража, а не наличие стоп-файла.

### Добавлено

- `gate.py --plans`: поля `state` (`running` / `stopped` / `closed` / `not-driven`),
  `state_label`, `reason`, `note` и `action` (`kind`, `text`, `command`) — готовая
  рекомендация «что сделать» с командой (`resume`, `unblock`, `tick`, `unhold`,
  `approve`, `drive`, `cron`, `none`).
- Функция `plan_view(cfg, p, driven, cron_ok)` в `step_pipeline/engine/gate.py`: одна
  строка состояния на план из `build_ctx` + `decide`, сбой движка даёт строку с причиной,
  а не падение всего `--plans`.
- Вкладка «Обзор» панели: строки планов вместо чипов — бейдж статуса, следующий шаг,
  полная причина остановки и подсказка «что сделать» с готовой командой.
- Поля `state` и `state_label` в строке сводки реестра проектов (`ui_server.py`).

### Изменено

- Стоп-флаг перестал быть статусом: «остановлен» считается по решению стража, поэтому
  остаточный `plan_<N>_stop.json` больше не рисует ложный стоп, а показывается пометкой
  «стоп снят (было: …)». Снимок панели (`stop`, `overview`, строка прогресса) и сводка
  реестра берут состояние из строки плана с запасным путём на старое поле.
- Панель: контейнер `#plans` переехал из «Потока текущего шага» в «Обзор»; бейдж режима
  и подсказки кнопок считаются по `state`, а не по `p.stop`.

## 0.11.0 — 06.11.2026

Разведка готовых решений стала ролью конвейера: план действующего формата без артефакта
разведки получает одну карточку `scout` и ждёт её результата.

### Добавлено

- Роль `pipeline-scout` (`step_pipeline/roles/pipeline-scout/SKILL.md`): таймбокс 30 минут,
  артефакт `docs/research/5-prior-art.md` (номер плана и суффикс) по §5a формата, вердикты
  «берём / форкаем / своё», «готового нет» — валидный исход.
- Действие стража `create_scout` с идемпотентным ключом вида `planloop:5:scout`: одна
  карточка на план, состояние «ждёт разведку плана N» до её закрытия.
- Ключи конфига `skills.scout` (`[pipeline-scout]`) и `runtimes.scout` (`30m`); ключ
  `profiles.scout` заводит владелец, движок читает его с умолчанием `scout`; роль
  копируется установщиком в категорию `software-development`.

### Изменено

- `build_config` установщика сохраняет ключи `profiles`, которых нет в тройке ролей
  мастера: правка владельца переживает повторный `setup` и шаг мастера «Проект».
- «Готового нет» в результате карточки разведки завершает ожидание как валидный исход;
  инцидентный стоп ставится только при провале карточки без этой фразы.
- Планы без строки `Конституция:` в шапке разведку не заказывают (legacy-планы 2-4 и
  существующие проекты работают как раньше).

## 0.10.0 — 05.11.2026

`REQUEST_CHANGES` по постановке больше не останавливает конвейер: постановку переписывает
роль prompter, после каждого круга ревью ставится заново.

### Изменено

- `decide` (правило 3): вердикт `REQUEST_CHANGES` по ревью постановки ставит карточку
  `planloop:<план>:<шаг>:promptfix:<N>` роли `profiles.prompter` с телом «переписать
  постановку» (закрыть блокирующие находки, сверить факты с HEAD, обновить `recon_commit`,
  прогнать `.pipeline/check_task_prompt.py`, коммит только файла постановки).
- После завершения карточки переписывания ревью ставится заново с номером круга:
  `planloop:<план>:<шаг>:promptreview:<N>` (первый круг остаётся без номера).
  Раньше `auto`-режим не переспрашивал ревью у свежей постановки — переписанная
  постановка уходила в исполнение без проверки.
- Стоп — только по исчерпании `max_fix_rounds`, при падении карточки, при нераспознанном
  вердикте и когда отчёт ревью не обновлён после закрытия карточки (защита от вердикта
  прошлого круга).
- Режим `prompt_review: never` по-прежнему не запускает ревью постановок, но не обрывает
  уже начатую цепочку переписывания.

## 0.9.0 — 04.11.2026

Два автоматических круга правок по ревью вместо одного. Раньше второй `REQUEST_CHANGES`
сразу останавливал конвейер и требовал владельца; теперь исполнитель получает ещё один
круг, и страж останавливается только по исчерпании лимита.

### Добавлено

- Мультипроектная панель: реестр `projects.json` в home профиля плюс разовые пути
  (`--extra-project`), переключатель в шапке, сводная таблица «проект, план, следующий
  шаг, закрыто, стоп, простой» и маршрут `GET /api/projects`; действия адресуются
  выбранному проекту полем `project` и подписаны его именем, проект без `.pipeline`
  помечается «не установлен». Ключ `project_root` в `config_schema` задаёт проект по
  умолчанию для `hermes pipeline` без `--project`.

### Изменено

- `decide`: карточка правок создаётся, пока число кругов меньше лимита
  (`max_fix_rounds`, по умолчанию 2) — ключи `planloop:<план>:<шаг>:fix:<N>` и
  `...:review:<N+1>` идут подряд, без остановки между первым и вторым кругом.
- `pipeline.json`: новый ключ `max_fix_rounds` (целое ≥ 1). `1` возвращает прежнее поведение.
  Мусор в ключе — ошибка конфигурации, а не молчаливое умолчание.
- Текст стопа говорит о лимите, а не о «втором REQUEST_CHANGES»:
  `REQUEST_CHANGES по шагу <шаг> — исчерпан лимит автоматических кругов правок (N)`.
- Правило закреплено в `docs/CONSTITUTION.md` (п. 4) и в таблице решений `docs/CONTEXT.md`;
  шаблон `templates/pipeline.json.example` обновлён.

Примечание: отметка версии 0.8.0 ставилась только в установленной копии плагина, в этом
CHANGELOG она не отражена.


## 0.7.0 — 04.11.2026

Конвейер больше не стоит между шагами и не начинает шаг по постановке, которая разъехалась
с кодом (план 2, шаг S6). Поведение движка по умолчанию меняется: `prefetch_prompt: true`,
`prompt_review: "auto"`.

### Добавлено

- Предзаказ постановки следующего шага: пока шаг N в работе, страж сразу заказывает
  постановку N+1 (ключ карточки `planloop:<план>:<шаг N+1>:prompt`). Повторных заказов нет:
  тик видит карточку заказа и просто ждёт. У последнего шага плана постановка не
  заказывается — иначе конвейер встал бы на закрытии последнего шага.
- Гейт закрытия: шаг N не закрывается в журнале, пока нет постановки N+1. Вместо записи
  журнала страж заказывает постановку и уведомляет владельца «шаг N принят, но закрыть не
  могу: нет постановки N+1»; как только постановка появилась, шаг закрывается сам.
  Гейт живёт в решении, поэтому не тратит действие тика на повторный отказ.
- Ревью постановки перед стартом шага (`prompt_review: auto | always | never`): свежая
  постановка (в шапке `recon_commit`, и с этого коммита до HEAD нет правок вне `docs/`)
  стартует без ревью; устаревшая — только после APPROVE ролью `reviewer`, отчёт
  `docs/reviews/<план>-<шаг>-prompt.md` с тем же `recon_commit`.
- В заказе постановки промптеру добавлен пункт: писать `recon_commit` в шапку постановки.

### Исправлено

- Неизвестный режим `prompt_review` в `pipeline.json` теперь ошибка конфигурации с перечнем
  допустимых значений, а не молчаливое умолчание: настройка не должна теряться тихо.

## 0.6.2 — 03.11.2026

- Тестовое сообщение `pipeline notify-test` уважает префикс проекта из `notify.prefix`
  (`snapshot.telegram_state` отдаёт `prefix`, текст собирает `telegram.test_message`).
  Причина: у нескольких конвейеров один чат, тест приходил без подписи и владелец не мог
  отличить, чей канал проверен.

## [0.6.1] — 2026-11-03

### Исправлено
- Панель отвечает по HTTP/1.1 с `Connection: close`: браузер больше не ждёт
  продолжения тела `/api/snapshot` и не показывает вечное «загрузка…».
  Причина: ответ по HTTP/1.0 без явного закрытия соединения Chrome держал открытым.
## [0.6.0] — 2026-11-03

**Почему панель «не работала».** После переименования плагина (`step-pipeline` → `step_pipeline`)
в `plugins/` остались копии с прежним именем: Hermes грузил старую копию, поэтому
`hermes pipeline` мог не находиться, а сервер отдавал старую страницу без вкладок.

### Исправлено
- `setup --upgrade` убирает из `plugins/` копии нашего плагина с чужим именем
  (`plugin-backups/<профиль>/`) и включает актуальный id в профиле, затем проверяет,
  что команда `hermes pipeline` отвечает.
- `hermes pipeline ui` отказывается садиться на порт, где уже отвечает другой UI:
  на Windows двойная привязка порта проходила молча, и старый сервер продолжал отдавать
  старую страницу. Теперь внятная ошибка с подсказкой `--stop` / `--port`.
- `/api/health` отдаёт `version` и `ui_sha`; панель показывает их в шапке — сразу видно,
  какая версия и какая страница реально работают.

### Изменено
- `setup --upgrade` теперь обновляет и роли: `.hermes/skills/...` приводится к версии
  плагина, прежняя копия уезжает в `.pipeline/roles-backup/<роль>-<время>/` (путь
  добавляется в `.gitignore`). До этого роли копировались только при первой установке,
  и правки `step_pipeline/roles/` не доезжали до поставленных проектов вовсе.

### Тесты
- `test_health_reports_version_and_ui_sha`, `test_busy_port_is_reported_not_silently_reused`,
  `test_busy_version_none_on_free_port`.
- `test_upgrade_refreshes_changed_role_and_keeps_backup`,
  `test_upgrade_leaves_fresh_roles_alone`, `test_setup_refreshes_roles_only_with_force`.
- `tests/conftest.py`: `HERMES_HOME` изолируется на `tmp_path` — прогон тестов больше
  не трогает настоящие `plugins/` разработчика (иначе `--upgrade` уносил бы его копии
  в `plugin-backups/`).

## [0.5.9] — 2026-11-03

Долги ревью 2-S1 закрыты: адреса в спеке и в поставляемом скилле открывают свой код.

### Исправлено

- `step_pipeline/roles/pipeline-reviewer/SKILL.md`: пример проверяемой рекомендации
  ссылается на `gate.py#ANCHOR:hold_risk_action`, а не на устаревший `gate.py:1402-1418`
  (там `ask_agent`/`poll_commands`); диапазон снят и из записи 0.5.3.
- `docs/PLAN-FORMAT.md` §3–§5: семь числовых ссылок приведены к фактическим адресам
  после сдвига `c45b442` — `:34` `153-205,208-239`, `:118` `237`, `:127` `193-196`,
  `:152` `125-126,129-130,181-182`, `:156` `184-185`, `:161` `197-201`,
  `:164` `186-188,204`.
- `CHANGELOG.md`: пустая строка перед заголовками `## [0.5.4]` и `## [0.5.2]`.

## [0.5.8] — 2026-11-03

Бот отвечает текстом, а не дампом терминала.

### Исправлено

- Агент вызывается с `--cli` и `NO_COLOR=1`/`TERM=dumb`: в чат больше не попадают рамки,
  панель Reasoning и строки вызовов инструментов.
- Длинный ответ режется на части по 3500 символов и уходит несколькими сообщениями,
  вместо обрыва на полуслове.

## [0.5.7] — 2026-11-03

Ответ бота читается как ответ, а не как лог.

### Исправлено

- `-Q` при вызове агента: без баннера и прогресса.
- `clean_agent_output`: убирает CR, ANSI-цвета, строки `session_id:` и «↻ Resumed session»,
  из-за которых ответ выглядел кривым.
- Тесты на очистку и на сохранение обычного текста.

## [0.5.6] — 2026-11-03

Бот говорит по делу и только с владельцем.

### Добавлено

- Свободный текст владельца уходит в диалог с агентом профиля (`hermes chat -q … --oneshot`,
  сессия `tg-<chat>` на чат) и ответ возвращается в тот же чат; команды `/…` работают как
  раньше. Выключается `notify.dialog.enabled: false`.
- Allowlist: команды и диалог принимаются только от владельца (`STEP_PIPELINE_TELEGRAM_OWNER_ID`,
  по умолчанию — chat id); чужие сообщения игнорируются с записью в stderr.
- Мастер установки: вопрос «Подключить бота?» с честным «без бота», скрытый ввод токена
  (`getpass`), автоподстановка owner id из /start, запись `STEP_PIPELINE_TELEGRAM_OWNER_ID`.

### Почему

Приём команд был, но любой, кто знал бота, мог прислать `/stop`; свободный текст молча
игнорировался, поэтому бот читался как односторонний.

## [0.5.5] — 2026-11-03

Улучшения закреплены тестами-сторожами.

### Добавлено

- `tests/test_roles.py`: раздел «Рекомендации владельцу» в поставляемом скилле ревьюера,
  правило «писать постановку частями» в скилле промптера, разрешимость и уникальность
  всех `#ANCHOR` из спеки.
- `docs/CONTEXT.md` §8: три пойманных грабли с указанием сторожей.

## [0.5.4] — 2026-11-03

Сообщения объясняют суть шага и суть замечаний.

### Изменено

- «шаг N взят в работу» теперь несёт три строки: что делаем (цель шага одной фразой),
  готово когда (критерий), номер карточки — `_step_summary` берёт цель, при её отсутствии
  критерий, затем название.
- Первое сообщение о REQUEST_CHANGES перечисляет до трёх замечаний ревьюера
  человеческим языком (markdown вычищен), путь к отчёту и номер карточки правок.
- Скилл ревьюера: раздел «Рекомендации владельцу» перенесён в поставляемую копию
  `step_pipeline/roles/pipeline-reviewer/SKILL.md` (1.1.0) — `.hermes/` в gitignore и до
  других проектов не доезжает.
- Адреса в `docs/PLAN-FORMAT.md` §11.2 и §5 для П12, П15-П18, П25 переведены на якоря
  `#ANCHOR:` в `gate.py` и `next_step.py`: строки больше не разъезжаются при вставках.
### Исправлено

- Скилл промптера 1.1.0: постановка пишется частями по 40–70 строк, а не одним
  `write_file` — одна попытка на 150+ строк упирается в лимит вывода модели
  (`finish_reason=length`) и дважды съедает 45-минутный лимит карточки.
- `docs/PLAN-FORMAT.md`: якорь критерия разделён на `#ANCHOR:пункты` (П12) и
  `#ANCHOR:критерий` (П17); адреса `next_step.py` для П25/П26 приведены к 190-191 и 192-193.
## [0.5.3] — 2026-11-03

Рекомендации ревьюера доходят до владельца, а не остаются в отчёте.

### Добавлено

- Обязательный раздел `## Рекомендации владельцу` в отчёте ревью (скилл pipeline-reviewer):
  1–3 проверяемых пункта «файл:строка + действие».
- Страж подтягивает этот раздел в уведомление дословно (`_review_recommendations`),
  общие варианты действий остаются ниже как подстраховка.

### Исправлено

- `step_pipeline/snapshot.py`: убрана метка `hold_risk` — файл из списка «Запрещено»,
  правка не запрашивалась находкой (замечание ревью 2-S1).
- `docs/PLAN-FORMAT.md` §11.2, строка П25: адрес ветки `hold_risk` в gate.py исправлен
  на якорь `gate.py#ANCHOR:hold_risk_action`.

## [0.5.2] — 2026-11-03

Стоп по второму REQUEST_CHANGES объясняет, что не так и что делать.

### Изменено

- Уведомление об исчерпании круга правок содержит замечания ревью (до 5 пунктов
  из отчёта) и три варианта действий: принять как есть, переписать постановку,
  доправить вручную; в тексте — имя файла отчёта.
- Хелпер `_review_findings` вытаскивает пункты списков из отчёта ревью.
- Тесты `tests/engine/test_gate_decide.py` (16 passed).
## [0.5.1] — 2026-11-03

Уведомления называют план.

### Исправлено

- Тексты уведомлений в ветках шага, ревью, правок и закрытия содержат номер плана
  («план 2, шаг S1 ...»): при двух ведомых планах с одинаковым номером шага два
  сообщения выглядели как дубль по одной работе.
- Тест tests/engine/test_notify_plan_prefix.py проверяет наличие номера плана.

## [0.5.0] — 2026-11-03

Страж не ведёт план, который владелец не утверждал.

### Добавлено

- Сверка утверждения перед карточкой: страж читает `plan_N_approval.json` из
  каталога состояния и пересчитывает sha256 файла плана (`engine/registry.py`).
- Пропуск плана с причиной «не утверждён» / «изменён после утверждения» и одно
  уведомление владельцу на план.
- Унаследованная запись (`"inherited": true`) для уже идущих планов: есть файл
  состояния или закрытые шаги в журнале — запись пишется, план ведётся дальше.
- Тесты `tests/engine/test_approval.py`.

### Почему

- Для новых проектов это ломающее изменение поведения: без утверждения конвейер
  план не берёт. Минор версии — по правилу AGENTS.md.

## [0.4.0] — 2026-11-02

Одно имя плагина, порт UI в конфиге проекта, лицензия и гигиена репозитория.

### Изменено

- Имя плагина в манифесте — `step_pipeline` (было `step-pipeline`): совпадает с
  каталогом, Python-пакетом и `toolset` из `__init__.py`.
- Порт UI живёт в `pipeline.json` проекта: ключ `ui_port`, значение по умолчанию 8770
  добавлено в `templates/pipeline.json.example`; флаг `--port` перекрывает конфиг.
- Из `config_schema` манифеста удалены мёртвые ключи `project_root` и `ui_port`:
  их не читал ни один модуль плагина.
- README: одно имя во всех командах, раздел про порт UI, раздел «Лицензия».

### Добавлено

- `LICENSE` (MIT) и упоминание в README.
- Записи `.gitignore`: `.pipeline/`, `.hermes/`, `docs/templates/`, `.idea/` —
  артефакты установки и IDE больше не висят в `git status`.
- Тесты `tests/test_manifest_hygiene.py` (имя манифеста совпадает с каталогом, нет
  мёртвых ключей, лицензия на месте, `.gitignore` закрывает артефакты, README без
  старого имени) и `tests/test_cli_ui_port.py` (порт из конфига проекта и перекрытие
  флагом).

### Почему

- Два имени жили одновременно: `plugins update` и `plugins remove` резолвят каталог
  `plugins/step_pipeline`, а `plugins list` и `plugins show` печатают имя из манифеста,
  поэтому половина команд README не выполнялась. Смена имени в манифесте — минор,
  потому что установленные копии с прежним `plugins.enabled` требуют одного
  `hermes plugins enable step_pipeline`.

## [0.3.0] — 2026-11-02

Тик не запускается на разъехавшейся копии движка.

### Добавлено

- Маркер целостности `.pipeline/ENGINE.sha256` — sha256 по содержимому всех `.py`
  движка; пишется при `setup` и `setup --upgrade`.
- Проверка перед тиком: `gate.py --run` сверяет движок с маркером и при расхождении
  не выполняется (код 3, в stderr — команда обновления). Легаси-установки без маркера
  продолжают работать.
- Тесты `tests/engine/test_engine_integrity.py`: стабильность хеша, дрейф, пустой
  маркер, легаси, согласованность `setup_flow` и движка.

### Почему

- Прецедент 02.11.2026: в проекте работала копия `gate.py` (1364 строки), в плагине
  лежала другая (1599 строк) — обе с `VERSION 0.2.0`. План двигали две разные логики:
  один конвейер шёл по шагам, которые считал следующими по своей версии разбора.

## [0.2.0] — 2026-11-01

Конвейер отвечает в чате и перестал молчать под cron.

### Добавлено

- Приём команд владельца из Telegram: `gate.py --commands` — один `getUpdates` с offset
  в `.pipeline/state/tg_offset.json`. Команды `/status`, `/plans`, `/stop [причина]`,
  `/resume`, `/hold ШАГ`, `/unhold ШАГ`, `/help`. Отвечаем только в настроенный чат,
  чужие сообщения игнорируем, на вебхуке (409) сообщаем причину, а не молчим.
- `setup` заводит вторую cron-джобу «бот команды» раз в минуту (no-agent) и кладёт
  `profiles/<профиль>/scripts/pipeline_commands.py`: страж идёт раз в 10 минут,
  а `/status` и `/stop` столько ждать нельзя.
- Ключ `notify.commands` в `pipeline.json` (включён по умолчанию там, где включены
  уведомления).

### Исправлено

- Тик-скрипт сам читает `.env` профиля: cron шлюза отдаёт `HERMES_HOME`, но не переменные,
  поэтому уведомления движка молчали (в stderr уходило только `[notify] нет токена/чата`).
- Установленный тик-скрипт получил UTF-8 в stdio и поиск `gate.py` по четырём местам:
  раньше это была урезанная копия без того и другого.
- `setup` делает `skills trust` всем трём ролям, а не только исполнителю: иначе воркеры
  постановщика и ревьюера падали `Unknown skill(s)` и карточка уходила в `blocked`.

### Тесты

- 126 тестов; новые: `tests/engine/test_tg_commands.py` (15), `tests/engine/test_tick.py` (7).

## [0.1.0] — 2026-11-01

Первая рабочая версия: конвейер шагов как плагин Hermes.

### Добавлено

- CLI `hermes pipeline setup|status|run|ui|doctor|notify-test|config`.
- Движок конвейера в `<проект>/.pipeline/`: реестр планов по файлам, контракт шага из
  плана, страж «шаг → постановка → исполнение → ревью → журнал → следующий шаг»,
  идемпотентные карточки канбана, инцидентные и владельческие стоп-флаги, ручной допуск.
- Роли-скиллы: orchestrator, prompter, reviewer, next-step, plan-authoring,
  agent-prompt-authoring.
- Локальный UI (stdlib, без сборки): поток шага, планы, шаги, карточки, журнал,
  кнопки тик/стоп/продолжить, настройки, самопроверка Telegram.
- Фоновый запуск UI: `--detach` (PID в `.pipeline/ui.json`), `--stop`.
- Предпросмотр без установки: `--preview` читает настоящие планы и карточки проекта
  движком плагина, ничего не записывая; действия выключены.
- Мастер установки спрашивает токен бота (скрытый ввод, проверка `getMe`), находит
  chat id через `getUpdates`, шлёт тестовое сообщение; уведомления через Bot API.
- Создание борды, профилей ролей (clone + `reasoning_effort=max`), лимитов канбана,
  cron-джобы стража, `.gitignore`.
- Маркер `.pipeline/VERSION` и `setup --upgrade`: обновление движка в проекте без
  переустановки плагина и без потери конфига.
- Инструменты агента: `pipeline_status`, `pipeline_run`, `pipeline_control`.
- Тесты: 48 плагина + 48 движка (e2e с поддельным `hermes`, фейковый Bot API, UI, предпросмотр).
