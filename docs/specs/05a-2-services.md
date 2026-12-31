# Spec 05a-2: Core and services

Part 2 of 4 of [chunk 5a](05a-ledger-and-accounts.md) · Closest review: yes.

This file is deleted before the chunk merges into `main`, so code, comments, and docs never cite it.

Facts marked _(checked)_ were tried on PostgreSQL 18, or tried or read in the installed libraries, on 2026-12-24.

## What this part covers

- **Builds:** the ledger rules in `finance.core`, the ledger, accounts, and idempotency services, and their audit events.
- **Out of scope:**
  - Tables, constraints, and seed rows (part 1), routes, request validation, and the `Idempotency-Key` header (part 3), and the UI (part 4).
  - Changing, voiding, or posting a transaction (5b), and renaming an account (5c).

**Relies on part 1**, which owns these. The models are in `finance.db`:

- `accounts`: `id`, `type`, `name`, `currency`, `created_at`. The unique index `uq_accounts_money_account_name` is on `lower(name)`, for money accounts only.
- `transactions`: `id`, `description`, `status`, `entry_count`, `replaces_id` (null), `voided_at` (null), `created_at`. `entry_count` must equal the number of entries.
- `entries`: `id`, `transaction_id`, `account_id`, `amount` in cents, `currency`, `entry_date`.
- `idempotency_keys`: `key`, `operation`, `request_hash` (32 bytes, SHA-256 of `request`), `response` (null until the write is done), `created_at`.
- The app role may only `SELECT` and `INSERT`, plus `UPDATE` on `idempotency_keys`.
- At commit, the database refuses a transaction whose entries don't match `entry_count` or don't sum to zero, with the constraint name `transactions_balance`.
- One seeded account of type `opening_balance`, named Opening Balances. It balances every opening balance. It is not income or an expense, so it never counts as spending.
- The `clean_ledger` test fixture.

## Core and services

Services take an open `Session` and never commit. The route commits. `now` and `correlation_id` are arguments.

**`finance.core.ledger`** (pure)

| Name                                                         | What it is                                                                                                                                                                                                      |
| ------------------------------------------------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `AccountType`, `TransactionStatus`                           | `StrEnum`s with upper-case names, such as `AccountType.CREDIT_CARD`. Account types: `checking`, `savings`, `credit_card`, `cash`, `loan`, `expense`, `income`, `opening_balance`. Statuses: `pending`, `posted` |
| `MONEY_ACCOUNT_TYPES`                                        | `frozenset` of the five money account types                                                                                                                                                                     |
| `MAX_AMOUNT`                                                 | `1_000_000_000_000` cents, or $10 billion                                                                                                                                                                       |
| `NewEntry(account_id: int, amount: Money, entry_date: date)` | Frozen, slotted dataclass                                                                                                                                                                                       |
| `InvalidEntriesError(ValueError)`                            | The message says which rule failed, never an amount                                                                                                                                                             |
| `check_entries(entries: Sequence[NewEntry]) -> None`         | Raises `InvalidEntriesError` for fewer than two entries, a zero amount, an amount past `MAX_AMOUNT`, or a sum that isn't zero. Mixed currencies raise `CurrencyMismatchError`                                   |

**`finance.services.ledger`**

| Function                                                                                                                         | What it does                                                                                                                       |
| -------------------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------- |
| `insert_transaction(session, *, description: str, status: TransactionStatus, entries: Sequence[NewEntry], now: datetime) -> int` | Calls `check_entries`, inserts the transaction and its entries, and flushes. Writes no event, so its caller must call the next one |
| `record_transaction_created(session, transaction_id: int, *, actor: Actor, now: datetime, correlation_id: UUID) -> None`         | Writes the audit event                                                                                                             |

**`finance.services.accounts`**

| Name                    | Signature or fields                                                                                                                 |
| ----------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| `OpeningBalance`        | `balance: Money`, `on: date`. Ledger sign                                                                                           |
| `AccountSummary`        | `id: int`, `name: str`, `type: AccountType`                                                                                         |
| `AccountBalance`        | `account: AccountSummary`, `balance: Money`                                                                                         |
| `AccountNameTakenError` | `Exception`. Doesn't quote the name. The caller must roll back                                                                      |
| `create_account`        | `(session, *, name: str, account_type: AccountType, opening: OpeningBalance \| None, actor, now, correlation_id) -> AccountSummary` |
| `list_balances`         | `(session, *, as_of: date) -> list[AccountBalance]`                                                                                 |

`NewEntry` and `OpeningBalance` check their fields when created, even for a zero balance. They raise `TypeError` for an amount that isn't `Money`, and for a date that isn't exactly a `date`: a `datetime` is refused, as in `finance.core.dates`.

Blank text is refused before it reaches the database, because PostgreSQL's error detail can quote the row. `insert_transaction` raises `ValueError` for a blank description, and `create_account` for a blank name. Neither message quotes the text.

Amounts use the ledger's sign: money into an account is positive, and a credit card or loan with money owed has a negative balance.

`create_account`:

- Raises `ValueError` if `account_type` isn't a money account.
- Turns a violation of `uq_accounts_money_account_name` into `AccountNameTakenError`, raised `from None` because PostgreSQL's detail quotes the name. It doesn't look the name up first, so two requests at once can't both pass.
- For a non-zero `opening`, adds a transaction with description `Opening balance`, status `posted`, and two entries on `opening.on`: the balance on the account, and its negative on the Opening Balances account. For `None` or a zero balance, adds none.
- Inserts the account, transaction, and entries before writing the first event, because that locks the audit log.
- The opening balance is the balance at the end of that day. This is the rule for later chunks: transactions on or before that date are already in it.

`list_balances`:

- Returns money accounts only, zero balances included, ordered by type (checking, savings, cash, credit card, loan), then `lower(name)`, then ID.
- A balance is the sum of entries dated on or before `as_of`, in transactions that aren't voided. **Pending counts; future-dated entries don't.**
- Pending counts because that money is already spoken for. The balance can then differ from the bank's posted balance, which chunk 8 has to allow for. Nothing in 5a creates a pending transaction, so changing this later is cheap.

**`finance.services.idempotency`**

- `run_once(session, *, key: UUID, operation: str, request: str, now: datetime, write: Callable[[], str]) -> str`
- `request` is JSON holding everything the client sent that affects the write: the body **and any path parameters**. Otherwise one key and body sent to two transactions would look like a retry.
- `IdempotencyKeyReusedError(Exception)`

How `run_once` works:

1. Insert the key with `ON CONFLICT DO NOTHING RETURNING`. This comes before any other statement in the request's transaction.
2. If a row came back, call `write()`, store its result in `response`, and return it.
3. If not, read the stored row. Same `operation` and `request_hash`: return `response` without calling `write`. Otherwise raise `IdempotencyKeyReusedError`.

What follows from that:

- **Concurrent duplicates:** the second insert waits for the first to commit, then sees its response _(checked)_. If the first rolls back, the second does the write.
- **Failed requests** store nothing, because the key rolls back with the change. The same key can then be used again, even with a corrected body.
- **Lock order:** idempotency key, then all ledger rows, then the audit log.

### Audit events

| What happened     | `record_type`  | `action` | `before` | `after`                                                                      |
| ----------------- | -------------- | -------- | -------- | ---------------------------------------------------------------------------- |
| Account added     | `accounts`     | `create` | null     | `type`, `name`, `currency`, `created_at`                                     |
| Transaction added | `transactions` | `create` | null     | `description`, `status`, `replaces_id`, `voided_at`, `created_at`, `entries` |

- `entries` is a list in ID order: `{"id", "account_id", "amount": {"amount", "currency"}, "entry_date"}`. Entries have no events of their own.
- `created_at` and `voided_at` go through `finance.core.audit.snapshot_time`, so a time reads the same in every event.
- An account with an opening balance writes both events, account first, with one `correlation_id`. The actor is `user` with the signed-in user's ID, and `reason` is null.
- Idempotency keys are bookkeeping and aren't audited.
- `finance.services.ledger` and `finance.services.accounts` must both import `record_event` by name, as `services/sessions.py` does. Test 14, in part 3, replaces it in one module only.

## Acceptance tests

Numbers are shared with the other parts, so this list has gaps. Part 3 tests some of this part's behavior over HTTP: the order of accounts (6), a reused key (10), a name already taken (12), and rolling back when an event fails (14).

Tests with a database are marked `db` and use `clean_ledger`, which empties the ledger and keeps the seed rows.

**Core (`tests/core/test_ledger.py`)**

- **1.** `check_entries` accepts a two-way and a three-way split. It refuses no entries, one entry, a sum off by a cent, a zero amount, and one cent past `MAX_AMOUNT`. No message contains an amount. `NewEntry` refuses a `datetime`.

**Ledger (`tests/db/test_ledger.py`)**

- **4.** `insert_transaction` refuses unbalanced entries and a blank description before writing anything.
- **5.** After several accounts with positive, negative, zero, and no opening balances, all entries sum to zero, and every transaction matches its `entry_count` and has exactly one `transactions`/`create` audit event. The check is a helper, `assert_ledger_is_sound(engine)`, that later chunks reuse. The event count catches a caller of `insert_transaction` that forgets `record_transaction_created`.

**Accounts and idempotency (`tests/db/test_accounts.py`, `tests/db/test_idempotency.py`)**

- **7.** A pending transaction counts in a balance, and a voided one doesn't. The test adds both with `insert_transaction` and `record_transaction_created`, then sets `voided_at` on one as the owner. `assert_ledger_is_sound` still passes.
- **11.** Two transactions use one key at once. The second waits, then returns the first's response. If the first rolls back, the second does the write.
- **13.** Adding a card with an opening balance writes the two events described under [Audit events](#audit-events), with one `correlation_id`, and `verify_audit_chain` finds no problems.

## Docs to update

- **`docs/architecture.md`:** an Idempotency section; under Ledger, the meaning of a balance, the opening-balance rule, and that a loan works like a credit card (negative while money is owed); under Standards, the new audit exception for idempotency keys.
- **`CLAUDE.md`:** the audit rule's exceptions gain idempotency keys. August approved this wording along with settled question 1. The sign rule gains loans: "A credit card or loan with money owed has a negative balance." August approves this wording along with the spec.
