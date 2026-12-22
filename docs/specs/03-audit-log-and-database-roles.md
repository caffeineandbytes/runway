# Spec 03: Audit log and database roles

PLAN.md chunk 3 · Size M · Closest review: yes (line-by-line human read)

This spec has two parts, split for reading. Both are built on one branch and merged in
one PR. Part 1 comes first because Part 2's database tests run on it.

- **Part 1: Database roles and test database.** Who can connect, what each role may
  do, settings, and where database tests run.
- **Part 2: Audit log.** The `audit_events` table, the hash chain, the writer, and
  `verify-audit`.

API sections give names, signatures in words, and behaviour. No code.

## Part 1: Database roles and test database

### Scope

- Two PostgreSQL roles: a migration role that owns the schema, and an app role with
  least privilege. An idempotent bootstrap script creates them.
- Settings for each role's connection, with a guard against the app connecting as the
  wrong role.
- A separate test database, so database tests never touch the one you develop against.

### Out of scope

- `entries` and `bank_lines` tables (chunks 5 and 7). This part sets the grant pattern
  they will follow.
- Idempotency keys (chunk 4).

### Database roles

Three roles locally and in CI. The home server has `runway_owner` and `runway_app`; the
bootstrap script runs there once, using whatever superuser that PostgreSQL install
already has.

| Role           | Used by                             | Can do                                                                                          |
| -------------- | ----------------------------------- | ----------------------------------------------------------------------------------------------- |
| `runway`       | Bootstrap script, locally and in CI | Superuser from the Postgres image. Creates the other roles. Nothing else uses it.               |
| `runway_owner` | Alembic, test setup                 | Owns the database, the `public` schema, and every table. Not a superuser.                       |
| `runway_app`   | API, worker, `verify-audit`         | `CONNECT` on the database, `USAGE` on the schema, then only the grants each migration gives it. |

- **Insert-only tables** (`audit_events` now; `entries` and `bank_lines` later): `SELECT`
  and `INSERT` only.
- **Other financial tables:** `SELECT`, `INSERT`, `UPDATE`. Never `DELETE` ("Never
  hard-delete financial records").
- **Operational tables** that genuinely expire rows (sessions, idempotency keys, the job
  queue): `DELETE` is granted table by table, in the migration that creates the table,
  with a comment saying why.
- **`alembic_version`:** no grants to `runway_app`. The app never reads it.
- **`TRUNCATE`, `REFERENCES`, `TRIGGER`:** never granted to `runway_app`.
- **Sequences:** identity columns need no separate grant. Any other sequence gets
  `USAGE` in the migration that creates it.
- **`PUBLIC`:** PostgreSQL 15 and later already deny `CREATE` on `public` to everyone.
  The bootstrap script also revokes `ALL` on the database from `PUBLIC`, so only the
  named roles can connect. This also removes `TEMP`, so no role can create temporary
  tables. Nothing needs them.
- **No default privileges.** Each migration grants explicitly. A table someone forgets
  to grant fails loudly, both in the app and in the grants test below. Default
  privileges would quietly hand the app role access to every new table.
- **Bootstrap script** (`backend/scripts/db_roles.py`, run by `make db-roles`):
  - Connects with `DATABASE_ADMIN_URL`.
  - Creates the two roles if missing and sets their passwords from `DATABASE_URL` and
    `MIGRATION_DATABASE_URL`. `ALTER ROLE ... PASSWORD` can't take a bind parameter, so
    passwords go in with `psycopg.sql.Literal`, never string formatting.
  - Creates the database named in `DATABASE_URL` if it's missing.
  - Makes `runway_owner` the owner of that database and its `public` schema, grants
    `runway_app` `CONNECT` and `USAGE`, and revokes `PUBLIC` access.
  - Safe to run any number of times. Never prints passwords.
  - It does not take over tables that already exist. An existing local database, where
    migration `0001` ran as the superuser, needs `make db-reset` once (see Data changes).

### Settings

- `DATABASE_URL`: `runway_app`. API, worker, and `verify-audit` use it. Required.
- `MIGRATION_DATABASE_URL`: `runway_owner`. Alembic's `env.py` and the test setup use
  it. Optional in `Settings`, so the API and worker never need the owner's password.
  `env.py` exits with a message naming the setting when it's missing.
- `DATABASE_ADMIN_URL`: the superuser. Only the bootstrap script uses it. Optional.
- **Role guard:** `Settings` rejects a `DATABASE_URL` whose user isn't `runway_app`, and
  a `MIGRATION_DATABASE_URL` whose user isn't `runway_owner`. An old `.env` that still
  points the app at the superuser then fails at startup instead of quietly running with
  every permission. The error names the setting, never its value.
- Local values in `.env.example` are fixed development passwords, as today.

### Test database

- Database tests run against `runway_test`, never `runway`. Same server, same roles and
  passwords, different database name. Like Rails's separate test database.
- `make test-db` points `DATABASE_URL` and `MIGRATION_DATABASE_URL` at `runway_test`,
  runs `db-roles` and `alembic upgrade head` against it, then runs pytest.
- A session fixture checks `current_database()` and stops the run unless the name ends
  in `_test`, so a misconfigured run can't wipe the development audit log.
- Fixtures provide an app-role engine and an owner-role engine. Before each test, the
  owner empties `audit_events`. The app role can't, by design.
- **`test_support` schema:** the owner creates it in the test database, with a
  `widgets` table, and grants `runway_app` `USAGE` on the schema and `SELECT, INSERT,
  UPDATE` on the table. Part 2's tests use it as the "change" that an event goes with,
  because no financial table exists yet and the app role can't create one. It isn't a
  migration and never exists outside `runway_test`. The grants test checks only
  `public`, so it doesn't see this schema.

### Data changes

- `alembic/env.py`: uses `MIGRATION_DATABASE_URL`.
- `Settings`: adds an optional `migration_database_url` and an optional
  `database_admin_url`, and the role guard.
- `.env.example`: the three URLs.
- `Makefile`: a new `db-roles` target. `dev` and `db-reset` run `db-roles` before
  `alembic upgrade head`. `test-db` uses `runway_test` as described above.
- CI:
  - Top-level `DATABASE_URL` changes to `runway_app`, so the backend and e2e jobs pass
    the role guard. They don't need the other two URLs.
  - The `db` job sets all three URLs and runs `make db-roles` first. It keeps the
    upgrade, downgrade, upgrade check, now running as `runway_owner`, then runs
    `make test-db`.
- **Existing local databases:** run `make db-reset` once after pulling this chunk.
  Migration `0001` ran as the superuser, so `alembic_version` belongs to it and
  `runway_owner` can't migrate. There's no real data yet, so a reset loses nothing.
  Copy the new URLs from `.env.example` into `.env` first; the role guard refuses the
  old `DATABASE_URL`. README's Getting started notes this until chunk 6.

### Edge cases

- **An old `.env` pointing the app at the superuser:** startup fails, naming
  `DATABASE_URL`.
- **`MIGRATION_DATABASE_URL` missing:** the API and worker start; Alembic exits with a
  message naming the setting.
- **Running the bootstrap script on a database it has already set up:** nothing changes.
- **Database tests pointed at a database not ending in `_test`:** the run stops before
  any test touches it.

### Acceptance tests

- Settings tests go in `backend/tests/test_settings.py` and run in `make check`.
- Database tests go in `backend/tests/db/`, marked `db`, and run in `make test-db`
  against `runway_test`.

#### Settings (`tests/test_settings.py`)

- [ ] A `DATABASE_URL` whose user isn't `runway_app` is rejected, and the error doesn't
      contain the URL or password.
- [ ] A `MIGRATION_DATABASE_URL` whose user isn't `runway_owner` is rejected.
- [ ] Settings load with only `DATABASE_URL` set.

#### Roles (`tests/db/test_roles.py`)

- [ ] As the app role, `UPDATE`, `DELETE`, and `TRUNCATE` on `audit_events` fail.
- [ ] As the app role, creating, altering, or dropping a table fails.
- [ ] As the app role, `SET ROLE runway_owner` fails.
- [ ] Every table in `public`, including `alembic_version`, has exactly the grants for
      `runway_app` listed in an expected map in the test. A new table missing from the
      map fails the test.
- [ ] The app role is not a superuser and owns nothing.
- [ ] The owner role is not a superuser.
- [ ] A role with no grants of its own can't connect to the database (`PUBLIC` is
      revoked).
- [ ] Running the bootstrap script twice succeeds and changes nothing.
- [ ] The bootstrap script's output never contains either password (test with
      distinctive passwords).

#### Test database (`tests/db/conftest.py`)

- [ ] Pointed at a database whose name doesn't end in `_test`, the run stops before any
      test runs.

## Part 2: Audit log

### Scope

- `audit_events` table, its migration, and its grants.
- Pure audit types and hashing in `finance.core.audit`: `Actor`, `ActorType`,
  `AuditAction`, the JSON value type, canonical serialization, and the hash function.
- An audit writer in `finance.db.audit` that services call inside their own database
  transaction.
- Hash chain: each event stores a hash that covers its own fields and the previous
  event's hash.
- A `verify-audit` command.

### Out of scope

- Saving the latest hash with each backup (chunk 6, ADR 0002).
- Generating correlation IDs in request middleware (chunk 4) and in jobs (first job
  chunk). This part only requires one on every event.
- A clock for services to inject (the first chunk with a real service). Here, tests pass
  `occurred_at` directly.
- Snapshot functions for real records (chunk 5 onward). Each table that is audited
  gets one when it is created.
- Indexes for looking up a record's history (chunk 5, when the history panel needs one).
- The audit viewer and export (chunk 21).
- Building a user actor from the signed-in session (chunk 4). This part defines the
  `Actor` type and requires it on every write. Its only callers are tests, which use a
  fixture actor `(system, "test")`.

### Known limits (accepted)

Runway has one user. The audit log is meant to catch accidents (a manual `psql` fix, a
bad migration, restoring the wrong backup) and to make any number explainable. It is not
meant to stop someone with owner access. These gaps are accepted:

- **Rebuilding the whole chain.** Someone with owner access can edit a row and recompute
  every hash after it. `verify-audit` then passes.
- **Deleting the newest events.** Removing the last few rows leaves a valid chain.
  `verify-audit` can't tell.
- **Wrong events.** If a bug writes an incorrect event, the chain protects it faithfully.
  The chain proves nothing changed after writing, not that the event was right.
- **Privacy.** `before` and `after` are readable by anyone who can read the table.
- **Events inserted by hand.** The hash is computed in Python, so a row inserted directly
  in `psql` isn't chained. `verify-audit` flags it as a broken link, unless the person
  computed the hash themselves (see the first point).

Chunk 6 saves the latest hash with each backup (ADR 0002). Comparing against it closes
the first two gaps for every event up to the last backup. Events since the last backup
stay exposed to both.

### `audit_events` table

| Column           | Type                                      | Null | Meaning                                                                           |
| ---------------- | ----------------------------------------- | ---- | --------------------------------------------------------------------------------- |
| `id`             | `bigint GENERATED ALWAYS AS IDENTITY`, PK | no   | Chain order. Gaps are normal (rolled-back inserts).                               |
| `occurred_at`    | `timestamptz`                             | no   | Time of the change, passed in by the caller.                                      |
| `actor_type`     | `text` + check                            | no   | One of `user`, `import`, `model`, `system`.                                       |
| `actor_id`       | `text`                                    | no   | Who or what, within that type (table below). No foreign key.                      |
| `action`         | `text` + check                            | no   | The verb: `create`, `update`, or `void`. `record_type` says what changed.         |
| `record_type`    | `text`                                    | no   | Table name of the record that changed.                                            |
| `record_id`      | `text`                                    | no   | Its primary key as text, so bigint and UUID keys both fit.                        |
| `before`         | `jsonb`                                   | yes  | Full snapshot before the change. Null on create.                                  |
| `after`          | `jsonb`                                   | yes  | Full snapshot after the change. A void keeps the row, so `after` shows it voided. |
| `reason`         | `text`                                    | yes  | Why. Required when `action` is `void` (checked by the writer and the database).   |
| `correlation_id` | `uuid`                                    | no   | Ties together every event from one request or job.                                |
| `hash_version`   | `smallint` + check                        | no   | Which canonical form the hash uses. Always `1` for now.                           |
| `prev_hash`      | `bytea`                                   | no   | The previous event's `hash`. 32 zero bytes for the first event.                   |
| `hash`           | `bytea`                                   | no   | SHA-256 of this event's canonical form.                                           |

- `actor_type` is text with a check constraint, not a PostgreSQL enum. Adding a value to
  an enum needs its own migration step and removing one is hard.
- `id` is `GENERATED ALWAYS`, so normal inserts can't choose it. Tests that insert a row
  by hand at a chosen `id` use `OVERRIDING SYSTEM VALUE`.

#### Actions

`action` is only the verb. Python mirrors the list as an `AuditAction`
`StrEnum`.

| Verb     | Used for                                                               | Reason required |
| -------- | ---------------------------------------------------------------------- | --------------- |
| `create` | Any new record, including the linked replacement after a void          | No              |
| `update` | Changing a record that is allowed to change, such as an account's name | No              |
| `void`   | Voiding a record                                                       | Yes             |

- Changing a transaction writes two events in one database transaction: `void` with a
  reason, then `create` for the replacement. They share a `correlation_id`. There is no
  `replace` verb.
- A later chunk that needs a new verb (for example `approve` in chunk 18, or `close` in
  chunk 8) replaces the check constraint in its own migration and decides whether the
  verb needs a reason. Adding a verb scans the table once to check existing rows, which
  is quick at this size. If the table ever gets large, add the constraint `NOT VALID`
  and then `VALIDATE` it, which doesn't block writes.

#### Actors

`actor_id` depends on `actor_type`:

| `actor_type` | `actor_id`                         | Example                                     |
| ------------ | ---------------------------------- | ------------------------------------------- |
| `user`       | `users.id` (chunk 4)               | The one user                                |
| `import`     | `import_batches.id` (chunk 7)      | The batch that wrote the bank lines         |
| `model`      | `extraction_runs.id` (chunk 17)    | The run, which records the model and prompt |
| `system`     | A fixed name for the job or script | `test`, `recurrence-expander`               |

- It is a row ID for three types and a name for `system`.
- No foreign key: one column can't reference several tables, and the `import` and
  `model` tables don't exist until chunks 7 and 17.
- A `system` name is a constant in the job's or script's own code, so the same job
  always records the same name. Old events keep the name they were written with; a
  renamed job doesn't reuse the old name for something else. Names never contain
  amounts, descriptions, or account details.
- A script that fixes data goes through a service and names itself, for example
  `(system, "fix-2027-01-duplicate-import")`. A fix made directly in `psql` writes no
  event (see Known limits).

#### Constraints

- `actor_type` is one of `user`, `import`, `model`, `system`.
- `action` is one of `create`, `update`, `void`.
- When `action` is `void`, `reason` is not null and not blank.
  - **Blank** means empty, or made up only of these 29 whitespace characters:
    U+0009–U+000D, U+001C–U+0020, U+0085, U+00A0, U+1680, U+2000–U+200A, U+2028,
    U+2029, U+202F, U+205F, U+3000. Tabs and newlines are included.
  - These are exactly the characters Python's `str.strip()` removes, so the writer
    checks `not reason.strip()`.
  - The database checks `btrim(reason, <those 29 characters>) <> ''`. The list is spelled
    out as `\uXXXX` escapes in an `E'...'` string, because `btrim` alone removes only
    spaces and what `\s` matches depends on the locale. The two checks agree exactly.
- `hash_version = 1`. A new version replaces this check in the migration that adds it.
- `octet_length(prev_hash) = 32` and `octet_length(hash) = 32`.
- `prev_hash` is unique. Two events can't follow the same event, so a fork in the chain
  fails at insert even if the lock below were skipped.
- `hash` is unique.
- At least one of `before` and `after` is not null.

### Hash chain (`finance.core.audit`)

- **Algorithm:** SHA-256 from `hashlib`.
- **Who computes it:** the Python audit writer, using a pure function in `finance.core`.
  `verify-audit` calls the same function.
- **What is hashed:** every column except `id` and `hash`. `id` is left out because it
  isn't known until the insert. Row order is still protected, because `prev_hash` links
  each event to the one before it.
- **Versions:** the writer always uses the current version, `1`. The hash function takes
  the version and picks the canonical form for it. An unknown version raises
  `ValueError`. Changing what is hashed means adding version 2 alongside version 1, never
  editing version 1, so old rows keep verifying.
- **Canonical form, version 1:** a JSON object with these keys: `hash_version`,
  `occurred_at`, `actor_type`, `actor_id`, `action`, `record_type`, `record_id`,
  `before`, `after`, `reason`, `correlation_id`, `prev_hash`. Written with sorted keys,
  no whitespace (`separators=(",", ":")`), `ensure_ascii=False`, then encoded as UTF-8.
  - `occurred_at`: converted to UTC with `astimezone(UTC)`, then written as ISO 8601 with
    exactly six fractional digits and a `Z`, for example `2026-12-17T08:30:00.000000Z`.
    Any aware `datetime` is accepted, because psycopg returns `timestamptz` values in
    the session's time zone. A naive `datetime` raises `ValueError`. PostgreSQL stores
    microseconds, so the value read back matches.
  - `correlation_id`: lowercase hyphenated UUID string.
  - `prev_hash`: lowercase hex.
  - `before`, `after`, `reason`: `null` when absent.
- **JSON values:** `JsonValue` is a recursive type alias: `str`, `int`, `bool`, `None`,
  `list[JsonValue]`, or `dict[str, JsonValue]`. No `float`: JSON floats don't round-trip
  exactly, and money is never a float anyway. Serialization raises `TypeError` for a
  `float` or any other type, and for any dict key that isn't a `str`. Python's `json`
  would otherwise turn `True` and `1` into `"true"` and `"1"`, so `{1: ..., "1": ...}`
  would have the same key twice. Callers convert dates to ISO strings and `Money` to
  `{"amount": <int>, "currency": "USD"}` first. This avoids `Any` (CLAUDE.md).
- **NUL characters:** PostgreSQL `text` and `jsonb` can't store `\x00`. Serialization
  raises `ValueError` for any string containing it, in a payload key or value or in a
  text field, so the error comes from the writer rather than the database.
- **Lone surrogates:** a lone surrogate (U+D800 to U+DFFF, malformed Unicode) can't be
  encoded as UTF-8, so it can't be hashed or stored. Serialization raises `ValueError`
  for any string containing one, in the same places as NUL.
- **Why `jsonb` still verifies:** PostgreSQL reorders keys and drops duplicate keys in
  `jsonb`. Sorting keys before hashing makes order not matter, and a `dict` can't have
  duplicates. Large ints round-trip exactly through `jsonb`.
- **Concurrency:** the writer takes a transaction-level advisory lock,
  `pg_advisory_xact_lock(<fixed key>)`, before reading the latest hash. A second writer
  waits until the first commits or rolls back. The lock is released automatically at the
  end of the transaction. Writes in a one-user app are rare, so waiting costs nothing.
- **Isolation level:** services use PostgreSQL's default, Read Committed. Each statement
  then sees the latest committed data, so the read after the lock finds the newest
  event. Under Repeatable Read or Serializable, the read could see an older "latest"
  event; the unique `prev_hash` constraint would reject the insert, so the chain stays
  safe, but the write would fail.
- **Rollback:** the event, its `id`, and the lock all go away. The next event links to
  the last committed one. The skipped `id` is a normal gap.

### `Actor`, `ActorType`, and `AuditAction` (`finance.core.audit`)

- `ActorType`: `StrEnum` with `USER`, `IMPORT`, `MODEL`, `SYSTEM`.
- `AuditAction`: `StrEnum` with `CREATE`, `UPDATE`, `VOID`, matching the check
  constraint.
- `Actor`: frozen, slotted dataclass with `type: ActorType` and `id: str`. An empty `id`
  raises `ValueError`.
- It lives in `core` so services can build one without importing `db`.

### Audit writer (`finance.db.audit`)

- `record_event(session, *, actor, action, record_type, record_id, before, after,
  reason, correlation_id, occurred_at)` returns the inserted event.
- Every argument is required and keyword-only, with no defaults. `reason`, `before`, and
  `after` can be `None`, but the caller has to say so.
- `occurred_at` is passed in by the caller. The writer never reads the clock itself.
- It takes the caller's session, flushes, and never commits. The service's commit saves
  the change and its event together, and a rollback removes both.
- `action` is an `AuditAction`.
- It raises `ValueError` when both `before` and `after` are `None`, and when `action` is
  `void` and `reason` is `None` or blank (defined under Constraints). The database
  checks both too; the writer checks first so the error is clear.
- `before` and `after` are `dict[str, JsonValue] | None`. Each audited table gets an
  explicit snapshot function that lists the fields to include. Nothing is copied
  automatically from the model, so a new column (a token, say) never lands in the audit
  log by accident.
- Several events in one transaction each link to the one before. The advisory lock is
  already held, and taking it again in the same transaction is allowed.
- **Errors never carry payloads.** PostgreSQL's error detail for a failed constraint
  includes the whole row (`Failing row contains (...)`), so it would put `before`,
  `after`, and `reason` into tracebacks and logs. The writer catches a database error at
  flush and raises `AuditWriteError` naming only the constraint, using `from None`.
  `make_engine` also sets `hide_parameters=True`, so SQLAlchemy's own error messages
  never include bound values from any query.

### `verify-audit` command

- Run with `make verify-audit`, or `uv run verify-audit` (a `[project.scripts]` entry
  pointing to `finance.cli.verify_audit:main`).
- `finance.cli` joins the top import-linter layer, next to `api` and `worker`. The
  checking logic is a read-only function in `finance.services.audit`, which uses the core
  hash function.
- Connects as `runway_app`. It only reads.
- Reads events in `id` order in batches (`yield_per`), so memory stays flat however long
  the log gets.
- For each event, it checks:
  - **Hash mismatch:** the recomputed hash differs from the stored `hash`.
  - **Broken link:** `prev_hash` differs from the previous row's stored `hash` (or from
    32 zero bytes for the first row).
  - **Unreadable:** the row can't be recomputed at all, for example a `float`
    edited into `before` by hand, or an unknown `hash_version`. It's reported as a
    problem and checking carries on. The row's stored `hash` is still used to check the
    next row's link.
- It prints one line per bad row, with the `id` and every problem found on that row. Then
  a summary line with the number of events checked and the number of bad rows, in that
  order and with no other numbers. A row with two problems is one line and counts as one
  bad row.
- Gaps in `id` are not problems.
- It prints IDs, problem kinds, and counts only. Never `before`, `after`, `reason`,
  actors, hashes, or the text of the error that made a row unreadable.
- Exit codes: `0` chain intact (including an empty table), `1` problems found, `2`
  couldn't check (settings, connection, permissions).
- No time target until there's real data to measure.

### Data changes

- Migration `0002`: creates `audit_events` with its constraints and grants `SELECT,
  INSERT` on it to `runway_app`. Roles are not created in migrations: they belong to the
  whole PostgreSQL server, have passwords, and `runway_owner` can't create roles.
- `finance.db.engine.make_engine`: sets the session time zone to UTC
  (`connect_args={"options": "-c TimeZone=UTC"}`) and `hide_parameters=True`.
- `Makefile`: a new `verify-audit` target.
- `pyproject.toml`: the `verify-audit` script entry, and `finance.cli` added to the top
  import-linter layer.

### Edge cases

- **The very first event:** `prev_hash` is 32 zero bytes.
- **Two events written at the same time:** the second writer waits on the advisory lock,
  then links to the first. If the lock were skipped, the unique `prev_hash` constraint
  rejects the second insert.
- **A transaction that writes several events:** each links to the one before it, in
  insert order.
- **A rolled-back transaction:** neither the change nor its event remains. The next
  event links to the last committed one, and `verify-audit` passes over the `id` gap.
- **`before` / `after` with nulls, nested objects and lists, non-ASCII text, and ints
  around ±10¹⁸:** they round-trip through `jsonb` and verify.
- **A `float`, `Decimal`, `date`, or `Money` inside `before` / `after`:** raises
  `TypeError`. The caller converts first.
- **A NUL character or a lone surrogate in any string:** raises `ValueError` before
  reaching the database.
- **A `void` reason of only whitespace, such as tabs and newlines:** counts as blank. The
  writer raises `ValueError`, and the database rejects it too.
- **A naive `occurred_at`:** raises `ValueError`.
- **An aware `occurred_at` in another time zone:** converted to UTC. It hashes the same
  as the same instant written in UTC.
- **A server whose PostgreSQL time zone isn't UTC:** the engine sets UTC per session,
  and the hash converts anyway, so `verify-audit` gives the same result.
- **Clock skew or identical timestamps:** not a problem. The chain follows `id`, not
  time.
- **A constraint fails during a write:** `AuditWriteError` names the constraint. No
  payload, reason, or actor appears in the message or the traceback.
- **Owner edits one row:** that row is reported as a hash mismatch.
- **Owner edits a row's `prev_hash`:** that row is both a hash mismatch and a broken link.
  It gets one line naming both, and counts as one bad row.
- **Owner deletes a row in the middle:** the next row is reported as a broken link.
- **Owner inserts a row in the middle:** the inserted row (and the one after it) are
  reported.
- **Owner swaps every column except `id` between two adjacent rows:** both rows and the
  row after them are reported as broken links. Unique constraints are checked row by
  row, so the test swaps `hash` and `prev_hash` through a placeholder value.
- **Owner edits a row so it can't be read** (a `float` in `before`, say): reported as
  unreadable, and the rest of the chain is still checked.
- **Owner rebuilds the whole chain:** not detected, see Known limits.
- **Owner deletes the newest events:** not detected, see Known limits.
- **An empty table:** `verify-audit` reports 0 events and 0 bad rows, and exits 0.
- **`verify-audit` can't connect:** exits 2 with a message that names the setting, never
  its value.

### Acceptance tests

- Pure tests go in `backend/tests/core/test_audit.py` and run in `make check`.
- Database tests go in `backend/tests/db/`, marked `db`, and run in `make test-db`
  against `runway_test` (see Part 1, Test database).

#### Hashing (`tests/core/test_audit.py`)

- [ ] Property (Hypothesis): serializing any event with any `JsonValue` payload, then
      parsing and serializing again, gives the same bytes.
- [ ] Property: changing any single hashed field changes the hash.
- [ ] Property: payload key order doesn't change the hash.
- [ ] A `float` anywhere in a payload raises `TypeError`. So do `Decimal`, `date`, and
      any dict key that isn't a `str` (test `bool`, `int`, and `None` keys).
- [ ] A NUL character in a payload key, a payload value, `actor_id`, `record_id`, or
      `reason` raises `ValueError`. So does a lone surrogate in a payload value.
- [ ] A naive `occurred_at` raises `ValueError`.
- [ ] An `occurred_at` at `+05:00` hashes the same as the same instant in UTC.
- [ ] A fixed event has a fixed, known hash (a regression check on the canonical form).
- [ ] An unknown `hash_version` raises `ValueError`.
- [ ] `Actor` with an empty `id` raises `ValueError`.

#### Writer and transactions (`tests/db/test_audit_writer.py`)

- [ ] A write to `test_support.widgets` and its event commit together.
- [ ] A forced error after the event is written rolls back the widget change and the
      event.
- [ ] Concurrent writers, step by step: connection A writes an event and holds its
      transaction open; connection B starts a write and is shown to be waiting on the
      lock; A commits; B finishes. The chain is valid and B links to A.
- [ ] Several events in one transaction produce a valid chain.
- [ ] The first event's `prev_hash` is 32 zero bytes.
- [ ] Every event is written with `hash_version` 1.
- [ ] A payload with nulls, nesting, non-ASCII text, and ints near ±10¹⁸ verifies after
      a round trip through the database.
- [ ] Inserting an event with a null `actor_type` or `actor_id` fails at the database.
- [ ] Inserting an event with an `actor_type` outside the four values fails at the
      database.
- [ ] Inserting an event with an action outside `create`, `update`, `void` fails at the
      database.
- [ ] Inserting a `void` event with a null or blank `reason` fails at the database. Test
      an empty string, a tab on its own, and one string of all 29 whitespace characters.
- [ ] Inserting an event with both `before` and `after` null fails at the database.
- [ ] Inserting an event with a `hash` or `prev_hash` that isn't 32 bytes fails at the
      database.
- [ ] Inserting an event with a `hash_version` other than 1 fails at the database.
- [ ] Inserting a second event with the same `prev_hash` fails at the database.
- [ ] Inserting a second event with the same `hash` fails at the database.
- [ ] A `void` action without a reason, or with a blank one, raises `ValueError`. Test the
      same blank values as the database test.
- [ ] Both `before` and `after` as `None` raises `ValueError`.
- [ ] A constraint failure raises `AuditWriteError` naming the constraint. Its message
      and its full formatted traceback contain none of the payload, reason, or actor
      (test with distinctive strings and digits).

#### `verify-audit` (`tests/db/test_verify_audit.py`)

- [ ] A clean chain exits 0. An empty table exits 0.
- [ ] Altering a row as the owner reports that row as a hash mismatch and exits 1.
- [ ] Deleting a row as the owner reports the next row as a broken link.
- [ ] Inserting a row as the owner is reported.
- [ ] Swapping every column except `id` between two adjacent rows reports both rows and
      the row after them.
- [ ] A row edited to hold a `float` is reported as unreadable, and a hash mismatch
      later in the chain is still reported.
- [ ] A rolled-back write leaves an `id` gap, and the chain still passes.
- [ ] With two altered rows, both are reported, one line each, and the summary line gives
      the number of events checked and 2 bad rows.
- [ ] A row whose `prev_hash` is altered gets one line with its `id` and both problems
      (hash mismatch and broken link), and the summary line counts 1 bad row.
- [ ] Output never contains payload values, actor IDs, or reasons (test with distinctive
      strings and digits).
- [ ] With the session time zone set to `America/New_York`, a clean chain still exits 0.
- [ ] A bad connection URL exits 2.

## Done when

- [ ] The acceptance tests in both parts were written first and seen to fail.
- [ ] `make check` and `make test-db` pass.
- [ ] The reviewer subagent has checked the diff against this spec and CLAUDE.md.
- [ ] August has read the diff line by line.
- [ ] Decisions worth keeping are moved to `docs/architecture.md` or an ADR before this
      spec is deleted: the hash, canonical form, and `hash_version`; the advisory lock
      and Read Committed; the three roles and grant pattern (no default privileges, no
      `DELETE` on financial tables); the role guard in settings; the actor shape and
      what `actor_id` means per type; the verb list and how to add a verb; full
      snapshots through explicit snapshot functions; errors that never carry payloads;
      the separate test database; and the known limits.
