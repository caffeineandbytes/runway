"""finance.db.audit.record_event, its transactions, and the audit_events constraints."""

import secrets
import time
import traceback
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import cast
from uuid import UUID

import pytest
from psycopg import errors
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session, sessionmaker

from finance.core.audit import Actor, ActorType, AuditAction, EventFields, compute_hash
from finance.db.audit import AuditEvent, AuditWriteError, record_event

from .audit_support import (
    BLANK_REASONS,
    OCCURRED_AT,
    SECRET_ACTOR,
    SECRET_AFTER,
    SECRET_BEFORE,
    SECRET_MARKERS,
    SECRET_REASON,
    ZERO_HASH,
    Payload,
    a_row,
    assert_linked_in_order,
    chain_problems,
    constraint_on,
    insert_row,
    insert_widget,
    stored_chain,
    write_event,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_audit_log")]


class ForcedError(Exception):
    """Raised by a test to make a service-style transaction fail."""


# Transactions


def service_that_fails_after_writing(sessions: sessionmaker[Session]) -> None:
    """Shaped like a service: one transaction, a change, its event, then an error."""
    with sessions.begin() as session:
        widget_id = insert_widget(session, "rolled back")
        event = write_event(session, record_id=str(widget_id))
        # The insert really happened before the error.
        assert event.id > 0
        raise ForcedError


def test_change_and_event_commit_together(app_sessions: sessionmaker[Session]) -> None:
    with app_sessions.begin() as session:
        widget_id = insert_widget(session, "committed")
        event = write_event(session, record_id=str(widget_id), after={"name": "committed"})
    with app_sessions() as session:
        name = session.execute(
            text("SELECT name FROM test_support.widgets WHERE id = :id"), {"id": widget_id}
        ).scalar_one()
        record_id = session.execute(
            text("SELECT record_id FROM audit_events WHERE id = :id"), {"id": event.id}
        ).scalar_one()
    assert name == "committed"
    assert record_id == str(widget_id)


def test_forced_error_rolls_back_change_and_event(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with pytest.raises(ForcedError):
        service_that_fails_after_writing(app_sessions)
    with app_engine.connect() as connection:
        widgets = connection.execute(text("SELECT count(*) FROM test_support.widgets"))
        assert widgets.scalar_one() == 0
    assert stored_chain(app_engine) == []


def test_writer_flushes_but_never_commits(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with app_sessions() as session:
        write_event(session)
        # Visible inside the writer's transaction, invisible outside until a commit.
        assert session.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 1
        assert stored_chain(app_engine) == []


# The chain


def test_first_event_links_to_32_zero_bytes(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with app_sessions.begin() as session:
        event = write_event(session)
    assert event.prev_hash == ZERO_HASH
    [(_, prev_hash, _, _)] = stored_chain(app_engine)
    assert prev_hash == ZERO_HASH


def test_several_events_in_one_transaction_chain_in_order(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with app_sessions.begin() as session:
        events = [write_event(session, record_id=str(number)) for number in range(3)]
    stored = stored_chain(app_engine)
    assert [event_id for event_id, *_ in stored] == [event.id for event in events]
    assert_linked_in_order(stored)
    assert chain_problems(app_sessions) == set()


def test_chain_follows_id_when_times_go_backwards(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    ids: list[int] = []
    for days in range(4):
        with app_sessions.begin() as session:
            ids.append(write_event(session, occurred_at=OCCURRED_AT - timedelta(days=days)).id)
    stored = stored_chain(app_engine)
    assert [event_id for event_id, *_ in stored] == ids
    assert_linked_in_order(stored)
    assert chain_problems(app_sessions) == set()


def test_every_event_is_written_with_hash_version_1(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with app_sessions.begin() as session:
        events = [write_event(session) for _ in range(2)]
    assert [event.hash_version for event in events] == [1, 1]
    assert [version for *_, version in stored_chain(app_engine)] == [1, 1]


def _wait_until_waiting_on_advisory_lock(engine: Engine, pid: int) -> None:
    deadline = time.monotonic() + 5
    with engine.connect() as connection:
        while time.monotonic() < deadline:
            waiting = connection.execute(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks"
                    " WHERE pid = :pid AND locktype = 'advisory' AND NOT granted)"
                ),
                {"pid": pid},
            ).scalar_one()
            connection.rollback()
            if waiting:
                return
            time.sleep(0.05)
    pytest.fail("The second writer never waited on the advisory lock")


def test_second_writer_waits_for_the_first_then_links_to_it(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    first, second = app_sessions(), app_sessions()
    try:
        # A writes and holds its transaction, and so the lock, open.
        event_a = write_event(first, record_id="a")
        second_pid = second.execute(text("SELECT pg_backend_pid()")).scalar_one()
        # If the writer took no lock, B would wait on A's row instead, then fail: bound it.
        second.execute(text("SET LOCAL lock_timeout = '10s'"))
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending_b = pool.submit(write_event, second, record_id="b")
            _wait_until_waiting_on_advisory_lock(app_engine, second_pid)
            assert not pending_b.done()
            first.commit()
            event_b = pending_b.result(timeout=10)
        second.commit()
    finally:
        first.close()
        second.close()
    assert event_b.prev_hash == event_a.hash
    assert [event_id for event_id, *_ in stored_chain(app_engine)] == [event_a.id, event_b.id]
    assert chain_problems(app_sessions) == set()


ROUND_TRIP_BEFORE: Payload = {
    "nothing": None,
    "flags": [True, False, None],
    "nested": {"list": [1, [2, {"deep": "yes"}]], "empty_object": {}, "empty_list": []},
    "text": 'Café ☕ 日本語 🙂 "quoted" \\ back\nslash',
    "big": 10**18,
    "small": -(10**18),
    "max_bigint": 2**63 - 1,
    "min_bigint": -(2**63),
    "beyond_bigint": 2**64 + 1,
    "zero": 0,
}


def test_payload_round_trips_through_the_database_and_verifies(
    app_sessions: sessionmaker[Session],
) -> None:
    after: Payload = {**ROUND_TRIP_BEFORE, "text": "Ünïcödé", "big": 10**18 - 1}
    with app_sessions.begin() as session:
        event = write_event(
            session,
            action=AuditAction.UPDATE,
            before=ROUND_TRIP_BEFORE,
            after=after,
            # Stored as an instant; read back in UTC.
            occurred_at=OCCURRED_AT.astimezone(timezone(timedelta(hours=5, minutes=30))),
        )
    with app_sessions() as session:
        stored = session.execute(
            text("SELECT before, after FROM audit_events WHERE id = :id"), {"id": event.id}
        ).one()
    assert stored.before == ROUND_TRIP_BEFORE
    assert stored.after == after
    assert chain_problems(app_sessions) == set()


# Stored values


def test_every_column_is_stored_as_passed(app_sessions: sessionmaker[Session]) -> None:
    # Every value differs from the others and from write_event's defaults, so a swapped or
    # dropped argument shows.
    fields = EventFields(
        hash_version=1,
        occurred_at=datetime(2026, 3, 4, 5, 6, 7, 891011, tzinfo=timezone(timedelta(hours=-7))),
        actor=Actor(ActorType.IMPORT, "batch-17"),
        action=AuditAction.VOID,
        record_type="gadgets",
        record_id="gadget-42",
        before={"name": "old", "voided": False},
        after={"name": "old", "voided": True},
        reason="entered twice",
        correlation_id=UUID("3f0c9a52-7d1e-4b68-8a35-c2e94d6b1f70"),
        prev_hash=ZERO_HASH,
    )
    with app_sessions.begin() as session:
        event = record_event(
            session,
            actor=fields.actor,
            action=fields.action,
            record_type=fields.record_type,
            record_id=fields.record_id,
            before=fields.before,
            after=fields.after,
            reason=fields.reason,
            correlation_id=fields.correlation_id,
            occurred_at=fields.occurred_at,
        )
    with app_sessions() as session:
        stored = session.execute(text("SELECT * FROM audit_events")).mappings().one()
    assert dict(stored) == {
        "id": event.id,
        # Aware datetimes compare as instants.
        "occurred_at": fields.occurred_at,
        "actor_type": "import",
        "actor_id": "batch-17",
        "action": "void",
        "record_type": "gadgets",
        "record_id": "gadget-42",
        "before": {"name": "old", "voided": False},
        "after": {"name": "old", "voided": True},
        "reason": "entered twice",
        "correlation_id": fields.correlation_id,
        "hash_version": 1,
        "prev_hash": ZERO_HASH,
        "hash": compute_hash(fields),
    }
    assert chain_problems(app_sessions) == set()


NAME_ONLY: Payload = {"name": "a"}


@pytest.mark.parametrize(
    ("action", "before", "after", "nulls"),
    [
        (AuditAction.CREATE, None, NAME_ONLY, (True, False)),
        (AuditAction.UPDATE, NAME_ONLY, None, (False, True)),
    ],
    ids=["before", "after"],
)
def test_missing_payload_is_stored_as_sql_null(
    app_sessions: sessionmaker[Session],
    action: AuditAction,
    before: Payload | None,
    after: Payload | None,
    nulls: tuple[bool, bool],
) -> None:
    # A JSON null isn't a SQL NULL: it would satisfy the check that one payload is present.
    with app_sessions.begin() as session:
        write_event(session, action=action, before=before, after=after)
    with app_sessions() as session:
        stored = session.execute(
            text("SELECT before IS NULL, after IS NULL FROM audit_events")
        ).one()
    assert tuple(stored) == nulls


@pytest.mark.parametrize(("before", "after"), [({}, None), (None, {})], ids=["before", "after"])
def test_empty_payload_is_not_a_missing_one(
    app_sessions: sessionmaker[Session], before: Payload | None, after: Payload | None
) -> None:
    with app_sessions.begin() as session:
        write_event(session, action=AuditAction.UPDATE, before=before, after=after)
    with app_sessions() as session:
        stored = session.execute(text("SELECT before, after FROM audit_events")).one()
    assert tuple(stored) == (before, after)
    assert chain_problems(app_sessions) == set()


# Writer validation


def assert_refused(
    sessions: sessionmaker[Session],
    error_type: type[Exception],
    write: Callable[[Session], AuditEvent],
) -> None:
    """The writer raises error_type and adds nothing, even if the caller then commits.

    The commit also shows that the error came before the database: a failed statement
    would have left the transaction unusable.
    """
    with sessions() as session:
        with pytest.raises(error_type):
            write(session)
        assert session.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 0
        session.commit()
    with sessions() as session:
        assert session.execute(text("SELECT count(*) FROM audit_events")).scalar_one() == 0


@pytest.mark.parametrize("reason", BLANK_REASONS.values(), ids=BLANK_REASONS.keys())
def test_void_without_a_reason_raises(
    app_sessions: sessionmaker[Session], reason: str | None
) -> None:
    assert_refused(
        app_sessions,
        ValueError,
        lambda session: write_event(
            session, action=AuditAction.VOID, before={"name": "a"}, reason=reason
        ),
    )


@pytest.mark.parametrize("reason", BLANK_REASONS.values(), ids=BLANK_REASONS.keys())
def test_delete_without_a_reason_raises(
    app_sessions: sessionmaker[Session], reason: str | None
) -> None:
    assert_refused(
        app_sessions,
        ValueError,
        lambda session: write_event(
            session, action=AuditAction.DELETE, before={"name": "a"}, after=None, reason=reason
        ),
    )


def test_delete_with_a_reason_is_saved_and_verifies(app_sessions: sessionmaker[Session]) -> None:
    with app_sessions.begin() as session:
        write_event(
            session, action=AuditAction.DELETE, before={"name": "a"}, after=None, reason="expired"
        )
    with app_sessions() as session:
        stored = session.execute(text("SELECT action, reason FROM audit_events")).one()
    assert tuple(stored) == ("delete", "expired")
    assert chain_problems(app_sessions) == set()


def test_both_payloads_none_raises(app_sessions: sessionmaker[Session]) -> None:
    assert_refused(
        app_sessions, ValueError, lambda session: write_event(session, before=None, after=None)
    )


def test_naive_occurred_at_raises(app_sessions: sessionmaker[Session]) -> None:
    naive = datetime(2026, 12, 17, 8, 30)  # noqa: DTZ001
    assert_refused(
        app_sessions, ValueError, lambda session: write_event(session, occurred_at=naive)
    )


@pytest.mark.parametrize("side", ["before", "after"])
def test_float_in_a_payload_raises_type_error(
    app_sessions: sessionmaker[Session], side: str
) -> None:
    payload = cast("Payload", {"amounts": [1, 1.5]})
    before, after = (payload, NAME_ONLY) if side == "before" else (NAME_ONLY, payload)
    assert_refused(
        app_sessions,
        TypeError,
        lambda session: write_event(session, action=AuditAction.UPDATE, before=before, after=after),
    )


@pytest.mark.parametrize("bad", ["\x00", "\ud800"], ids=["NUL", "lone surrogate"])
def test_string_that_cannot_be_stored_raises_value_error(
    app_sessions: sessionmaker[Session], bad: str
) -> None:
    assert_refused(
        app_sessions,
        ValueError,
        lambda session: write_event(session, after={"name": f"a{bad}"}),
    )


# Errors from the database


PROBE_RECORD_TYPE = "probe-record"
PROBE_CONSTRAINT = "ck_audit_events_test_probe"


def write_leaky_event(sessions: sessionmaker[Session]) -> AuditWriteError:
    """Write an event full of distinctive values that the database will reject."""
    with sessions() as session, pytest.raises(AuditWriteError) as caught:
        write_event(
            session,
            actor=SECRET_ACTOR,
            action=AuditAction.VOID,
            record_type=PROBE_RECORD_TYPE,
            before=SECRET_BEFORE,
            after=SECRET_AFTER,
            reason=SECRET_REASON,
        )
    return caught.value


def assert_carries_no_payload(error: AuditWriteError) -> None:
    # format_exception includes any chained cause or context, as a log would.
    shown = str(error) + repr(error) + "".join(traceback.format_exception(error))
    for marker in SECRET_MARKERS:
        assert marker not in shown


@pytest.fixture
def probe_constraint(owner_engine: Engine) -> Iterator[None]:
    """A temporary check that rejects PROBE_RECORD_TYPE.

    The writer checks void reasons and empty payloads itself, so no real check constraint
    can fail through it. This one can, and PostgreSQL's error for a failed check quotes
    the whole row ("Failing row contains ..."), which is the leak being tested for.
    """
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                f"ALTER TABLE audit_events ADD CONSTRAINT {PROBE_CONSTRAINT}"
                f" CHECK (record_type <> '{PROBE_RECORD_TYPE}')"
            )
        )
    try:
        yield
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f"ALTER TABLE audit_events DROP CONSTRAINT {PROBE_CONSTRAINT}"))


@pytest.mark.usefixtures("probe_constraint")
def test_failed_check_names_the_constraint_and_carries_no_payload(
    app_sessions: sessionmaker[Session],
) -> None:
    error = write_leaky_event(app_sessions)
    assert PROBE_CONSTRAINT in str(error)
    assert_carries_no_payload(error)


def test_failed_unique_names_the_constraint_and_carries_no_payload(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    # Two hand-inserted rows: the newest (highest id) has hash H, and an older one already
    # follows H. The writer links to the newest, so its insert breaks unique prev_hash.
    newest_hash = secrets.token_bytes(32)
    with owner_engine.begin() as connection:
        insert_row(connection, a_row(id=2_000_000_000, hash=newest_hash))
        insert_row(connection, a_row(id=1_999_999_999, prev_hash=newest_hash))
    error = write_leaky_event(app_sessions)
    assert constraint_on(owner_engine, "prev_hash", "u")[0] in str(error)
    assert_carries_no_payload(error)


# Constraints, checked by inserting rows by hand as the app role


def assert_rejected(engine: Engine, row: dict[str, object], error_type: type[Exception]) -> None:
    with engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        insert_row(connection, row)
    assert isinstance(caught.value.orig, error_type), type(caught.value.orig).__name__


def test_a_valid_hand_inserted_row_is_accepted(app_engine: Engine) -> None:
    """The baseline for the constraint tests: each one changes a single column of this."""
    with app_engine.begin() as connection:
        insert_row(connection, a_row())


NOT_NULL_COLUMNS = [
    "occurred_at",
    "actor_type",
    "actor_id",
    "action",
    "record_type",
    "record_id",
    "correlation_id",
    "hash_version",
    "prev_hash",
    "hash",
]


@pytest.mark.parametrize("column", NOT_NULL_COLUMNS)
def test_null_required_column_is_rejected(app_engine: Engine, column: str) -> None:
    assert_rejected(app_engine, a_row(**{column: None}), errors.NotNullViolation)


@pytest.mark.parametrize("actor_type", ["admin", "USER", "", "system "])
def test_unknown_actor_type_is_rejected(app_engine: Engine, actor_type: str) -> None:
    assert_rejected(app_engine, a_row(actor_type=actor_type), errors.CheckViolation)


@pytest.mark.parametrize("action", ["replace", "random", "approve", "CREATE", ""])
def test_unknown_action_is_rejected(app_engine: Engine, action: str) -> None:
    assert_rejected(app_engine, a_row(action=action), errors.CheckViolation)


@pytest.mark.parametrize("reason", BLANK_REASONS.values(), ids=BLANK_REASONS.keys())
def test_void_without_a_reason_is_rejected(app_engine: Engine, reason: str | None) -> None:
    row = a_row(action="void", before='{"name": "a"}', reason=reason)
    assert_rejected(app_engine, row, errors.CheckViolation)


def test_void_with_a_reason_is_accepted(app_engine: Engine) -> None:
    with app_engine.begin() as connection:
        insert_row(connection, a_row(action="void", before='{"name": "a"}', reason="duplicate"))


@pytest.mark.parametrize("reason", BLANK_REASONS.values(), ids=BLANK_REASONS.keys())
def test_delete_without_a_reason_is_rejected(app_engine: Engine, reason: str | None) -> None:
    row = a_row(action="delete", before='{"name": "a"}', after=None, reason=reason)
    # The same row with a reason is accepted, so the reason is why this one isn't.
    with app_engine.connect() as connection:
        insert_row(connection, {**row, "reason": "expired"})
        connection.rollback()
    assert_rejected(app_engine, row, errors.CheckViolation)


def test_both_payloads_null_is_rejected(app_engine: Engine) -> None:
    assert_rejected(app_engine, a_row(before=None, after=None), errors.CheckViolation)


@pytest.mark.parametrize("column", ["hash", "prev_hash"])
@pytest.mark.parametrize("length", [0, 31, 33, 64])
def test_hash_that_is_not_32_bytes_is_rejected(
    app_engine: Engine, column: str, length: int
) -> None:
    row = a_row(**{column: secrets.token_bytes(length)})
    assert_rejected(app_engine, row, errors.CheckViolation)


@pytest.mark.parametrize("version", [0, 2, -1])
def test_hash_version_other_than_1_is_rejected(app_engine: Engine, version: int) -> None:
    assert_rejected(app_engine, a_row(hash_version=version), errors.CheckViolation)


@pytest.mark.parametrize("column", ["prev_hash", "hash"])
def test_duplicate_hash_is_rejected(app_engine: Engine, column: str) -> None:
    first = a_row()
    with app_engine.begin() as connection:
        insert_row(connection, first)
    assert_rejected(app_engine, a_row(**{column: first[column]}), errors.UniqueViolation)


def test_id_cannot_be_chosen_without_overriding(app_engine: Engine) -> None:
    with app_engine.connect() as connection, pytest.raises(DBAPIError) as caught:
        insert_row(connection, a_row(id=1), overriding=False)
    assert isinstance(caught.value.orig, errors.GeneratedAlways), type(caught.value.orig).__name__
