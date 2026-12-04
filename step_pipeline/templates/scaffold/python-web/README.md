# {{name}}

Проект создан каркасом `python-web` конвейера шагов: FastAPI, Jinja2, тесты и CI уже на месте.

## Установка

Windows:

    python -m venv .venv
    .venv/Scripts/python.exe -m pip install -r requirements.txt

Linux и macOS:

    python -m venv .venv
    .venv/bin/python -m pip install -r requirements.txt

## Тесты

    python -m pytest

## Сервер

    python run.py

Адрес — `http://127.0.0.1:8000/`, порт задаётся переменной окружения `PORT`.
Проверка живости — `GET /healthz` отвечает `{"status": "ok"}`.

## Проверки

Линтер `ruff` ставится отдельно (в CI это отдельная строка): `python -m ruff check .`.

## Что дальше

1. Опиши проект в `docs/BRIEF.md` — команда `hermes pipeline start`.
2. Добавь маршрут в `app/main.py` и тест к нему в `tests/test_app.py`.
