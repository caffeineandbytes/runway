# Spec 02: Money and dates

PLAN.md chunk 2 · Size S · Closest review: yes (line-by-line human read)

## Scope

- An immutable `Money` type in `finance.core.money`: add, subtract, negate, compare,
  allocate, and sum.
- Date helpers on `datetime.date` in `finance.core.dates`: a half-open date range, month
  start and end, and adding months with clamping from the original day.
- Both modules are pure: no I/O, no clock, no framework, no third-party imports.

## Out of scope

- Parsing amount text (chunks 7, 17).
- Database column mapping and BIGINT bounds (chunk 5).
- API serialization and Pydantic models (chunk 5; the boundary converts).
- Multiplication, division, and percentages. `allocate` covers splitting.
- Display formatting (UI only).
- Recurrence rules and weekend shifting (chunk 9).
- Exchange rates (ADR 0009).

## Public API

Names, signatures in words, and behaviour. No code.

### `finance.core.money`

#### `Currency`

A `StrEnum` with two members:

- `USD = "USD"` is the only real currency (ADR 0009).
- `XTS = "XTS"` is the ISO 4217 code reserved for testing. It exists so tests can exercise
  the currency-mismatch checks. Real data never uses it. The API boundary (chunk 5 on)
  accepts only USD.

Adding a real currency later is a one-line change. Pydantic validates a `StrEnum` at the
boundary without extra code.

#### `Money`

- A frozen, slotted dataclass with two fields: `amount: int` (minor units, so cents for
  USD) and `currency: Currency`. Assigning to a field raises `FrozenInstanceError`.
- The constructor raises `TypeError` when:
  - `type(amount) is not int`. This rejects `bool` (a subclass of `int`), `float`,
    `Decimal`, `str`, and `int` subclasses. `isinstance` is not enough because
    `isinstance(True, int)` is true.
  - `currency` is not a `Currency` member, including the bare string `"USD"`.
- No size limit in core. Chunk 5 decides what the database column can hold.
- Core does not import Pydantic. The API layer converts to and from `Money`.
  import-linter enforces this: `pydantic` is on the forbidden list for `finance.core` in
  `backend/pyproject.toml`.
- `Money.zero(currency)` is a class method that returns a zero amount in that currency.

#### Arithmetic and comparison

- `a + b`, `a - b`, and `-a` return a new `Money`.
- `<`, `<=`, `>`, `>=` compare amounts.
- When both operands are `Money` with different currencies, arithmetic and ordering
  raise `CurrencyMismatchError`.
- When the other operand is not `Money` (for example `int` or `float`), the method
  returns `NotImplemented`, so Python raises `TypeError`. `money + 1` never works.
- `==` uses the dataclass default: equal only when amount and currency are both equal.
  Different currencies compare unequal instead of raising, so `__hash__` stays
  consistent and `in` checks on sets and dicts behave normally.
- Hashable, so `Money` can be a dict key or set member.

#### Summing

- No `__radd__`. Built-in `sum(moneys)` starts from `int` 0, so it raises `TypeError`
  rather than quietly working.
- `total(items, currency)` is a module-level function that sums an iterable of `Money`.
  An empty iterable returns `Money.zero(currency)`. Any item in another currency raises
  `CurrencyMismatchError`. The currency argument is required so the empty case has a
  defined answer.

#### `allocate`

- `Money.allocate(weights)` is a method. `weights` is a `Sequence[int]` and the result
  is a `list[Money]` with one share per weight, in the same order.
- **Remainder rule: largest remainder.** Each share gets the floor of
  `abs(amount) * weight / sum(weights)`. The cents left over go one at a time to the
  shares with the largest fractional remainders. Ties go to the **lower index**.
- All arithmetic is integer. No floats, not even when comparing remainders.
- **Negative amounts mirror the positive case.** Allocate `abs(amount)`, then negate
  every share. So `Money(-100).allocate([1, 1, 1])` gives `[-34, -33, -33]`.
- Zero weights get a zero share.
- A zero amount gives all zero shares.
- It raises `AllocationError` when the weights are empty, all zero, or include a
  negative weight.
- It raises `TypeError` when a weight is not an `int`, including `bool`.
- Every share has the input's currency.

#### Errors

- `MoneyError(Exception)` is the base for money errors.
- `CurrencyMismatchError(MoneyError)`: an operation mixed two currencies.
- `AllocationError(MoneyError, ValueError)`: `allocate` was given weights it can't use.
- Wrong Python types raise the built-in `TypeError`, not a `MoneyError`.
- Error messages never include amounts. They may name currencies.

#### `repr` and `str`

- Both return `Money(USD, <redacted>)`, so an amount never reaches a log line or a
  traceback by accident ("Never log amounts").
- Tests assert on `.amount` directly, so failures still show the numbers. Hypothesis
  falsifying examples show the redacted form. To debug one, print `.amount` locally.
- Display formatting (`$1,234.56`) lives only in the UI. The API sends integer cents.

### `finance.core.dates`

Only helpers with a known caller in an upcoming chunk. Written with the stdlib
`calendar` and `datetime` modules. No dateutil.

Every function and constructor that takes a date raises `TypeError` when given a
`datetime`. `datetime` is a subclass of `date`, so it would otherwise slip through, and
financial dates are calendar dates.

#### `DateRange`

- A frozen, slotted dataclass with `start: date` and `end: date`. It is **half-open**:
  `[start, end)` contains `start` but not `end`.
- `start == end` is a valid empty range. `end < start` raises `ValueError`.
- `DateRange.inclusive(first, last)` builds the range `[first, last + 1 day)`. Use it
  when a person names both ends, as in "Jan 1 to Jan 31". `last < first` raises
  `ValueError`, including when `last` is one day before `first`, which would otherwise
  give an empty range.
- `day in range` is true when `start <= day < end`. A `datetime` or other non-date
  returns false instead of raising.
- Iterating yields each day from `start` up to but not including `end`.
- `len(range)` is the number of days.
- Callers: balance check periods (chunk 8), projection windows (chunk 10), and category
  reports (chunk 15).
- Why half-open: adjacent ranges join with no gap or overlap, which chunk 9's "expanding
  two adjacent ranges equals expanding the combined range" test needs.

#### Month helpers

- `month_start(day)` returns the 1st of `day`'s month.
- `month_end(day)` returns the last calendar day of `day`'s month. It is an inclusive
  date, so Feb 2028 gives Feb 29.
- `month_range(day)` returns the `DateRange` covering `day`'s whole month, from
  `month_start` up to the next month's 1st.
- Callers: closing a month (chunk 8) and monthly totals (chunks 10, 15).

#### `add_months(original, months)`

- Returns `original` moved by `months`, which may be negative or zero.
- When the target month is shorter than `original`'s day, it clamps to that month's last
  valid day.
- It is always computed from the original date, never chained. Callers that build a
  series call `add_months(original, n)` for each `n`. A series on Jan 31 then goes
  Feb 28, Mar 31, Apr 30, and never drifts to the 28th.
- Caller: recurrence rules (chunk 9).

## Data changes

None. No tables, migrations, API routes, or frontend changes.

## Edge cases

Money:

- Zero, and negative amounts.
- Very large values, around ±10¹². Python ints don't overflow, and the database limit is
  chunk 5's problem.
- Mixed currencies, tested as USD against XTS.
- `True`, `1.0`, `Decimal("1")`, and `"100"` passed as the amount. `"USD"` passed as the
  currency.
- `money + 0`, and `sum([money])`.

`allocate`:

- One weight: the whole amount.
- Zero weights mixed with positive ones.
- An amount smaller than the number of shares: `2` over `[1, 1, 1]` gives `[1, 1, 0]`.
- A negative amount: the mirror image.
- Ties in the remainder: `100` over `[1, 1, 1]` gives `[34, 33, 33]`.
- Very large weights, where the integer math must not lose precision.
- Empty weights, all zero, a negative weight, and a `bool` weight.

Dates:

- Feb 29 in a leap year. `add_months(2028-02-29, 12)` gives 2029-02-28.
- Month ends: Jan 31 + 1 month gives Feb 28 (Feb 29 in 2028). Jan 31 + 2 months gives
  Mar 31.
- Year boundaries: Dec 15 + 1 month gives Jan 15 of the next year. Jan 15 − 1 month
  gives Dec 15 of the previous year.
- Empty ranges, where `start == end`.
- `datetime` passed where a `date` is expected.

## Acceptance tests

Tests live in `backend/tests/core/`. Shared Hypothesis strategies go in `strategies.py`:
amounts (including 0, negatives, and around ±10¹²), weights (non-empty lists of non-negative ints
with at least one positive, including runs of zeros), and dates (biased toward month
ends and Feb 29).

### Property tests (`test_allocate.py`)

- [ ] For any amount (including negative and zero) and any valid weights (including
      zeros), the shares sum exactly to the amount, and each share has the input's
      currency.
- [ ] Each share differs from its exact proportional value
      (`amount * weight / sum(weights)`, compared using `Fraction`) by less than one
      cent.
- [ ] A zero weight always gets a zero share.
- [ ] `(-m).allocate(w)` equals the negation of each share of `m.allocate(w)`.
- [ ] The same input always produces the same output.

### Example tests (`test_allocate.py`)

- [ ] `100` over `[1, 1, 1]` gives `[34, 33, 33]`, so ties go to the lower index.
- [ ] `2` over `[1, 1, 1]` gives `[1, 1, 0]`.
- [ ] `-100` over `[1, 1, 1]` gives `[-34, -33, -33]`.
- [ ] `100` over `[1, 2, 3]` gives `[17, 33, 50]`, and over `[3, 2, 1]` gives
      `[50, 33, 17]`, so the largest remainder wins, not the lowest index.
- [ ] One weight gets the whole amount. Zero weights mixed with positive ones get zero.
      A zero amount gives all zero shares.
- [ ] Weights near 10¹⁸ split exactly.
- [ ] Empty, all-zero, and negative weights raise `AllocationError`. A `bool` weight
      raises `TypeError`.

### Example tests (`test_money.py`)

- [ ] Every operation that mixes USD and XTS (`+ - < <= > >=`, `total`) raises
      `CurrencyMismatchError`.
- [ ] Money in different currencies compares unequal and does not raise.
- [ ] Equal values have equal hashes.
- [ ] Assigning to a field of `Money` raises.
- [ ] The constructor raises `TypeError` for `True`, `1.0`, `Decimal("1")`, and `"100"`
      as the amount, and for `"USD"` as the currency.
- [ ] `money + 1` and `money < 1` raise `TypeError`.
- [ ] Built-in `sum([money])` raises `TypeError`.
- [ ] `total([], USD)` equals `Money.zero(USD)`.
- [ ] `total` adds amounts, including negatives, and reads a one-shot generator.
- [ ] `total([Money(100, XTS)], USD)` raises `CurrencyMismatchError`: items are
      checked against the `currency` argument, not against each other.
- [ ] `repr` and `str` don't contain the amount's digits. Test with an amount whose
      digits can't appear in `"USD"`.

### Property tests (`test_money.py`)

- [ ] `a + b - b == a`, `-(-a) == a`, and `a + (-a) == zero`.
- [ ] Ordering matches the ordering of `.amount`.
- [ ] `total(items, c)` equals `Money(sum of the items' amounts, c)`.

### Dates (`test_dates.py`)

- [ ] `add_months` examples: Jan 31 + 1 → Feb 28. Jan 31 + 1 in 2028 → Feb 29.
      Jan 31 + 2 → Mar 31. Feb 29 2028 + 12 → Feb 28 2029. Dec 15 + 1 → Jan 15 of the
      next year. Jan 15 − 1 → Dec 15 of the previous year. `+ 0` is the same date.
- [ ] Property: `add_months(d, n)` lands in the right year and month, and its day is
      `min(d.day, days in that month)`.
- [ ] Property: for any `d`, `month_start(d) <= d <= month_end(d)`, all three are in
      the same month, and `month_end(d) + 1 day` is a 1st.
- [ ] Property: `len(r) == len(list(r))`, and every iterated day is `in r`.
- [ ] Property: for adjacent ranges `a = [x, y)` and `b = [y, z)`,
      `list(a) + list(b) == list(DateRange(x, z))`.
- [ ] `DateRange.inclusive(first, last)` contains `last` and not `last + 1 day`.
- [ ] An empty range has length 0 and yields nothing.
- [ ] `end < start` raises `ValueError`.
- [ ] `DateRange.inclusive(first, last)` with `last` one day before `first` raises
      `ValueError`.
- [ ] Every function and constructor raises `TypeError` for a `datetime`.

## Done when

- [ ] The acceptance tests above were written first and seen to fail.
- [ ] `make check` passes.
- [ ] The reviewer subagent has checked the diff against this spec and CLAUDE.md.
- [ ] August has read the diff line by line.
- [ ] Decisions worth keeping (remainder rule, repr policy, half-open ranges, rejecting
      `datetime`, XTS as the test currency) are moved to `docs/architecture.md` or an ADR before this spec is
      deleted.
