# Spec 01: Repo and guardrails

Chunk 1 of [PLAN.md](../../PLAN.md). Size S.

## Goal

One repo with `backend/` and `frontend/`, the checks from [the stack](../architecture.md#stack) behind `make check`, an import rule enforcing the `core` boundary, a generated API client, local PostgreSQL in Docker, CI with tests plus dependency and secret scanning, and the Claude Code settings.

**Done when:** a fresh clone runs with `make dev`, and CI fails on each of:

1. a planted fake secret,
2. a database import inside `finance.core`,
3. an API change without regenerated types.

The repo is public. A secret must be caught before it reaches a commit, not only after a push.

## Decisions

| Topic | Choice |
|---|---|
| Tool versions | Each tool's own standard file: `.node-version`, `packageManager` in `frontend/package.json`, `required-version` in `backend/pyproject.toml`, `.python-version`, and the gitleaks hook's `rev`. No version manager is required; local and CI both read these files |
| Python | 3.14, pinned in `.python-version`, installed by uv. `uv.lock` committed |
| Node | 24 LTS, pinned in `.node-version`. pnpm through Corepack, `pnpm-lock.yaml` committed |
| Database | PostgreSQL 18 image in `compose.yaml`, host port 5433 (avoids a local Postgres on 5432) |
| DB access | Synchronous: plain `def` routes, SQLAlchemy 2.0 sync sessions, psycopg 3 |
| Migrations | Alembic, initialized with an empty baseline. First tables come in chunk 3 |
| API client | openapi-typescript generates types; openapi-fetch makes the typed calls |
| Secret scanning | gitleaks as a pre-commit hook and in CI; GitHub push protection on |
| Dependency scanning | pip-audit and `pnpm audit` in CI; Dependabot alerts and version updates |
| Local hooks | pre-commit framework, gitleaks only, using gitleaks's own hook so pre-commit builds the pinned version |
| `make check` | Needs no Docker. Database tests run in `make test-db` and in CI |

## Prerequisites

Docker (Docker Desktop or OrbStack on macOS), Node 24 with Corepack, uv, and gitleaks, installed however the developer likes. The README gives a Homebrew example and links each pinned version. Pyright, Ruff, import-linter, pre-commit, and pip-audit are backend dev dependencies, not global installs.

## Scope

### Layout

```
backend/
  pyproject.toml, uv.lock, alembic.ini
  src/finance/{core,db,services,api,worker}/   empty packages except as listed below
  src/finance/db/migrations/                    Alembic env and empty baseline
  scripts/export_openapi.py
  tests/
frontend/
  package.json, pnpm-lock.yaml, vite.config.ts
  openapi.json                                  exported schema, committed
  src/api/schema.d.ts                           generated, committed
  src/api/client.ts
  e2e/
.github/workflows/{ci,secrets-audit}.yml, .github/dependabot.yml, .github/actions/{setup,gitleaks}/
.claude/settings.json
.pre-commit-config.yaml, .gitleaks.toml
compose.yaml, .env.example, .gitignore, Makefile, .node-version, .python-version
```

`.gitignore` covers `.env`, `.env.*` (except `.env.example`), `private/`, `.venv/`, `node_modules/`, build output, and test reports.

### Backend

- FastAPI app built by a factory function, so tests can build their own app.
- `GET /api/health` returns `{"status": "ok"}`. It is the only route. Chunk 4 adds it to the signed-out allowlist.
- Settings via pydantic-settings, reading `DATABASE_URL` from the environment or `.env`. Missing or invalid settings fail at startup with the setting's name, never its value.
- An engine and session factory in `finance.db`. No tables.
- `scripts/export_openapi.py` writes `frontend/openapi.json` with sorted keys, two-space indent, and a trailing newline, so the output is identical across runs and machines.

### Backend checks

- **Pyright** in strict mode over `src` and `tests`, with `reportAny` on for `finance.core` and `finance.services`.
- **Ruff** lint (a broad rule set including bugbear, isort, and `flake8-tidy-imports`) and format.
- **import-linter** contracts:
  - `finance.core` imports none of `finance.db`, `finance.services`, `finance.api`, `finance.worker`, `sqlalchemy`, `alembic`, `psycopg`, `fastapi`, `starlette`, `pydantic_settings`, `procrastinate`, `httpx`, `anthropic`, `os`, `pathlib`, `socket`, `subprocess`, `logging`, `time`.
  - Layers: `api` and `worker` above `services`, above `db`, above `core`.
- **Ruff banned-API rule** scoped to `finance/core`: `datetime.datetime.now`, `datetime.datetime.utcnow`, `datetime.date.today`, and `time.time`. Import rules can't see a clock call on an allowed module.
- **pytest** with a `db` marker. Plain `pytest` skips `db` tests. Hypothesis installed for chunk 2.

### Frontend

- Vite, React, and TypeScript in strict mode. One page that calls `/api/health` through the generated client and shows the status.
- The Vite dev server proxies `/api` to the backend on port 8000.
- `src/api/schema.d.ts` is generated from `openapi.json` by openapi-typescript. `src/api/client.ts` creates the openapi-fetch client. No hand-written request types.
- ESLint with typescript-eslint strict and type-checked rules, `tsc --noEmit`, Vitest, and one Playwright smoke test.
- pnpm settings: `minimumReleaseAge` of 3 days, dependency install scripts blocked except on an explicit allowlist, `--frozen-lockfile` in CI.

### Makefile

| Target | Does |
|---|---|
| `dev` | Check that Docker, Node, pnpm, and uv are available and Docker is running, `uv sync`, `pnpm install`, copy `.env.example` to `.env` if missing, install the pre-commit hook, `docker compose up -d --wait`, `alembic upgrade head`, then run uvicorn with reload and Vite together. Ctrl-C stops both |
| `check` | Ruff check, Ruff format check, Pyright, import-linter, pytest (not `db`), API types drift check, ESLint, `tsc`, Vitest |
| `test-db` | pytest `-m db` against the compose database |
| `e2e` | Playwright against a running backend and frontend |
| `api-types` | Export `openapi.json`, then regenerate `schema.d.ts` |
| `audit` | pip-audit and `pnpm audit --audit-level=high` |
| `db-reset` | Drop the compose volume and migrate from scratch, after a confirmation prompt |

Each target exits non-zero on the first failure. Targets run tools from `PATH`. The drift check runs `api-types` into a temporary directory and compares the result with the committed files, so `make check` never changes tracked files.

### CI

`.github/workflows/ci.yml`, on pushes and pull requests. Top-level `permissions: contents: read`. Third-party actions pinned by commit SHA. A local composite action sets up Node from `.node-version` (`actions/setup-node`), pnpm through Corepack, and uv from `required-version` (`astral-sh/setup-uv`), so CI reads the same version files as local machines. Another builds gitleaks at the hook's `rev` with `go install`, which checks the source against the Go checksum database. uv and pnpm caches keyed on the lockfiles.

| Job | Fails when |
|---|---|
| backend | `uv sync --locked` fails, or Ruff, Pyright, import-linter, or pytest fails |
| frontend | `pnpm install --frozen-lockfile`, ESLint, `tsc`, or Vitest fails |
| api-types | Regenerated `openapi.json` or `schema.d.ts` differs from the committed files |
| db | Postgres 18 service: `alembic upgrade head`, `downgrade base`, `upgrade head`, then `pytest -m db` |
| e2e | The Playwright smoke test fails against the built frontend and a running backend |
| secrets | gitleaks over every commit reachable from the commit under test (`fetch-depth: 0`, no `--all`) finds a leak. Other branches don't affect a PR's result |
| deps | pip-audit or `pnpm audit --audit-level=high` reports a vulnerability |

`.github/workflows/secrets-audit.yml` runs weekly and on demand: gitleaks over every branch and tag (its default `--all`), so a leak on an unmerged branch is still found. It is not a required check.

`.github/dependabot.yml` covers `pip` (uv), `npm` (pnpm), and `github-actions`, weekly.

### Manual GitHub settings

Documented in the README, done once by the owner:

- Secret scanning and push protection on.
- Dependabot alerts on.
- Branch protection on `main`: pull request required, all CI jobs above required.

### Claude Code settings

`.claude/settings.json`, added after `make check` works: the block from PLAN.md chunk 1, plus the sandbox turned on with `docker` excluded so Compose still works. Check the sandbox key names against the [Claude Code settings docs](https://code.claude.com/docs/en/settings) when writing it.

### README

Replace "nothing to run" with the prerequisites, `make dev`, the other make targets, and the manual GitHub settings.

## Out of scope

- Tables, database roles, audit log (chunk 3)
- Money type (chunk 2)
- Sign-in, CSRF, CSP, idempotency keys (chunk 4)
- Deployment and backups (chunk 6)
- Procrastinate setup. Only the empty `worker` package exists.

## Edge cases

- **Docker not running, or port 5433 taken:** `make dev` stops with a one-line message saying which, not a traceback.
- **`.env` already exists:** never overwritten.
- **Re-running `make dev`:** safe. Installs, compose, and migrations are all idempotent.
- **Unstable schema export:** key order or whitespace differences would make the drift check fail at random. The export is byte-identical on repeat runs.
- **Import forms:** `import sqlalchemy as sa`, `from sqlalchemy.orm import Session`, `from ..db import engine`, and an import inside a function in `core` are all caught.
- **Indirect imports:** `core` importing another `finance` module that imports the database is caught (import-linter follows `finance.*` imports transitively).
- **Test secrets:** the fake secret for the gitleaks test is built at runtime, never stored in a file. `.gitleaks.toml` does not allowlist `backend/` or `frontend/`.
- **Push protection first:** a planted secret may be blocked at push before CI runs. That also counts as caught.
- **One source per version:** each version appears in one file, listed under Decisions. `engines` in `package.json` allows Node 24 only, and `requires-python` allows 3.14 only, as guards. uv's `required-version` is a minimum, so CI uses the newest uv that satisfies it.
- **Stale lockfile:** a dependency added to `pyproject.toml` or `package.json` without updating the lockfile fails CI.
- **No real data:** no fixtures, sample files, or screenshots with real financial data.
- **Settings errors:** an invalid `DATABASE_URL` produces an error naming the setting without printing its value.

## Acceptance tests

Write these first and confirm they fail.

**Automated**

1. **Fresh clone:** CI runs the e2e job from a clean checkout. The Playwright test opens the UI and sees health "ok".
2. **Clean tree:** `make check` passes with Docker stopped.
3. **Core boundary:** a pytest copies `backend/` to a temp directory, adds a module to `core` for each import form in the edge cases, and expects import-linter to fail each time. Another module calling `date.today()` makes Ruff fail.
4. **Secret detection:** a pytest builds a fake key in a temp directory at runtime, runs gitleaks on it, and expects a finding. A second test parses `.gitleaks.toml` and fails if it allowlists `backend/` or `frontend/`.
5. **API drift:** a pytest adds a route to a test app, exports its schema, regenerates types into a temp directory, and expects them to differ from the committed files. Exporting the real app twice gives identical bytes.
6. **Database:** the `db` job migrates up, down, and up on Postgres 18, and a `db` test opens a session and runs `SELECT 1`.
7. **Settings:** a pytest parses `.claude/settings.json` and checks the ask rule, the three deny rules, the Stop hook, and the sandbox setting.
8. **Settings errors:** a pytest starts the settings with a bad `DATABASE_URL` and checks that the error names the variable and doesn't contain its value.

**Manual, once**

Open three throwaway pull requests: one with a planted fake secret, one with `import sqlalchemy` in `core`, and one with a new route without `make api-types`. Each must go red in the expected job (or, for the secret, be blocked by push protection). Put the run links in the pull request that merges this chunk, then close the three.
