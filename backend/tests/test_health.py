from fastapi.testclient import TestClient
from pydantic import PostgresDsn

from finance.api.app import create_app
from finance.settings import Settings


def test_health_returns_ok() -> None:
    settings = Settings(
        database_url=PostgresDsn("postgresql+psycopg://runway_app:p@localhost:5433/db")
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_is_the_only_route() -> None:
    paths = set(create_app().openapi()["paths"])
    assert paths == {"/api/health"}
