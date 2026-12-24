# Tools come from your PATH; README.md says how to install them.
# Each target stops at the first failing command.
SHELL := bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help
MAKEFLAGS += --no-print-directory

UV := uv run --locked
PNPM := pnpm
DB_PORT := 5433
TEST_DATABASE := $(UV) python scripts/with_test_database.py

.PHONY: help dev check backend-check frontend-check api-types api-types-check test-database test-db e2e audit db-roles db-reset set-password verify-audit preflight

help: ## List targets
	@grep -E '^[a-z0-9-]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-12s %s\n", $$1, $$2}'

preflight:
	@for tool in docker node pnpm uv; do \
	  command -v "$$tool" >/dev/null || { echo "$$tool is not installed. See README.md, Getting started." >&2; exit 1; }; \
	done
	@docker info >/dev/null 2>&1 || { echo "Docker is not running. Start Docker Desktop or OrbStack, then run make dev again." >&2; exit 1; }
	@if [ -z "$$(docker compose ps --status running --quiet db 2>/dev/null)" ] \
	    && (exec 3<>/dev/tcp/127.0.0.1/$(DB_PORT)) 2>/dev/null; then \
	  echo "Port $(DB_PORT) is taken by another program. Stop it, then run make dev again." >&2; exit 1; \
	fi

dev: preflight ## Install everything, start the database, migrate, run backend and frontend
	cd backend && uv sync --locked
	cd frontend && $(PNPM) install --frozen-lockfile
	@if [ ! -f .env ]; then cp .env.example .env && echo "Created .env from .env.example"; fi
	cd backend && $(UV) pre-commit install
	docker compose up -d --wait
	$(MAKE) db-roles
	cd backend && $(UV) alembic upgrade head
	@echo "Backend on http://localhost:8000, frontend on http://localhost:5173. Ctrl-C stops both."
	@trap 'kill 0' INT TERM; \
	  (cd backend && $(UV) uvicorn finance.api.app:create_app --factory --reload --port 8000) & \
	  (cd frontend && $(PNPM) dev) & \
	  wait

check: backend-check api-types-check frontend-check ## Lint, types, import rules, unit tests (no Docker)

backend-check:
	cd backend && $(UV) ruff check .
	cd backend && $(UV) ruff format --check .
	cd backend && $(UV) basedpyright
	cd backend && $(UV) lint-imports
	cd backend && $(UV) pytest

frontend-check:
	cd frontend && $(PNPM) lint
	cd frontend && $(PNPM) typecheck
	cd frontend && $(PNPM) test

api-types: ## Export openapi.json, then regenerate src/api/schema.d.ts
	cd backend && $(UV) python scripts/export_openapi.py --out ../frontend/openapi.json
	cd frontend && $(PNPM) api-types

# Regenerates into a temporary directory, so it never changes tracked files.
api-types-check:
	@tmp="$$(mktemp -d)"; trap 'rm -rf "$$tmp"' EXIT; \
	(cd backend && $(UV) python scripts/export_openapi.py --out "$$tmp/openapi.json"); \
	(cd frontend && $(PNPM) exec openapi-typescript "$$tmp/openapi.json" --output "$$tmp/schema.d.ts" >/dev/null); \
	if ! diff -u frontend/openapi.json "$$tmp/openapi.json" \
	   || ! diff -u frontend/src/api/schema.d.ts "$$tmp/schema.d.ts"; then \
	  echo "API types are out of date. Run make api-types and commit the result." >&2; exit 1; \
	fi; \
	echo "API types are up to date."

# Same server, roles, and passwords as development; the database is runway_test.
test-database:
	cd backend && $(TEST_DATABASE) python scripts/db_roles.py
	cd backend && $(TEST_DATABASE) alembic upgrade head

test-db: test-database ## Database tests against runway_test, set up and migrated first
	cd backend && $(TEST_DATABASE) pytest -m db

# Only ever set in runway_test. The setup script and Playwright both read it.
e2e: export E2E_PASSWORD := fake-e2e-password
e2e: ## Playwright against the built UI and runway_test, on its own server (port 8001)
	cd frontend && $(PNPM) build
	$(MAKE) test-database
	cd backend && $(TEST_DATABASE) python scripts/set_e2e_password.py
	cd frontend && $(UV) --project ../backend python ../backend/scripts/with_test_database.py $(PNPM) e2e

audit: ## Known vulnerabilities in Python and Node dependencies
	cd backend && $(UV) pip-audit --skip-editable
	cd frontend && $(PNPM) audit --audit-level=high

db-roles: ## Create the database roles and the database, and grant access (safe to rerun)
	cd backend && $(UV) python scripts/db_roles.py

set-password: ## Set the password you sign in with, or replace it and sign out every device
	cd backend && $(UV) set-password

verify-audit: ## Check the audit log's hash chain for altered, missing, or added events
	cd backend && $(UV) verify-audit

db-reset: ## Delete the local database and migrate from scratch
	@read -r -p "Delete the local database and all its data? Type yes to continue: " answer; \
	  [ "$$answer" = yes ] || { echo "Cancelled."; exit 1; }
	docker compose down --volumes
	docker compose up -d --wait
	$(MAKE) db-roles
	cd backend && $(UV) alembic upgrade head
