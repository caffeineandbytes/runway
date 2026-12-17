"""Spec 02 acceptance tests: finance.core.dates."""

import calendar
from collections.abc import Callable
from datetime import date, datetime, timedelta

import pytest
from hypothesis import given
from hypothesis import strategies as st

from finance.core.dates import (
    DateRange,
    add_months,
    month_end,
    month_range,
    month_start,
)

from .strategies import dates

ONE_DAY = timedelta(days=1)
# Long enough to cross month and year ends, short enough to iterate quickly.
MAX_RANGE_DAYS = 400


def _offset(start: date, days: int) -> date:
    return start + timedelta(days=days)


def date_ranges() -> st.SearchStrategy[DateRange]:
    """Ranges of 0 to MAX_RANGE_DAYS days, starting on any dates() value."""
    lengths = st.integers(min_value=0, max_value=MAX_RANGE_DAYS)

    def build(start: date, days: int) -> DateRange:
        return DateRange(start, _offset(start, days))

    return st.builds(build, dates(), lengths)


def ordered_pairs() -> st.SearchStrategy[tuple[date, date]]:
    """(first, last) with first <= last, at most MAX_RANGE_DAYS apart."""
    gaps = st.integers(min_value=0, max_value=MAX_RANGE_DAYS)

    def build(first: date, days: int) -> tuple[date, date]:
        return first, _offset(first, days)

    return st.builds(build, dates(), gaps)


def adjacent_triples() -> st.SearchStrategy[tuple[date, date, date]]:
    """(x, y, z) with x <= y <= z. Either gap may be 0, so empty halves are covered."""
    gaps = st.integers(min_value=0, max_value=MAX_RANGE_DAYS)

    def build(x: date, a: int, b: int) -> tuple[date, date, date]:
        y = _offset(x, a)
        return x, y, _offset(y, b)

    return st.builds(build, dates(), gaps, gaps)


# add_months


@pytest.mark.parametrize(
    ("original", "months", "expected"),
    [
        pytest.param(date(2026, 1, 31), 1, date(2026, 2, 28), id="jan31+1"),
        pytest.param(date(2028, 1, 31), 1, date(2028, 2, 29), id="jan31+1-leap"),
        pytest.param(date(2026, 1, 31), 2, date(2026, 3, 31), id="jan31+2"),
        pytest.param(date(2028, 2, 29), 12, date(2029, 2, 28), id="feb29+12"),
        pytest.param(date(2026, 12, 15), 1, date(2027, 1, 15), id="dec15+1"),
        pytest.param(date(2026, 1, 15), -1, date(2025, 12, 15), id="jan15-1"),
        pytest.param(date(2026, 5, 20), 0, date(2026, 5, 20), id="plus-zero"),
    ],
)
def test_add_months_examples(original: date, months: int, expected: date) -> None:
    """The spec's worked examples: clamping, leap years, year boundaries, and zero."""
    assert add_months(original, months) == expected


@given(dates(), st.integers(min_value=-1200, max_value=1200))
def test_add_months_property(d: date, months: int) -> None:
    """Lands in the right year and month; day is min(d.day, days in that month)."""
    year, month_index = divmod(d.year * 12 + (d.month - 1) + months, 12)
    month = month_index + 1
    days_in_month = calendar.monthrange(year, month)[1]

    result = add_months(d, months)

    assert (result.year, result.month) == (year, month)
    assert result.day == min(d.day, days_in_month)


# Month helpers


@given(dates())
def test_month_start_end(d: date) -> None:
    """month_start(d) <= d <= month_end(d), same month, month_end(d) + 1 day is a 1st."""
    start = month_start(d)
    end = month_end(d)

    assert start <= d <= end
    assert (start.year, start.month) == (d.year, d.month)
    assert (end.year, end.month) == (d.year, d.month)
    assert start.day == 1
    assert (end + ONE_DAY).day == 1


@given(dates())
def test_month_range_matches_helpers(d: date) -> None:
    """month_range(d) starts at month_start(d) and its last day is month_end(d)."""
    r = month_range(d)

    assert r.start == month_start(d)
    assert r.end == month_end(d) + ONE_DAY
    assert d in r


# DateRange


@given(date_ranges())
def test_range_len_matches_iter(r: DateRange) -> None:
    """len(r) == len(list(r)), and every iterated day is in r."""
    days = list(r)

    assert len(r) == len(days)
    assert all(day in r for day in days)
    assert r.end not in r


@given(adjacent_triples())
def test_adjacent_ranges_concat(triple: tuple[date, date, date]) -> None:
    """For [x, y) and [y, z): list(a) + list(b) == list(DateRange(x, z))."""
    x, y, z = triple
    assert list(DateRange(x, y)) + list(DateRange(y, z)) == list(DateRange(x, z))


def test_inclusive_constructor_example() -> None:
    """Jan 1 to Jan 31, inclusive, is all 31 days of January and nothing of February."""
    r = DateRange.inclusive(date(2026, 1, 1), date(2026, 1, 31))

    assert r == DateRange(date(2026, 1, 1), date(2026, 2, 1))
    assert len(r) == 31
    assert date(2026, 1, 31) in r
    assert date(2026, 2, 1) not in r


@given(ordered_pairs())
def test_inclusive_constructor(pair: tuple[date, date]) -> None:
    """DateRange.inclusive(first, last) contains last and not last + 1 day."""
    first, last = pair
    r = DateRange.inclusive(first, last)

    assert first in r
    assert last in r
    assert last + ONE_DAY not in r
    assert r.end == last + ONE_DAY


@given(dates())
def test_inclusive_single_day(d: date) -> None:
    """inclusive(d, d) holds exactly one day."""
    assert list(DateRange.inclusive(d, d)) == [d]


@given(dates())
def test_empty_range(d: date) -> None:
    """start == end has length 0 and yields nothing."""
    r = DateRange(d, d)

    assert len(r) == 0
    assert list(r) == []
    assert d not in r


def test_end_before_start_raises() -> None:
    """end < start raises ValueError."""
    # The spec fixes the type, not the message, so there's nothing stable to match.
    with pytest.raises(ValueError):  # noqa: PT011
        DateRange(date(2026, 1, 2), date(2026, 1, 1))


def test_inclusive_last_before_first_raises() -> None:
    """inclusive(first, last) with last one day before first raises, not an empty range."""
    # One day back is the only gap where last + 1 day == first, so __post_init__ alone
    # would accept it as an empty range.
    with pytest.raises(ValueError):  # noqa: PT011
        DateRange.inclusive(date(2026, 1, 2), date(2026, 1, 1))


# Rejecting datetime

NOON = datetime(2026, 1, 31, 12, 0)  # noqa: DTZ001 -- naive is fine; only the type matters

DATETIME_CALLS: dict[str, Callable[[], object]] = {
    "DateRange-start": lambda: DateRange(NOON, date(2026, 2, 28)),
    "DateRange-end": lambda: DateRange(date(2026, 1, 1), NOON),
    "inclusive-first": lambda: DateRange.inclusive(NOON, date(2026, 2, 28)),
    "inclusive-last": lambda: DateRange.inclusive(date(2026, 1, 1), NOON),
    "month_start": lambda: month_start(NOON),
    "month_end": lambda: month_end(NOON),
    "month_range": lambda: month_range(NOON),
    "add_months": lambda: add_months(NOON, 1),
}


@pytest.mark.parametrize("call", DATETIME_CALLS)
def test_rejects_datetime(call: str) -> None:
    """Each raises TypeError when given a datetime."""
    with pytest.raises(TypeError):
        DATETIME_CALLS[call]()


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(datetime(2026, 1, 15), id="datetime"),  # noqa: DTZ001
        pytest.param("2026-01-15", id="str"),
        pytest.param(None, id="none"),
    ],
)
def test_contains_non_date_is_false(value: object) -> None:
    """A datetime or other non-date is not `in` a DateRange, and checking doesn't raise."""
    january = DateRange(date(2026, 1, 1), date(2026, 2, 1))
    assert value not in january
