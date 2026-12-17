"""Shared Hypothesis strategies for finance.core tests."""

import calendar
from datetime import date

from hypothesis import strategies as st

from finance.core.money import Currency, Money

LARGE = 10**12
# Large enough that amount * weight (up to 10**30) would lose precision as a float.
HUGE_WEIGHT = 10**18
# Keeps add_months(d, ±1200) and 400-day ranges clear of date.min and date.max.
# Includes 2000 (a leap year) and 2100 (not one).
MIN_YEAR = 1901
MAX_YEAR = 2199


def amounts() -> st.SearchStrategy[int]:
    """Ints from about -10**12 to 10**12, including 0 and negatives."""
    # integers() already favours 0 and the bounds; sampled_from makes the edges certain.
    return st.integers(min_value=-LARGE, max_value=LARGE) | st.sampled_from(
        [0, 1, -1, LARGE, -LARGE]
    )


def currencies() -> st.SearchStrategy[Currency]:
    """Any Currency member."""
    return st.sampled_from(Currency)


def moneys(currency: Currency | None = None) -> st.SearchStrategy[Money]:
    """Money built from amounts(), in currency if given, otherwise any currency."""
    currency_strategy = currencies() if currency is None else st.just(currency)
    return st.builds(Money, amounts(), currency_strategy)


def weights() -> st.SearchStrategy[list[int]]:
    """Non-empty lists of ints >= 0 with at least one positive, including runs of zeros
    and very large weights."""
    # Zero is one of three branches, so lists often hold runs of zeros.
    weight = (
        st.just(0)
        | st.integers(min_value=1, max_value=HUGE_WEIGHT)
        | st.sampled_from([1, HUGE_WEIGHT])
    )
    return st.lists(weight, min_size=1, max_size=12).filter(any)


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def _feb_29(year: int) -> date:
    return date(year, 2, 29)


def dates() -> st.SearchStrategy[date]:
    """Dates biased toward month ends and Feb 29."""
    years = st.integers(min_value=MIN_YEAR, max_value=MAX_YEAR)
    any_day = st.dates(date(MIN_YEAR, 1, 1), date(MAX_YEAR, 12, 31))
    month_ends = st.builds(_month_end, years, st.integers(min_value=1, max_value=12))
    feb_29s = years.filter(calendar.isleap).map(_feb_29)
    return any_day | month_ends | feb_29s
