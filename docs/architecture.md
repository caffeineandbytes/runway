# Architecture

## Overview

```mermaid
flowchart TB
  subgraph devices["Devices"]
    phone["Phone"]
    laptop["Laptop"]
    desktop["Desktop"]
  end
  files["Bank files: CSV, OFX"]
  subgraph server["Home server"]
    ui["React UI files"]
    api["FastAPI: sign-in, validation, services"]
    worker["Worker: imports, receipts, backups"]
    core["core: money, recurrence, projection, plans"]
    db[("PostgreSQL: ledger, schedule, plans, jobs, audit log")]
    store[("Receipt images")]
  end
  claude["Claude API"]
  backup[("Encrypted off-site backup")]

  devices -- "HTTPS over private VPN" --> api
  api -- "serves" --> ui
  files -- "upload" --> api
  files -- "watched folder" --> worker
  api --> core
  worker --> core
  api --> db
  worker --> db
  api --> store
  worker --> store
  worker -- "receipt image" --> claude
  worker -- "nightly" --> backup
```

There is one database, on the home server. Every device reads and writes that copy, so there is nothing to sync.

FastAPI serves the built UI from the folder in `UI_DIR`, so the page gets the same security headers as the API. The app won't start if that folder has no `index.html`. In development `UI_DIR` is unset, and Vite serves the UI instead.

## Code layout

```
backend/src/finance/
  core/       Pure logic: money, dates, recurrence, projection, plans, allocation.
              No database, network, clock, or framework imports.
  db/         Tables, migrations, queries, audit writer.
  services/   Every write goes through here, with its audit event.
  api/        FastAPI routes. Thin: check input, call a service, return a result.
  worker/     Background jobs. Calls the same services.
  cli/        Commands, such as set-password and verify-audit. Calls the same services.
frontend/     React. Talks to the API, never to the database.
```

`core` depends on nothing. The calculations that matter most can then be tested exhaustively in milliseconds.

## Main tables

| Area | Tables |
|---|---|
| Ledger | `accounts` (bank accounts and categories), `transactions`, `entries`, `balance_snapshots`, `closed_periods` |
| Imports | `import_batches`, `bank_lines` |
| Schedule | `scheduled_items`, `scheduled_item_versions`, `occurrence_overrides`, `occurrence_matches` |
| Plans | `plans`, `plan_changes`, `projection_runs` |
| Receipts | `receipts`, `receipt_lines`, `extraction_runs`, `category_rules` |
| Sign-in | `users` (one row), `sessions` |
| Trust | `audit_events`, `idempotency_keys` |

## Ledger

Every transaction has two or more entries that add up to zero. Categories are accounts too, so purchases, splits, transfers, and card payments all have the same shape:

| What happened | Entries |
|---|---|
| Groceries on debit | Checking −50, Groceries +50 |
| One receipt, two categories | Checking −80, Groceries +60, Household +20 |
| Move money to savings | Checking −500, Savings +500 |
| Buy dinner on a card | Credit card −40, Restaurants +40 |
| Pay the card | Checking −40, Credit card +40 |
| Paycheck | Checking +2000, Salary −2000 |

Spending is the total of entries in expense categories, so transfers and card payments can't be counted as spending. The UI shows income as a positive number and never mentions debits or credits.

- **Balance:** the sum of an account's entries dated on or before a given day, leaving out voided transactions. Pending transactions count, because that money is already spoken for, so a balance can differ from the bank's posted one. Entries with a later date don't count.
- **Today's date:** the browser sends it as `as_of`. The server runs in UTC, where it is already tomorrow on a US evening.
- **Credit cards and loans:** the balance is negative while money is owed.
- **Opening balance:** the balance at the end of its day, so transactions on or before that date are already in it. It is stored as a transaction between the account and Opening Balances, an account that is neither income nor an expense, so it never counts as spending. A zero opening balance adds no transaction.

## Design rules

1. **Balances are calculated, not stored.** A balance is the sum of an account's entries. What the bank reports is saved separately as a snapshot and used as a check.
2. **Bank data and the ledger are separate.** `bank_lines` keeps exactly what the bank sent and never changes. Each line is matched to one entry.
3. **Posted entries are never edited.** Changing a transaction voids it and adds a linked replacement in the same step. The UI shows this as one transaction with a history.
4. **A receipt explains a transaction; it is not a second one.** It splits an existing transaction across categories. Only cash receipts create one.
5. **A plan is a list of changes on top of the baseline, not a copy.** When rent changes, every plan picks it up.
6. **Projection is a pure function.** Same inputs and engine version, same output. That makes saved projections reproducible.

## Idempotency

A client sends a key with each write except sign-in and sign-out, where repeating does no harm, so that sending it again can't save it twice. Every write route takes the key, a UUID, in the `Idempotency-Key` header. `run_once` in `finance.services.idempotency` handles this:

- **First time:** it saves the key, does the write, and stores the response with the key, all in one database transaction.
- **Same key, same request:** it returns the stored response and writes nothing. If the first request is still running, the second waits for it.
- **Same key, different request:** it is refused. The operation and a SHA-256 hash of the request are compared, and the request includes any path parameters.
- **Failed write:** it stores nothing, because the key rolls back with the change. The key can be used again, even with a corrected request.
- **Lock order:** the key first, then all ledger rows, then the audit log.

Keys are kept for good.

## Validation errors

Bad input gets a 422 from one handler, `finance.api.errors`, on every route. Each error has only `type`, `loc`, and `msg`, and `msg` never repeats a submitted value:

- **Custom validators** raise fixed text, never the value.
- **Request models** use no discriminated unions, because their errors quote the input.
- **Two accepted exceptions:** a malformed UUID's `msg` quotes one character of it, and `loc` repeats the name of an unknown field.

## Sign-in

One user, one password, and a session in PostgreSQL for each signed-in device. Every route needs a session unless it is on a short public list. The flow diagrams, rules, and accepted gaps are in [Sign-in](sign-in.md).

## Database roles

| Role | Used by | Can do |
|---|---|---|
| `runway` | `make db-roles`, locally and in CI | Superuser. Creates the other two roles |
| `runway_owner` | Alembic, test setup | Owns the database, the `public` schema, and every table. Not a superuser |
| `runway_app` | API, worker, `set-password`, `verify-audit` | Only what each migration grants it |

- **Grants:** insert-only tables get `SELECT, INSERT`. Other financial tables also get `UPDATE`, granted by the first migration that needs it, and never `DELETE`. Tables whose rows really expire, such as sessions, get `DELETE` in their own migration, with a comment saying why.
- **No default privileges.** A table someone forgets to grant fails loudly, instead of the app quietly getting access to every new table.
- **Role guard:** settings reject a `DATABASE_URL` that isn't `runway_app`, and a `MIGRATION_DATABASE_URL` that isn't `runway_owner`.
- **Tests** run against a separate database, `runway_test`, and stop if the database name doesn't end in `_test`.

## Audit log

Each row of `audit_events` records one change, written in the same database transaction as the change. Rows are chained by hash, and `make verify-audit` finds altered ones. The format, rules, and limits are in [Audit log](audit-log.md).

## Stack

| Part | Choice |
|---|---|
| Frontend | React with TypeScript, built with Vite |
| API | Python with FastAPI and Pydantic |
| Database | PostgreSQL, with SQLAlchemy for queries and Alembic for migrations |
| Background jobs | Procrastinate, a job queue that runs on PostgreSQL |
| Backend checks | pytest, Hypothesis, basedpyright (Pyright strict, plus its `reportAny` rule), Ruff, import-linter |
| Frontend checks | Vitest, ESLint, Playwright for end-to-end tests |
| API types | TypeScript client generated from FastAPI's OpenAPI schema |

## Standards

| Concern | Standard |
|---|---|
| Clean | Logic in `core`, thin UI, one spec per chunk, a short decision record for anything hard to reverse |
| Maintainable | External services behind interfaces with fakes; no abstraction until there are two real uses |
| Secure | Least-privilege database role, secrets outside the repo, no bank passwords or full account numbers stored |
| Auditable | No write without an event, except a session's last-used time, deleting expired sessions, and idempotency keys, which are bookkeeping, and rows a migration seeds, where the migration is the record; every figure links to its source; posted entries are insert-only; model output stored separately from what was approved |
| Performant | Five-year projection of four plans under 200 ms; ledger pages under 300 ms with 100,000 transactions; uploads return at once while extraction runs in the background. Measure before adding caches |

## Receipt privacy

Receipt images are sent to the model provider. Anthropic says API data is [not used for training by default](https://privacy.claude.com/en/articles/7996868-how-long-do-you-store-my-organization-s-data) and is [deleted within 30 days, with exceptions](https://privacy.claude.com/en/articles/7996866-data-retention).

## Decisions

The reasons behind this design are in [`docs/adr/`](adr/).
