"""The ledger's rules: account types, statuses, and what makes a set of entries valid."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from finance.core.money import Money


class AccountType(StrEnum):
    CHECKING = "checking"
    SAVINGS = "savings"
    CREDIT_CARD = "credit_card"
    CASH = "cash"
    LOAN = "loan"
    EXPENSE = "expense"
    INCOME = "income"
    OPENING_BALANCE = "opening_balance"


class TransactionStatus(StrEnum):
    PENDING = "pending"
    POSTED = "posted"


MONEY_ACCOUNT_TYPES = frozenset(
    {
        AccountType.CHECKING,
        AccountType.SAVINGS,
        AccountType.CREDIT_CARD,
        AccountType.CASH,
        AccountType.LOAN,
    }
)

# In cents: $10 billion.
MAX_AMOUNT = 1_000_000_000_000


class InvalidEntriesError(ValueError):
    """Entries that can't form a transaction. Says which rule failed, never an amount."""


@dataclass(frozen=True, slots=True)
class NewEntry:
    """An entry to be saved: money into an account (positive) or out of it (negative)."""

    account_id: int
    amount: Money
    entry_date: date


def check_entries(entries: Sequence[NewEntry]) -> None:
    """Raise InvalidEntriesError unless the entries can form a transaction."""
    raise NotImplementedError
