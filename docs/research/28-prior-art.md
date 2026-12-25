# Разведка 28. Готовые реферальные SEO-проекты: чем собрать сайт под партнёрские программы без внешних зависимостей плагина

Дата: 26.12.2026. Объект: что уже есть в плагине и в готовых генераторах для функции
«выбрал партнёрские программы — получил готовый SEO-проект под рефералы»; как собрать
статический сайт, SEO-вывод и гейты партнёрской маркировки, не добавляя в рантайм
Node, Go и PyPI-пакеты. Метод: чтение `step_pipeline/scaffold.py`, `step_pipeline/brief.py`,
`step_pipeline/cli.py`, `step_pipeline/templates/scaffold/python-web/`; опыт локального
проекта владельца `C:/Projects/mnerabotu` (SEO-сайт под партнёрские программы); обзор
GitHub API (звёзды, последний коммит, лицензия — 26.12.2026).

## Вопрос разведки

1. Можно ли расширить существующий каркас и каталог данных в плагине или нужен отдельный
   генератор? Какие части уже готовы?
2. Какие внешние статические генераторы дают полезную форму (структура контента, sitemap,
   JSON-LD, RSS) и можно ли взять их код?
3. Что из опыта mnerabotu переносится как требования к гейтам, а что является только
   предметной логикой того проекта?

## Кандидаты

| Кандидат | Ссылка | Звёзды | Дата коммита | Лицензия | Что даёт | Стоимость, дн | Вердикт |
|---|---|---|---|---|---|---|---|
| `step_pipeline/scaffold.py` и шаблон `python-web` | `step_pipeline/scaffold.py` | свой код репозитория | 2026-12-26 | MIT | готовый генератор каркаса: шаблоны, плейсхолдер, отказ непустому каталогу, `py_compile`, тесты; добавляем стек `seo-affiliate` и контекстные параметры | 1.5 | форкаем |
| `step_pipeline/brief.py` | `step_pipeline/brief.py` | свой код репозитория | 2026-12-26 | MIT | семь разделов брифа, вопросы с умолчаниями, валидация; добавляем выбор `seo-affiliate` и строку партнёрской программы | 0.5 | форкаем |
| `step_pipeline/cli.py` | `step_pipeline/cli.py` | свой код репозитория | 2026-12-26 | MIT | команды `start`/`plan`/`doctor`; добавляем `partners` и опции `--stack`/`--partner`/`--url`/`--email` | 1.0 | форкаем |
| `step_pipeline/templates/scaffold/python-web` | `step_pipeline/templates/scaffold/python-web` | свой код репозитория | 2026-12-26 | MIT | образец структуры каркаса, тестов и CI; берём форму, содержимое сайта новое | 0.5 | форкаем |
| mnerabotu (локальный проект владельца) | `C:/Projects/mnerabotu` | не применимо | 2026-12-22 | не публикуется | рабочий SEO-сайт под партнёрские программы: `check_links.py`, `check_cpa.py`, `check_instruction.py`, `check_article.py`, `check_design.py`, очередь публикаций; берём требования к гейтам, код не копируем | 0.5 | своё |
| withastro/astro | https://github.com/withastro/astro | 64894 | 2026-12-24 | NOASSERTION | идеи контент-коллекций, sitemap, JSON-LD; требует Node-сборки, в плагин не берём | 0 | своё |
| gohugoio/hugo | https://github.com/gohugoio/hugo | 91052 | 2026-12-24 | Apache-2.0 | идеи быстрой статической сборки, sitemap и RSS из коробки; внешний Go-бинарник, только идеи | 0 | своё |
| getnikola/nikola | https://github.com/getnikola/nikola | 2746 | 2026-12-04 | MIT | статический генератор на Python с front matter и RSS; как зависимость не берём, идеи формата | 0 | своё |
| squidfunk/mkdocs-material | https://github.com/squidfunk/mkdocs-material | 27696 | 2026-12-25 | MIT | готовые SEO-теги и sitemap для документации; профиль не контент-сайт под партнёрки, только идеи | 0 | своё |
| GoogleChrome/lighthouse | https://github.com/GoogleChrome/lighthouse | 31437 | 2026-12-24 | Apache-2.0 | аудит SEO и доступности в браузере; требует Chrome, вне плагина и рантайма | 0 | своё |

## Итог

Решение: go — делаем своим кодом на stdlib. Встроенный JSON-каталог партнёрских программ
и пользовательский каталог, второй стек `seo-affiliate` в существующих `scaffold.py`,
`brief.py`, `cli.py`, генератор статического сайта и пять гейтов (`seo_audit`,
`check_links`, `check_partner`, `check_content`, `check_legal`) — обычные Python-скрипты
без внешних зависимостей. Внешние генераторы (Astro, Hugo, Nikola, MkDocs Material) дают
только идеи структуры и SEO-вывода; их код и тексты не копируются, Node/Go/PyPI-пакеты в
каркас не добавляются. Lighthouse остаётся возможным dev-инструментом владельца вне
плагина.

Лицензии кандидатов: свой код репозитория — MIT; локальный проект владельца — не
публикуется; withastro/astro — NOASSERTION (не берём); gohugoio/hugo — Apache-2.0;
getnikola/nikola — MIT; squidfunk/mkdocs-material — MIT; GoogleChrome/lighthouse — Apache-2.0.
Внешний код и тексты не копируются.

Правки по разведке: 0
