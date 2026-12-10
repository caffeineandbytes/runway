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
