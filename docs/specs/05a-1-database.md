# Spec 05a-1: Database

Part 1 of 4 of [chunk 5a](05a-ledger-and-accounts.md) · Closest review: yes. The ledger shape is expensive to change once real data exists.

This file is deleted before the chunk merges into `main`, so code, comments, and docs never cite it.

Facts marked _(checked)_ were tried on PostgreSQL 18, or tried or read in the installed libraries, on 2026-12-24.

## What this part covers

- **Builds:** the migration for four tables, their SQLAlchemy models, grants, the balance check, the seed rows, and the `clean_ledger` test fixture.
- **Relies on:** nothing else from this chunk.
- **Out of scope:**
  - `finance.core.ledger`, services, and audit events (part 2), routes (part 3), and the UI (part 4).
  - Changing, voiding, or posting a transaction (5b). That needs an `UPDATE` grant and a trigger on `transactions`, but no change to these tables.

## Decisions

| Question                            | Decision                                 | Why                                                                                        |
| ----------------------------------- | ---------------------------------------- | ------------------------------------------------------------------------------------------ |
| Where is pending or posted stored?  | On the transaction                       | Entries can't be updated. A transfer stays pending until both sides are done               |
| Where is the replacement link?      | `replaces_id` on the **new** transaction | It is written at insert, so linking never updates the old row                              |
| Where is a void's reason?           | In its audit event only                  | `record_event` already requires one                                                        |
| What balances an opening balance?   | One account of type `opening_balance`    | Not income or an expense, so it never counts as spending                                   |
| How long are idempotency keys kept? | For good                                 | A few rows a day. No clean-up code, no `DELETE` grant, and a very late retry is still safe |

## Data changes

Migration `20261224_0004_ledger.py`, revision `0004`. IDs are `bigint GENERATED ALWAYS AS IDENTITY`. Columns are not null unless marked. Check constraints follow the naming convention, for example `ck_entries_amount`.

"Not blank" is `btrim(column, E'…') <> ''` with the 29 characters Python's `str.strip()` removes: the `BLANK_CHARACTERS` list that migrations `0002` and `0003` each define. With one argument, `btrim` strips only the ASCII space, so a name of non-breaking spaces would pass.

Each table has a model in `finance.db`, imported in `finance/db/__init__.py` like the others.

**`accounts`** · `runway_app`: `SELECT, INSERT`

| Column       | Type        | Rules                                                                                               |
| ------------ | ----------- | --------------------------------------------------------------------------------------------------- |
| `id`         | bigint, PK  |                                                                                                     |
| `type`       | text        | One of `checking`, `savings`, `credit_card`, `cash`, `loan`, `expense`, `income`, `opening_balance` |
| `name`       | text        | Not blank |
| `currency`   | text        | `= 'USD'`                                                                                           |
| `created_at` | timestamptz |                                                                                                     |

- The first five types are **money accounts**. `expense` and `income` are **categories**.
- Unique index `uq_accounts_money_account_name` on `lower(name)`, for money accounts only. It also catches someone adding the same account twice by hand.
- Unique index `uq_accounts_one_opening_balance` on `type` where `type = 'opening_balance'`, so there is at most one.

**`transactions`** · `runway_app`: `SELECT, INSERT`

| Column        | Type              | Rules                                                                |
| ------------- | ----------------- | -------------------------------------------------------------------- |
| `id`          | bigint, PK        |                                                                      |
| `description` | text              | Not blank. Untrusted, never logged |
| `status`      | text              | `pending` or `posted`                                                |
| `entry_count` | smallint          | `>= 2`                                                               |
| `replaces_id` | bigint, null      | FK `transactions`, unique: a transaction has at most one replacement |
| `voided_at`   | timestamptz, null | Null means not voided                                                |
| `created_at`  | timestamptz       |                                                                      |

A transaction has no date of its own. Its dates are on its entries.

The unique `replaces_id` doesn't stop a stale tab from replacing a transaction that another tab posted or voided, or a replacement for one that was never voided. 5b handles both.

**`entries`** · `runway_app`: `SELECT, INSERT`

| Column           | Type       | Rules                                              |
| ---------------- | ---------- | -------------------------------------------------- |
| `id`             | bigint, PK |                                                    |
| `transaction_id` | bigint     | FK `transactions`, indexed                         |
| `account_id`     | bigint     | FK `accounts`. Index on `(account_id, entry_date)` |
| `amount`         | bigint     | Cents. Not zero, and between −10¹² and 10¹²        |
| `currency`       | text       | `= 'USD'`                                          |
| `entry_date`     | date       |                                                    |

The limit on `amount` is `MAX_AMOUNT` in part 2.

**`idempotency_keys`** · `runway_app`: `SELECT, INSERT, UPDATE`

| Column         | Type        | Rules                                                                               |
| -------------- | ----------- | ----------------------------------------------------------------------------------- |
| `key`          | uuid, PK    |                                                                                     |
| `operation`    | text        | The route's operation ID, such as `createAccount`                                   |
| `request_hash` | bytea       | 32 bytes, SHA-256 of the validated request                                          |
| `response`     | text, null  | The response body as JSON. Null only inside the transaction that is doing the write |
| `created_at`   | timestamptz |                                                                                     |

`UPDATE` fills in `response` after the key has been claimed.

### The balance check

- One function, `check_transaction_balance()`, finds the transaction and requires that its entries number exactly `entry_count` and sum to zero.
- Two `DEFERRABLE INITIALLY DEFERRED` constraint triggers call it, after each insert on `transactions` and on `entries`. The first catches a transaction with no entries. The second catches later additions.
- A failure raises SQLSTATE `23514` (`check_violation`) with the constraint name `transactions_balance` and no amounts. Through SQLAlchemy this is an `IntegrityError` from `session.commit()`.
- Zero entries, one entry, a non-zero sum, and a balanced pair added later all fail _(checked)_.
- The sum ignores currency because only USD can be stored. A second currency would have to change this function.

### Seed rows

The migration inserts these with plain SQL and no audit events. The migration is itself the record, and a later change logs the full `before`. This is a new exception to the audit rule in `CLAUDE.md`.

| Type              | Names                                                                                                                                                                                                                                            |
| ----------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `opening_balance` | Opening Balances                                                                                                                                                                                                                                 |
| `expense`         | Housing, Loan Interest, Groceries, Restaurants, Household, Utilities, Insurance, Transportation, Health, Pets, Personal Care, Fitness, Subscriptions, Shopping, Entertainment, Travel, Gifts and Donations, Taxes, Fees and Card Interest, Other |
| `income`          | Salary, Interest, Other Income                                                                                                                                                                                                                   |

The downgrade drops the triggers, function, and tables. Audit events stay.

## Acceptance tests

Numbers are shared with the other parts, so this list has gaps.

Backend tests with a database are marked `db`. `clean_ledger`, a new fixture, connects as the owner, truncates `entries`, `transactions`, and `idempotency_keys`, and deletes money accounts. It keeps the seed rows. Parts 2 and 3 use it too.

**Ledger (`tests/db/test_ledger.py`)**

- **2.** Through raw SQL as the app role, a commit fails with `transactions_balance` for a transaction with no entries, one entry, or a non-zero sum.
- **3.** Adding a pair that sums to zero to a committed transaction fails.

The expected grants in `test_roles.py` gain the four new tables. That proves the app role can't update or delete ledger rows.

**Accounts (`tests/db/test_accounts.py`)**

- **16a.** The migrated database has exactly one Opening Balances account and the starter categories. (Test 6, in part 3, checks that `listAccounts` returns none of them.)

## Docs to update

- **`docs/adr/0012-ledger-enforced-at-commit.md`** (new, and in the ADR index): the check runs at commit because entries go in one at a time, so the sum is only right at the end; `entry_count` is there because without it a pair that sums to zero could be added to a committed transaction. Also status on the transaction, the link on the replacement, the Opening Balances account, and the amount limit. It names marking a pending transaction as posted as the one exception to the rule in `CLAUDE.md` that a change means void and replace.
- **`docs/architecture.md`:** under Database roles, that `UPDATE` is granted by the first chunk that needs it; under Standards, the new audit exception for rows a migration seeds.
- **`CLAUDE.md`:** the audit rule's exceptions gain rows a migration seeds. August approved this wording along with settled question 1.
