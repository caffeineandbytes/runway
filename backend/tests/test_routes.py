"""What every route has in common: who may call it, from where, and what it sends back.

No database is needed: a request without a cookie is turned away before one is used. The
database URL points nowhere, so a route that did use it would answer 500.
"""

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import PostgresDsn

from finance.api.app import create_app
from finance.api.auth import require_session
from finance.core.ledger import MAX_AMOUNT
from finance.services.sessions import SignedIn
from finance.settings import Settings, SettingsError

from .route_support import READ_METHODS, every_route

ORIGIN = "https://runway.example.ts.net"
PUBLIC_OPERATIONS = {"getHealth", "signIn"}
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

# Where these fields are in a createAccount body.
AMOUNT = ("opening_balance", "balance", "amount")
CURRENCY = ("opening_balance", "balance", "currency")
DATE = ("opening_balance", "date")


class RouteError(Exception):
    """Raised by a test's own route."""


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


@pytest.fixture
def signed_in_client(app: FastAPI, client: TestClient) -> TestClient:
    """Counts as signed in without a cookie or a database, so requests reach validation."""
    app.dependency_overrides[require_session] = lambda: SignedIn(session_id=1, user_id=1)
    return client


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


# Input that is refused


def post_json(client: TestClient, path: str, body: object, *, key: str | None = None) -> Response:
    """Sends NaN and lone surrogates too, which the client's own json= refuses to encode."""
    headers = {"Origin": ORIGIN, "Content-Type": "application/json"}
    if key is not None:
        headers["Idempotency-Key"] = key
    return client.post(path, content=json.dumps(body), headers=headers)


def account_request() -> dict[str, Any]:
    """A valid createAccount body."""
    return {
        "name": "Test Card",
        "type": "credit_card",
        "opening_balance": {
            "balance": {"amount": -4000, "currency": "USD"},
            "date": "2026-12-24",
        },
    }


def account_request_with(field: tuple[str, ...], value: object) -> dict[str, Any]:
    """A valid createAccount body, except that this field has this value."""
    body = account_request()
    *parents, name = field
    target = body
    for parent in parents:
        target = target[parent]
    target[name] = value
    return body


def only_error(response: Response) -> dict[str, Any]:
    """The one error in a 422 answer, which holds nothing but its type, place, and message."""
    assert response.status_code == 422, response.text
    [error] = response.json()["detail"]
    assert set(error) == {"type", "loc", "msg"}
    return error


def test_every_keyed_write_route_needs_an_idempotency_key(
    app: FastAPI,
    signed_in_client: TestClient,
    keyed_write_routes: Callable[[FastAPI], list[tuple[str, str, str]]],
) -> None:
    routes = keyed_write_routes(app)
    assert "createAccount" in {operation_id for operation_id, _, _ in routes}
    for operation_id, method, path in routes:
        response = signed_in_client.request(method, path, headers={"Origin": ORIGIN})
        assert response.status_code == 422, operation_id
        places = [error["loc"] for error in response.json()["detail"]]
        assert ["header", "Idempotency-Key"] in places, operation_id


@pytest.mark.parametrize(
    ("field", "value"),
    [
        pytest.param(AMOUNT, 12.0, id="amount with a decimal point"),
        pytest.param(AMOUNT, float("nan"), id="amount that is NaN"),
        pytest.param(AMOUNT, MAX_AMOUNT + 1, id="amount a cent past the limit"),
        pytest.param(AMOUNT, -MAX_AMOUNT - 1, id="amount owed a cent past the limit"),
        pytest.param(CURRENCY, "XTS", id="test-only currency"),
        pytest.param(("name",), "   ", id="blank name"),
        pytest.param(("name",), "a" * 101, id="name of 101 characters"),
        pytest.param(("name",), "Test\x00Card", id="name with a NUL"),
        pytest.param(("name",), "Test\ud800Card", id="name with a lone surrogate"),
        pytest.param(("type",), "expense", id="not a money account"),
        pytest.param(DATE, 0, id="date as a number"),
        pytest.param(DATE, "86400", id="date as a timestamp"),
        pytest.param(DATE, "0024-12-24", id="date with a half-typed year"),
        pytest.param(DATE, "2101-01-01", id="date past the last year allowed"),
        pytest.param(("color",), "red", id="unknown field"),
        pytest.param(("opening_balance", "color"), "red", id="unknown field in opening_balance"),
        pytest.param(("opening_balance", "balance", "color"), "red", id="unknown field in balance"),
    ],
)
def test_bad_account_request_is_refused_naming_the_field(
    signed_in_client: TestClient, field: tuple[str, ...], value: object
) -> None:
    body = account_request_with(field, value)
    response = post_json(signed_in_client, "/api/accounts", body, key=str(uuid4()))
    assert only_error(response)["loc"] == ["body", *field]


def test_malformed_idempotency_key_is_refused(signed_in_client: TestClient) -> None:
    response = post_json(signed_in_client, "/api/accounts", account_request(), key="not-a-uuid")
    assert only_error(response)["loc"] == ["header", "Idempotency-Key"]


@pytest.mark.parametrize(
    "as_of",
    [
        pytest.param("1766534400", id="timestamp"),
        pytest.param("0024-12-24", id="half-typed year"),
        pytest.param("2101-01-01", id="past the last year allowed"),
    ],
)
def test_bad_as_of_is_refused(signed_in_client: TestClient, as_of: str) -> None:
    response = signed_in_client.get("/api/accounts", params={"as_of": as_of})
    assert only_error(response)["loc"] == ["query", "as_of"]


def test_nan_password_is_refused_without_a_server_error(client: TestClient) -> None:
    response = post_json(client, "/api/session", {"password": float("nan")})
    assert only_error(response)["loc"] == ["body", "password"]


@pytest.mark.parametrize(
    ("field", "value", "submitted"),
    [
        pytest.param(("name",), "Quokka\x00", "Quokka", id="name"),
        pytest.param(AMOUNT, 1_000_000_000_001, "1000000000001", id="amount"),
        pytest.param(DATE, "86400", "86400", id="date"),
    ],
)
def test_refusal_does_not_repeat_what_was_sent(
    signed_in_client: TestClient, field: tuple[str, ...], value: object, submitted: str
) -> None:
    body = account_request_with(field, value)
    response = post_json(signed_in_client, "/api/accounts", body, key=str(uuid4()))
    assert only_error(response)["loc"] == ["body", *field]
    assert submitted not in response.text
