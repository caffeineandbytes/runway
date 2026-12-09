# Runway

Personal finance app that projects account balances, compares what-if plans, and turns receipts into categorized spending.

**Status:** planning. There is no code yet, so there is nothing to run. Progress is tracked in [PLAN.md](PLAN.md).

## Planned features

- **Accounts:** balances built from a double-entry ledger and checked against the bank
- **Projections:** balances on any future date, from recurring and one-time items
- **Plans:** named sets of changes, compared side by side
- **Receipts:** a photo becomes line items, each with a category
- **Audit trail:** every number traces back to its source

## Stack

Python (FastAPI), TypeScript (React), PostgreSQL.

## Documentation

- [Architecture](docs/architecture.md): structure, ledger, and standards
- [Decisions](docs/adr/): why it is built this way
- [Build plan](PLAN.md): what comes next
- [CLAUDE.md](CLAUDE.md): rules for working on this repo with Claude Code
