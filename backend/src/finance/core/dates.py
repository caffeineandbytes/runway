"""Calendar-date helpers. Financial dates are datetime.date, never datetime.

Every function and constructor here raises TypeError for a datetime, which is a
subclass of date and would otherwise slip through.

Results past date.min or date.max (years 1 and 9999) raise the stdlib's
OverflowError or ValueError. No financial date comes near either end.
"""

from calendar import monthrange
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Self

ONE_DAY = timedelta(days=1)


def _require_date(value: object, name: str) -> None:
    """Raise TypeError unless value is exactly a date (a datetime is rejected)."""
    if type(value) is not date:
        raise TypeError(f"{name} must be a date")


def _require_ordered(earlier: date, later: date, earlier_name: str, later_name: str) -> None:
    """Raise ValueError when later < earlier. names labels the two in the message."""
    if later < earlier:
        raise ValueError(f"{later_name} must be on or after {earlier_name}")


@dataclass(frozen=True, slots=True)
class DateRange:
    """Half-open [start, end): contains start, not end. Empty when start == end.

    Falsy when empty, like range(). Check for a missing range with `is None`.
    """

    start: date
    end: date

    def __post_init__(self) -> None:
        """Raise TypeError for a datetime, and ValueError when end < start."""
        _require_date(self.start, "start")
        _require_date(self.end, "end")
        _require_ordered(self.start, self.end, "start", "end")

    @classmethod
    def inclusive(cls, first: date, last: date) -> Self:
        """The range [first, last + 1 day), for when a person names both ends."""
        _require_date(first, "first")
        _require_date(last, "last")
        _require_ordered(first, last, "first", "last")
        return cls(first, last + ONE_DAY)

    def __contains__(self, day: object) -> bool:
        """start <= day < end. A datetime or non-date returns False, not an error."""
        if type(day) is not date:
            return False
        return self.start <= day < self.end

    def __iter__(self) -> Iterator[date]:
        """Each day from start up to but not including end."""
        for offset in range(len(self)):
            yield self.start + timedelta(days=offset)

    def __len__(self) -> int:
        """Number of days."""
        return (self.end - self.start).days


def month_start(day: date) -> date:
    """The 1st of day's month."""
    _require_date(day, "day")
    return day.replace(day=1)


def month_end(day: date) -> date:
    """The last calendar day of day's month (an inclusive date)."""
    _require_date(day, "day")
    _, days_in_month = monthrange(day.year, day.month)
    return day.replace(day=days_in_month)


def month_range(day: date) -> DateRange:
    """[month_start(day), 1st of the next month)."""
    _require_date(day, "day")
    return DateRange(month_start(day), month_end(day) + ONE_DAY)


def add_months(original: date, months: int) -> date:
    """original moved by months (may be negative), clamped to the last valid day.

    Always computed from the original date, never chained: a series on Jan 31 is
    add_months(jan31, 1), add_months(jan31, 2), ... giving Feb 28, Mar 31, Apr 30.
    """
    if type(months) is not int:
        raise TypeError("months must be an int")
    _require_date(original, "original")

    total = original.month - 1 + months  # 0-based month index
    year_offset, month_index = divmod(total, 12)  # month_index is 0-11
    year = original.year + year_offset
    month = month_index + 1
    _, days_in_month = monthrange(year, month)
    day = min(original.day, days_in_month)

    return date(year=year, month=month, day=day)
