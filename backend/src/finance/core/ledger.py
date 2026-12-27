"""The ledger's rules: account types, statuses, and what makes a set of entries valid."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum

from finance.core.dates import require_date
from finance.core.money import Money, total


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

    def __post_init__(self) -> None:
        """Raise TypeError for an amount that isn't Money, or a datetime."""
        if type(self.amount) is not Money:
            raise TypeError("amount must be Money")
        require_date(self.entry_date, "entry_date")


def check_limit(amount: Money) -> None:
    """Raise InvalidEntriesError for an amount past MAX_AMOUNT."""
    if abs(amount.amount) > MAX_AMOUNT:
        raise InvalidEntriesError("an entry's amount is past the limit")


def check_entries(entries: Sequence[NewEntry]) -> None:
    """Raise InvalidEntriesError unless the entries can form a transaction.

    Mixed currencies raise CurrencyMismatchError.
    """
    if len(entries) < 2:
        raise InvalidEntriesError("a transaction needs at least two entries")
    if any(entry.amount.amount == 0 for entry in entries):
        raise InvalidEntriesError("an entry's amount must not be zero")
    for entry in entries:
        check_limit(entry.amount)
    if total((entry.amount for entry in entries), entries[0].amount.currency).amount != 0:
        raise InvalidEntriesError("entries must sum to zero")
