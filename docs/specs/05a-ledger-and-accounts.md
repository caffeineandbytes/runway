# Spec 05a: Ledger and accounts

PLAN.md chunk 5a · Size M · Closest review: yes. The ledger shape is expensive to change once real data exists.

This is the overview. Each part below has its own spec, and building a part needs only that part's file. All five files are deleted before the chunk merges into `main`, so code, comments, and docs never cite them. Each part's "Docs to update" says what moves to `architecture.md`, `CLAUDE.md`, and an ADR.

## Summary

Four tables, two routes, an accounts screen, an add-account form, and navigation. A write's idempotency key, its change, and its audit events commit together.

## Scope

**Not in this chunk, though you might expect it:**

- Adding, changing, or voiding transactions, including a wrong opening balance (5b).
- An endpoint or screen that lists categories (5b).
- Recording loan payments and interest (5b).
- Loan rates, payment schedules, principal and interest calculation, and payoff dates (12b).
- Renaming or archiving an account. Renaming is in 5b and archiving in 15 (settled question 4).
- A total across accounts. The plan doesn't ask for one.

## Parts

| Part                                      | Builds                                                                | Acceptance tests                             |
| ----------------------------------------- | --------------------------------------------------------------------- | -------------------------------------------- |
| [1. Database](05a-1-database.md)          | Migration, models, grants, the balance check, seed rows               | 2, 3, 16a, and the grants in `test_roles.py` |
| [2. Core and services](05a-2-services.md) | Ledger rules, accounts and balances, idempotency, audit events        | 1, 4, 5, 7, 11, 13                           |
| [3. API](05a-3-api.md)                    | `listAccounts`, `createAccount`, the generated TypeScript client      | 6, 8, 9, 10, 12, 14, 15, 16b                 |
| [4. UI](05a-4-ui.md)                      | Navigation, accounts screen, add-account form, serving the UI's pages | 17 to 24                                     |

Test numbers are unique across the parts, so each file's list has gaps.

## How they merge

1. Each part is one PR, built from its own file, with its own tests and docs.
2. It passes `make check`, `make test-db`, and `make e2e`, then merges into the branch `chunk-5a-ledger-and-accounts` before the next part starts.
3. When all four are in, tick 5a in `PLAN.md` and delete these specs. The notes for later chunks (5b, 10, 12b, 13, and 15) are already in `PLAN.md`.
4. The branch then merges into `main`.

## Settled questions

All settled on 2026-12-24: August agreed to each recommendation.

1. **The migration seeds categories without audit events.** The migration is itself the record, and a later change logs the full `before`. A `make seed` command would be fully audited, but it is a setup step that can be forgotten. Part 1.
2. **The balance includes pending transactions**, because that money is already spoken for. Part 2.
3. **React Router is added**, with plain addresses such as `/accounts`, because 5b needs a page for each account. The alternative was a small router of our own. Part 4.
4. **Renaming accounts goes in 5b, and archiving in 15 beside categories.** Otherwise a typo in an account's name can't be fixed in the app once real data is in.
