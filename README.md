# Runway

Personal finance app that projects account balances, compares what-if plans, and turns receipts into categorized spending.

**Status:** early. The repo, checks, and CI are in place; features come next. Progress is tracked in [PLAN.md](PLAN.md).

## Getting started

You need Docker (Docker Desktop or OrbStack on macOS) and these tools, installed however you like:

| Tool | Version | Pinned in |
|---|---|---|
| Node | 24 (from [nodejs.org](https://nodejs.org/), or a version manager such as [fnm](https://github.com/Schniz/fnm) that reads `.node-version`) | [`.node-version`](.node-version) |
| pnpm | through Corepack, which comes with Node 24 | `packageManager` in [`frontend/package.json`](frontend/package.json) |
| uv | 0.11.32 or newer | `required-version` in [`backend/pyproject.toml`](backend/pyproject.toml) |
| Python | 3.14, installed by uv | [`.python-version`](.python-version) |
| gitleaks | 8.19 or newer, for `make check` | `rev` in [`.pre-commit-config.yaml`](.pre-commit-config.yaml) |
| gh | optional | |

With Homebrew on macOS, after installing Node 24, for example:

```bash
xcode-select --install
```

```bash
brew install uv gitleaks gh
```

```bash
corepack enable pnpm
```

Then, from a fresh clone:

```bash
make dev
```

This installs the packages, creates `.env` from `.env.example` if it's missing, installs the gitleaks pre-commit hook (pre-commit builds the pinned gitleaks itself), starts PostgreSQL on port 5433, creates the database roles, migrates it, and runs the backend (http://localhost:8000) and frontend (http://localhost:5173). Ctrl-C stops both. Running it again is safe.

Then set the password you sign in with, in another terminal:

```bash
make set-password
```

Open http://localhost:5173 in Chrome or Firefox. Use `localhost`, not `127.0.0.1`, or signing in is refused. Safari may drop the sign-in cookie on `http://localhost`.

If you forget the password, run `make set-password` again. It replaces the password and signs out every device.

**Database created before the roles existed:** the app now connects as `runway_app` and migrations run as `runway_owner`. If your local database was set up earlier, copy the three database URLs from `.env.example` into `.env` (the app refuses to start with the old `DATABASE_URL`), then run `make db-reset` once. The old database has no real data, so nothing is lost.

## Make targets

| Target | Does |
|---|---|
| `make dev` | Set up everything and run backend and frontend |
| `make check` | Ruff, basedpyright, import-linter, pytest, API types drift check, ESLint, `tsc`, Vitest. No Docker needed |
| `make test-db` | Database tests against `runway_test`, a separate database on the local PostgreSQL |
| `make e2e` | Playwright against the built UI and `runway_test`. Starts its own server on port 8001, so it needs the database container but not `make dev`. The first time, run `pnpm exec playwright install chromium` in `frontend/` |
| `make api-types` | Regenerate `frontend/openapi.json` and the TypeScript client types after an API change |
| `make audit` | pip-audit and `pnpm audit` |
| `make db-roles` | Create the `runway_owner` and `runway_app` roles and the database, and grant access. Safe to rerun |
| `make set-password` | Set the password you sign in with, or replace it and sign out every device |
| `make verify-audit` | Check the audit log for altered, missing, or added events. Fails if it finds any or can't check. To tell which, run `uv run verify-audit` in `backend/`: it exits 1 for problems, 2 if it can't check |
| `make db-reset` | Delete the local database and migrate from scratch (asks first) |

## GitHub settings

Done once by the repository owner, under **Settings**:

- **Advanced Security:** turn on secret scanning, push protection, and Dependabot alerts.
- **Branches:** protect `main`: require a pull request, and require these status checks: `backend`, `frontend`, `api-types`, `db`, `e2e`, `secrets`, `deps`. The weekly `Secrets audit` workflow, which scans every branch, is not a required check.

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
- [Sign-in](docs/sign-in.md): the sign-in flow, sessions, and accepted gaps
- [Audit log](docs/audit-log.md): what is recorded, and how it is checked
- [Decisions](docs/adr/): why it is built this way
- [Build plan](PLAN.md): what comes next
- [CLAUDE.md](CLAUDE.md): rules for working on this repo with Claude Code
