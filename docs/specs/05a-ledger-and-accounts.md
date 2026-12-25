# Spec 05a: Ledger and accounts

PLAN.md chunk 5a · Size M · Closest review: yes. The ledger shape is expensive to change once real data exists.

This file is deleted before merge, so code, comments, and docs never cite it. [Docs to update](#docs-to-update) says what moves to `architecture.md` and an ADR.

Facts marked *(checked)* were tried on PostgreSQL 18, or tried or read in the installed libraries, on 2026-12-24.

## Summary

Four tables, two routes, an accounts screen, an add-account form, and navigation. A write's idempotency key, its change, and its audit events commit together.

## Scope

**Not in this chunk, though you might expect it:**

- Adding, changing, or voiding transactions, including a wrong opening balance (5b).
- An endpoint or screen that lists categories (5b).
- Recording loan payments and interest (5b).
- Loan rates, payment schedules, principal and interest calculation, and payoff dates (12b).
- Renaming or archiving an account. Renaming is in 5b and archiving in 15 (open question 4).
- A total across accounts. The plan doesn't ask for one.

## Decisions

| Question | Decision | Why |
|---|---|---|
| Where is pending or posted stored? | On the transaction | Entries can't be updated. A transfer stays pending until both sides are done |
| Where is the replacement link? | `replaces_id` on the **new** transaction | It is written at insert, so linking never updates the old row |
| Where is a void's reason? | In its audit event only | `record_event` already requires one |
| What balances an opening balance? | One account of type `opening_balance` | Not income or an expense, so it never counts as spending |
| Which sign does the API use? | The ledger's: a card with $40 owed is `-4000` | One convention everywhere. Only the form converts |
| Who supplies today's date? | The browser sends `as_of` | The server runs in UTC, which is already tomorrow on a US evening |
| How long are idempotency keys kept? | For good | A few rows a day. No clean-up code, no `DELETE` grant, and a very late retry is still safe |

## Data changes

Migration `20261224_0004_ledger.py`, revision `0004`. IDs are `bigint GENERATED ALWAYS AS IDENTITY`. Columns are not null unless marked. Check constraints follow the naming convention, for example `ck_entries_amount`.

**`accounts`** · `runway_app`: `SELECT, INSERT`

| Column | Type | Rules |
|---|---|---|
| `id` | bigint, PK | |
| `type` | text | One of `checking`, `savings`, `credit_card`, `cash`, `loan`, `expense`, `income`, `opening_balance` |
| `name` | text | `btrim(name) <> ''` |
| `currency` | text | `= 'USD'` |
| `created_at` | timestamptz | |

- The first five types are **money accounts**. `expense` and `income` are **categories**.
- `loan` covers mortgages, home equity lines, car loans, and loans from a card issuer. Like a credit card, it has a negative balance while money is owed.
- Unique index `uq_accounts_money_account_name` on `lower(name)`, for money accounts only. It also catches someone adding the same account twice by hand.
- Unique index `uq_accounts_one_opening_balance` on `type` where `type = 'opening_balance'`, so there is at most one.

**`transactions`** · `runway_app`: `SELECT, INSERT`

| Column | Type | Rules |
|---|---|---|
| `id` | bigint, PK | |
| `description` | text | `btrim(description) <> ''`. Untrusted, never logged |
| `status` | text | `pending` or `posted` |
| `entry_count` | smallint | `>= 2` |
| `replaces_id` | bigint, null | FK `transactions`, unique: a transaction has at most one replacement |
| `voided_at` | timestamptz, null | Null means not voided |
| `created_at` | timestamptz | |

A transaction has no date of its own. Its dates are on its entries.

**`entries`** · `runway_app`: `SELECT, INSERT`

| Column | Type | Rules |
|---|---|---|
| `id` | bigint, PK | |
| `transaction_id` | bigint | FK `transactions`, indexed |
| `account_id` | bigint | FK `accounts`. Index on `(account_id, entry_date)` |
| `amount` | bigint | Cents. Not zero, and between −10¹² and 10¹² |
| `currency` | text | `= 'USD'` |
| `entry_date` | date | |

**`idempotency_keys`** · `runway_app`: `SELECT, INSERT, UPDATE`

| Column | Type | Rules |
|---|---|---|
| `key` | uuid, PK | |
| `operation` | text | The route's operation ID, such as `createAccount` |
| `request_hash` | bytea | 32 bytes, SHA-256 of the validated request |
| `response` | text, null | The response body as JSON. Null only inside the transaction that is doing the write |
| `created_at` | timestamptz | |

`UPDATE` fills in `response` after the key has been claimed.

### The balance check

- One function, `check_transaction_balance()`, finds the transaction and requires that its entries number exactly `entry_count` and sum to zero.
- Two `DEFERRABLE INITIALLY DEFERRED` constraint triggers call it, after each insert on `transactions` and on `entries`. The first catches a transaction with no entries. The second catches later additions.
- A failure raises SQLSTATE `23514` (`check_violation`) with the constraint name `transactions_balance` and no amounts. Through SQLAlchemy this is an `IntegrityError` from `session.commit()`.
- Zero entries, one entry, a non-zero sum, and a balanced pair added later all fail *(checked)*.
- The sum ignores currency because only USD can be stored. A second currency would have to change this function.

### Seed rows

The migration inserts these with plain SQL and no audit events (open question 1).

| Type | Names |
|---|---|
| `opening_balance` | Opening balances |
| `expense` | Housing, Loan interest, Groceries, Restaurants, Household, Utilities, Insurance, Transportation, Health, Pets, Personal care, Fitness, Subscriptions, Shopping, Entertainment, Travel, Gifts and donations, Taxes, Fees and card interest, Other |
| `income` | Salary, Interest, Other income |

The downgrade drops the triggers, function, and tables. Audit events stay.

### What 5b adds

None of this is built now, and it needs no change to these tables.

- **Database:** grant `UPDATE` on `transactions`, with a trigger that allows only `status` from `pending` to `posted` and `voided_at` from null to a time. Column-level grants aren't an option: `test_no_column_level_grants` forbids them.
- **Loans:** a payment is a transfer from a bank account to the loan, so it isn't spending. Interest, and any escrow included in the payment, are separate transactions that raise the amount owed and count as spending. Escrow goes under the Housing category.
- **Two tabs:** the unique `replaces_id` doesn't stop a stale tab from replacing a transaction that another tab posted or voided, or a replacement for one that was never voided. So every void, change, or posting first runs an `UPDATE` with `WHERE id = … AND voided_at IS NULL AND status = <the status the tab saw>`. Zero rows is a conflict, and nothing else is written.
- **A key lost to a 401:** 5b must settle this. Say a save works but its answer is lost, the session ends, and the retry gets a 401. The sign-in screen replaces the form, so the user starts again with a new key. In 5a the unique account name catches the duplicate. A transaction has nothing like that.

## Core and services

Services take an open `Session` and never commit. The route commits. `now` and `correlation_id` are arguments.

**`finance.core.ledger`** (pure)

| Name | What it is |
|---|---|
| `AccountType`, `TransactionStatus` | `StrEnum`s with the values above, in upper case: `AccountType.CREDIT_CARD` |
| `MONEY_ACCOUNT_TYPES` | `frozenset` of the five money account types |
| `MAX_AMOUNT` | `1_000_000_000_000` cents, or $10 billion |
| `NewEntry(account_id: int, amount: Money, entry_date: date)` | Frozen, slotted dataclass |
| `InvalidEntriesError(ValueError)` | The message says which rule failed, never an amount |
| `check_entries(entries: Sequence[NewEntry]) -> None` | Raises `InvalidEntriesError` for fewer than two entries, a zero amount, an amount past `MAX_AMOUNT`, or a sum that isn't zero. Mixed currencies raise `CurrencyMismatchError` |

**`finance.services.ledger`**

| Function | What it does |
|---|---|
| `insert_transaction(session, *, description: str, status: TransactionStatus, entries: Sequence[NewEntry], now: datetime) -> int` | Calls `check_entries`, inserts the transaction and its entries, and flushes. Writes no event, so its caller must call the next one |
| `record_transaction_created(session, transaction_id: int, *, actor: Actor, now: datetime, correlation_id: UUID) -> None` | Writes the audit event |

**`finance.services.accounts`**

| Name | Signature or fields |
|---|---|
| `OpeningBalance` | `balance: Money`, `on: date`. Ledger sign |
| `AccountSummary` | `id: int`, `name: str`, `type: AccountType` |
| `AccountBalance` | `account: AccountSummary`, `balance: Money` |
| `AccountNameTakenError` | `Exception`. Doesn't quote the name. The caller must roll back |
| `create_account` | `(session, *, name: str, account_type: AccountType, opening: OpeningBalance \| None, actor, now, correlation_id) -> AccountSummary` |
| `list_balances` | `(session, *, as_of: date) -> list[AccountBalance]` |

`create_account`:

- Raises `ValueError` if `account_type` isn't a money account.
- Turns a violation of `uq_accounts_money_account_name` into `AccountNameTakenError`, raised `from None` because PostgreSQL's detail quotes the name. It doesn't look the name up first, so two requests at once can't both pass.
- For a non-zero `opening`, adds a transaction with description `Opening balance`, status `posted`, and two entries on `opening.on`: the balance on the account, and its negative on Opening balances. For `None` or a zero balance, adds none.
- Inserts the account, transaction, and entries before writing the first event, because that locks the audit log.

`list_balances`:

- Returns money accounts only, zero balances included, ordered by type (checking, savings, cash, credit card, loan), then `lower(name)`, then ID.
- A balance is the sum of entries dated on or before `as_of`, in transactions that aren't voided. **Pending counts; future-dated entries don't.**

**`finance.services.idempotency`**

- `run_once(session, *, key: UUID, operation: str, request: str, now: datetime, write: Callable[[], str]) -> str`
- `request` is JSON holding everything the client sent that affects the write: the body **and any path parameters**. Otherwise one key and body sent to two transactions would look like a retry.
- `IdempotencyKeyReusedError(Exception)`

How `run_once` works:

1. Insert the key with `ON CONFLICT DO NOTHING RETURNING`. This comes before any other statement in the request's transaction.
2. If a row came back, call `write()`, store its result in `response`, and return it.
3. If not, read the stored row. Same `operation` and `request_hash`: return `response` without calling `write`. Otherwise raise `IdempotencyKeyReusedError`.

What follows from that:

- **Concurrent duplicates:** the second insert waits for the first to commit, then sees its response *(checked)*. If the first rolls back, the second does the write.
- **Failed requests** store nothing, because the key rolls back with the change. The same key can then be used again, even with a corrected body.
- **Lock order:** idempotency key, then all ledger rows, then the audit log.

### Audit events

| What happened | `record_type` | `action` | `before` | `after` |
|---|---|---|---|---|
| Account added | `accounts` | `create` | null | `type`, `name`, `currency`, `created_at` |
| Transaction added | `transactions` | `create` | null | `description`, `status`, `replaces_id`, `voided_at`, `created_at`, `entries` |

- `entries` is a list in ID order: `{"id", "account_id", "amount": {"amount", "currency"}, "entry_date"}`. Entries have no events of their own.
- An account with an opening balance writes both events, account first, with one `correlation_id`. The actor is `user` with the signed-in user's ID, and `reason` is null.
- Idempotency keys are bookkeeping and aren't audited.

## HTTP interface

Both routes are in `finance.api.accounts`, on the protected router.

| Method | Path | Operation ID | Success |
|---|---|---|---|
| `GET` | `/api/accounts?as_of=2026-12-24` | `listAccounts` | 200 |
| `POST` | `/api/accounts` | `createAccount` | 201 |

**`listAccounts` response.** `as_of` is required.

```json
{
  "as_of": "2026-12-24",
  "accounts": [
    {"id": 21, "name": "Everyday", "type": "checking", "balance": {"amount": 123456, "currency": "USD"}},
    {"id": 22, "name": "Visa", "type": "credit_card", "balance": {"amount": -4000, "currency": "USD"}}
  ]
}
```

**`createAccount` request**, with an `Idempotency-Key` header. All three fields are required; `opening_balance` may be null.

```json
{
  "name": "Visa",
  "type": "credit_card",
  "opening_balance": {"balance": {"amount": -4000, "currency": "USD"}, "date": "2026-12-24"}
}
```

**Response:** `{"id": 22, "name": "Visa", "type": "credit_card"}`. It has no balance, because a balance needs an `as_of`. The UI reloads the list.

**Validation:**

- `name`: surrounding whitespace is stripped, then 1 to 100 characters, none in Unicode category Cc (control characters).
- `type`: one of the five money account types.
- `amount`: a strict integer within ±`MAX_AMOUNT`. `12.0`, `"12"`, and `true` are refused. The limit is for requests only: a balance in a response is a sum and can be larger.
- `currency`: only `USD`; anything else answers 422. The request model can't use the `Currency` enum, because its test-only `XTS` would pass and then break the database check, a 500.
- `date` and `as_of`: only the text `YYYY-MM-DD`, from 1970-01-01 to 2100-12-31. Both use one type, `CalendarDate`, whose `BeforeValidator` checks the text. Without it Pydantic takes `0`, `"86400"`, and `as_of=1766534400` as dates *(checked)*. The range catches a half-typed year such as 0024.
- A future `date` is allowed.
- Unknown fields are refused.

**Errors:** as in the sign-in chunk, 401 `not_signed_in`, 403 `wrong_origin`, and 500 `internal_error`, plus:

| Status | `detail` | When |
|---|---|---|
| 409 | `account_name_taken` | A money account has this name, ignoring case |
| 409 | `idempotency_key_reused` | The key was saved with a different request |
| 422 | FastAPI's list | Bad input, or a missing or malformed `Idempotency-Key` |

**The key** is a UUID the browser makes. `finance.api.idempotency` defines `IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]`, and every write route takes one. Keys are global, because there is one user. `createAccount` has no path parameters, so it passes `body.model_dump_json()` as `request`. Whitespace and key order in the original JSON then don't matter.

**The answer** takes one path, first time or replay. `write` returns the response model's `model_dump_json()`. The route passes what `run_once` returns to the model's `model_validate_json` and returns the result, so a replay also answers 201.

A deploy that changes a request or response shape between a write and its retry could make the retry fail. It still can't save twice, so this is accepted.

## UI

- **Routes:** `/accounts` and `/accounts/new`, using React Router's `BrowserRouter` (open question 3). `/` and any unknown address redirect to `/accounts`, replacing the history entry. `App` contains the router. Screen tests set the address with `window.history.replaceState`, then render `App` with a fake client.
- **Serving them:** in `create_app`, `app.frontend` changes from `fallback=None` to `fallback="auto"`. Opening or reloading `/accounts/new` then gets `index.html`, and a missing script still gets 404 *(checked)*. Not `"index.html"`: if that file is missing, FastAPI's own error comes first and shows the folder's path, which an existing test forbids *(checked)*.
- **Unknown `/api` paths** still answer 404 to the app's own requests. Typed into the address bar, they get the page, because the fallback goes by `Accept: text/html` *(checked)*. Accepted.
- **Shell**, replacing `HomeScreen`: the name Runway, a `<nav aria-label="Main">` with an Accounts link, and Sign out. The nav is a bar at the bottom below 40rem and at the top above it. Signing out behaves as it does now.
- **Any 401** shows the sign-in screen. Any other failure to load shows the existing "Can't reach the server. Try again."

### Accounts screen

Heading "Accounts".

- Asks for balances as of the browser's local date, each time the screen opens. Left open past midnight, it shows yesterday's until opened again. Accepted.
- Lists each account's name and balance under Checking, Savings, Cash, Credit cards, and Loans. Empty groups are hidden.
- With no accounts: "No accounts yet". There is always an "Add account" link.

| Account | Balance | Shown as |
|---|---|---|
| Checking, savings, cash | `123456` / `-5000` | `$1,234.56` / `-$50.00` |
| Credit card, loan | `-4000` / `1200` / `0` | `$40.00 owed` / `$12.00 in credit` / `$0.00` |

`formatMoney` returns what `Intl.NumberFormat("en-US")` does, with an ASCII hyphen (U+002D) before the `$` *(checked)*. It knows nothing about account types. The screen passes it a card's or loan's amount without the sign, and adds "owed" or "in credit". JavaScript is exact to about 9 × 10¹⁵, so a balance is exact unless thousands of entries sit at the cap. Accepted.

### Add-account form

Heading "Add account".

| Field | Behavior |
|---|---|
| Account name | Required. `maxLength` 100, like the server |
| Type | Checking (default), Savings, Credit card, Cash, Loan |
| Balance, or **Amount owed** for a credit card or loan | `inputmode="decimal"`. Never takes a minus sign. Hint for a loan: "The principal balance, not the payoff amount". A payoff amount includes interest to date, which would then be counted twice |
| Checkbox | Checking and savings: "Overdrawn". Credit card: "The card owes me money". Cash and loan: none. Changing the type clears it |
| As of | Defaults to today and can't be later. Hint: "Your balance at the end of this day" |

- **Signs:** the form sends a negative amount for a card or loan, or for an overdrawn account, and a positive one when the card's box is ticked. A checkbox is needed because the iPhone's decimal keypad has no minus key. The form can't enter an overpaid loan. Accepted.
- **"End of this day" is the rule for later chunks:** transactions on or before that date are already in the opening balance.
- **`parseAmount`** returns cents as a whole number, zero or more, or `null` if the text isn't an amount. It never uses floats and ignores surrounding spaces. `1234`, `1234.5`, `1,234.56`, and `$1,234.56` work. The empty string, `-5`, `.50`, `1234.`, `1,5`, `12,34.56`, `1.234`, and anything over `MAX_AMOUNT` return `null`.
- **The form, not `parseAmount`, decides that empty means zero.** It checks for blank text first. Blank or zero sends `opening_balance: null`.
- **Saving:** the button is disabled meanwhile. On success the app goes to the accounts screen.
- **The key:** the form makes one with `crypto.randomUUID()` when it opens and keeps it for every attempt. Browsers offer that function only over HTTPS or on `localhost`. There is no fallback, so testing from a phone needs HTTPS, which chunk 6 sets up. The `Secure` session cookie already needs it.

The form checks these itself on submit, with the browser's own messages off (`noValidate`). It always checks the date, even when the balance is blank or zero and the date isn't sent. Each message shows by its field, and nothing is sent.

| Problem | Message |
|---|---|
| Blank name | "Enter a name." |
| `parseAmount` returned `null` | "Enter an amount such as 1,234.56." |
| Date empty, before 1970, or after today, whatever the balance | "Enter a date from 1970 to today." |

| Answer | What the user sees |
|---|---|
| 409 `account_name_taken` | "You already have an account with that name." |
| 409 `idempotency_key_reused` | "Your first try was saved. Check your accounts before adding it again." The form makes a new key |
| 422 | "Runway couldn't accept this. Check each field and try again." |
| 403 `wrong_origin` | "Runway can't save from this address. Open it at its usual address." |
| 401 | The sign-in screen. The form and its key are lost (see [What 5b adds](#what-5b-adds)) |
| No answer, or a 5xx | "Can't reach the server. Try again." Trying again is safe |

**Modules:** `Shell.tsx`, `AccountsScreen.tsx`, `AddAccountScreen.tsx`, `accounts.ts` (API calls), `money.ts` with `parseAmount(text: string): number | null` and `formatMoney(amount: number, currency: string): string`, and `dates.ts` with `localToday(): string`.

## Acceptance tests

Backend tests with a database are marked `db`. `clean_ledger`, a new fixture, connects as the owner, truncates `entries`, `transactions`, and `idempotency_keys`, and deletes money accounts. It keeps the seed rows.

**Core (`tests/core/test_ledger.py`)**

1. `check_entries` accepts a two-way and a three-way split. It refuses no entries, one entry, a sum off by a cent, a zero amount, and one cent past `MAX_AMOUNT`. No message contains an amount.

**Ledger (`tests/db/test_ledger.py`)**

2. Through raw SQL as the app role, a commit fails with `transactions_balance` for a transaction with no entries, one entry, or a non-zero sum.
3. Adding a pair that sums to zero to a committed transaction fails.
4. `insert_transaction` refuses unbalanced entries before writing anything.
5. After several accounts with positive, negative, zero, and no opening balances, all entries sum to zero, and every transaction matches its `entry_count` and has exactly one `transactions`/`create` audit event. The check is a helper, `assert_ledger_is_sound(engine)`, that later chunks reuse. The event count catches a caller of `insert_transaction` that forgets `record_transaction_created`.

The expected grants in `test_roles.py` gain the four new tables. That proves the app role can't update or delete ledger rows.

**Accounts and idempotency (`tests/db/test_accounts.py`, `tests/db/test_idempotency.py`)**

6. Over HTTP, checking with `123456`, a card with `-4000`, and a loan with `-2500000` are listed in that order with those balances. The test adds them in the reverse order, so sorting by ID would fail. The day before the opening date, all three show 0.
7. A pending transaction counts in a balance, and a voided one doesn't. The test adds both with `insert_transaction` and `record_transaction_created`, then sets `voided_at` on one as the owner. `assert_ledger_is_sound` still passes.
8. In `tests/test_routes.py`, without a database: with `require_session` overridden, every write route except `signIn` and `signOut` answers 422 naming the `Idempotency-Key` header when it is missing.
9. A map of sample requests covers every write route except those two, and a route missing from the map fails the test. Each sample is sent twice with one key. Both answers match, status included, and the second adds no rows to any table, `audit_events` included.
10. The same key with a different body answers 409 `idempotency_key_reused` and saves nothing.
11. Two transactions use one key at once. The second waits, then returns the first's response. If the first rolls back, the second does the write.
12. With "Visa" saved, "VISA" is refused with `account_name_taken` and leaves no key behind. The same key with a new name then works.
13. Adding a card with an opening balance writes the two events described above, with one `correlation_id`, and `verify_audit_chain` finds no problems.
14. If the second event fails, the answer is 500 and no new account, transaction, entry, key, or event remains. The test uses `monkeypatch` to make `finance.services.ledger.record_event` raise `AuditWriteError`. The account's event goes through `finance.services.accounts.record_event`, so it is still written first. Both modules must import `record_event` by name, as `services/sessions.py` does.
15. `createAccount` answers 422 for `12.0`, an amount past the limit, `EUR`, `XTS`, a blank name, a name with a NUL character, type `expense`, and the dates `0`, `"86400"`, and year 0024. `listAccounts` answers 422 for `as_of=1766534400` and for year 0024.
16. The migrated database has exactly one Opening balances account and the starter categories. `listAccounts` returns none of them.

**Serving the UI (`tests/test_routes.py`)**

17. With a built UI, `GET /accounts/new` with `Accept: text/html` returns the page and the policy header. With `Accept: */*`, a missing asset and an unknown `/api` path answer 404.

**Frontend (Vitest)**

18. `parseAmount` and `formatMoney` handle the examples above, and `formatMoney` is exact for `MAX_AMOUNT`.
19. `localToday` gives the local date late in the evening in a zone behind UTC.
20. Entering 40 as a card's amount owed sends `-4000`. With "The card owes me money" ticked it sends `4000`. A loan's amount owed is sent as negative. An overdrawn checking balance is negative. An empty or zero balance sends `opening_balance: null`.
21. A blank name, a bad amount, and an empty, pre-1970, or future date each show their message and send nothing. The date cases run with a balance and with a blank one.
22. After a failed attempt, trying again sends the same key. `account_name_taken` shows its message and keeps the key. `idempotency_key_reused` shows its message, and the next attempt has a new key.
23. The accounts screen shows the empty state, the card and loan wording, and the sign-in screen after a 401. An unknown address shows the accounts screen.

**End to end (Playwright)**

24. At 320 px and at desktop width: sign in, add a checking account and a credit card, see both balances, and reload on the same screen. Reload `/accounts/new` too. Nothing scrolls sideways, the nav is usable, and the policy reports no violations. Names are unique to each run, because `runway_test` keeps its rows.

**Existing tests that change:** `App.test.tsx` and `e2e/sign-in.spec.ts` look for "No accounts yet" straight after sign-in. The unit test's fake server must also answer `GET /api/accounts`. The end-to-end test must look for the Accounts heading, because the test database may hold accounts. Neither checks any less.

## Docs to update

- **`docs/adr/0012-ledger-enforced-at-commit.md`** (new, and in the ADR index): the check runs at commit because entries go in one at a time, so the sum is only right at the end; `entry_count` is there because without it a pair that sums to zero could be added to a committed transaction. Also status on the transaction, the link on the replacement, the Opening balances account, and the amount limit. It names marking a pending transaction as posted as the one exception to the rule in `CLAUDE.md` that a change means void and replace.
- **`docs/architecture.md`:** an Idempotency section; under Ledger, the meaning of a balance, the opening-balance rule, that a loan works like a credit card (negative while money is owed), and `as_of` from the browser; under Overview, that the server returns the page for the UI's own addresses; under Database roles, that `UPDATE` is granted by the first chunk that needs it; under Standards, the new audit exceptions.
- **`CLAUDE.md`:** the audit rule's exceptions gain idempotency keys and rows a migration seeds. August approves this wording along with open question 1. The sign rule gains loans: "A credit card or loan with money owed has a negative balance." August approves this wording along with the spec.
- **`PLAN.md`:** tick 5a. The notes for later chunks (5b, 10, 12b, 13, and 15) are already there.

## Open questions

All settled on 2026-12-24: August agreed to each recommendation.

1. **May the migration seed categories without audit events?** Recommended: yes. The migration is itself the record, and a later change logs the full `before`. It adds an exception to a CLAUDE.md rule. The alternative is a `make seed` command that goes through a service: fully audited, but a setup step that can be forgotten.
2. **Should the balance include pending transactions?** Recommended: yes, because that money is already spoken for. It can then differ from the bank's posted balance, which chunk 8 has to allow for. Nothing in 5a creates a pending transaction, so changing this later is cheap.
3. **Add React Router?** Recommended: yes, with plain addresses such as `/accounts`. 5b needs a page for each account. The server needs one changed argument, and the existing `test_routes.py` passes with it *(checked)*. It is a question because it adds a dependency. The alternative is a small router of our own.
4. **Where do renaming and archiving accounts go?** Recommended: renaming in 5b, archiving in 15 beside categories. Otherwise a typo in an account's name can't be fixed in the app once real data is in.
