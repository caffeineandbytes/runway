"""Spec 02 acceptance tests: Money.allocate."""

from fractions import Fraction

import pytest
from hypothesis import given

from finance.core.money import AllocationError, Currency, Money, total

from .strategies import HUGE_WEIGHT, moneys
from .strategies import weights as valid_weights

USD = Currency.USD


def amounts_of(shares: list[Money]) -> list[int]:
    """Just the amounts, so example tests read as plain lists of ints."""
    return [share.amount for share in shares]


# Properties (use moneys() and weights() from strategies)


@given(moneys(), valid_weights())
def test_shares_sum_to_amount(money: Money, weights: list[int]) -> None:
    """Shares sum exactly to the amount, for any amount including negative and zero."""
    shares = money.allocate(weights)
    assert len(shares) == len(weights)
    assert total(shares, money.currency) == money


@given(moneys(), valid_weights())
def test_shares_keep_currency(money: Money, weights: list[int]) -> None:
    """Every share has the input's currency."""
    assert all(share.currency == money.currency for share in money.allocate(weights))


@given(moneys(), valid_weights())
def test_each_share_within_one_cent_of_exact(money: Money, weights: list[int]) -> None:
    """|share - amount * weight / sum(weights)| < 1, compared using Fraction."""
    weight_sum = sum(weights)
    for share, w in zip(money.allocate(weights), weights, strict=True):
        exact = Fraction(money.amount * w, weight_sum)
        assert abs(share.amount - exact) < 1


@given(moneys(), valid_weights())
def test_zero_weight_gets_zero(money: Money, weights: list[int]) -> None:
    """A zero weight always gets a zero share."""
    for share, w in zip(money.allocate(weights), weights, strict=True):
        if w == 0:
            assert share == Money.zero(money.currency)


@given(moneys(), valid_weights())
def test_negative_mirrors_positive(money: Money, weights: list[int]) -> None:
    """(-m).allocate(w) == [-s for s in m.allocate(w)]."""
    assert (-money).allocate(weights) == [-share for share in money.allocate(weights)]


@given(moneys(), valid_weights())
def test_deterministic(money: Money, weights: list[int]) -> None:
    """The same input always produces the same output."""
    assert money.allocate(weights) == money.allocate(list(weights))


# Examples


def test_ties_go_to_lower_index() -> None:
    """100 over [1, 1, 1] gives [34, 33, 33]."""
    assert amounts_of(Money(100, USD).allocate([1, 1, 1])) == [34, 33, 33]


def test_largest_remainder_wins_over_lower_index() -> None:
    """100 over [1, 2, 3] gives [17, 33, 50]: remainders are 4, 2, 0 sixths."""
    assert amounts_of(Money(100, USD).allocate([1, 2, 3])) == [17, 33, 50]


def test_remainder_not_given_to_first_share() -> None:
    """100 over [3, 2, 1] gives [50, 33, 17]: the leftover cent skips index 0."""
    assert amounts_of(Money(100, USD).allocate([3, 2, 1])) == [50, 33, 17]


def test_amount_smaller_than_shares() -> None:
    """2 over [1, 1, 1] gives [1, 1, 0]."""
    assert amounts_of(Money(2, USD).allocate([1, 1, 1])) == [1, 1, 0]


def test_negative_example() -> None:
    """-100 over [1, 1, 1] gives [-34, -33, -33]."""
    assert amounts_of(Money(-100, USD).allocate([1, 1, 1])) == [-34, -33, -33]


def test_single_weight_gets_everything() -> None:
    """One weight takes the whole amount, whatever its size."""
    assert Money(12_345, USD).allocate([7]) == [Money(12_345, USD)]


def test_zero_weights_mixed_with_positive() -> None:
    """100 over [0, 1, 0, 1] gives [0, 50, 0, 50]."""
    assert amounts_of(Money(100, USD).allocate([0, 1, 0, 1])) == [0, 50, 0, 50]


def test_zero_amount_gives_zero_shares() -> None:
    """0 over [1, 2] gives [0, 0]."""
    assert amounts_of(Money(0, USD).allocate([1, 2])) == [0, 0]


def test_huge_weights_keep_precision() -> None:
    """Weights near 10**18 split exactly; float math would drift here."""
    shares = Money(10**12 + 1, USD).allocate([HUGE_WEIGHT, HUGE_WEIGHT - 1])
    assert amounts_of(shares) == [500_000_000_001, 500_000_000_000]


@pytest.mark.parametrize(
    "weights",
    [
        pytest.param([], id="empty"),
        pytest.param([0, 0], id="all-zero"),
        pytest.param([1, -1, 2], id="negative"),
    ],
)
def test_invalid_weights_raise(weights: list[int]) -> None:
    """Each case raises AllocationError."""
    with pytest.raises(AllocationError):
        Money(100, USD).allocate(weights)


def test_bool_weight_raises_type_error() -> None:
    """[True, 1] raises TypeError."""
    with pytest.raises(TypeError):
        Money(100, USD).allocate([True, 1])
