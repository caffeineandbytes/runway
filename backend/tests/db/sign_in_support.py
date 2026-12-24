"""Helpers shared by the sign-in database tests."""

import time
from datetime import UTC, datetime
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.services.passwords import set_password, sign_in_with_password

COOKIE = "runway_session"
# Exactly 15 characters, the shortest allowed.
OLD_PASSWORD = "fake-password-1"
NEW_PASSWORD = "fake-password-new"
START = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)


# Through the API


def sign_in(device: TestClient, password: str) -> Response:
    return device.post("/api/session", json={"password": password})


def signed_in_token(device: TestClient, password: str) -> str:
    """Signs the device in and returns the token from its cookie."""
    response = sign_in(device, password)
    assert response.status_code == 204, response.text
    return device.cookies[COOKIE]


# Through the services, at a chosen time


def save_password(sessions: sessionmaker[Session], password: str) -> None:
    with sessions.begin() as session:
        set_password(session, password, now=START, correlation_id=uuid4())


def save_sign_in(sessions: sessionmaker[Session], password: str, *, now: datetime) -> str:
    with sessions.begin() as session:
        token = sign_in_with_password(session, password, now=now, correlation_id=uuid4())
    assert token is not None
    return token


# What is stored


def count_sessions(engine: Engine) -> int:
    with engine.connect() as connection:
        return connection.execute(text("SELECT count(*) FROM sessions")).scalar_one()


def stored_events(engine: Engine) -> list[tuple[str, str, str, str, str, str | None]]:
    """(record_type, record_id, action, actor_type, actor_id, reason), oldest first."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT record_type, record_id, action, actor_type, actor_id, reason"
                " FROM audit_events ORDER BY id"
            )
        )
        return [
            (
                row.record_type,
                row.record_id,
                row.action,
                row.actor_type,
                row.actor_id,
                row.reason,
            )
            for row in rows
        ]


# Overlapping transactions


def backend_pid(session: Session) -> int:
    return session.execute(text("SELECT pg_backend_pid()")).scalar_one()


def wait_until_blocked(engine: Engine, *, waiter: int, holder: int) -> None:
    """Returns once the waiter's connection is waiting for a lock the holder's has."""
    deadline = time.monotonic() + 5
    with engine.connect() as connection:
        while time.monotonic() < deadline:
            blocked = connection.execute(
                text("SELECT :holder = ANY (pg_blocking_pids(:waiter))"),
                {"holder": holder, "waiter": waiter},
            ).scalar_one()
            connection.rollback()
            if blocked:
                return
            time.sleep(0.05)
    pytest.fail("The second transaction never waited for the first")
