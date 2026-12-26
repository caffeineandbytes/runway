# 0012. Check that transactions balance at commit

**Status:** Accepted · **Date:** 2026-12-26

## Context

Every transaction's entries sum to zero ([0001](0001-double-entry-ledger.md)), and PostgreSQL enforces the ledger's rules so that a bug in the app can't break them ([0002](0002-insert-only-records-in-postgresql.md)). Entries are inserted one at a time, so the sum is only right once the last one is in. The app can't update entries, so anything that changes later has to be stored somewhere else.

## Decision

- **The database checks each transaction at commit**, with triggers on `transactions` and `entries` that wait until then. An unbalanced or incomplete transaction fails with the constraint name `transactions_balance` and no amounts.
- **`entry_count` on the transaction** says how many entries it has, and the check requires exactly that many. Without it, a pair that sums to zero could be added to a committed transaction.
- **Pending or posted is stored on the transaction.** A transfer stays pending until both sides are done. Marking a pending transaction as posted will be the one exception to the rule in `CLAUDE.md` that a change means void and replace.
- **The replacement points to the transaction it replaces**, in `replaces_id`. The link is written at insert, so linking never updates the old row. A transaction has at most one replacement.
- **One Opening Balances account**, of its own type, balances the starting balance of every money account. It is neither income nor an expense, so it never counts as spending.
- **An entry's amount is limited to 10¹² cents**, or 10 billion dollars, either way. It can't be zero.

## Alternatives considered

- **Checking only in the service:** No triggers to maintain. A bug or a hand-written query could then save an unbalanced transaction.
- **Checking after each insert:** The first entry of every transaction would fail.
- **Status on each entry:** Closer to how a bank shows the two sides of a transfer. Entries are insert-only, so posting one would mean replacing the transaction.

## Consequences

- An unbalanced transaction fails when the session commits, not when the entry is added.
- Every insert into `transactions` has to give the right `entry_count`.
- The check ignores currency, because only USD can be stored ([0009](0009-one-currency.md)). A second currency would have to change it.
