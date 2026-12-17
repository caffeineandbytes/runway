"""Money as integer minor units plus a currency.

See docs/specs/02-money-and-dates.md and ADR 0009.
"""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Self


class Currency(StrEnum):
    USD = "USD"
    # ISO 4217's code reserved for testing. Lets tests exercise currency mismatches.
    XTS = "XTS"


class MoneyError(Exception):
    """Base for all money errors."""


class CurrencyMismatchError(MoneyError):
    """An operation mixed two currencies."""


class AllocationError(MoneyError, ValueError):
    """allocate() was given weights it can't use."""


@dataclass(frozen=True, slots=True, repr=False)
class Money:
    """An amount in minor units (cents for USD) and its currency. Immutable."""

    amount: int
    currency: Currency

    def __post_init__(self) -> None:
        """Raise TypeError unless type(amount) is exactly int and currency is a Currency.

        Rejects bool, float, Decimal, str, int subclasses, and the bare string "USD".
        """
        if not isinstance(self.currency, Currency):  # pyright: ignore[reportUnnecessaryIsInstance]
            raise TypeError("currency must be a Currency")
        if type(self.amount) is not int:
            raise TypeError("amount must be an int")

    @classmethod
    def zero(cls, currency: Currency) -> Self:
        """A zero amount in currency."""
        return cls(0, currency)

    # Arithmetic. Mixed currencies raise CurrencyMismatchError; a non-Money operand
    # returns NotImplemented, so Python raises TypeError.

    def _check_same_currency(self, other: Money) -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(f"{self.currency} vs {other.currency}")

    def __add__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return Money(self.amount + other.amount, self.currency)

    def __sub__(self, other: object) -> Money:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return Money(self.amount - other.amount, self.currency)

    def __neg__(self) -> Money:
        return Money(-self.amount, self.currency)

    # Ordering. Same rules as arithmetic. __eq__ and __hash__ come from the dataclass:
    # different currencies compare unequal rather than raising.

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount < other.amount

    def __le__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount <= other.amount

    def __gt__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount > other.amount

    def __ge__(self, other: object) -> bool:
        if not isinstance(other, Money):
            return NotImplemented
        self._check_same_currency(other)
        return self.amount >= other.amount

    def allocate(self, weights: Sequence[int]) -> list[Money]:
        """Split into len(weights) shares that sum exactly to self.

        Largest remainder: each share gets the floor of its exact portion, then the
        leftover cents go one each to the largest fractional remainders, ties to the
        lower index. Integer arithmetic only. Negative amounts mirror the positive case.
        Zero weights get zero.

        Raises AllocationError for empty, all-zero, or negative weights, and TypeError
        for a weight that isn't exactly int (including bool).
        """
        if not weights:
            raise AllocationError("weights must not be empty")

        if any(type(w) is not int for w in weights):
            raise TypeError("weights must be ints")

        if any(w < 0 for w in weights):
            raise AllocationError("weights must not be negative")

        total_weight = sum(weights)
        if total_weight == 0:
            raise AllocationError("weights must not all be zero")

        magnitude = abs(self.amount)
        shares: list[int] = []
        remainders: list[int] = []
        for w in weights:
            share, r = divmod(magnitude * w, total_weight)
            shares.append(share)
            remainders.append(r)

        leftover = magnitude - sum(shares)
        by_largest_remainder = sorted(range(len(weights)), key=lambda i: (-remainders[i], i))
        for i in by_largest_remainder[:leftover]:
            shares[i] += 1

        sign = -1 if self.amount < 0 else 1
        return [Money(sign * s, self.currency) for s in shares]

    def __repr__(self) -> str:
        """Money(USD, <redacted>). Never shows the amount (CLAUDE.md: never log amounts)."""
        return f"Money({self.currency}, <redacted>)"

    def __str__(self) -> str:
        """Same as repr."""
        return self.__repr__()


def total(items: Iterable[Money], currency: Currency) -> Money:
    """Sum items. An empty iterable gives Money.zero(currency).

    Raises CurrencyMismatchError if any item's currency differs from currency.
    """
    return sum(items, Money.zero(currency))
