"""Read-only check of the audit log's hash chain.

Stub: names and types only. Nothing is implemented yet.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from sqlalchemy.orm import Session


class ProblemKind(StrEnum):
    HASH_MISMATCH = "hash mismatch"
    BROKEN_LINK = "broken link"
    UNREADABLE = "unreadable"


@dataclass(frozen=True, slots=True)
class ChainProblem:
    """One bad row. Holds its id and what's wrong, never its contents."""

    event_id: int
    kind: ProblemKind


@dataclass(frozen=True, slots=True)
class ChainReport:
    checked: int
    problems: Sequence[ChainProblem]


def verify_audit_chain(session: Session, *, batch_size: int = 1000) -> ChainReport:
    """Check every event in id order, reading batch_size rows at a time."""
    raise NotImplementedError
