# 0002. Keep financial history insert-only, enforced by PostgreSQL

**Status:** Accepted · **Date:** 2026-12-09

## Context

Every balance has to be explainable later, including after a mistake or a bug. Rules that live only in application code can be bypassed by that code.

## Decision

Ledger entries, imported bank lines, and audit events are only ever added. A change voids the old transaction and adds a linked replacement. The app connects with a PostgreSQL role that can't update or delete those rows, and audit events are chained by hash.

## Alternatives considered

- **Editable rows plus an audit log:** Simpler queries and fewer rows. The log would be the only record of past values, so one missed log entry loses history.
- **SQLite:** One file and no server to run, which suits a single user. It has no user roles, so the database could not block the app from changing its own history.

## Consequences

- Every past state can be reconstructed.
- Corrections create extra rows, which the UI groups into one history.
- Someone with owner access to the database could still rebuild the hash chain, so the latest hash is also stored with each backup.
