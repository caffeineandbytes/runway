"""The audit writer, called by services inside their own database transaction.

Stub: names and types only. Nothing is implemented yet.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from finance.core.audit import Actor, AuditAction, JsonValue


class AuditWriteError(Exception):
    """The database rejected an audit event. Names the constraint, never the payload."""


class AuditEvent:
    """A stored audit event. Not mapped to a table yet."""

    id: int
    hash_version: int
    prev_hash: bytes
    hash: bytes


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
    """Add an event to the chain in the caller's transaction. Flushes, never commits."""
    raise NotImplementedError
