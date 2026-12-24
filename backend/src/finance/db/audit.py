"""The audit_events table and its writer, called by services in their own transaction."""

from datetime import datetime
from uuid import UUID

import psycopg
from sqlalchemy import (
    BigInteger,
    DateTime,
    Identity,
    LargeBinary,
    SmallInteger,
    Text,
    Uuid,
    func,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Mapped, Session, mapped_column

from finance.core.audit import (
    FIRST_PREV_HASH,
    HASH_VERSION,
    Actor,
    AuditAction,
    EventFields,
    JsonValue,
    compute_hash,
)
from finance.db.base import Base

# Any fixed number works, as long as nothing else in the app locks on it.
AUDIT_CHAIN_LOCK = 7_283_001

ACTIONS_THAT_NEED_REASON = frozenset({AuditAction.VOID, AuditAction.DELETE})


class AuditWriteError(Exception):
    """The database rejected an audit event. Names the constraint, never the payload."""


class AuditEvent(Base):
    """A stored audit event. Its check constraints are only in the migrations."""

    __tablename__ = "audit_events"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    actor_type: Mapped[str] = mapped_column(Text)
    actor_id: Mapped[str] = mapped_column(Text)
    action: Mapped[str] = mapped_column(Text)
    record_type: Mapped[str] = mapped_column(Text)
    record_id: Mapped[str] = mapped_column(Text)
    # none_as_null: None is stored as SQL NULL. The default is a JSON null, which would
    # satisfy the check that before or after is present.
    before: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    after: Mapped[dict[str, JsonValue] | None] = mapped_column(JSONB(none_as_null=True))
    reason: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[UUID] = mapped_column(Uuid)
    hash_version: Mapped[int] = mapped_column(SmallInteger)
    prev_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)


def record_event(  # noqa: PLR0913 - every argument is required, by design
    session: Session,
    *,
    actor: Actor,
    action: AuditAction,
    record_type: str,
    record_id: str,
    before: dict[str, JsonValue] | None,
    after: dict[str, JsonValue] | None,
    reason: str | None,
    correlation_id: UUID,
    occurred_at: datetime,
) -> AuditEvent:
    """Add an event to the chain in the caller's transaction. Flushes, never commits.

    Expects Read Committed, PostgreSQL's default, so that the read after the lock sees the
    event another writer just committed.
    """
    if before is None and after is None:
        raise ValueError("an audit event needs before, after, or both")
    if action in ACTIONS_THAT_NEED_REASON and (reason is None or not reason.strip()):
        raise ValueError(f"a {action.value} needs a reason")

    # The caller's own pending changes go first, so an error in them isn't reported as an
    # audit error.
    session.flush()
    # One writer at a time. The lock lasts until the caller commits or rolls back.
    session.execute(select(func.pg_advisory_xact_lock(AUDIT_CHAIN_LOCK)))
    latest_hash = session.scalar(select(AuditEvent.hash).order_by(AuditEvent.id.desc()).limit(1))

    fields = EventFields(
        hash_version=HASH_VERSION,
        occurred_at=occurred_at,
        actor=actor,
        action=action,
        record_type=record_type,
        record_id=record_id,
        before=before,
        after=after,
        reason=reason,
        correlation_id=correlation_id,
        prev_hash=FIRST_PREV_HASH if latest_hash is None else latest_hash,
    )
    event = AuditEvent(
        occurred_at=fields.occurred_at,
        actor_type=fields.actor.type.value,
        actor_id=fields.actor.id,
        action=fields.action.value,
        record_type=fields.record_type,
        record_id=fields.record_id,
        before=fields.before,
        after=fields.after,
        reason=fields.reason,
        correlation_id=fields.correlation_id,
        hash_version=fields.hash_version,
        prev_hash=fields.prev_hash,
        hash=compute_hash(fields),
    )
    session.add(event)
    try:
        session.flush()
    except DBAPIError as error:
        # `from None`: PostgreSQL's own message quotes the whole rejected row.
        raise AuditWriteError(_describe(error)) from None
    return event


def _describe(error: DBAPIError) -> str:
    cause = error.orig
    if isinstance(cause, psycopg.Error):
        if cause.diag.constraint_name:
            return f"audit event rejected by constraint {cause.diag.constraint_name}"
        return f"audit event not saved (SQLSTATE {cause.sqlstate or 'none'})"
    return "audit event not saved"
