"""Adding transactions and their entries to the ledger."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session

from finance.core.audit import Actor
from finance.core.ledger import NewEntry, TransactionStatus


def insert_transaction(
    session: Session,
    *,
    description: str,
    status: TransactionStatus,
    entries: Sequence[NewEntry],
    now: datetime,
) -> int:
    """Add a transaction and its entries. The caller must record its audit event."""
    raise NotImplementedError


def record_transaction_created(
    session: Session, transaction_id: int, *, actor: Actor, now: datetime, correlation_id: UUID
) -> None:
    """Write the audit event for a transaction that insert_transaction added."""
    raise NotImplementedError
