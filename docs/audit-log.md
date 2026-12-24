# Audit log

Part of the [architecture](architecture.md).

Each row of `audit_events` records one change: who, what, when, why, and full snapshots before and after. A service writes it with `record_event`, in the same database transaction as the change.

- **Actor:** a type and an ID. The ID is a row ID for `user` (`users`), `import` (`import_batches`), and `model` (`extraction_runs`), and a fixed name for `system`, such as `recurrence-expander`. A renamed job never reuses an old name for something else.
- **Action:** `create`, `update`, `void`, or `delete`; `record_type` says what changed. `void` is for a record that is cancelled but kept, and `delete` for a row that is really removed, such as a session. Both need a reason. Replacing a transaction writes a `void` and a `create` with the same `correlation_id`. To add a verb, replace the check constraint in a new migration, add it to `AuditAction`, and decide whether it needs a reason.
- **Snapshots:** each audited table has a function that lists the fields to include. Nothing is copied from a model automatically, so a new column can't land in the log by accident. Times go through `snapshot_time`, which puts them in UTC, so the same time reads the same in every event.
- **Hash:** SHA-256 over every column except `id` and `hash`, including the previous event's hash. The input is JSON with sorted keys and no whitespace, in UTF-8, with times in UTC to the microsecond. Floats are refused, because they don't round-trip exactly.
- **`hash_version`** names that form. Changing what is hashed means adding a version, never editing an old one, so old events keep verifying.
- **One writer at a time:** the writer takes a transaction-level advisory lock before reading the latest hash. This relies on Read Committed, PostgreSQL's default. A unique `prev_hash` stops the chain from forking even without the lock.
- **Errors never carry payloads.** PostgreSQL quotes the whole row when a constraint fails, so the writer raises `AuditWriteError` with only the constraint's name. The engine also keeps bound values out of SQLAlchemy's own messages, but PostgreSQL's message can still quote them, so never log a raw database error.
- **`make verify-audit`** recomputes the chain and prints the ID of each bad row and what is wrong with it.

The log is there to catch accidents and explain numbers, not to stop someone with owner access. It doesn't detect:

- a chain rebuilt from an edited row onwards, or the newest events being deleted. Saving the latest hash with each backup will cover events up to that backup
- an event that was wrong when it was written

A hand edit that Python can't load, such as an `occurred_at` of `infinity`, stops `verify-audit` with an error instead of being reported as a bad row. The app can't write such a row.

`before` and `after` are readable by anyone who can read the table.
