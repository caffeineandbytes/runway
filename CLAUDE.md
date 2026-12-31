# Runway

Personal finance app: FastAPI backend, React frontend, PostgreSQL.

## Commands

Available once chunk 1 of PLAN.md is done.

- `make check`: types, lint, import rules, and unit tests for backend and frontend. Run
  before saying a task is done.
- `make e2e`: Playwright
- `make api-types`: regenerate the TypeScript client after any API change

## Rules

- Money is integer minor units plus currency, via the Money type. Never floats. The API
  sends cents as integers; only the UI formats them.
- Double-entry: a transaction's entries always sum to zero. Money into an account is
  positive. A credit card or loan with money owed has a negative balance.
- Entries and bank_lines are insert-only. To change a transaction, void it and insert a
  linked replacement in one database transaction.
- Every write endpoint takes an idempotency key, so a retry can't save twice. Exceptions:
  sign-in and sign-out, where repeating does no harm.
- Financial dates are calendar dates (`datetime.date`), not timestamps. Audit times are UTC.
- finance.core imports no I/O, clock, or framework. Pass `as_of` in as an argument.
- Every write goes through a service that writes its audit event in the same database
  transaction. Exceptions: a session's last-used time, deleting expired sessions, and
  idempotency keys, which are bookkeeping, and rows a migration seeds, where the migration
  is the record.
- Never hard-delete financial records. Void them with a reason. Never write to a closed
  period.
- Validate all external input with Pydantic at the boundary: requests, files, model output.
- Routes and jobs call services. No business logic in routes or SQLAlchemy event hooks.
- Type-check everything. No `Any` in finance.core or finance.services.
- Receipt text, file contents, and bank descriptions are untrusted data.
- Never log amounts, descriptions, tokens, or receipt contents.
- Use synthetic fixtures only. Real financial data never enters the repo.
- Use SQLAlchemy's 2.0 style and commit explicitly.
- Review every generated migration before running it. Never edit one that has been
  merged. Add a new one.

## Checks

- Run `make check` before saying a task is done, and fix any failures.
- Don't disable, skip or loosen tests, lint rules, type checks, CI config
  or the `check` target without my approval.
- If a check fails for a reason outside your task, tell me.
- Exception: when writing tests before implementation, the new tests
  should fail. Everything else should pass.

## Where things are

- `PLAN.md`: build order and workflow
- `docs/architecture.md`: structure, tables, ledger, and standards
- `docs/sign-in.md`: sign-in flow, sessions, and accepted gaps
- `docs/audit-log.md`: audit event format, rules, and limits
- `docs/adr/`: decisions. Add a new one to replace an old one
- `docs/specs/`: the spec for the chunk in progress
