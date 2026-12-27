"""finance.core.ledger, and the field checks OpeningBalance shares with it."""

from collections.abc import Callable
from datetime import date, datetime

import pytest

from finance.core.ledger import MAX_AMOUNT, InvalidEntriesError, NewEntry, check_entries
from finance.core.money import Currency, CurrencyMismatchError, Money
from finance.services.accounts import OpeningBalance

ENTRY_DATE = date(2026, 12, 24)
A_DATETIME = datetime(2026, 12, 24, 8, 30)  # noqa: DTZ001
ONE_DOLLAR = Money(100, Currency.USD)


def entries_of(amounts: list[int]) -> list[NewEntry]:
    """One entry for each amount in cents, each on its own account."""
    return [
        NewEntry(account_id=number, amount=Money(amount, Currency.USD), entry_date=ENTRY_DATE)
        for number, amount in enumerate(amounts, start=1)
    ]


@pytest.mark.parametrize(
    "amounts",
    [
        pytest.param([-MAX_AMOUNT, MAX_AMOUNT], id="two-way, at the limit"),
        pytest.param([-987654, 864198, 123456], id="three-way"),
    ],
)
def test_balanced_entries_are_accepted(amounts: list[int]) -> None:
    check_entries(entries_of(amounts))


@pytest.mark.parametrize(
    "amounts",
    [
        pytest.param([], id="no entries"),
        pytest.param([987654], id="one entry"),
        pytest.param([987654, -987653], id="sum off by a cent"),
        pytest.param([987654, -987654, 0], id="zero amount"),
        # Only one entry is past the limit in each, so each sign is checked on its own.
        pytest.param([MAX_AMOUNT + 1, -987654, 987653 - MAX_AMOUNT], id="a cent past the limit"),
        pytest.param([-MAX_AMOUNT - 1, 987654, MAX_AMOUNT - 987653], id="the same, negative"),
    ],
)
def test_invalid_entries_are_refused_without_quoting_an_amount(amounts: list[int]) -> None:
    with pytest.raises(InvalidEntriesError) as caught:
        check_entries(entries_of(amounts))
    # Single digits are left out: a message may say how many entries are needed.
    for amount in amounts:
        if abs(amount) > 9:
            assert str(abs(amount)) not in str(caught.value)


def test_mixed_currencies_are_refused() -> None:
    # The bare numbers sum to zero, so only the currencies are wrong.
    entries = [
        NewEntry(account_id=1, amount=Money(987654, Currency.USD), entry_date=ENTRY_DATE),
        NewEntry(account_id=2, amount=Money(-987654, Currency.XTS), entry_date=ENTRY_DATE),
    ]
    with pytest.raises(CurrencyMismatchError):
        check_entries(entries)


@pytest.mark.parametrize(
    "create",
    [
        pytest.param(lambda: NewEntry(1, ONE_DOLLAR, A_DATETIME), id="entry, datetime"),
        pytest.param(
            lambda: NewEntry(1, 100, ENTRY_DATE),  # pyright: ignore[reportArgumentType]
            id="entry, not Money",
        ),
        pytest.param(
            lambda: OpeningBalance(Money.zero(Currency.USD), A_DATETIME),
            id="zero opening balance, datetime",
        ),
        pytest.param(
            lambda: OpeningBalance(100, ENTRY_DATE),  # pyright: ignore[reportArgumentType]
            id="opening balance, not Money",
        ),
    ],
)
def test_wrong_field_types_are_refused(create: Callable[[], object]) -> None:
    with pytest.raises(TypeError):
        create()
