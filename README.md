# Runway

Personal finance app that projects account balances, compares what-if plans, and turns receipts into categorized spending.

**Status:** early. The repo, checks, and CI are in place; features come next. Progress is tracked in [PLAN.md](PLAN.md).

## Getting started (macOS)

Install the Xcode command line tools and [mise](https://mise.jdx.dev/), plus Docker Desktop or OrbStack:

```bash
xcode-select --install
```

```bash
brew install mise gh
```

Don't install Node, pnpm, uv, or gitleaks with Homebrew: `make dev` runs `mise install`, which gets the exact versions in [`mise.toml`](mise.toml). uv installs the Python version in [`.python-version`](.python-version). Then, from a fresh clone:

```bash
make dev
```

This installs the tools and packages, creates `.env` from `.env.example` if it's missing, installs the gitleaks pre-commit hook, starts PostgreSQL on port 5433, migrates it, and runs the backend (http://localhost:8000) and frontend (http://localhost:5173). Ctrl-C stops both. Running it again is safe.

## Make targets

| Target | Does |
|---|---|
| `make dev` | Set up everything and run backend and frontend |
| `make check` | Ruff, basedpyright, import-linter, pytest, API types drift check, ESLint, `tsc`, Vitest. No Docker needed |
| `make test-db` | Database tests against the local PostgreSQL |
| `make e2e` | Playwright against a running backend and frontend |
| `make api-types` | Regenerate `frontend/openapi.json` and the TypeScript client types after an API change |
| `make audit` | pip-audit and `pnpm audit` |
| `make db-reset` | Delete the local database and migrate from scratch (asks first) |

## GitHub settings

Done once by the repository owner, under **Settings**:

- **Advanced Security:** turn on secret scanning, push protection, and Dependabot alerts.
- **Branches:** protect `main`: require a pull request, and require these status checks: `backend`, `frontend`, `api-types`, `db`, `e2e`, `secrets`, `deps`.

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
