"""The database's own balance check, and the service that adds transactions."""

from datetime import UTC, date, datetime

import pytest
from psycopg import errors
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from finance.core.ledger import AccountType, NewEntry, TransactionStatus
from finance.core.money import Currency, Money
from finance.services import ledger as ledger_service

from .ledger_support import add_account, assert_ledger_is_sound, count_rows, usd

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_ledger")]

CREATED_AT = datetime(2026, 12, 24, 8, 30, tzinfo=UTC)
ENTRY_DATE = date(2026, 12, 24)


# The database's check. Raw SQL as the app role, so nothing else can reject these rows.


@pytest.fixture
def account_ids(clean_ledger: None, app_sessions: sessionmaker[Session]) -> tuple[int, int]:
    """Two committed accounts for entries to move money between."""
    with app_sessions.begin() as session:
        return insert_account(session, "Test Checking"), insert_account(session, "Test Savings")


def insert_account(session: Session, name: str) -> int:
    return session.execute(
        text(
            "INSERT INTO accounts (type, name, currency, created_at)"
            " VALUES ('checking', :name, 'USD', :created_at) RETURNING id"
        ),
        {"name": name, "created_at": CREATED_AT},
    ).scalar_one()


def insert_transaction(session: Session, entry_count: int) -> int:
    return session.execute(
        text(
            "INSERT INTO transactions (description, status, entry_count, created_at)"
            " VALUES ('Test transaction', 'posted', :entry_count, :created_at) RETURNING id"
        ),
        {"entry_count": entry_count, "created_at": CREATED_AT},
    ).scalar_one()


def insert_entry(session: Session, transaction_id: int, account_id: int, amount: int) -> None:
    session.execute(
        text(
            "INSERT INTO entries (transaction_id, account_id, amount, currency, entry_date)"
            " VALUES (:transaction_id, :account_id, :amount, 'USD', :entry_date)"
        ),
        {
            "transaction_id": transaction_id,
            "account_id": account_id,
            "amount": amount,
            "entry_date": ENTRY_DATE,
        },
    )


def assert_commit_fails_the_balance_check(session: Session) -> str:
    """Returns the database's error text."""
    with pytest.raises(IntegrityError) as caught:
        session.commit()
    error = caught.value.orig
    assert isinstance(error, errors.CheckViolation), type(error).__name__
    assert error.diag.constraint_name == "transactions_balance"
    return str(error)


@pytest.mark.parametrize(
    "amounts",
    [
        pytest.param([], id="no entries"),
        # Also a non-zero sum, which can't be avoided: an entry's amount is never zero.
        pytest.param([987654], id="one entry"),
        # The right number of entries, so only the sum is wrong.
        pytest.param([987654, -123456], id="non-zero sum"),
    ],
)
def test_commit_fails_for_an_incomplete_or_unbalanced_transaction(
    app_sessions: sessionmaker[Session], account_ids: tuple[int, int], amounts: list[int]
) -> None:
    with app_sessions() as session:
        transaction_id = insert_transaction(session, entry_count=2)
        for account_id, amount in zip(account_ids, amounts, strict=False):
            insert_entry(session, transaction_id, account_id, amount)
        message = assert_commit_fails_the_balance_check(session)

    # Errors can end up in logs, so the text has neither an amount nor the sum.
    for digits in ("987654", "123456", "864198"):
        assert digits not in message


def test_balanced_pair_cannot_be_added_to_a_committed_transaction(
    app_sessions: sessionmaker[Session], account_ids: tuple[int, int]
) -> None:
    first, second = account_ids
    with app_sessions() as session:
        # Three entries, so a check that always expects two fails here.
        transaction_id = insert_transaction(session, entry_count=3)
        insert_entry(session, transaction_id, first, -1250)
        insert_entry(session, transaction_id, second, 1000)
        insert_entry(session, transaction_id, second, 250)
        session.commit()

    # The sum stays zero, so only the number of entries is wrong.
    with app_sessions() as session:
        insert_entry(session, transaction_id, first, 300)
        insert_entry(session, transaction_id, second, -300)
        assert_commit_fails_the_balance_check(session)


# The service


@pytest.mark.parametrize(
    ("description", "amounts"),
    [
        pytest.param("Test transaction", (-1250, 1249), id="unbalanced entries"),
        pytest.param(" \t", (-1250, 1250), id="blank description"),
    ],
)
def test_service_refuses_a_bad_transaction_before_writing(
    app_sessions: sessionmaker[Session],
    account_ids: tuple[int, int],
    description: str,
    amounts: tuple[int, int],
) -> None:
    entries = [
        NewEntry(account_id, usd(amount), ENTRY_DATE)
        for account_id, amount in zip(account_ids, amounts, strict=True)
    ]
    with app_sessions() as session:
        with pytest.raises(ValueError):  # noqa: PT011 - the message is free to change
            ledger_service.insert_transaction(
                session,
                description=description,
                status=TransactionStatus.POSTED,
                entries=entries,
                now=CREATED_AT,
            )
        # Runs the deferred balance check on any rows left behind.
        session.commit()
        assert count_rows(session, "transactions") == 0
        assert count_rows(session, "entries") == 0


def test_service_refuses_another_currency_without_quoting_an_amount(
    app_sessions: sessionmaker[Session], account_ids: tuple[int, int]
) -> None:
    first, second = account_ids
    with app_sessions() as session:
        with pytest.raises(ValueError) as caught:  # noqa: PT011 - the message is free to change
            ledger_service.insert_transaction(
                session,
                description="Test transaction",
                status=TransactionStatus.POSTED,
                entries=[
                    NewEntry(first, Money(-987654, Currency.XTS), ENTRY_DATE),
                    NewEntry(second, Money(987654, Currency.XTS), ENTRY_DATE),
                ],
                now=CREATED_AT,
            )
        assert "987654" not in str(caught.value)
        assert count_rows(session, "transactions") == 0


@pytest.mark.usefixtures("clean_audit_log")
def test_ledger_is_sound_after_adding_accounts(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    with app_sessions.begin() as session:
        accounts = [
            add_account(session, "Test Checking", opening_cents=250_000),
            add_account(session, "Test Card", AccountType.CREDIT_CARD, opening_cents=-48_019),
            add_account(session, "Test Savings", AccountType.SAVINGS, opening_cents=0),
            add_account(session, "Test Cash", AccountType.CASH),
        ]
    with app_sessions() as session:
        # Only a non-zero opening balance adds a transaction.
        assert count_rows(session, "transactions") == 2
        audited = session.execute(
            text(
                "SELECT record_id FROM audit_events"
                " WHERE record_type = 'accounts' AND action = 'create'"
            )
        ).scalars()
        # Sorted lists rather than sets, so an account with two events fails.
        assert sorted(audited) == sorted(str(account.id) for account in accounts)
    assert_ledger_is_sound(app_engine)
