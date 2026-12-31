"""finance.services.idempotency, and sending a write twice through the API."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.api.app import create_app
from finance.services.idempotency import IdempotencyKeyReusedError, run_once

from .ledger_support import NOW, count_rows
from .sign_in_support import backend_pid, wait_until_blocked

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_ledger")]

# For each write route that takes a key: a valid body, and the status of a successful answer.
SAMPLE_REQUESTS: dict[str, tuple[dict[str, object], int]] = {
    "createAccount": (
        {
            "name": "Test Checking",
            "type": "checking",
            "opening_balance": {
                "balance": {"amount": 100_000, "currency": "USD"},
                "date": "2026-12-20",
            },
        },
        201,
    ),
}


def save(
    session: Session,
    key: UUID,
    response: str,
    writes: list[str],
    *,
    operation: str = "createAccount",
    request: str = '{"name": "Test Checking"}',
) -> str:
    """One request. If it does the write, it adds its response to writes."""

    def write() -> str:
        writes.append(response)
        return response

    return run_once(
        session,
        key=key,
        operation=operation,
        request=request,
        now=NOW,
        write=write,
    )


def overlap(
    sessions: sessionmaker[Session], engine: Engine, *, finish_first: Callable[[Session], None]
) -> tuple[str, list[str]]:
    """Sends one request twice, and finishes the first only once the second is waiting for it.

    Returns the second's response, and the response of each request that did the write.
    """
    key = uuid4()
    writes: list[str] = []
    first, second = sessions(), sessions()
    try:
        save(first, key, "from the first", writes)
        first_pid, second_pid = backend_pid(first), backend_pid(second)
        # Ends the second's wait if this test fails before it finishes the first.
        second.execute(text("SET LOCAL lock_timeout = '10s'"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(save, second, key, "from the second", writes)
            wait_until_blocked(engine, waiter=second_pid, holder=first_pid)
            finish_first(first)
            response = pending.result(timeout=10)
        second.commit()
    finally:
        first.close()
        second.close()
    return response, writes


def test_duplicate_waits_then_gets_the_first_response(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    response, writes = overlap(app_sessions, app_engine, finish_first=Session.commit)
    assert response == "from the first"
    assert writes == ["from the first"]


def test_duplicate_does_the_write_if_the_first_rolls_back(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    response, writes = overlap(app_sessions, app_engine, finish_first=Session.rollback)
    assert response == "from the second"
    assert writes == ["from the first", "from the second"]


@pytest.mark.parametrize(
    ("operation", "request_json"),
    [
        pytest.param("createTransaction", '{"name": "Test Checking"}', id="another operation"),
        pytest.param("createAccount", '{"name": "Test Savings"}', id="another request"),
    ],
)
def test_key_reused_for_something_else_is_refused(
    app_sessions: sessionmaker[Session], operation: str, request_json: str
) -> None:
    key = uuid4()
    writes: list[str] = []
    with app_sessions.begin() as session:
        save(session, key, "from the first", writes)
    with app_sessions() as session, pytest.raises(IdempotencyKeyReusedError):
        save(session, key, "from the second", writes, operation=operation, request=request_json)
    assert writes == ["from the first"]


# Through the API


def count_every_table(owner_engine: Engine) -> dict[str, int]:
    """Rows in each table. As the owner, because the app role can't read them all."""
    with Session(owner_engine) as session:
        tables = session.scalars(
            text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
        ).all()
        return {table: count_rows(session, table) for table in tables}


def test_every_keyed_write_sent_twice_is_done_once_and_answered_the_same(
    signed_in_device: TestClient,
    owner_engine: Engine,
    keyed_write_routes: Callable[[FastAPI], list[tuple[str, str, str]]],
) -> None:
    routes = keyed_write_routes(create_app())
    assert {operation_id for operation_id, _, _ in routes} == set(SAMPLE_REQUESTS)
    for operation_id, method, path in routes:
        body, success = SAMPLE_REQUESTS[operation_id]
        headers = {"Idempotency-Key": str(uuid4())}
        before = count_every_table(owner_engine)

        first = signed_in_device.request(method, path, json=body, headers=headers)
        assert first.status_code == success, (operation_id, first.text)
        after_first = count_every_table(owner_engine)
        assert after_first["idempotency_keys"] == before["idempotency_keys"] + 1, operation_id

        # The same request, although its JSON text differs.
        reordered = dict(reversed(body.items()))
        second = signed_in_device.request(method, path, json=reordered, headers=headers)
        assert (second.status_code, second.text) == (first.status_code, first.text), operation_id
        assert count_every_table(owner_engine) == after_first, operation_id


def test_key_reused_with_a_different_body_is_a_conflict_and_saves_nothing(
    signed_in_device: TestClient, owner_engine: Engine
) -> None:
    body, _ = SAMPLE_REQUESTS["createAccount"]
    headers = {"Idempotency-Key": str(uuid4())}
    first = signed_in_device.post("/api/accounts", json=body, headers=headers)
    assert first.status_code == 201, first.text
    before = count_every_table(owner_engine)

    second = signed_in_device.post(
        "/api/accounts", json={**body, "name": "Test Savings"}, headers=headers
    )

    assert second.status_code == 409
    assert second.json() == {"detail": "idempotency_key_reused"}
    assert count_every_table(owner_engine) == before
