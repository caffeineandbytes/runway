"""The accounts a newly migrated database starts with, and finance.services.accounts."""

import traceback
from datetime import date, datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.core.ledger import MAX_AMOUNT, AccountType, NewEntry, TransactionStatus
from finance.core.money import Currency, Money
from finance.services.accounts import (
    AccountBalance,
    AccountNameTakenError,
    OpeningBalance,
    create_account,
    list_balances,
)
from finance.services.ledger import insert_transaction, record_transaction_created

from .audit_support import chain_problems
from .ledger_support import (
    NOW,
    OPENED_ON,
    TEST_USER,
    TODAY,
    add_account,
    assert_ledger_is_sound,
    count_rows,
    usd,
)

pytestmark = [pytest.mark.db, pytest.mark.usefixtures("clean_ledger")]

STARTER_ACCOUNTS = {
    "opening_balance": ["Opening Balances"],
    "expense": [
        "Housing",
        "Loan Interest",
        "Groceries",
        "Restaurants",
        "Household",
        "Utilities",
        "Insurance",
        "Transportation",
        "Health",
        "Pets",
        "Personal Care",
        "Fitness",
        "Subscriptions",
        "Shopping",
        "Entertainment",
        "Travel",
        "Gifts and Donations",
        "Taxes",
        "Fees and Card Interest",
        "Other",
    ],
    "income": ["Salary", "Interest", "Other Income"],
}

# The same name in different case. Constants because a traceback quotes source lines: a
# literal in the failing call would show up there.
TAKEN_NAME = "Quokka Checking"
SAME_NAME_IN_OTHER_CASE = "qUOKKA cHECKING"


def test_migrated_database_has_opening_balances_and_starter_categories(
    app_engine: Engine,
) -> None:
    with app_engine.connect() as connection:
        rows = connection.execute(text("SELECT type, name FROM accounts"))
        stored = [(str(row.type), str(row.name)) for row in rows]
    # Sorted lists rather than sets, so a row seeded twice fails.
    assert sorted(stored) == sorted(
        (type_, name) for type_, names in STARTER_ACCOUNTS.items() for name in names
    )


# Adding an account


def test_taken_name_is_refused_without_quoting_it(app_sessions: sessionmaker[Session]) -> None:
    with app_sessions.begin() as session:
        add_account(session, TAKEN_NAME)
    with app_sessions() as session, pytest.raises(AccountNameTakenError) as caught:
        add_account(session, SAME_NAME_IN_OTHER_CASE)
    shown = "".join(traceback.format_exception(caught.value))
    assert TAKEN_NAME.lower() not in shown.lower()


@pytest.mark.parametrize(
    ("name", "account_type"),
    [
        pytest.param("Test Expense", AccountType.EXPENSE, id="not a money account"),
        pytest.param(" \t", AccountType.CHECKING, id="blank name"),
    ],
)
def test_bad_account_is_refused_before_writing(
    app_sessions: sessionmaker[Session], name: str, account_type: AccountType
) -> None:
    tables = ("accounts", "transactions", "entries", "audit_events")
    # Never commits: clean_ledger wouldn't remove an expense account added by mistake.
    with app_sessions() as session:
        before = [count_rows(session, table) for table in tables]
        with pytest.raises(ValueError):  # noqa: PT011 - the message is free to change
            add_account(session, name, account_type, opening_cents=100_000)
        session.flush()
        assert [count_rows(session, table) for table in tables] == before


@pytest.mark.parametrize(
    "balance",
    [
        pytest.param(Money(987654, Currency.XTS), id="not USD"),
        pytest.param(Money(0, Currency.XTS), id="zero, not USD"),
        pytest.param(usd(MAX_AMOUNT + 1), id="a cent past the limit"),
    ],
)
def test_bad_opening_balance_is_refused_before_adding_the_account(
    app_sessions: sessionmaker[Session], balance: Money
) -> None:
    with app_sessions() as session:
        before = count_rows(session, "accounts")
        with pytest.raises(ValueError) as caught:  # noqa: PT011 - the message is free to change
            create_account(
                session,
                name="Test Checking",
                account_type=AccountType.CHECKING,
                opening=OpeningBalance(balance, OPENED_ON),
                actor=TEST_USER,
                now=NOW,
                correlation_id=uuid4(),
            )
        assert str(balance.amount) not in str(caught.value)
        assert count_rows(session, "accounts") == before


# Balances


def add_transfer(
    session: Session,
    *,
    from_id: int,
    to_id: int,
    cents: int,
    status: TransactionStatus = TransactionStatus.POSTED,
    on: date = TODAY,
) -> int:
    transaction_id = insert_transaction(
        session,
        description="Test transfer",
        status=status,
        entries=[NewEntry(from_id, usd(-cents), on), NewEntry(to_id, usd(cents), on)],
        now=NOW,
    )
    record_transaction_created(
        session, transaction_id, actor=TEST_USER, now=NOW, correlation_id=uuid4()
    )
    return transaction_id


@pytest.mark.usefixtures("clean_audit_log")
def test_pending_transaction_counts_in_a_balance_and_a_voided_one_does_not(
    app_sessions: sessionmaker[Session], app_engine: Engine, owner_engine: Engine
) -> None:
    with app_sessions.begin() as session:
        checking = add_account(session, "Test Checking", opening_cents=100_000)
        savings = add_account(session, "Test Savings", AccountType.SAVINGS)
        add_transfer(
            session,
            from_id=checking.id,
            to_id=savings.id,
            cents=2_500,
            status=TransactionStatus.PENDING,
        )
        voided_id = add_transfer(session, from_id=checking.id, to_id=savings.id, cents=4_000)
    # As the owner, because the app role can't update a transaction.
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE transactions SET voided_at = :now WHERE id = :id"),
            {"now": NOW, "id": voided_id},
        )

    with app_sessions() as session:
        balances = list_balances(session, as_of=TODAY)
    assert balances == [
        AccountBalance(checking, usd(97_500)),
        AccountBalance(savings, usd(2_500)),
    ]
    assert_ledger_is_sound(app_engine)


def test_balances_list_unused_accounts_and_leave_out_future_entries(
    app_sessions: sessionmaker[Session],
) -> None:
    with app_sessions.begin() as session:
        checking = add_account(session, "Test Checking", opening_cents=100_000)
        only_future = add_account(session, "Test Savings", AccountType.SAVINGS)
        no_entries = add_account(session, "Test Cash", AccountType.CASH)
        add_transfer(
            session,
            from_id=checking.id,
            to_id=only_future.id,
            cents=2_500,
            on=TODAY + timedelta(days=1),
        )

    with app_sessions() as session:
        balances = list_balances(session, as_of=TODAY)
    assert balances == [
        AccountBalance(checking, usd(100_000)),
        AccountBalance(only_future, usd(0)),
        AccountBalance(no_entries, usd(0)),
    ]


def test_balances_refuse_a_datetime(app_sessions: sessionmaker[Session]) -> None:
    with app_sessions() as session, pytest.raises(TypeError):
        list_balances(session, as_of=datetime(2026, 12, 24, 8, 30))  # noqa: DTZ001


# Audit events


@pytest.mark.usefixtures("clean_audit_log")
def test_adding_a_card_with_an_opening_balance_writes_two_events(
    app_sessions: sessionmaker[Session], app_engine: Engine
) -> None:
    correlation_id = uuid4()
    with app_sessions.begin() as session:
        card = add_account(
            session,
            "Test Card",
            AccountType.CREDIT_CARD,
            opening_cents=-48_019,
            correlation_id=correlation_id,
        )

    with app_engine.connect() as connection:
        opening_balances_id = connection.execute(
            text("SELECT id FROM accounts WHERE type = 'opening_balance'")
        ).scalar_one()
        transaction_id = connection.execute(text("SELECT id FROM transactions")).scalar_one()
        entries = connection.execute(
            text("SELECT id, account_id, amount, entry_date FROM entries ORDER BY id")
        ).all()
        events = connection.execute(
            text(
                "SELECT record_type, record_id, action, actor_type, actor_id, before, after,"
                " reason, correlation_id, occurred_at FROM audit_events ORDER BY id"
            )
        ).mappings()
        stored_events = [dict(event) for event in events]

    # Either entry may have the lower ID.
    assert sorted((entry.account_id, entry.amount) for entry in entries) == sorted(
        [(card.id, -48_019), (opening_balances_id, 48_019)]
    )
    assert [entry.entry_date for entry in entries] == [OPENED_ON, OPENED_ON]

    same_in_both = {
        "action": "create",
        "actor_type": "user",
        "actor_id": TEST_USER.id,
        "before": None,
        "reason": None,
        "correlation_id": correlation_id,
        "occurred_at": NOW,
    }
    assert stored_events == [
        {
            **same_in_both,
            "record_type": "accounts",
            "record_id": str(card.id),
            "after": {
                "type": "credit_card",
                "name": "Test Card",
                "currency": "USD",
                "created_at": "2026-12-24T08:30:00+00:00",
            },
        },
        {
            **same_in_both,
            "record_type": "transactions",
            "record_id": str(transaction_id),
            "after": {
                "description": "Opening balance",
                "status": "posted",
                "replaces_id": None,
                "voided_at": None,
                "created_at": "2026-12-24T08:30:00+00:00",
                "entries": [
                    {
                        "id": entry.id,
                        "account_id": entry.account_id,
                        "amount": {"amount": entry.amount, "currency": "USD"},
                        "entry_date": "2026-12-20",
                    }
                    for entry in entries
                ],
            },
        },
    ]
    assert chain_problems(app_sessions) == set()
