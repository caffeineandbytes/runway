"""The accounts a newly migrated database starts with, finance.services.accounts, and its API."""

import traceback
from datetime import date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, text
from sqlalchemy.orm import Session, sessionmaker

from finance.core.ledger import MAX_AMOUNT, AccountType, NewEntry, TransactionStatus
from finance.core.money import Currency, Money
from finance.db.audit import AuditWriteError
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
from .sign_in_support import stored_events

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


# Through the API


def post_account(
    device: TestClient,
    name: str,
    account_type: str,
    *,
    opening_cents: int | None = None,
    key: UUID | None = None,
) -> Response:
    """Any opening balance is as of OPENED_ON."""
    opening_balance = None
    if opening_cents is not None:
        opening_balance = {
            "balance": {"amount": opening_cents, "currency": "USD"},
            "date": OPENED_ON.isoformat(),
        }
    return device.post(
        "/api/accounts",
        json={"name": name, "type": account_type, "opening_balance": opening_balance},
        headers={"Idempotency-Key": str(uuid4() if key is None else key)},
    )


def test_added_accounts_are_listed_in_order_with_their_balances(
    signed_in_device: TestClient,
) -> None:
    # (name as sent, name as saved, type, opening balance), in the order they are listed.
    accounts = [
        ("  alpha ", "alpha", "checking", 123_456),
        ("Beta", "Beta", "checking", None),
        ("Test Savings", "Test Savings", "savings", 500_000),
        ("Test Cash", "Test Cash", "cash", 2_000),
        ("Test Card", "Test Card", "credit_card", -4_000),
        ("Test Loan", "Test Loan", "loan", -2_500_000),
    ]
    ids: dict[str, int] = {}
    # Added in reverse, so a list in the order they were added would be wrong.
    for sent_name, name, account_type, opening_cents in reversed(accounts):
        response = post_account(
            signed_in_device, sent_name, account_type, opening_cents=opening_cents
        )
        assert response.status_code == 201, response.text
        created = response.json()
        assert created == {"id": created["id"], "name": name, "type": account_type}
        ids[name] = created["id"]

    day_before = OPENED_ON - timedelta(days=1)
    for as_of, has_opened in ((OPENED_ON, True), (day_before, False)):
        response = signed_in_device.get("/api/accounts", params={"as_of": as_of.isoformat()})
        assert response.status_code == 200, response.text
        assert response.json() == {
            "as_of": as_of.isoformat(),
            "accounts": [
                {
                    "id": ids[name],
                    "name": name,
                    "type": account_type,
                    "balance": {
                        "amount": (opening_cents or 0) if has_opened else 0,
                        "currency": "USD",
                    },
                }
                for _, name, account_type, opening_cents in accounts
            ],
        }


def test_audit_event_for_an_added_account_names_the_signed_in_user(
    signed_in_device: TestClient, owner_engine: Engine
) -> None:
    created = post_account(signed_in_device, "Test Checking", "checking")
    assert created.status_code == 201, created.text

    with owner_engine.connect() as connection:
        user_id = connection.execute(text("SELECT id FROM users")).scalar_one()
    account_id = str(created.json()["id"])
    assert stored_events(owner_engine)[-1] == (
        "accounts",
        account_id,
        "create",
        "user",
        str(user_id),
        None,
    )


def test_taken_name_is_a_conflict_and_its_key_can_be_used_again(
    signed_in_device: TestClient, app_sessions: sessionmaker[Session]
) -> None:
    assert post_account(signed_in_device, "Visa", "credit_card").status_code == 201
    with app_sessions() as session:
        keys_before = count_rows(session, "idempotency_keys")
    key = uuid4()

    refused = post_account(signed_in_device, "VISA", "credit_card", key=key)

    assert refused.status_code == 409
    assert refused.json() == {"detail": "account_name_taken"}
    with app_sessions() as session:
        assert count_rows(session, "idempotency_keys") == keys_before
    corrected = post_account(signed_in_device, "Other Visa", "credit_card", key=key)
    assert corrected.status_code == 201, corrected.text


def test_nothing_is_saved_if_the_second_audit_event_cannot_be_written(
    signed_in_device: TestClient,
    app_sessions: sessionmaker[Session],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tables = ("accounts", "transactions", "entries", "idempotency_keys", "audit_events")
    with app_sessions() as session:
        before = [count_rows(session, table) for table in tables]

    failed: list[bool] = []

    def fail(*_args: object, **_kwargs: object) -> None:
        failed.append(True)
        raise AuditWriteError

    # Only the transaction's event goes through here. The account's is written first.
    monkeypatch.setattr("finance.services.ledger.record_event", fail)
    response = post_account(signed_in_device, "Test Checking", "checking", opening_cents=100_000)

    assert response.status_code == 500
    assert response.json() == {"detail": "internal_error"}
    assert failed == [True]  # Any other error would also be a 500 that saves nothing.
    with app_sessions() as session:
        assert [count_rows(session, table) for table in tables] == before
