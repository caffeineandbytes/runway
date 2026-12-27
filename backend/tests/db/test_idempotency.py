"""finance.services.idempotency."""

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.services.idempotency import IdempotencyKeyReusedError, run_once

from .ledger_support import NOW
from .sign_in_support import backend_pid, wait_until_blocked

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_ledger")]


def save(
    session: Session,
    key: UUID,
    response: str,
    writes: list[str],
    *,
    operation: str = "createAccount",
) -> str:
    """One request. If it does the write, it adds its response to writes."""

    def write() -> str:
        writes.append(response)
        return response

    return run_once(
        session,
        key=key,
        operation=operation,
        request='{"name": "Test Checking"}',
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


def test_key_reused_for_another_operation_is_refused(
    app_sessions: sessionmaker[Session],
) -> None:
    key = uuid4()
    writes: list[str] = []
    with app_sessions.begin() as session:
        save(session, key, "from the first", writes)
    with app_sessions() as session, pytest.raises(IdempotencyKeyReusedError):
        save(session, key, "from the second", writes, operation="createTransaction")
    assert writes == ["from the first"]
