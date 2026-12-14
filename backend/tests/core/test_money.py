"""Spec 02 acceptance tests: Money example and property tests."""

from collections.abc import Callable
from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finance.core.money import Currency, CurrencyMismatchError, Money, total

from .strategies import currencies, moneys

# Excuses only the pytest.fail() stub. Once a test is written, any real failure
# (including NotImplementedError) shows red. Delete the marker when the test passes.
UNWRITTEN = pytest.mark.xfail(reason="test not written yet", raises=pytest.fail.Exception)

USD = Currency.USD
XTS = Currency.XTS

type BinaryOp = Callable[[Money, object], object]

BINARY_OPS: dict[str, BinaryOp] = {
    "+": lambda a, b: a + b,
    "-": lambda a, b: a - b,
    "<": lambda a, b: a < b,
    "<=": lambda a, b: a <= b,
    ">": lambda a, b: a > b,
    ">=": lambda a, b: a >= b,
}


def same_currency_pairs() -> st.SearchStrategy[tuple[Money, Money]]:
    """Two Money values that share a currency, so arithmetic is allowed."""
    return currencies().flatmap(lambda c: st.tuples(moneys(c), moneys(c)))


def same_currency_lists() -> st.SearchStrategy[tuple[Currency, list[Money]]]:
    """A currency and a list (possibly empty) of Money in that currency."""
    return currencies().flatmap(lambda c: st.tuples(st.just(c), st.lists(moneys(c))))


# Examples


def _total_of_two(a: Money, b: object) -> object:
    return total([a, b], a.currency)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("op", ["+", "-", "<", "<=", ">", ">=", "total"])
def test_mixed_currency_raises(op: str) -> None:
    """USD against XTS raises CurrencyMismatchError for each operation."""
    func = _total_of_two if op == "total" else BINARY_OPS[op]
    with pytest.raises(CurrencyMismatchError):
        func(Money(100, USD), Money(100, XTS))


def test_mixed_currency_not_equal() -> None:
    """Money(100, USD) != Money(100, XTS), and comparing them doesn't raise."""
    usd = Money(100, USD)
    xts = Money(100, XTS)
    assert usd != xts
    assert not (usd == xts)  # noqa: SIM201 -- checks __eq__ itself, not just __ne__
    assert xts not in {usd}


def test_equal_values_hash_equal() -> None:
    """Equal Money values have equal hashes and work as dict keys."""
    a = Money(12_345, USD)
    b = Money(12_345, USD)
    assert a is not b
    assert a == b
    assert hash(a) == hash(b)
    assert {a: "found"}[b] == "found"


@pytest.mark.parametrize(("field", "value"), [("amount", 1), ("currency", XTS)])
def test_frozen_assignment_raises(field: str, value: object) -> None:
    """Assigning to amount or currency raises FrozenInstanceError."""
    money = Money(100, USD)
    with pytest.raises(FrozenInstanceError):
        setattr(money, field, value)


@pytest.mark.parametrize(
    ("amount", "currency"),
    [
        pytest.param(True, USD, id="bool-amount"),
        pytest.param(1.0, USD, id="float-amount"),
        pytest.param(Decimal("1"), USD, id="decimal-amount"),
        pytest.param("100", USD, id="str-amount"),
        pytest.param(100, "USD", id="str-currency"),
    ],
)
def test_constructor_rejects(amount: object, currency: object) -> None:
    """Each case raises TypeError."""
    with pytest.raises(TypeError):
        Money(amount, currency)  # pyright: ignore[reportArgumentType]


@pytest.mark.parametrize("op", ["+", "-", "<"])
def test_int_operand_type_error(op: str) -> None:
    """money + 1, money - 1, and money < 1 raise TypeError."""
    with pytest.raises(TypeError):
        BINARY_OPS[op](Money(100, USD), 1)


def test_sum_builtin_fails() -> None:
    """Built-in sum([money]) raises TypeError (it starts from int 0)."""
    with pytest.raises(TypeError):
        sum([Money(100, USD)])  # pyright: ignore[reportCallIssue, reportArgumentType]


def test_total_empty_is_zero() -> None:
    """total([], USD) == Money.zero(USD)."""
    assert total([], USD) == Money.zero(USD)


def test_total_adds_amounts() -> None:
    """total sums the amounts, including negatives."""
    items = [Money(1_000, USD), Money(-250, USD), Money(5, USD)]
    assert total(items, USD) == Money(755, USD)


def test_total_accepts_a_generator() -> None:
    """total reads a one-shot iterable correctly (it may only pass over it once)."""
    items = (Money(n, USD) for n in (100, 200, 300))
    assert total(items, USD) == Money(600, USD)


def test_total_checks_against_currency_argument() -> None:
    """A single item in another currency raises, even with nothing to compare it to."""
    with pytest.raises(CurrencyMismatchError):
        total([Money(100, XTS)], USD)


def test_repr_hides_amount() -> None:
    """repr and str don't contain the amount's digits. Use digits not in "USD"."""
    money = Money(987_654_321, USD)
    for text in (repr(money), str(money)):
        assert not any(ch.isdigit() for ch in text)
        assert text == "Money(USD, <redacted>)"


# Properties


@given(same_currency_pairs())
def test_add_then_subtract_round_trips(pair: tuple[Money, Money]) -> None:
    """a + b - b == a."""
    a, b = pair
    assert a + b - b == a


@given(moneys())
def test_negation(a: Money) -> None:
    """-(-a) == a, and a + (-a) == Money.zero(a.currency)."""
    negated = -a
    assert -negated == a
    assert a + (-a) == Money.zero(a.currency)


@given(same_currency_pairs())
def test_ordering_matches_amount(pair: tuple[Money, Money]) -> None:
    """For same-currency a and b, a < b exactly when a.amount < b.amount (and so on)."""
    a, b = pair
    assert (a < b) == (a.amount < b.amount)
    assert (a <= b) == (a.amount <= b.amount)
    assert (a > b) == (a.amount > b.amount)
    assert (a >= b) == (a.amount >= b.amount)


@given(same_currency_lists())
def test_total_matches_sum_of_amounts(case: tuple[Currency, list[Money]]) -> None:
    """total(items, c) == Money(sum of each item's amount, c)."""
    currency, items = case
    assert total(items, currency) == Money(sum(m.amount for m in items), currency)
