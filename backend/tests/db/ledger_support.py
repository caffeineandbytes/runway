"""Helpers shared by the ledger's database tests."""

from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import Engine, text
from sqlalchemy.orm import Session

from finance.core.audit import Actor, ActorType
from finance.core.ledger import AccountType
from finance.core.money import Currency, Money
from finance.services.accounts import AccountSummary, OpeningBalance, create_account

TEST_USER = Actor(ActorType.USER, "1")
NOW = datetime(2026, 12, 24, 8, 30, tzinfo=UTC)
TODAY = date(2026, 12, 24)
# Not the date of NOW, so the two can't be mixed up.
OPENED_ON = date(2026, 12, 20)


def usd(cents: int) -> Money:
    return Money(cents, Currency.USD)


def add_account(
    session: Session,
    name: str,
    account_type: AccountType = AccountType.CHECKING,
    *,
    opening_cents: int | None = None,
    correlation_id: UUID | None = None,
) -> AccountSummary:
    """create_account with defaults. Any opening balance is as of OPENED_ON."""
    return create_account(
        session,
        name=name,
        account_type=account_type,
        opening=None if opening_cents is None else OpeningBalance(usd(opening_cents), OPENED_ON),
        actor=TEST_USER,
        now=NOW,
        correlation_id=uuid4() if correlation_id is None else correlation_id,
    )


def count_rows(session: Session, table: str) -> int:
    # Table names come from the tests, never from outside input.
    return session.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608


def assert_ledger_is_sound(engine: Engine) -> None:
    """Every committed transaction is complete and audited, and all entries sum to zero.

    Only for transactions added through the services: one inserted by hand has no event.
    Tests that call this need clean_audit_log too: an old event could have the same ID.
    """
    with engine.connect() as connection:
        sums_to_zero = connection.execute(
            text("SELECT coalesce(sum(amount), 0) = 0 FROM entries")
        ).scalar_one()
        incomplete = connection.execute(
            text(
                "SELECT t.id FROM transactions t WHERE t.entry_count <>"
                " (SELECT count(*) FROM entries e WHERE e.transaction_id = t.id)"
            )
        ).all()
        without_one_event = connection.execute(
            text(
                "SELECT t.id FROM transactions t WHERE 1 <>"
                " (SELECT count(*) FROM audit_events a WHERE a.record_type = 'transactions'"
                " AND a.action = 'create' AND a.record_id = CAST(t.id AS text))"
            )
        ).all()
    assert sums_to_zero, "All entries together don't sum to zero"
    assert incomplete == [], "Transactions whose entries don't match entry_count"
    assert without_one_event == [], "Transactions without exactly one create event"
