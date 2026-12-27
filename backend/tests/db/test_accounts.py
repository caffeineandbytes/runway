"""The accounts a newly migrated database starts with."""

import pytest
from sqlalchemy import Engine, text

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
