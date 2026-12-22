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

  devices -- "HTTPS over private VPN" --> ui
  devices -- "HTTPS over private VPN" --> api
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

## Code layout

```
backend/src/finance/
  core/       Pure logic: money, dates, recurrence, projection, plans, allocation.
              No database, network, clock, or framework imports.
  db/         Tables, migrations, queries, audit writer.
  services/   Every write goes through here, with its audit event.
  api/        FastAPI routes. Thin: check input, call a service, return a result.
  worker/     Background jobs. Calls the same services.
  cli/        Commands, such as verify-audit. Calls the same services.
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

## Design rules

1. **Balances are calculated, not stored.** A balance is the sum of an account's entries. What the bank reports is saved separately as a snapshot and used as a check.
2. **Bank data and the ledger are separate.** `bank_lines` keeps exactly what the bank sent and never changes. Each line is matched to one entry.
3. **Posted entries are never edited.** Changing a transaction voids it and adds a linked replacement in the same step. The UI shows this as one transaction with a history.
4. **A receipt explains a transaction; it is not a second one.** It splits an existing transaction across categories. Only cash receipts create one.
5. **A plan is a list of changes on top of the baseline, not a copy.** When rent changes, every plan picks it up.
6. **Projection is a pure function.** Same inputs and engine version, same output. That makes saved projections reproducible.

## Database roles

| Role | Used by | Can do |
|---|---|---|
| `runway` | `make db-roles`, locally and in CI | Superuser. Creates the other two roles |
| `runway_owner` | Alembic, test setup | Owns the database, the `public` schema, and every table. Not a superuser |
| `runway_app` | API, worker, `verify-audit` | Only what each migration grants it |

- **Grants:** insert-only tables get `SELECT, INSERT`. Other financial tables also get `UPDATE`, never `DELETE`. Tables whose rows really expire, such as sessions, get `DELETE` in their own migration, with a comment saying why.
- **No default privileges.** A table someone forgets to grant fails loudly, instead of the app quietly getting access to every new table.
- **Role guard:** settings reject a `DATABASE_URL` that isn't `runway_app`, and a `MIGRATION_DATABASE_URL` that isn't `runway_owner`.
- **Tests** run against a separate database, `runway_test`, and stop if the database name doesn't end in `_test`.

## Audit log

Each row of `audit_events` records one change: who, what, when, why, and full snapshots before and after. A service writes it with `record_event`, in the same database transaction as the change.

- **Actor:** a type and an ID. The ID is a row ID for `user` (`users`), `import` (`import_batches`), and `model` (`extraction_runs`), and a fixed name for `system`, such as `recurrence-expander`. A renamed job never reuses an old name for something else.
- **Action:** `create`, `update`, or `void`; `record_type` says what changed. A void needs a reason. Replacing a transaction writes a `void` and a `create` with the same `correlation_id`. To add a verb, replace the check constraint in a new migration, add it to `AuditAction`, and decide whether it needs a reason.
- **Snapshots:** each audited table has a function that lists the fields to include. Nothing is copied from a model automatically, so a new column can't land in the log by accident.
- **Hash:** SHA-256 over every column except `id` and `hash`, including the previous event's hash. The input is JSON with sorted keys and no whitespace, in UTF-8, with times in UTC to the microsecond. Floats are refused, because they don't round-trip exactly.
- **`hash_version`** names that form. Changing what is hashed means adding a version, never editing an old one, so old events keep verifying.
- **One writer at a time:** the writer takes a transaction-level advisory lock before reading the latest hash. This relies on Read Committed, PostgreSQL's default. A unique `prev_hash` stops the chain from forking even without the lock.
- **Errors never carry payloads.** PostgreSQL quotes the whole row when a constraint fails, so the writer raises `AuditWriteError` with only the constraint's name. The engine also keeps bound values out of SQLAlchemy's own messages, but PostgreSQL's message can still quote them, so never log a raw database error.
- **`make verify-audit`** recomputes the chain and prints the ID of each bad row and what is wrong with it.

The log is there to catch accidents and explain numbers, not to stop someone with owner access. It doesn't detect:

- a chain rebuilt from an edited row onwards, or the newest events being deleted. Saving the latest hash with each backup will cover events up to that backup
- an event that was wrong when it was written

A hand edit that Python can't load, such as an `occurred_at` of `infinity`, stops `verify-audit` with an error instead of being reported as a bad row. The app can't write such a row.

`before` and `after` are readable by anyone who can read the table.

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
| Auditable | No write without an event; every figure links to its source; posted entries are insert-only; model output stored separately from what was approved |
| Performant | Five-year projection of four plans under 200 ms; ledger pages under 300 ms with 100,000 transactions; uploads return at once while extraction runs in the background. Measure before adding caches |

## Receipt privacy

Receipt images are sent to the model provider. Anthropic says API data is [not used for training by default](https://privacy.claude.com/en/articles/7996868-how-long-do-you-store-my-organization-s-data) and is [deleted within 30 days, with exceptions](https://privacy.claude.com/en/articles/7996866-data-retention).

## Decisions

The reasons behind this design are in [`docs/adr/`](adr/).
