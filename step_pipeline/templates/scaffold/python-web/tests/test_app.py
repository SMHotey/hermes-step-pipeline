"""Приёмка каркаса: /healthz и главная страница отвечают без настройки."""
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_healthz_returns_ok() -> None:
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_index_shows_project_name() -> None:
    response = client.get("/")
    assert response.status_code == 200
    assert "{{name}}" in response.text
