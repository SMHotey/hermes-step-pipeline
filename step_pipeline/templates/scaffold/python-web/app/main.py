"""Приложение {{name}}: главная страница, /healthz и статика."""
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

BASE = Path(__file__).resolve().parent

app = FastAPI(title="{{name}}")
templates = Jinja2Templates(directory=str(BASE / "templates"))
app.mount("/static", StaticFiles(directory=str(BASE / "static")), name="static")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    """Проверка живости: 200 и status=ok."""
    return {"status": "ok"}


@app.get("/", response_class=HTMLResponse)
def index() -> str:
    """Главная страница из шаблона: имя проекта подставлено при генерации каркаса."""
    return templates.get_template("index.html").render()
