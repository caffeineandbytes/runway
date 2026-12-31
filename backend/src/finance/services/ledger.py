"""Adding transactions and their entries to the ledger."""

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from finance.core.audit import Actor, AuditAction, JsonValue, snapshot_time
from finance.core.ledger import NewEntry, TransactionStatus, check_entries
from finance.core.money import Currency, Money
from finance.db.audit import record_event
from finance.db.ledger import Entry, Transaction


def require_usd(amount: Money) -> None:
    """Raise ValueError for any other currency, which the ledger's tables refuse."""
    if amount.currency is not Currency.USD:
        raise ValueError("the ledger only holds USD")


def insert_transaction(
    session: Session,
    *,
    description: str,
    status: TransactionStatus,
    entries: Sequence[NewEntry],
    now: datetime,
) -> int:
    """Add a transaction and its entries. The caller must record its audit event."""
    # Checked here because PostgreSQL's error for a rejected row quotes the whole row.
    if not description.strip():
        raise ValueError("a transaction needs a description")
    check_entries(entries)
    for entry in entries:
        require_usd(entry.amount)
    transaction = Transaction(
        description=description,
        status=status.value,
        entry_count=len(entries),
        created_at=now,
    )
    session.add(transaction)
    session.flush()  # Assigns the ID.
    session.add_all(
        Entry(
            transaction_id=transaction.id,
            account_id=entry.account_id,
            amount=entry.amount.amount,
            currency=entry.amount.currency.value,
            entry_date=entry.entry_date,
        )
        for entry in entries
    )
    session.flush()
    return transaction.id


def record_transaction_created(
    session: Session, transaction_id: int, *, actor: Actor, now: datetime, correlation_id: UUID
) -> None:
    """Write the audit event for a transaction that insert_transaction added."""
    transaction = session.get_one(Transaction, transaction_id)
    entries = session.scalars(
        select(Entry).where(Entry.transaction_id == transaction_id).order_by(Entry.id)
    ).all()
    record_event(
        session,
        actor=actor,
        action=AuditAction.CREATE,
        record_type="transactions",
        record_id=str(transaction_id),
        before=None,
        after=_snapshot(transaction, entries),
        reason=None,
        correlation_id=correlation_id,
        occurred_at=now,
    )


def _snapshot(transaction: Transaction, entries: Sequence[Entry]) -> dict[str, JsonValue]:
    """What an audit event holds about a transaction. Its entries have no events of their own."""
    voided_at = transaction.voided_at
    return {
        "description": transaction.description,
        "status": transaction.status,
        "replaces_id": transaction.replaces_id,
        "voided_at": None if voided_at is None else snapshot_time(voided_at),
        "created_at": snapshot_time(transaction.created_at),
        "entries": [
            {
                "id": entry.id,
                "account_id": entry.account_id,
                "amount": {"amount": entry.amount, "currency": entry.currency},
                "entry_date": entry.entry_date.isoformat(),
            }
            for entry in entries
        ],
    }
