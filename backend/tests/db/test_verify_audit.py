"""verify-audit: the checking service, and the command around it.

Which rows are reported, and why, is checked through finance.services.audit. The command
is run as a subprocess for what only it does: exit codes and what it prints.
"""

import os
import re
import secrets
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import Engine, make_url, text
from sqlalchemy.orm import Session, sessionmaker

from finance.core.audit import AuditAction
from finance.db import make_engine
from finance.services.audit import ProblemKind, verify_audit_chain
from finance.settings import Settings

from .audit_support import (
    SECRET_ACTOR,
    SECRET_AFTER,
    SECRET_BEFORE,
    SECRET_MARKERS,
    SECRET_REASON,
    a_row,
    chain_problems,
    constraint_on,
    insert_row,
    rolled_back_write,
    stored_chain,
    write_chain,
    write_event,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_audit_log")]

HASH_MISMATCH = ProblemKind.HASH_MISMATCH
BROKEN_LINK = ProblemKind.BROKEN_LINK
UNREADABLE = ProblemKind.UNREADABLE


def as_owner(owner_engine: Engine, statement: str, **params: object) -> None:
    """Tamper with the log the way someone with owner access in psql could."""
    with owner_engine.begin() as connection:
        connection.execute(text(statement), params)


def alter(owner_engine: Engine, event_id: int) -> None:
    as_owner(
        owner_engine, "UPDATE audit_events SET record_id = 'tampered' WHERE id = :id", id=event_id
    )


def delete(owner_engine: Engine, event_id: int) -> None:
    as_owner(owner_engine, "DELETE FROM audit_events WHERE id = :id", id=event_id)


def put_float_in(owner_engine: Engine, event_id: int, value: str = "1.5") -> None:
    as_owner(
        owner_engine,
        "UPDATE audit_events SET after = jsonb_set(after, '{amount}', CAST(:value AS jsonb))"
        " WHERE id = :id",
        id=event_id,
        value=value,
    )


SWAPPED_COLUMNS = (
    "occurred_at",
    "actor_type",
    "actor_id",
    "action",
    "record_type",
    "record_id",
    "before",
    "after",
    "reason",
    "correlation_id",
    "hash_version",
    "prev_hash",
    "hash",
)


def swap_all_but_id(owner_engine: Engine, first_id: int, second_id: int) -> None:
    """Swap every column except id between two rows.

    Unique constraints are checked row by row, so the first row's hashes are parked on
    placeholder values while the second row takes them.
    """
    select_columns = ", ".join(
        f"CAST({c} AS text) AS {c}" if c in {"before", "after"} else c for c in SWAPPED_COLUMNS
    )
    assignments = ", ".join(
        f"{c} = CAST(:{c} AS jsonb)" if c in {"before", "after"} else f"{c} = :{c}"
        for c in SWAPPED_COLUMNS
    )
    # Column names are the fixed tuple above.
    update = f"UPDATE audit_events SET {assignments} WHERE id = :target"  # noqa: S608
    with owner_engine.begin() as connection:
        rows = {
            row.id: dict(row._mapping)  # pyright: ignore[reportPrivateUsage]
            for row in connection.execute(
                text(f"SELECT id, {select_columns} FROM audit_events WHERE id IN (:a, :b)"),  # noqa: S608
                {"a": first_id, "b": second_id},
            )
        }
        connection.execute(
            text("UPDATE audit_events SET prev_hash = :p, hash = :h WHERE id = :id"),
            {"p": secrets.token_bytes(32), "h": secrets.token_bytes(32), "id": first_id},
        )
        connection.execute(text(update), {**rows[first_id], "target": second_id})
        connection.execute(text(update), {**rows[second_id], "target": first_id})


# Clean chains


def test_clean_chain_has_no_problems(app_sessions: sessionmaker[Session]) -> None:
    write_chain(app_sessions, 3)
    with app_sessions() as session:
        report = verify_audit_chain(session)
    assert report.checked == 3
    assert list(report.problems) == []


def test_empty_table_has_no_problems(app_sessions: sessionmaker[Session]) -> None:
    with app_sessions() as session:
        report = verify_audit_chain(session)
    assert report.checked == 0
    assert list(report.problems) == []


def test_rolled_back_write_leaves_a_gap_and_the_chain_passes(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    [first] = write_chain(app_sessions, 1)
    gap = rolled_back_write(app_sessions)
    [last] = write_chain(app_sessions, 1)
    assert first < gap < last
    assert [event_id for event_id, *_ in stored_chain(app_engine)] == [first, last]
    assert chain_problems(app_sessions) == set()


def test_clean_chain_passes_with_the_session_in_another_time_zone(
    app_sessions: sessionmaker[Session],
) -> None:
    write_chain(app_sessions, 3)
    with app_sessions() as session:
        session.execute(text("SET TIME ZONE 'America/New_York'"))
        try:
            assert session.execute(text("SHOW TimeZone")).scalar_one() == "America/New_York"
            report = verify_audit_chain(session)
        finally:
            # SET outlasts the transaction; don't hand this connection back to the pool so.
            session.execute(text("RESET TimeZone"))
            session.commit()
    assert report.checked == 3
    assert list(report.problems) == []


def test_links_are_checked_across_batches(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 6)
    # A checker that forgot the previous hash at a batch boundary would report the first
    # row of each batch, and one that counted per batch would lose the total. Batches of
    # four leave the last one part full.
    for batch_size in (2, 4):
        with app_sessions() as session:
            report = verify_audit_chain(session, batch_size=batch_size)
        assert report.checked == 6
        assert list(report.problems) == []
    # ids[3] now starts a batch, and follows ids[1] from the batch before.
    delete(owner_engine, ids[2])
    assert chain_problems(app_sessions, batch_size=2) == {(ids[3], BROKEN_LINK)}


# Tampering


def test_altered_row_is_a_hash_mismatch(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 3)
    alter(owner_engine, ids[1])
    assert chain_problems(app_sessions) == {(ids[1], HASH_MISMATCH)}


def write_full_chain(sessions: sessionmaker[Session], count: int) -> list[int]:
    """Like write_chain, but with before, after, and reason all filled in."""
    ids: list[int] = []
    for number in range(count):
        with sessions.begin() as session:
            event = write_event(
                session,
                action=AuditAction.VOID,
                record_id=str(number),
                before={"name": "a", "voided": False},
                after={"name": "a", "voided": True},
                reason="duplicate",
            )
            ids.append(event.id)
    return ids


# Every hashed column, with SQL for a different value that the constraints still allow.
# hash_version is tested separately: any other version makes a row unreadable.
EDITS = {
    "occurred_at": "occurred_at + interval '1 microsecond'",
    "actor_type": "'user'",
    "actor_id": "'someone-else'",
    "action": "'update'",
    "record_type": "'gadgets'",
    "record_id": "'tampered'",
    "before": """'{"name": "b", "voided": false}'""",
    "after": """'{"name": "b", "voided": true}'""",
    "reason": "'mistake'",
    "correlation_id": "gen_random_uuid()",
    "prev_hash": "sha256('tampered')",
}


@pytest.mark.parametrize("column", EDITS)
def test_editing_any_hashed_column_is_a_hash_mismatch(
    app_sessions: sessionmaker[Session], owner_engine: Engine, column: str
) -> None:
    ids = write_full_chain(app_sessions, 3)
    assert chain_problems(app_sessions) == set()
    as_owner(
        owner_engine,
        f"UPDATE audit_events SET {column} = {EDITS[column]} WHERE id = :id",  # noqa: S608
        id=ids[1],
    )
    expected = {(ids[1], HASH_MISMATCH)}
    if column == "prev_hash":
        expected.add((ids[1], BROKEN_LINK))
    assert chain_problems(app_sessions) == expected


@pytest.mark.parametrize("column", ["before", "after"])
def test_removing_a_payload_is_a_hash_mismatch(
    app_sessions: sessionmaker[Session], owner_engine: Engine, column: str
) -> None:
    ids = write_full_chain(app_sessions, 3)
    as_owner(
        owner_engine,
        f"UPDATE audit_events SET {column} = NULL WHERE id = :id",  # noqa: S608
        id=ids[1],
    )
    assert chain_problems(app_sessions) == {(ids[1], HASH_MISMATCH)}


def test_editing_the_stored_hash_also_breaks_the_next_link(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 4)
    as_owner(
        owner_engine,
        "UPDATE audit_events SET hash = sha256('tampered') WHERE id = :id",
        id=ids[1],
    )
    assert chain_problems(app_sessions) == {(ids[1], HASH_MISMATCH), (ids[2], BROKEN_LINK)}


def test_two_altered_rows_are_both_reported(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 5)
    alter(owner_engine, ids[1])
    alter(owner_engine, ids[3])
    assert chain_problems(app_sessions) == {(ids[1], HASH_MISMATCH), (ids[3], HASH_MISMATCH)}


def test_deleted_row_makes_the_next_a_broken_link(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 4)
    delete(owner_engine, ids[1])
    assert chain_problems(app_sessions) == {(ids[2], BROKEN_LINK)}


def test_deleted_first_row_makes_the_next_a_broken_link(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 3)
    delete(owner_engine, ids[0])
    assert chain_problems(app_sessions) == {(ids[1], BROKEN_LINK)}


def test_inserted_row_is_reported_with_the_row_after_it(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    write_chain(app_sessions, 1)
    gap = rolled_back_write(app_sessions)
    [last] = write_chain(app_sessions, 1)
    with owner_engine.begin() as connection:
        insert_row(connection, a_row(id=gap))
    # Neither of a_row's random hashes is right, so the inserted row has both problems.
    # The row after it is untouched, but no longer follows the row before it.
    assert chain_problems(app_sessions) == {
        (gap, HASH_MISMATCH),
        (gap, BROKEN_LINK),
        (last, BROKEN_LINK),
    }


def test_swapping_two_adjacent_rows_reports_both_and_the_next(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 4)
    swap_all_but_id(owner_engine, ids[1], ids[2])
    # Each row's hash still matches its own content: only the links are wrong.
    assert chain_problems(app_sessions) == {
        (ids[1], BROKEN_LINK),
        (ids[2], BROKEN_LINK),
        (ids[3], BROKEN_LINK),
    }


def test_unreadable_row_is_reported_and_checking_carries_on(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 5)
    put_float_in(owner_engine, ids[1])
    alter(owner_engine, ids[3])
    # ids[2] is not a broken link: the unreadable row's stored hash still anchors it.
    assert chain_problems(app_sessions) == {(ids[1], UNREADABLE), (ids[3], HASH_MISMATCH)}


def test_unreadable_row_can_also_be_a_broken_link(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 4)
    delete(owner_engine, ids[1])
    put_float_in(owner_engine, ids[2])
    # Checking the link needs only the stored hashes, not the contents.
    assert chain_problems(app_sessions) == {(ids[2], UNREADABLE), (ids[2], BROKEN_LINK)}


def test_empty_actor_id_is_unreadable(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 3)
    # The database allows it, but no Actor can be built from it.
    as_owner(owner_engine, "UPDATE audit_events SET actor_id = '' WHERE id = :id", id=ids[1])
    assert chain_problems(app_sessions) == {(ids[1], UNREADABLE)}


def test_unknown_hash_version_is_unreadable(
    app_sessions: sessionmaker[Session], owner_engine: Engine
) -> None:
    ids = write_chain(app_sessions, 3)
    # The check constraint allows only 1, so the owner drops it first, as a careless
    # migration might. It's put back afterwards.
    name, definition = constraint_on(owner_engine, "hash_version", "c")
    as_owner(owner_engine, f'ALTER TABLE audit_events DROP CONSTRAINT "{name}"')
    try:
        as_owner(
            owner_engine, "UPDATE audit_events SET hash_version = 99 WHERE id = :id", id=ids[1]
        )
        assert chain_problems(app_sessions) == {(ids[1], UNREADABLE)}
    finally:
        as_owner(owner_engine, "UPDATE audit_events SET hash_version = 1")
        as_owner(owner_engine, f'ALTER TABLE audit_events ADD CONSTRAINT "{name}" {definition}')


# The command


class VerifyAudit:
    """Runs the installed verify-audit script, pointed at the test database."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url

    def __call__(self, **env: str) -> subprocess.CompletedProcess[str]:
        script = Path(sys.executable).with_name("verify-audit")
        return subprocess.run(
            [str(script)],
            env={**os.environ, "DATABASE_URL": self.database_url, **env},
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )


FIRST_COMMAND_ID = 500_001


@pytest.fixture
def verify_audit(db_settings: Settings, owner_engine: Engine) -> VerifyAudit:
    """The command. Event ids start high, so in its output they can't pass for counts."""
    as_owner(
        owner_engine, f"ALTER TABLE audit_events ALTER COLUMN id RESTART WITH {FIRST_COMMAND_ID}"
    )
    return VerifyAudit(str(db_settings.database_url))


PROBLEM_NAMES = {
    HASH_MISMATCH: "hash mismatch",
    BROKEN_LINK: "broken link",
    UNREADABLE: "unreadable",
}


def numbers_in(line: str) -> list[int]:
    return [int(digits) for digits in re.findall(r"\d+", line)]


def assert_reports(
    result: subprocess.CompletedProcess[str],
    bad_rows: dict[int, set[ProblemKind]],
    *,
    checked: int,
) -> None:
    """The output is one line for each bad row, naming its problems, then the summary.

    An uncaught exception also exits 1, so the exit code alone proves nothing.
    """
    output = result.stdout + result.stderr
    assert "Traceback" not in output, output
    assert result.returncode == (1 if bad_rows else 0), output
    lines = [line for line in result.stdout.splitlines() if line.strip()]
    assert len(lines) == len(bad_rows) + 1, output
    *row_lines, summary = lines
    reported: dict[int, set[ProblemKind]] = {}
    for line in row_lines:
        [event_id] = [number for number in numbers_in(line) if number >= FIRST_COMMAND_ID]
        reported[event_id] = {kind for kind, name in PROBLEM_NAMES.items() if name in line.lower()}
    assert reported == bad_rows
    # Events checked, then bad rows.
    assert numbers_in(summary) == [checked, len(bad_rows)], summary


def test_command_exits_0_on_a_clean_chain(
    app_sessions: sessionmaker[Session], verify_audit: VerifyAudit
) -> None:
    write_chain(app_sessions, 3)
    assert_reports(verify_audit(), {}, checked=3)


def test_command_exits_0_on_an_empty_table(verify_audit: VerifyAudit) -> None:
    assert_reports(verify_audit(), {}, checked=0)


def test_command_exits_0_with_the_session_in_another_time_zone(
    app_sessions: sessionmaker[Session],
    db_settings: Settings,
    verify_audit: VerifyAudit,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_chain(app_sessions, 3)
    # PostgreSQL applies PGTZ after the engine's own setting, so it wins. The command
    # inherits it.
    monkeypatch.setenv("PGTZ", "America/New_York")
    engine = make_engine(str(db_settings.database_url))
    try:
        with engine.connect() as connection:
            zone = connection.execute(text("SHOW TimeZone")).scalar_one()
    finally:
        engine.dispose()
    assert zone == "America/New_York"
    assert_reports(verify_audit(), {}, checked=3)


def test_command_reports_an_altered_row_and_exits_1(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 3)
    alter(owner_engine, ids[1])
    assert_reports(verify_audit(), {ids[1]: {HASH_MISMATCH}}, checked=3)


def test_command_reports_two_altered_rows_on_a_line_each(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 5)
    alter(owner_engine, ids[1])
    alter(owner_engine, ids[3])
    assert_reports(verify_audit(), {ids[1]: {HASH_MISMATCH}, ids[3]: {HASH_MISMATCH}}, checked=5)


def test_command_reports_an_altered_prev_hash_as_one_row_with_both_problems(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 3)
    as_owner(
        owner_engine,
        "UPDATE audit_events SET prev_hash = sha256('tampered') WHERE id = :id",
        id=ids[1],
    )
    assert_reports(verify_audit(), {ids[1]: {HASH_MISMATCH, BROKEN_LINK}}, checked=3)


def test_command_reports_a_deleted_row_as_a_broken_link_and_exits_1(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 4)
    delete(owner_engine, ids[1])
    assert_reports(verify_audit(), {ids[2]: {BROKEN_LINK}}, checked=3)


def test_command_reports_an_unreadable_row_and_exits_1(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 3)
    put_float_in(owner_engine, ids[1])
    assert_reports(verify_audit(), {ids[1]: {UNREADABLE}}, checked=3)


def test_command_reports_every_kind_of_problem(
    app_sessions: sessionmaker[Session], owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    ids = write_chain(app_sessions, 7)
    alter(owner_engine, ids[1])
    put_float_in(owner_engine, ids[2])
    delete(owner_engine, ids[4])
    assert_reports(
        verify_audit(),
        {ids[1]: {HASH_MISMATCH}, ids[2]: {UNREADABLE}, ids[5]: {BROKEN_LINK}},
        checked=6,
    )


SECRET_FLOAT = "3.1415926535"
SECRET_FLOAT_DIGITS = "1415926535"


def test_command_output_never_contains_payloads_actors_reasons_or_hashes(
    app_sessions: sessionmaker[Session],
    app_engine: Engine,
    owner_engine: Engine,
    verify_audit: VerifyAudit,
) -> None:
    ids: list[int] = []
    for number in range(5):
        with app_sessions.begin() as session:
            event = write_event(
                session,
                actor=SECRET_ACTOR,
                action=AuditAction.VOID,
                record_id=str(number),
                before=SECRET_BEFORE,
                after=SECRET_AFTER,
                reason=SECRET_REASON,
            )
            ids.append(event.id)
    hashes = [
        h.hex() for _, prev_hash, hash_, _ in stored_chain(app_engine) for h in (prev_hash, hash_)
    ]
    # One of each problem: a mismatch, an unreadable row, and a broken link.
    alter(owner_engine, ids[1])
    put_float_in(owner_engine, ids[2], SECRET_FLOAT)
    delete(owner_engine, ids[3])
    result = verify_audit()
    assert_reports(
        result,
        {ids[1]: {HASH_MISMATCH}, ids[2]: {UNREADABLE}, ids[4]: {BROKEN_LINK}},
        checked=4,
    )
    output = result.stdout + result.stderr
    for marker in (*SECRET_MARKERS, SECRET_FLOAT_DIGITS):
        assert marker not in output
    for hash_hex in hashes:
        assert hash_hex[:16] not in output.lower()


def test_command_exits_2_when_it_cannot_connect(
    db_settings: Settings, verify_audit: VerifyAudit
) -> None:
    marker = "Pangolin-pw-5772156649"
    unreachable = (
        make_url(str(db_settings.database_url))
        .set(port=1, password=marker)
        .render_as_string(hide_password=False)
    )
    result = verify_audit(DATABASE_URL=unreachable)
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "DATABASE_URL" in output
    assert "Pangolin" not in output
    assert "5772156649" not in output


def test_command_exits_2_when_settings_are_invalid(
    db_settings: Settings, verify_audit: VerifyAudit
) -> None:
    # The role guard refuses anything but runway_app.
    as_owner_role = (
        make_url(str(db_settings.database_url))
        .set(username="runway_owner")
        .render_as_string(hide_password=False)
    )
    result = verify_audit(DATABASE_URL=as_owner_role)
    output = result.stdout + result.stderr
    assert result.returncode == 2, output
    assert "DATABASE_URL" in output


def test_command_exits_2_without_permission_to_read(
    owner_engine: Engine, verify_audit: VerifyAudit
) -> None:
    as_owner(owner_engine, "REVOKE SELECT ON audit_events FROM runway_app")
    try:
        result = verify_audit()
    finally:
        as_owner(owner_engine, "GRANT SELECT ON audit_events TO runway_app")
    assert result.returncode == 2, result.stdout + result.stderr
