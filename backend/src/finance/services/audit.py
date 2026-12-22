"""Read-only check of the audit log's hash chain."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from finance.core.audit import (
    FIRST_PREV_HASH,
    Actor,
    ActorType,
    AuditAction,
    EventFields,
    compute_hash,
)
from finance.db.audit import AuditEvent


class ProblemKind(StrEnum):
    HASH_MISMATCH = "hash mismatch"
    BROKEN_LINK = "broken link"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class ChainProblem:
    """One thing wrong with one row. Holds the row's id, never its contents."""

    event_id: int
    kind: ProblemKind


@dataclass(frozen=True, slots=True)
class ChainReport:
    checked: int
    problems: Sequence[ChainProblem]


def verify_audit_chain(session: Session, *, batch_size: int = 1000) -> ChainReport:
    """Check every event in id order, reading batch_size rows at a time."""
    events = session.scalars(
        select(AuditEvent)
        .order_by(AuditEvent.id)
        # populate_existing: check what is stored now, not a copy the session already holds.
        .execution_options(yield_per=batch_size, populate_existing=True)
    )
    checked = 0
    problems: list[ChainProblem] = []
    expected_prev_hash = FIRST_PREV_HASH
    for event in events:
        checked += 1
        content_problem = _check_content(event)
        if content_problem is not None:
            problems.append(ChainProblem(event.id, content_problem))
        if event.prev_hash != expected_prev_hash:
            problems.append(ChainProblem(event.id, ProblemKind.BROKEN_LINK))
        # The stored hash, even on a bad row, so one bad row doesn't blame the next.
        expected_prev_hash = event.hash
    return ChainReport(checked, problems)


def _check_content(event: AuditEvent) -> ProblemKind | None:
    """Whether the row still matches its own hash."""
    try:
        recomputed = compute_hash(
            EventFields(
                hash_version=event.hash_version,
                occurred_at=event.occurred_at,
                actor=Actor(ActorType(event.actor_type), event.actor_id),
                action=AuditAction(event.action),
                record_type=event.record_type,
                record_id=event.record_id,
                before=event.before,
                after=event.after,
                reason=event.reason,
                correlation_id=event.correlation_id,
                prev_hash=event.prev_hash,
            )
        )
    except TypeError, ValueError:
        # The error is dropped: it could describe the row's contents.
        return ProblemKind.UNREADABLE
    return None if recomputed == event.hash else ProblemKind.HASH_MISMATCH
