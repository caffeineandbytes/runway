# Build plan

The app is built in 27 chunks. Each one is a branch, a few Claude Code sessions at most, and a merge. Every phase ends with something that works.

Related: [architecture](docs/architecture.md) · [decisions](docs/adr/) · [rules for Claude Code](CLAUDE.md)

## Workflow

1. **Specify**, in plan mode:
   > Read PLAN.md chunk N. Interview me about anything ambiguous, then write docs/specs/NN-name.md with scope, data changes, edge cases, and acceptance tests. Don't write code yet.
2. **Build**, in a fresh session:
   > Implement docs/specs/NN-name.md. Write the acceptance tests first and confirm they fail. Show me the output of `make check` when done.
3. **Review**:
   > Use a subagent to review this diff against docs/specs/NN-name.md and the rules in CLAUDE.md. Report gaps in correctness, security, or audit coverage. Skip style.
4. **Merge**, tick the chunk here, then `/clear`.

Once a chunk ships, delete its spec. Git keeps the history, and anything worth keeping belongs in `docs/architecture.md` or a decision record.

**Changing the plan:** edit this file in the same branch as the work that prompted it. If the change affects the architecture, update `docs/architecture.md` and add a record in `docs/adr/`. Finished chunks stay as they are; new work gets a new chunk.

**Exception:** a change that comes from trying an idea in the [prototype](https://claude.ai/artifact/AwXaKMKQK19KZcvW5YYRGF) gets its own branch and PR, since no chunk's work prompted it. Try it there first, change the plan, then bring the prototype back in line if the plan ended up different. The prototype is a demo with made-up data. It isn't a spec, and none of its code goes into the app.

- Cheap to change at any time: screens, charts, receipt provider, import formats, doing receipts (phase 5) before projections (phases 3 and 4).
- Expensive once real data exists: money representation, ledger shape, audit log. Settle these in chunks 2, 3, and 5a.

**Closest review:** the diffs for chunks 2, 3, 5a, 5b, 5c, 9, 10, 12b, 12c, 13, and 18 get a line-by-line human read. Mistakes there produce wrong numbers without any error.

## Chunks

Size: **S** about one session, **M** two or three, **L** split it if the spec runs past two pages.

### Phase 1: Foundations

**[X] 1. Repo and guardrails (S)**

- Build: one repo with `backend/` and `frontend/`, the checks listed in [the stack](docs/architecture.md#stack) behind `make check`, an import-linter rule enforcing the `core` boundary, a generated API client, local PostgreSQL in Docker, CI with tests plus dependency and secret scanning, and the Claude Code settings below.
- Done when: a fresh clone runs with one command, and CI fails on a planted fake secret, a database import inside `core`, and an API change without regenerated types.

`.claude/settings.json`, added once `make check` exists:

```json
{
  "permissions": {
    "ask": ["Bash(git push *)"],
    "deny": ["Read(.env)", "Read(.env.local)", "Read(./private/**)"]
  },
  "hooks": {
    "Stop": [
      {
        "hooks": [{ "type": "command", "command": "make check 1>&2 || exit 2" }]
      }
    ]
  }
}
```

Deny rules don't stop [a script that opens the file itself](https://code.claude.com/docs/en/permissions#read-and-edit), so the [sandbox](https://code.claude.com/docs/en/sandboxing.md) should be on too. Real statements and receipts stay outside the repo folder.

**[X] 2. Money and dates (S)**

- Build: an immutable `Money` type (add, subtract, negate, compare, allocate) and date helpers on `datetime.date`.
- Done when: Hypothesis property tests show `allocate` always sums exactly to the input, including negatives and zero weights; mixing currencies raises an error.

**[X] 3. Audit log and database roles (M)**

- Build: `audit_events` with time, actor (user, import, model, system), action, record, before, after, reason, correlation ID, and a hash chained to the previous event. Two roles: the migration role owns the schema; the app role can only insert and read audit events, ledger entries, and bank lines, and can't delete financial rows. A `verify-audit` command.
- Done when: the app role's attempts to update or delete an audit event fail; a forced error rolls back the change and its event together; altering a row as the owner makes `verify-audit` name that row.
- Limit: someone with owner access could rebuild the whole chain, so chunk 6 stores the latest hash outside the database.

**[X] 4. Sign-in (M)**

- Build: sign-in with one strong password, stored only as an Argon2 hash; `make set-password` on the server to set it, or to replace it and sign out every device; secure session cookies backed by PostgreSQL; CSRF protection; a strict content security policy; a sign-in page and an empty home page with a sign-out button, both usable on a phone.
- Done when: every route rejects signed-out requests unless it is on a short public list, checked by a test that lists all routes automatically; resetting the password ends every session; and the page the browser loads carries the policy.

### Phase 2: Accounts

**[ ] 5a. Ledger and accounts (M)**

- Build: the ledger tables, shaped for everything in 5b (a date on each entry, since a transfer can leave on Friday and arrive on Monday; pending vs posted; the link from a voided transaction to its replacement); checking, savings, credit card, cash, loan, and category accounts; a starter category list; opening balances; idempotency keys on every write except sign-in and sign-out; an accounts screen with balances; navigation that works on phone and desktop screens.
- Done when: the service and the database both reject entries that don't sum to zero; all ledger entries together always sum to zero; an account added with an opening balance shows that balance; sending the same write twice saves it once.
- Built in four PRs, each with its own spec, tests, and docs: database, core and services, API, UI. Each merges into the chunk's branch before the next starts. The branch merges into `main` once all four are in.

**[ ] 5b. Transactions (M)**

- Build: add, change, and void transactions; transfers, card payments, and loan payments; marking a pending transaction as posted; a transaction list for each account; a history panel on each transaction.
- Loans: a payment is a transfer to the loan. Interest, and any escrow included in the payment, are separate transactions that raise the amount owed and count as spending. Escrow goes under Housing.
- Database: grant `UPDATE` on `transactions`, with a trigger that allows only `status` from `pending` to `posted` and `voided_at` from null to a time. Column-level grants aren't an option, because `test_no_column_level_grants` forbids them.
- Two tabs: every void, change, or posting first runs an `UPDATE` that matches only if the transaction isn't voided and still has the status the tab saw. Zero rows is a conflict, and nothing else is written. The unique `replaces_id` alone doesn't catch a stale tab. Test that a transaction can have only one replacement; no 5a test does.
- Shared code: one helper builds the idempotency request from the body and path parameters, and one function adds a transaction together with its audit event, so no caller can forget either.
- Settle in the spec: what happens to an idempotency key when a 401 interrupts a save. The save may have worked, but the sign-in screen replaces the form, so the user starts again with a new key and could save the transaction twice.
- Done when: transfers, card payments, and loan payments never count as spending, but loan interest and escrow do; after a payment, its interest, and its escrow, the amount owed falls by the principal only; changing a transaction voids it and adds a linked replacement in one step, and the history shows both; two tabs changing one transaction produce a conflict instead of a lost update; the 5a ledger checks still pass after every kind of change.

**[ ] 5c. Fixing accounts (S)**

- Depends on chunk 5b, which it uses to void and replace opening balances.
- Build: rename an account; change its opening balance; remove an account added by mistake.
- Removing an account: allowed only when nothing but its opening balance is left unvoided. It voids the opening balance and marks the account removed in one database transaction. The row and its history stay, and the account disappears from every list. Otherwise it is refused, and the message says what to void or move first. Closing a real account that is no longer used is archiving, in chunk 15.
- A removed account frees its name: the unique index on money account names leaves removed accounts out. Removing an account and adding it again is also how to fix a wrong type.
- Opening balance: changing it voids it and adds a linked replacement, like any other transaction. Changing it to zero only voids it, and an account opened at zero can be given one. Settle in the spec what happens when a new date passes existing transactions, since those are already in the opening balance.
- Database: grant `UPDATE` on `accounts`, with a trigger that allows only a new `name`, and `removed_at` from null to a time. Removing locks the account's row, and saving a transaction checks it, so a transaction can't land on an account while it is being removed.
- Done when: a renamed account keeps its transactions, and a name already in use is refused; removing an account with only an opening balance hides it, keeps its history, and lets its name be used again; removing one with any other unvoided transaction is refused, including one saved at the same moment from another tab; a corrected opening balance shows in the account's balance and never counts as spending; the 5a ledger checks still pass after each of these.

**[ ] 6. Private deployment and backups (M)**

- Build: deployment with [Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve) or similar for private HTTPS (leave its public Funnel option off), `APP_ORIGIN` and `UI_DIR` set on the server, PostgreSQL's `log_error_verbosity` set to `terse` so its log leaves out row contents, automatic start after a reboot, disk encryption, nightly encrypted off-site backups of the database and files, latest audit hash saved with each backup, a restore script, and an alert when a backup or job fails.
- Done when: the app opens on a phone, laptop, and desktop but not from a device outside the VPN; sign-in works on a real phone, including in Safari; a backup has been restored to a clean machine, balances match, and `verify-audit` passes.
- **Enter real data only after this chunk.**

**[ ] 7. File import (M)**

- Build: CSV and OFX import by upload or watched folder, a saved column mapping per bank, preview before commit, duplicate detection, undo for a whole batch. Raw rows go into `bank_lines`. New purchases start in an Uncategorized account. When both sides of a transfer arrive from different banks, suggest joining them.
- Done when: importing the same file twice adds nothing; overlapping date ranges add only new rows; two genuine same-day, same-amount purchases both survive; a transfer imported from both accounts ends up as one transaction.

**[ ] 8. Balance checks (S)**

- Build: enter or import the bank's balance, compare with the calculated one, show the gap. Closing a gap takes an explicit adjustment with a reason. Once a month matches, close it so later changes can't alter it without reopening.
- Done when: a deliberately missing transaction is flagged with the exact difference and the date range it falls in.

### Phase 3: Projections

**[ ] 9. Recurrence rules (M)**

- Build, in `core`: weekly, every N weeks, twice monthly, monthly, yearly; end dates; weekend shifting; skip, move, or change one occurrence; amount changes from a given date.
- Watch for: the calendar standard [drops invalid dates](https://rfc-editor.org/errata/eid4271), so a rule for the 31st skips short months. Use "last valid day" instead, calculated from the original date so Jan 31 → Feb 28 → Mar 31 doesn't drift.
- Done when: tests cover leap years, month ends, year boundaries, and weekend shifts that cross a month; expanding two adjacent ranges equals expanding the combined range.

**[ ] 10. Projection engine (M)**

- Build, in `core`: `project(accounts, schedule, as_of, end_date)` returning daily balances per account and, for each movement, the item that caused it. Each scheduled item moves money from one account to another, like the ledger. Include transfers and card payments. Report the lowest balance, its date, and the first day below a chosen threshold.
- Watch for: loan interest (chunk 12b), savings and card interest, and card payments that follow the statement (chunk 12c) all depend on balances the projection itself produces, so don't assume every amount is known before it runs.
- Done when: ending balance always equals opening balance plus all movements; a transfer changes the total only while it is in transit; results don't depend on input order; a hand-checked three-month example matches to the cent.

**[ ] 11. Projection screen (M)**

- Build: manage recurring and one-time items, refuse to remove an account that the schedule uses, pick an end date, see a balance chart and a day list. Clicking a day shows what moved the balance.
- Done when: going from an empty schedule to a projection takes under five minutes in a phone browser, and `make demo` loads an invented household so the app can be shown without real data.
- **First useful release: live with it for a week before continuing.**

**[ ] 12. Match actual transactions to the schedule (M)**

- Build: suggest matches by account, amount tolerance, and date window, for the user to confirm. Unmatched past items show as overdue and stay in the projection as due today until matched or skipped. Detect likely recurring items from history and offer to add them.
- Done when: a paycheck arriving two days early is counted once, never twice or zero times.

**[ ] 12b. Loans (M)**

- Build: loan terms (rate, rate changes from a given date, payment amount and schedule, minimum payment, any escrow included in the payment); interest calculated in `core`; the principal and interest in each payment; payoff date and total interest left; projections that include interest and stop payments once a loan is paid off.
- Watch for: lenders calculate interest differently (monthly or daily) and round differently. Settle which methods to support in the spec.
- Done when: a hand-checked payoff schedule, for a payment that includes escrow, matches to the cent, including the smaller last payment; a rate change leaves everything before its date unchanged; an extra payment lowers the total interest and never moves the payoff date later, and a large enough one moves it earlier; a loan whose payment never pays it off says so instead of giving a date; a projection past the payoff date shows no further payments, and its loan balance matches the payoff schedule.

**[ ] 12c. Interest and minimum payments (M)**

- Depends on chunk 12b.
- Build: an interest rate, with changes from a given date, for checking, savings, and credit cards (cash has none, and 0% is allowed); interest earned on savings and checking; card statement and due dates; card interest; a minimum payment rule for each card (a percentage of the balance, a percentage plus interest, or a fixed amount, with a floor); scheduled card payments that pay the statement balance, the minimum, or a fixed amount; a warning when a scheduled card or loan payment is below the minimum.
- Watch for: a card usually charges no interest on purchases when the last statement was paid in full, so a rate alone isn't enough. Issuers and banks differ on daily balances, compounding, and rounding. Settle which methods to support in the spec. Projected interest is an estimate; the bank's actual figure is what gets recorded.
- Done when: a hand-checked example matches to the cent for savings interest, a card paid in full (no interest), and a card paid at the minimum; each minimum rule is tested at its floor and when the balance is below the floor; an account at 0% projects exactly as it did before this chunk; actual interest that arrives from the bank is counted once, never on top of the projected amount.

### Phase 4: Plans

**[ ] 13. Plans (M)**

- Build: named plans holding ordered changes (add, remove, or modify an item, or add a one-time amount, including extra loan payments), applied to the baseline by a pure function.
- Done when: an empty plan equals the baseline exactly; baseline edits flow into plans; a plan change pointing at a removed item shows a conflict instead of vanishing.

**[ ] 14. Compare and save (M)**

- Build: overlay up to four plans; table of ending balance, lowest balance and date, cash minus debt, interest paid, and difference from baseline; an explanation of which changes cause the difference. Save a run with its full inputs, input hash, and engine version. Compare an old run with what actually happened.
- Watch for: comparing plans on a checking balance alone makes paying only a card's minimum look best, because the growing debt is hidden. Rank plans on cash minus debt.
- Done when: re-running a saved projection under its engine version reproduces it exactly, the listed causes add up to the difference, and paying only the minimum on a card that charges more than savings earn never ranks above paying it in full.

### Phase 5: Receipts

**[ ] 15. Categories and splits (S)**

- Build: manage the category list (two levels, archive instead of delete), archive accounts, split a transaction across categories, recategorize in bulk, spending by category.
- Done when: archived categories keep their history, and category totals match the totals of all money accounts, loans included and opening balances left out, for any date range.

**[ ] 16. Capture and storage (M)**

- Build: phone camera and file upload, several photos per receipt, files stored outside the web root under random names. Check the real file type, cap the size, and re-encode images to strip location data.
- Done when: a renamed executable, an oversized image, and a duplicate photo are all handled, and files can't be fetched without signing in.

**[ ] 17. Extraction (L)**

- Build: a `ReceiptExtractor` interface with a Claude implementation and a fake for tests, run as a background job. Save the raw response, model, and prompt version for each run. Give the model no tools, since a receipt could contain text aimed at it.
- Watch for: [structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs.md) guarantee the JSON's shape, not correct values. They don't enforce numeric limits, and a refusal or token cutoff can still break the schema. Have the model return amounts as printed text and parse them in code.
- Check with arithmetic, not the model's confidence: lines + tax + tip − discounts = total. Anything else goes to review.
- Done when: a private set of about 30 real receipts, stored outside the repo (groceries, restaurant with tip, return, long, faded) gives a measured accuracy score that can be rerun whenever the model or prompt changes.

**[ ] 18. Review and match (L)**

- Build: image beside editable lines, running total check, suggested bank transaction, category per line. Tax, tip, and discounts are spread across lines with `allocate`. Approval replaces the transaction's category entries.
- Done when: category entries equal the bank amount to the cent, approving twice changes nothing, and history shows what the model read versus what the user corrected.

**[ ] 19. Category rules and auto-approval (M)**

- Build: rules from the user's corrections (merchant + item → category), applied before asking the model. Auto-approve only when the arithmetic checks out, the transaction match is unambiguous, and every line hits a rule. One inbox for everything that needs attention.
- Done when: each category shows whether a rule, the model, or the user set it, and any automatic approval can be undone.

### Phase 6: Automation and hardening

**[ ] 20. Bank sync (M, optional)**

- Do this only if file import becomes a chore. Nothing else depends on it.
- Build: a `BankProvider` interface feeding the chunk 7 import path. Encrypt access tokens with a key kept outside the database. Handle pending transactions that change when they post.
- Options: [Plaid's Trial plan](https://support.plaid.com/hc/en-us/articles/39994173227159-What-is-the-Plaid-Trial-plan) is free for up to 10 connections in the US and Canada, but [removing one doesn't free its slot](https://support.plaid.com/hc/en-us/articles/39917307426967). [SimpleFIN Bridge](https://beta-bridge.simplefin.org/) is read-only and lists $1.50 a month or $15 a year plus tax.
- Done when: replaying a sync changes nothing, a pending charge that posts with a different amount updates one record, and an expired connection is clearly visible.

**[ ] 21. Audit viewer and export (S)**

- Build: search by date, record, and actor; trace any balance back to its transactions and their source file or receipt; full export to CSV and JSON, usable to rebuild the ledger without this app. Escape values that a spreadsheet would run as formulas.
- Done when: any displayed number can be explained without opening the database.

**[ ] 22. Security and performance pass (M)**

- Build: a pass through [OWASP ASVS](https://github.com/OWASP/ASVS), and a written threat model (lost phone, stolen backup, malicious upload, leaked API key, compromised dependency), a fix or an accepted-risk note for each, key rotation, a retention setting for receipt images (each deletion is itself audited), load test with 10 years of synthetic data.
- Done when: the performance targets in [the standards](docs/architecture.md#standards) pass in CI and a key rotation has been rehearsed.

**[ ] 23. Passkeys (M)**

- Depends on chunk 6. Can be done any time after it.
- Build: passkey sign-in beside the password, using the same sessions; add and remove passkeys; a recovery path for a lost device.
- Watch for: a passkey is tied to the site's address. The final address has to be chosen in chunk 6 before a real passkey is registered.
- Done when: a passkey signs in on a phone, laptop, and desktop at the real address; a removed passkey no longer signs in, and the sessions it started have ended; losing every passkey doesn't lock the user out.

## Out of scope

Sending payments or starting bank transfers (transfers are recorded, not made), investments, multiple users, tax reports, budgets, and editing while offline.

**Known gap:** projections only include scheduled items, so everyday spending like groceries is missing and results look too optimistic. Until that is solved, a recurring estimate such as "Groceries, weekly" fills the gap. After chunk 19, category history can suggest the amount.
