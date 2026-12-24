"""Setting the password, signing in and out, and what each leaves in the database."""

import hashlib
import json
import logging
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.db import User
from finance.services.passwords import set_password, sign_in_with_password
from finance.services.sessions import authenticate, sign_out

from .audit_support import chain_problems
from .sign_in_support import (
    COOKIE,
    NEW_PASSWORD,
    OLD_PASSWORD,
    START,
    backend_pid,
    count_sessions,
    save_password,
    save_sign_in,
    sign_in,
    signed_in_token,
    stored_events,
    wait_until_blocked,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_sign_in")]

type NewDevice = Callable[[], TestClient]
type RunSetPassword = Callable[[str, str], tuple[int, str]]

ONE_MICROSECOND = timedelta(microseconds=1)

# Everything an audit event may hold about a row in each table.
SNAPSHOT_KEYS = {
    "users": {"created_at", "password_changed_at"},
    "sessions": {"user_id", "created_at"},
}


def stored_password_hash(engine: Engine) -> str:
    with engine.connect() as connection:
        return connection.execute(text("SELECT password_hash FROM users")).scalar_one()


def only_session_id(engine: Engine) -> str:
    with engine.connect() as connection:
        return str(connection.execute(text("SELECT id FROM sessions")).scalar_one())


def event_snapshot_keys(engine: Engine) -> list[tuple[str, str, set[str] | None, set[str] | None]]:
    """(record_type, action, keys in before, keys in after) for every event, oldest first."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT record_type, action, before, after FROM audit_events ORDER BY id")
        )
        return [
            (
                row.record_type,
                row.action,
                None if row.before is None else set(row.before),
                None if row.after is None else set(row.after),
            )
            for row in rows
        ]


def set_with_command(run_set_password: RunSetPassword, password: str) -> None:
    exit_code, output = run_set_password(password, password)
    assert exit_code == 0, output


# The password command


def test_15_character_password_is_set_as_an_argon2_hash_and_signs_in(
    run_set_password: RunSetPassword, new_device: NewDevice, app_engine: Engine
) -> None:
    assert len(OLD_PASSWORD) == 15
    exit_code, output = run_set_password(OLD_PASSWORD, OLD_PASSWORD)
    assert exit_code == 0, output
    assert output.strip() == "Password set. All devices are signed out."
    assert stored_password_hash(app_engine).startswith("$argon2id$")
    assert sign_in(new_device(), OLD_PASSWORD).status_code == 204


def test_setting_a_new_password_signs_out_every_device_and_replaces_the_old_one(
    run_set_password: RunSetPassword, new_device: NewDevice
) -> None:
    set_with_command(run_set_password, OLD_PASSWORD)
    devices = [new_device(), new_device()]
    for device in devices:
        signed_in_token(device, OLD_PASSWORD)
        assert device.get("/api/session").status_code == 204

    set_with_command(run_set_password, NEW_PASSWORD)

    for device in devices:
        assert device.get("/api/session").status_code == 401
    assert sign_in(new_device(), OLD_PASSWORD).status_code == 401
    assert sign_in(new_device(), NEW_PASSWORD).status_code == 204


# Signing in and out


def test_sign_in_sets_the_cookie_and_the_session_works(
    app_sessions: sessionmaker[Session], new_device: NewDevice
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    device = new_device()
    response = sign_in(device, OLD_PASSWORD)
    assert response.status_code == 204
    [cookie] = response.headers.get_list("set-cookie")
    name_and_token, *attributes = cookie.split("; ")
    assert name_and_token.startswith(f"{COOKIE}=")
    # Attribute names and SameSite's value aren't case-sensitive.
    assert sorted(attribute.lower() for attribute in attributes) == [
        "httponly",
        f"max-age={30 * 24 * 60 * 60}",
        "path=/",
        "samesite=strict",
        "secure",
    ]
    assert device.get("/api/session").status_code == 204


def test_wrong_password_gets_no_cookie(
    app_sessions: sessionmaker[Session], new_device: NewDevice
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    response = sign_in(new_device(), NEW_PASSWORD)
    assert response.status_code == 401
    assert response.json() == {"detail": "wrong_password"}
    assert "set-cookie" not in response.headers


def test_signing_in_before_a_password_is_set_is_a_wrong_password(new_device: NewDevice) -> None:
    response = sign_in(new_device(), OLD_PASSWORD)
    assert response.status_code == 401
    assert response.json() == {"detail": "wrong_password"}
    assert "set-cookie" not in response.headers


def test_sessions_table_holds_the_tokens_hash_and_not_the_token(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    token = save_sign_in(app_sessions, OLD_PASSWORD, now=START)
    with app_engine.connect() as connection:
        row = connection.execute(text("SELECT * FROM sessions")).mappings().one()
    assert bytes(row["token_hash"]) == hashlib.sha256(token.encode()).digest()
    for value in row.values():
        assert token not in str(value)
        assert token.encode() != value


def test_sign_out_ends_only_that_session(
    app_sessions: sessionmaker[Session], new_device: NewDevice
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    this_device, other_device = new_device(), new_device()
    old_token = signed_in_token(this_device, OLD_PASSWORD)
    signed_in_token(other_device, OLD_PASSWORD)

    assert this_device.delete("/api/session").status_code == 204

    assert COOKIE not in this_device.cookies
    # A copy of the cookie, sent by something that ignored being told to drop it.
    replayed = new_device().get("/api/session", headers={"Cookie": f"{COOKIE}={old_token}"})
    assert replayed.status_code == 401
    assert replayed.json() == {"detail": "not_signed_in"}
    assert other_device.get("/api/session").status_code == 204


def test_signing_out_a_session_that_is_already_gone_writes_no_event(
    app_sessions: sessionmaker[Session], app_engine: Engine, owner_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    token = save_sign_in(app_sessions, OLD_PASSWORD, now=START)
    with app_sessions.begin() as session:
        signed_in = authenticate(session, token, now=START)
    assert signed_in is not None
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM sessions"))
    before = stored_events(app_engine)
    with app_sessions.begin() as session:
        sign_out(session, signed_in, now=START, correlation_id=uuid4())
    assert stored_events(app_engine) == before


# Expiry


@pytest.mark.parametrize(
    ("last_used_after", "limit"),
    [
        (timedelta(0), timedelta(days=7)),
        # Used a day before, so only the 30 days since signing in can end it.
        (timedelta(days=29), timedelta(days=30)),
    ],
    ids=["7 days unused", "30 days old"],
)
def test_session_works_until_its_limit_and_not_at_it(
    app_sessions: sessionmaker[Session],
    owner_engine: Engine,
    last_used_after: timedelta,
    limit: timedelta,
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    token = save_sign_in(app_sessions, OLD_PASSWORD, now=START)
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE sessions SET last_used_at = :used"), {"used": START + last_used_after}
        )
    # Rolled back, because authenticating saves a new last-used time.
    with app_sessions() as session:
        assert authenticate(session, token, now=START + limit - ONE_MICROSECOND) is not None
        session.rollback()
    with app_sessions() as session:
        assert authenticate(session, token, now=START + limit) is None


def set_session_age(owner_engine: Engine, *, created: timedelta, last_used: timedelta) -> None:
    """Moves the only session's times into the past, since the API uses the real clock."""
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE sessions SET created_at = now() - CAST(:created AS interval),"
                " last_used_at = now() - CAST(:last_used AS interval)"
            ),
            {"created": created, "last_used": last_used},
        )


def let_time_pass(owner_engine: Engine, elapsed: timedelta) -> None:
    """Moves the only session's times further into the past by the same amount."""
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE sessions SET created_at = created_at - CAST(:elapsed AS interval),"
                " last_used_at = last_used_at - CAST(:elapsed AS interval)"
            ),
            {"elapsed": elapsed},
        )


def test_using_a_session_restarts_its_7_days(
    app_sessions: sessionmaker[Session], new_device: NewDevice, owner_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    device = new_device()
    signed_in_token(device, OLD_PASSWORD)
    set_session_age(owner_engine, created=timedelta(days=6), last_used=timedelta(days=6))
    assert device.get("/api/session").status_code == 204
    # 12 days after signing in, but 6 after that request.
    let_time_pass(owner_engine, timedelta(days=6))
    assert device.get("/api/session").status_code == 204


def test_using_a_session_does_not_extend_its_30_days(
    app_sessions: sessionmaker[Session], new_device: NewDevice, owner_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    device = new_device()
    signed_in_token(device, OLD_PASSWORD)
    set_session_age(owner_engine, created=timedelta(days=29), last_used=timedelta(days=1))
    assert device.get("/api/session").status_code == 204
    # Past the limit by more than the database's clock and this one could differ.
    let_time_pass(owner_engine, timedelta(days=1, minutes=5))
    assert device.get("/api/session").status_code == 401


def test_signing_in_deletes_expired_sessions_without_an_event(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    save_sign_in(app_sessions, OLD_PASSWORD, now=START)
    expired_id = only_session_id(app_engine)
    live_token = save_sign_in(app_sessions, OLD_PASSWORD, now=START + timedelta(days=6))
    events_before = stored_events(app_engine)

    save_sign_in(app_sessions, OLD_PASSWORD, now=START + timedelta(days=8))

    with app_engine.connect() as connection:
        ids = {str(row.id) for row in connection.execute(text("SELECT id FROM sessions"))}
    assert len(ids) == 2
    assert expired_id not in ids
    with app_sessions() as session:
        assert authenticate(session, live_token, now=START + timedelta(days=8)) is not None
    [new_event] = stored_events(app_engine)[len(events_before) :]
    assert new_event[0] == "sessions"
    assert new_event[2] == "create"


def test_reset_writes_no_event_for_an_expired_session(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    save_sign_in(app_sessions, OLD_PASSWORD, now=START)
    events_before = stored_events(app_engine)

    with app_sessions.begin() as session:
        set_password(session, NEW_PASSWORD, now=START + timedelta(days=8), correlation_id=uuid4())

    assert count_sessions(app_engine) == 0
    [new_event] = stored_events(app_engine)[len(events_before) :]
    assert new_event == ("users", "1", "update", "system", "set-password", None)


# Signing in while the password is being reset


def test_sign_in_waits_for_a_reset_then_refuses_the_old_password(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    resetting, signing_in = app_sessions(), app_sessions()
    try:
        # The sign-in's Session already holds the user, old hash included. This variable
        # matters: SQLAlchemy forgets a loaded object that nothing refers to, and the
        # sign-in would then read the new hash whether or not it asked for a fresh one.
        loaded_user = signing_in.get(User, 1)
        assert loaded_user is not None
        waiter, holder = backend_pid(signing_in), backend_pid(resetting)
        # Bounds the wait if the reset is never committed.
        signing_in.execute(text("SET LOCAL lock_timeout = '10s'"))
        set_password(resetting, NEW_PASSWORD, now=START, correlation_id=uuid4())
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                sign_in_with_password,
                signing_in,
                OLD_PASSWORD,
                now=START,
                correlation_id=uuid4(),
            )
            wait_until_blocked(app_engine, waiter=waiter, holder=holder)
            assert not pending.done()
            resetting.commit()
            token = pending.result(timeout=15)
        signing_in.commit()
        assert loaded_user in signing_in
    finally:
        resetting.close()
        signing_in.close()
    assert token is None
    assert count_sessions(app_engine) == 0


def test_reset_waits_for_a_sign_in_then_ends_its_session(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    signing_in, resetting = app_sessions(), app_sessions()
    try:
        waiter, holder = backend_pid(resetting), backend_pid(signing_in)
        # Bounds the wait if the sign-in is never committed.
        resetting.execute(text("SET LOCAL lock_timeout = '10s'"))
        token = sign_in_with_password(signing_in, OLD_PASSWORD, now=START, correlation_id=uuid4())
        assert token is not None
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(
                set_password, resetting, NEW_PASSWORD, now=START, correlation_id=uuid4()
            )
            wait_until_blocked(app_engine, waiter=waiter, holder=holder)
            assert not pending.done()
            signing_in.commit()
            # The session was really saved, so the reset is what removes it.
            assert count_sessions(app_engine) == 1
            pending.result(timeout=15)
        resetting.commit()
    finally:
        signing_in.close()
        resetting.close()
    assert count_sessions(app_engine) == 0


# Audit events


def test_each_change_writes_its_audit_event_and_the_chain_verifies(
    run_set_password: RunSetPassword,
    new_device: NewDevice,
    app_sessions: sessionmaker[Session],
    app_engine: Engine,
) -> None:
    set_with_command(run_set_password, OLD_PASSWORD)
    device = new_device()
    signed_in_token(device, OLD_PASSWORD)
    signed_out_id = only_session_id(app_engine)
    assert device.delete("/api/session").status_code == 204
    signed_in_token(device, OLD_PASSWORD)
    reset_id = only_session_id(app_engine)
    set_with_command(run_set_password, NEW_PASSWORD)

    command = ("system", "set-password")
    user = ("user", "1")
    # Counted rather than listed: a reset's own events have no set order.
    assert Counter(stored_events(app_engine)) == Counter(
        [
            ("users", "1", "create", *command, None),
            ("sessions", signed_out_id, "create", *user, None),
            ("sessions", signed_out_id, "delete", *user, "signed out"),
            ("sessions", reset_id, "create", *user, None),
            ("sessions", reset_id, "delete", *command, "password reset"),
            ("users", "1", "update", *command, None),
        ]
    )
    for record_type, action, before, after in event_snapshot_keys(app_engine):
        keys = SNAPSHOT_KEYS[record_type]
        assert before == (None if action == "create" else keys), (record_type, action)
        assert after == (None if action == "delete" else keys), (record_type, action)
    assert chain_problems(app_sessions) == set()


def test_snapshots_match_across_events_when_now_is_not_in_utc(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    now = START.astimezone(timezone(timedelta(hours=-8)))
    with app_sessions.begin() as session:
        set_password(session, OLD_PASSWORD, now=now, correlation_id=uuid4())
    save_sign_in(app_sessions, OLD_PASSWORD, now=now)
    # Updates the user and deletes the session, reading both back from the database.
    with app_sessions.begin() as session:
        set_password(session, NEW_PASSWORD, now=now, correlation_id=uuid4())

    with app_engine.connect() as connection:
        rows = connection.execute(
            text("SELECT record_type, action, before, after FROM audit_events")
        ).all()
    events = {(row.record_type, row.action): row for row in rows}
    assert events["users", "update"].before == events["users", "create"].after
    assert events["sessions", "delete"].before == events["sessions", "create"].after


def test_no_password_token_or_hash_reaches_an_event_or_a_log(
    run_set_password: RunSetPassword,
    new_device: NewDevice,
    app_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.DEBUG):
        set_with_command(run_set_password, OLD_PASSWORD)
        password_hashes = [stored_password_hash(app_engine)]
        device = new_device()
        tokens = [signed_in_token(device, OLD_PASSWORD)]
        assert device.delete("/api/session").status_code == 204
        tokens.append(signed_in_token(device, OLD_PASSWORD))
        set_with_command(run_set_password, NEW_PASSWORD)
        password_hashes.append(stored_password_hash(app_engine))

    with app_engine.connect() as connection:
        events = [
            json.dumps(dict(row), default=str)
            for row in connection.execute(text("SELECT * FROM audit_events")).mappings()
        ]
    assert events
    recorded = "\n".join([*events, caplog.text])
    secrets = [
        OLD_PASSWORD,
        NEW_PASSWORD,
        *tokens,
        *(hashlib.sha256(token.encode()).hexdigest() for token in tokens),
        # The last part of an Argon2 string is the hash itself.
        *(password_hash.rsplit("$", 1)[1] for password_hash in password_hashes),
    ]
    for secret in secrets:
        assert secret not in recorded


def test_sign_in_saves_no_session_if_its_audit_event_cannot_be_written(
    app_sessions: sessionmaker[Session],
    new_device: NewDevice,
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    save_password(app_sessions, OLD_PASSWORD)
    device = new_device()
    with owner_engine.begin() as connection:
        connection.execute(text("REVOKE INSERT ON audit_events FROM runway_app"))
    try:
        response = sign_in(device, OLD_PASSWORD)
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("GRANT INSERT ON audit_events TO runway_app"))
    assert response.status_code == 500
    assert "set-cookie" not in response.headers
    assert count_sessions(app_engine) == 0
