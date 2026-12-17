# 0010. Make money and dates strict types in core

**Status:** Accepted · **Date:** 2026-12-16

## Context

Every later chunk does arithmetic on money and dates: balances, splits, recurrence, projections and reports. Lost cents, amounts leaking into logs, timestamps used as dates, and off-by-one ranges are all hard to find once real data exists. This record builds on [0009](0009-one-currency.md).

## Decision

`finance.core.money` and `finance.core.dates` are pure, strict types:

- **Money** is a frozen dataclass of an `int` amount in minor units and a `Currency`. The constructor checks `type(amount) is int`, so `bool`, `float`, `Decimal` and `str` raise `TypeError`. Mixing currencies raises `CurrencyMismatchError`. There is no `__radd__`, so the built-in `sum()` fails. Use `total(items, currency)`, which also gives an empty list a currency.
- **Splitting** uses the largest remainder method with integer arithmetic only. Each share gets the floor of its exact portion, and the leftover cents go one each to the largest remainders, with ties going to the lower index. A negative amount splits as the mirror of its positive.
- **`repr` and `str` hide the amount** (`Money(USD, <redacted>)`), so an amount can't reach a log line or traceback by accident.
- **`XTS`**, the ISO 4217 code reserved for testing, is the second `Currency` member, so tests can exercise currency mismatches. The API accepts only USD.
- **Financial dates are `datetime.date`.** Every date helper raises `TypeError` for a `datetime`, which is a subclass of `date` and would otherwise slip through.
- **Ranges are half-open**, `[start, end)`. `DateRange.inclusive(first, last)` builds one from the two ends a person names.
- **`add_months` clamps to the month's last day and always counts from the original date.** A series is `add_months(original, n)` for each `n`, so Jan 31 gives Feb 28, Mar 31, Apr 30.

## Alternatives considered

- **`Decimal` amounts:** Also exact, but they allow fractions of a cent, which the ledger can't store.
- **Putting the leftover cents on the first or last share:** Simpler. One share can then be off by several cents. With the largest remainder, every share is within a cent of its exact portion.
- **Showing amounts in `repr`:** Easier debugging, at the risk of amounts reaching logs.
- **Inclusive ranges:** Closer to how people speak. Adjacent ranges would overlap, or need "minus one day" arithmetic to join.
- **Moving a series one month at a time from the previous date:** Simpler. It drifts after a short month: Jan 31, Feb 28, Mar 28.
- **Accepting `datetime` and truncating it:** More forgiving, but it hides time-zone mistakes in the place they cost most.

## Consequences

- Adjacent ranges join with no gap or overlap, which recurrence (chunk 9) relies on.
- Tests assert on `.amount`. A failing Hypothesis example shows the redacted form, so to debug it, print `.amount` locally.
- An empty `DateRange` is falsy, like `range()`. Callers check for a missing range with `is None`.
- Core puts no limit on the size of an amount. The database column sets the limit (chunk 5).
- Dates near `date.min` and `date.max` raise the standard library's errors. No financial date comes close to either.
