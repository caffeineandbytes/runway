"""Helpers shared by the audit log's database tests."""

import json
import secrets
from collections.abc import Mapping
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.core.audit import Actor, ActorType, AuditAction, JsonValue
from finance.db.audit import AuditEvent, record_event
from finance.services.audit import ProblemKind, verify_audit_chain

type Payload = dict[str, JsonValue]

TEST_ACTOR = Actor(ActorType.SYSTEM, "test")
OCCURRED_AT = datetime(2026, 12, 17, 8, 30, tzinfo=UTC)
DEFAULT_AFTER: Payload = {"name": "a"}
ZERO_HASH = bytes(32)

# What counts as blank in a void's reason: these 29 characters, and nothing else.
BLANK_CHARACTERS = [
    chr(code)
    for code in (
        *range(0x0009, 0x000D + 1),
        *range(0x001C, 0x0020 + 1),
        0x0085,
        0x00A0,
        0x1680,
        *range(0x2000, 0x200A + 1),
        0x2028,
        0x2029,
        0x202F,
        0x205F,
        0x3000,
    )
]
BLANK_REASONS: dict[str, str | None] = {
    "none": None,
    "empty": "",
    "tab": "\t",
    "all 29 characters": "".join(BLANK_CHARACTERS),
}

# Distinctive values, so a leak can't be a coincidence. The digits are long enough never
# to match an event id or a line number, and are looked for on their own. They're
# constants because a traceback quotes source lines: a literal in the failing call would
# show up there.
SECRET_ACTOR = Actor(ActorType.IMPORT, "Narwhal-actor-7319482650")
SECRET_REASON = "Quokka reason 2718281828"
SECRET_BEFORE: Payload = {"memo": "Zebra-before-4815162342", "amount": 1623424863}
SECRET_AFTER: Payload = {"memo": "Ibis-after-9041776325", "amount": 5772156649, "voided": True}
SECRET_MARKERS = (
    "Narwhal",
    "7319482650",
    "Quokka",
    "2718281828",
    "Zebra",
    "4815162342",
    "1623424863",
    "Ibis",
    "9041776325",
    "5772156649",
)


def insert_widget(session: Session, name: str) -> int:
    return session.execute(
        text("INSERT INTO test_support.widgets (name) VALUES (:name) RETURNING id"),
        {"name": name},
    ).scalar_one()


def write_event(
    session: Session,
    *,
    actor: Actor = TEST_ACTOR,
    action: AuditAction = AuditAction.CREATE,
    record_type: str = "widgets",
    record_id: str = "1",
    before: Payload | None = None,
    after: Payload | None = DEFAULT_AFTER,
    reason: str | None = None,
    correlation_id: UUID | None = None,
    occurred_at: datetime = OCCURRED_AT,
) -> AuditEvent:
    """record_event with defaults, so each test spells out only what it's about."""
    return record_event(
        session,
        actor=actor,
        action=action,
        record_type=record_type,
        record_id=record_id,
        before=before,
        after=after,
        reason=reason,
        correlation_id=uuid4() if correlation_id is None else correlation_id,
        occurred_at=occurred_at,
    )


def write_chain(sessions: sessionmaker[Session], count: int) -> list[int]:
    """count events, each committed in its own transaction. Returns their ids in order."""
    ids: list[int] = []
    for number in range(count):
        with sessions.begin() as session:
            ids.append(write_event(session, record_id=str(number)).id)
    return ids


def rolled_back_write(sessions: sessionmaker[Session]) -> int:
    """Writes an event, then rolls back. Returns the id it used, which is now a gap."""
    with sessions() as session:
        event = write_event(session)
        event_id = event.id
        session.rollback()
    return event_id


def chain_problems(
    sessions: sessionmaker[Session], *, batch_size: int | None = None
) -> set[tuple[int, ProblemKind]]:
    """Every (event id, problem) verify_audit_chain reports."""
    with sessions() as session:
        report = (
            verify_audit_chain(session)
            if batch_size is None
            else verify_audit_chain(session, batch_size=batch_size)
        )
    return {(problem.event_id, problem.kind) for problem in report.problems}


def stored_chain(engine: Engine) -> list[tuple[int, bytes, bytes, int]]:
    """(id, prev_hash, hash, hash_version) for every event, in id order."""
    with engine.connect() as connection:
        rows = connection.execute(
            text("SELECT id, prev_hash, hash, hash_version FROM audit_events ORDER BY id")
        )
        return [(row.id, bytes(row.prev_hash), bytes(row.hash), row.hash_version) for row in rows]


def assert_linked_in_order(chain: list[tuple[int, bytes, bytes, int]]) -> None:
    """Each event in a stored_chain follows the one before it, starting from zero bytes."""
    expected_prev = ZERO_HASH
    for _, prev_hash, hash_, _ in chain:
        assert prev_hash == expected_prev
        expected_prev = hash_


def constraint_on(engine: Engine, column: str, kind: str) -> tuple[str, str]:
    """(name, definition) of the one constraint on just this audit_events column.

    kind is pg_constraint's contype: "c" for a check, "u" for unique.
    """
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT c.conname, pg_get_constraintdef(c.oid) AS definition"
                " FROM pg_constraint c JOIN pg_attribute a ON a.attrelid = c.conrelid"
                " WHERE c.conrelid = CAST('audit_events' AS regclass)"
                " AND c.contype = :kind AND a.attname = :column AND c.conkey = ARRAY[a.attnum]"
            ),
            {"kind": kind, "column": column},
        ).one()
        return str(row.conname), str(row.definition)


# Rows inserted by hand, bypassing the writer


def a_row(**changes: object) -> dict[str, object]:
    """A valid audit_events row, as raw column values, with any column replaced.

    before and after are JSON text. The hashes are random, so they're unique but don't
    chain: fine for constraint tests, and how a row typed into psql would look.
    """
    row: dict[str, object] = {
        "occurred_at": OCCURRED_AT,
        "actor_type": "system",
        "actor_id": "test",
        "action": "create",
        "record_type": "widgets",
        "record_id": "1",
        "before": None,
        "after": json.dumps(DEFAULT_AFTER),
        "reason": None,
        "correlation_id": uuid4(),
        "hash_version": 1,
        "prev_hash": secrets.token_bytes(32),
        "hash": secrets.token_bytes(32),
    }
    row.update(changes)
    return row


def insert_row(
    connection: Connection, row: Mapping[str, object], *, overriding: bool | None = None
) -> int:
    """Insert a raw row. By default, a row with an id uses OVERRIDING SYSTEM VALUE."""
    columns = list(row)
    values = [f"CAST(:{c} AS jsonb)" if c in {"before", "after"} else f":{c}" for c in columns]
    if overriding is None:
        overriding = "id" in row
    clause = " OVERRIDING SYSTEM VALUE" if overriding else ""
    # Column names come from a_row and the tests, never from outside input.
    statement = (
        f"INSERT INTO audit_events ({', '.join(columns)}){clause}"  # noqa: S608
        f" VALUES ({', '.join(values)}) RETURNING id"
    )
    return connection.execute(text(statement), dict(row)).scalar_one()
