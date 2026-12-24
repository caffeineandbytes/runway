"""What every route has in common: who may call it, from where, and what it sends back.

No database is needed: a request without a cookie is turned away before one is used. The
database URL points nowhere, so a route that did use it would answer 500.
"""

import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import PostgresDsn

from finance.api.app import create_app
from finance.settings import Settings, SettingsError

ORIGIN = "https://runway.example.ts.net"
PUBLIC_OPERATIONS = {"getHealth", "signIn"}
READ_METHODS = {"GET", "HEAD", "OPTIONS"}
POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; "
    "connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)
SECURITY_HEADERS = {
    "content-security-policy": POLICY,
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
}

# A constant, so a logged traceback, which quotes source lines, can't show the text itself.
ERROR_MESSAGE = "Quokka failing row 2718281828"


class RouteError(Exception):
    """Raised by a test's own route."""


@dataclass(frozen=True)
class RouteCall:
    operation_id: str | None
    method: str
    path: str


def every_route(app: FastAPI) -> list[RouteCall]:
    calls: list[RouteCall] = []
    for context in iter_route_contexts(app.routes):
        assert context.path is not None
        assert context.methods, f"{context.path} doesn't say which methods it takes"
        operation_id: str | None = getattr(context, "operation_id", None)
        calls.extend(
            RouteCall(operation_id, method, context.path) for method in sorted(context.methods)
        )
    return calls


def settings_with(ui_dir: Path | None = None) -> Settings:
    return Settings(
        database_url=PostgresDsn("postgresql+psycopg://runway_app:p@127.0.0.1:1/db"),
        app_origin=ORIGIN,
        ui_dir=ui_dir,
    )


def assert_security_headers(response: Response) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get_list(name) == [value]


def client_for(app: FastAPI) -> TestClient:
    # A server error comes back as a response, the way a browser would see it.
    return TestClient(app, base_url=ORIGIN, raise_server_exceptions=False)


@pytest.fixture
def app() -> FastAPI:
    return create_app(settings_with())


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with client_for(app) as client:
        yield client


def test_known_routes_are_in_the_route_list(app: FastAPI) -> None:
    """The tests below loop over the list, so one that missed routes would prove nothing."""
    found = {route.operation_id for route in every_route(app)}
    assert found >= PUBLIC_OPERATIONS
    assert "signOut" in found


def test_every_route_needs_a_session_unless_it_is_public(app: FastAPI, client: TestClient) -> None:
    protected = [route for route in every_route(app) if route.operation_id not in PUBLIC_OPERATIONS]
    assert protected
    for route in protected:
        response = client.request(route.method, route.path, headers={"Origin": ORIGIN})
        assert response.status_code == 401, route
        assert response.json() == {"detail": "not_signed_in"}, route


@pytest.mark.parametrize(
    "headers",
    # The last one starts with the right origin, so comparing only the start isn't enough.
    [{}, {"Origin": "null"}, {"Origin": ORIGIN + ".evil.example"}],
    ids=["missing", "null", "different"],
)
def test_every_write_route_refuses_another_origin(
    app: FastAPI, client: TestClient, headers: dict[str, str]
) -> None:
    writes = [route for route in every_route(app) if route.method not in READ_METHODS]
    assert writes
    for route in writes:
        response = client.request(route.method, route.path, headers=headers)
        assert response.status_code == 403, route
        assert response.json() == {"detail": "wrong_origin"}, route


@pytest.mark.parametrize("path", ["/docs", "/redoc", "/openapi.json"])
def test_api_documentation_is_not_served(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 404


def test_built_ui_loads_and_every_response_has_the_security_headers(tmp_path: Path) -> None:
    page = "<!doctype html><title>Built page</title>"
    (tmp_path / "index.html").write_text(page)
    with client_for(create_app(settings_with(ui_dir=tmp_path))) as client:
        ui = client.get("/")
        signed_out = client.get("/api/session")
        wrong_origin = client.delete("/api/session")
    assert ui.status_code == 200
    assert ui.text == page
    assert signed_out.status_code == 401
    assert wrong_origin.status_code == 403
    for response in (ui, signed_out, wrong_origin):
        assert_security_headers(response)


def test_missing_ui_folder_stops_startup(tmp_path: Path) -> None:
    client = client_for(create_app(settings_with(ui_dir=tmp_path / "missing")))
    with pytest.raises(RuntimeError, match="does not exist"), client:
        pass


def test_ui_folder_without_an_index_page_stops_startup(tmp_path: Path) -> None:
    """A project folder set by mistake must not have its files served."""
    (tmp_path / ".env").write_text("FAKE=1\n")
    client = client_for(create_app(settings_with(ui_dir=tmp_path)))
    with pytest.raises(SettingsError, match=r"UI_DIR.*index\.html") as caught, client:
        pass
    assert str(tmp_path) not in str(caught.value)


def test_unexpected_error_is_a_500_that_logs_its_type_but_not_its_message(
    app: FastAPI, caplog: pytest.LogCaptureFixture
) -> None:
    @app.get("/api/failing")
    def failing() -> None:  # pyright: ignore[reportUnusedFunction]
        raise RouteError(ERROR_MESSAGE)

    # This client raises any error that gets past the app. A real server would log it,
    # message included, even if the browser got the right answer.
    with TestClient(app, base_url=ORIGIN) as client, caplog.at_level(logging.DEBUG):
        response = client.get("/api/failing")
    assert response.status_code == 500
    assert response.json() == {"detail": "internal_error"}
    assert_security_headers(response)
    assert "RouteError" in caplog.text
    assert ERROR_MESSAGE not in caplog.text
