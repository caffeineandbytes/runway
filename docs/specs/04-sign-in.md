# Spec 04: Sign-in

PLAN.md chunk 4 · Size M · High risk: sign-in, and a migration

## Summary

- One user, one strong password. `make set-password` on the server sets it, stored only as an Argon2 hash.
- Running it again is the recovery path: it replaces the password and signs out every device.
- Signing in creates a session row in PostgreSQL and a cookie. Every API route needs a session unless it is on a short public list.
- FastAPI can serve the built UI, so the content security policy reaches the page itself.

Facts marked *(checked)* were confirmed on 2026-12-22 against documentation or the installed version.

## How it works

**Signing in**

```mermaid
sequenceDiagram
  actor You
  participant B as Browser
  participant A as FastAPI
  participant D as PostgreSQL

  You->>B: Type the password
  B->>A: POST /api/session with the password
  A->>A: Is Origin the app's own address?
  Note over A: If not, 403 wrong_origin
  A->>D: Lock and read the password hash
  A->>A: Does the password match the hash?
  Note over A: If not, 401 wrong_password
  A->>A: Make a random token
  A->>D: Save the token's hash as a session, plus an audit event
  A-->>B: 204, with the token in a cookie
  B-->>You: Home page
```

**Every request after that**

```mermaid
sequenceDiagram
  participant B as Browser
  participant A as FastAPI
  participant D as PostgreSQL

  B->>A: Request, with the cookie attached automatically
  A->>A: If it is a write, is Origin the app's own address?
  Note over A: If not, 403 wrong_origin
  A->>D: Find a session matching the token's hash
  Note over A: None, or expired: 401, and the sign-in page
  A->>A: Run the route
  A-->>B: Response
```

- **Signing out** deletes the session row, so the cookie stops working at once.
- **`make set-password`** replaces the password hash and deletes every session row, so every device has to sign in again.

## Decisions

| Decision | Reason |
|---|---|
| Strong means at least **15 characters**. No rules about digits or symbols | [NIST's minimum](https://pages.nist.gov/800-63-4/sp800-63b.html) for a password used alone, and it advises against composition rules *(checked)* |
| Printable ASCII only | Every keyboard then sends the same bytes, so no Unicode normalization |
| Hash with `argon2-cffi` and its default settings | Argon2id, about 20 ms here, typed, runs on Python 3.14 *(checked, 25.1.0)* |
| The hash is a column on a one-row `users` table | Audit events by a `user` need a `users` row ID anyway |
| `make set-password` connects as `runway_app` | No owner password needed to run it. It adds one grant the API itself doesn't use, `INSERT` on `users` |
| Sign-in and reset both lock the `users` row | One lock closes the race between them |
| CSRF: `SameSite=Strict` plus an exact `Origin` check. No token | Nothing for the browser code to fetch, store or send |
| FastAPI serves the built UI when `UI_DIR` is set, using `app.frontend` | A few lines, and the header is real and testable now. Vite still serves the UI in `make dev` |
| `/docs`, `/redoc` and `/openapi.json` are off | They are public by default, and the policy would break the docs pages. `make api-types` still works, because it calls `app.openapi()` *(checked)* |

## Scope and out of scope

- **In:** settings, migration `0003`, the password command, sessions, route protection, CSRF check, policy header, sign-in and empty home screens, and a self-contained `make e2e`.
- **Later chunks:** idempotency keys and navigation (5a); HTTPS, the real address and daily use of the built UI (6); passkeys (23).
- **Out:** changing the password in the UI, a list of devices, "sign out everywhere", more than one user.

## Accepted gaps

- **No rate limiting.** A long password and a private VPN make guessing impractical. Someone on the VPN could still slow sign-in by flooding it.
- **The command can't tell a long password from a good one.** It suggests a password manager or several random words.
- **Recovery needs a shell on the server**, and an unlocked, signed-in device has full access until its session ends or the password is reset.
- **Someone who takes over the API process could replace the hash.** They could already read all the data.
- **`make dev` doesn't send the policy.** Vite's live reload needs inline scripts. End-to-end tests use the built UI.
- **Safari may refuse the `Secure` cookie on `http://localhost`.** Develop in Chrome or Firefox. HTTPS in chunk 6 avoids this.
- **A malformed sign-in body is echoed back to its sender** in FastAPI's 422, so 422 bodies are never logged.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `APP_ORIGIN` | `http://localhost:5173` | The app's address, exactly as browsers send it in `Origin` |
| `UI_DIR` | none | Absolute path of the built UI. Unset in development |

- `APP_ORIGIN` must be `https://host` or `http://localhost`, lowercase, with an optional port and nothing after it. An explicit default port (`:443` with https, `:80` with http) is rejected, because browsers leave it out of `Origin`. Anything else, a trailing slash included, stops startup with a `SettingsError` that names the setting only.
- The default keeps existing `.env` files and CI working. Forgetting it in production is safe: every write gets 403.
- A `UI_DIR` that doesn't exist stops startup (`check_dir=True`).

## Tables

Migration `0003`. Times are `timestamptz`.

**`users`** · `runway_app`: `SELECT, INSERT, UPDATE`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint, PK | `CHECK (id = 1)`, so there is only ever one user |
| `password_hash` | text | Argon2 string, which includes its salt and settings |
| `created_at`, `password_changed_at` | timestamptz | |

**`sessions`** · `runway_app`: `SELECT, INSERT, UPDATE, DELETE`

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity, PK | Used in audit events. Not a secret |
| `token_hash` | bytea, unique | SHA-256 of the cookie's token |
| `user_id` | bigint, FK `users` | |
| `created_at`, `last_used_at` | timestamptz | Expiry is worked out from these |

- `UPDATE` on `users` is also what lets the app role run `SELECT ... FOR UPDATE` [*(checked)*](https://www.postgresql.org/docs/18/sql-select.html).
- The migration has a comment saying why `sessions` gets `DELETE`: its rows expire.

## Password command

`make set-password` runs `uv run set-password` (`finance.cli.set_password:main`).

- Asks for the password twice with `getpass`, so it is never shown and never an argument.
- If the terminal can't hide typing, `getpass` would only warn and carry on *(checked)*. The command turns that warning into an error and stops before reading anything.
- Rejects a password that is under 15 characters, has other than printable ASCII, or doesn't match the second entry. It says which, never repeating the password.
- On success, prints "Password set. All devices are signed out."
- **Exit codes:** `0` set, `1` password rejected, `2` couldn't run (settings, no terminal, Ctrl-D, database, `AuditWriteError`), with no traceback. Database errors print only the error's type, as `verify-audit` does.

## Services

Services take an open `Session` and never commit, like `record_event`. The route, command or sign-in dependency commits. `now` and `correlation_id` are arguments.

| Function | Does |
|---|---|
| `passwords.set_password(session, password, *, now, correlation_id) -> None` | Creates or updates the user, deletes every session |
| `passwords.check_password(session, password) -> int \| None` | Locks the user row, verifies, returns the user ID. `None` if wrong or no password is set |
| `passwords.sign_in_with_password(session, password, *, now, correlation_id) -> str \| None` | `check_password`, then `create_session` |
| `sessions.create_session(session, user_id, *, now, correlation_id) -> str` | Adds the session and returns the token. Knows nothing about passwords |
| `sessions.authenticate(session, token, *, now) -> SignedIn \| None` | Finds a live session. `SignedIn` holds the session and user IDs |
| `sessions.sign_out(session, signed_in, *, now, correlation_id) -> None` | Deletes that session with `DELETE ... RETURNING`. Writes its audit event only if a row came back |

- `passwords` imports `sessions`, never the reverse. Passkeys can later call `create_session` unchanged.
- **Token:** `secrets.token_urlsafe(32)`. A fast hash is enough because the token is random.
- **Expiry:** a session ends 30 days after `created_at` or 7 days after `last_used_at`, and has expired at exactly that moment. Both are constants.
- **`last_used_at`** is written only when it is over an hour old, with a plain `UPDATE` statement. Changing the loaded object would raise an error if the row had just been deleted.
- **Clean-up:** `create_session` and `set_password` first delete expired sessions, so no background job is needed.

### Sign-in racing with a reset

- `check_password` and `set_password` both start with `SELECT ... FOR UPDATE` on the `users` row and hold it until commit.
- **Reset first:** sign-in waits, then reads the new hash, and the old password fails.
- **Sign-in first:** reset waits, then deletes the session that sign-in just made. The delete must be a separate statement after the lock, so that it sees that session.
- The locking read uses `populate_existing=True`. Without it, SQLAlchemy keeps the old hash on a row the `Session` had already loaded.
- **Lock order:** `users`, then `sessions`, then the audit chain. Finish all deletes before the first `record_event`.

### Audit events

| What happened | `record_type` | `action` | `actor_type` | `actor_id` | `reason` |
|---|---|---|---|---|---|
| Password first set | `users` | `create` | `system` | `set-password` | |
| Password replaced | `users` | `update` | `system` | `set-password` | |
| Signed in | `sessions` | `create` | `user` | `1` | |
| Signed out | `sessions` | `delete` | `user` | `1` | `signed out` |
| Live session ended by a reset, one event each | `sessions` | `delete` | `system` | `set-password` | `password reset` |

- **`delete` is a new action**, for a row that is really removed. `void` stays for records that are cancelled but kept. Like `void`, it needs a reason, enforced by both `record_event` and the database. Migration `0003` replaces the two check constraints on `audit_events`, and `AuditAction` gains `DELETE`. Existing events and `hash_version` don't change. The app role still can't delete financial rows.
- **Migration downgrade:** the old constraints can't hold `delete` events, and audit events are never removed to make room. If any exist, the downgrade fails and changes nothing.
- **Columns:** these already exist in `audit_events`. `record_type` is the table that changed, and `record_id` holds the row's ID. For a `user`, `actor_id` is the `users` row ID. For `system`, it is the command's name.
- **Snapshots:** `users` has `created_at` and `password_changed_at`. `sessions` has `user_id` and `created_at`. Never the password, the token, or a hash of either.
- **Not audited:** `last_used_at` and deleting expired sessions. A failed sign-in changes nothing.

**CLAUDE.md rules to reword**, during implementation:

- **Idempotency:** "Every write endpoint takes an idempotency key, so a retry can't save twice. Exceptions: sign-in and sign-out, where repeating does no harm."
- **Audit:** "Every write goes through a service that writes its audit event in the same database transaction. Exceptions: a session's last-used time and deleting expired sessions, which are bookkeeping."

## Routes and errors

| Method | Path | Operation ID | Access | Request body | Success status | Cookie on success | Error status | Error `detail` |
|---|---|---|---|---|---|---|---|---|
| `GET` | `/api/health` | `getHealth` | Public | | 200, as now | | | |
| `POST` | `/api/session` | `signIn` | Public | `{password}` | 204 | Set | 401 | `wrong_password` |
| `GET` | `/api/session` | `getSession` | Signed in | | 204 | | 401 | `not_signed_in` |
| `DELETE` | `/api/session` | `signOut` | Signed in | | 204 | Cleared | 401 | `not_signed_in` |
| `GET` | UI files, when `UI_DIR` is set | | Public | | 200, the file | | 404 | |

`signOut` still answers 204 if another request deletes the session after its sign-in check has passed.

**Errors shared by all API routes**

| Status | `detail` | When |
|---|---|---|
| 403 | `wrong_origin` | A write whose `Origin` isn't exactly `APP_ORIGIN` |
| 422 | FastAPI's list of problems | The request body is malformed. Only `signIn` takes one |
| 500 | `internal_error` | Anything unexpected |

- **Signed in is the default.** Protected routes share one router whose dependency requires a session. Public routes go on a second router.
- With no cookie, the dependency answers 401 without using the database. Otherwise it opens its own short `Session`, calls `authenticate`, and commits before the route runs, so `last_used_at` is saved on reads too.
- **Cookie:** `runway_session`, with `Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age` of 30 days, no `Domain`.
- `password` is a `SecretStr`, so it can't show up in a `repr`. The route doesn't check its length; a short one is just wrong.
- Errors keep FastAPI's shape, `{"detail": "wrong_password"}`.

**One middleware** covers every response, UI files included:

1. Any method except `GET`, `HEAD` and `OPTIONS` needs an `Origin` header exactly equal to `APP_ORIGIN`. Otherwise it is 403 `wrong_origin`, before the route runs. A missing or `null` origin fails.
2. An unexpected error becomes 500 `internal_error`. The log gets its type and stack locations but not its message, because PostgreSQL's messages can quote a row, hashes included.
3. Every response, errors included, gets this `Content-Security-Policy`:
   `default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'`

`app.frontend("/", directory=ui_dir, fallback=None, check_dir=True)` is called in `lifespan`, after settings load. API routes match first, and the middleware's header reaches the UI files *(checked, FastAPI 0.168.3)*.

## Screens

| Screen | Contents | States |
|---|---|---|
| Loading | "Runway" | |
| Sign in | Labelled password field, "Sign in" button | Ready, busy (button disabled), "Wrong password.", "Can't reach the server. Try again." |
| Home | "Runway", "No accounts yet", "Sign out" button | Ready, busy, "Can't reach the server. Try again." |

- On load, `GET /api/session` chooses the screen. No router library.
- A 401 from `getSession` or `signOut` shows the sign-in screen. If the first call fails any other way, show the sign-in screen with the "Can't reach" message.
- For `signIn` and `signOut`, any answer except 204 or 401 shows "Can't reach the server. Try again."
- The password field is `type="password"` with `autocomplete="current-password"`, so password managers fill it in. It is a real form, so Enter submits. Errors use `role="alert"`.
- **Phone**, with one plain CSS file: no sideways scrolling at 320 px wide, buttons at least 44 px tall, and text fields at least 16 px so iOS doesn't zoom in.

## Edge cases

- **No password set yet:** sign-in answers `wrong_password`. The README says to run `make set-password` after the first `make dev`.
- **Two first-time runs at once:** the second hits the primary key and exits 2. Run it again.
- **Signing out twice, or from two tabs:** a later request with the dead cookie gets 401 from the dependency, and the UI shows the sign-in screen. Two at the same moment can both get 204, with one event.
- **Opened at `127.0.0.1` instead of `localhost`:** writes get 403. Use `localhost`.

## Acceptance tests

`db` tests run in `make test-db`, the rest in `make check`. `TestClient` needs an `https://` base URL, or it won't send back a `Secure` cookie. Database tests empty `users`, `sessions` and `audit_events` first, as the owner.

- **Routes and headers**
  - [ ] A test lists every route with `fastapi.routing.iter_route_contexts(app.routes)`, which includes routes from routers *(checked)*. Called without a cookie but with the right `Origin`, each answers 401 `not_signed_in` unless it is on the test's public list: `getHealth` and `signIn`. The public list must match real routes, and `signOut` must be found.
  - [ ] Every write route in the app answers 403 for a missing, `null` or different `Origin`.
  - [ ] `/docs`, `/redoc` and `/openapi.json` answer 404.
  - [ ] With `UI_DIR` set to a temporary folder, `/` loads signed out. `/`, a 401 and a 403 all carry the exact policy. A missing folder stops startup.
  - [ ] An error raised in a route gives 500 `internal_error` with the policy. The log has its type but not its message.
  - [ ] `APP_ORIGIN` accepts `https://runway.example.ts.net` and `http://localhost:5173`. It rejects `http://example.com`, a trailing slash, and an explicit default port without repeating the value.
- **Password command**
  - [ ] `db`: sets a password that then signs in. The table holds an Argon2 hash.
  - [ ] `db`: running it again ends every session, the old password fails and the new one works.
  - [ ] 14 characters, a non-ASCII character, and two entries that differ each exit 1 without repeating the password. 15 characters pass (`db`).
  - [ ] With no terminal and the password piped in, it exits 2. Run it with `start_new_session=True` and a timeout, because `getpass` opens `/dev/tty` first and would hang in a real terminal.
  - [ ] With an unreachable database, it exits 2 and prints only the error's type.
- **Sessions** (`db`)
  - [ ] Sign-in sets the cookie with exactly the attributes above, and `getSession` then answers 204. A wrong password gets 401 and no cookie.
  - [ ] The token isn't in the `sessions` table, only its hash.
  - [ ] A session works just before its 7-day and 30-day limits and fails at them. Using it through `GET /api/session` moves the 7-day limit but not the 30-day one.
  - [ ] Sign-out ends that session, and its old cookie gets 401. Another device's session still works.
  - [ ] Authenticate, delete the session elsewhere, then call `sign_out`: no new event.
  - [ ] Signing in deletes expired sessions, keeps live ones, and writes no event for the clean-up.
  - [ ] Reset first: a sign-in whose `Session` has already loaded the user waits for an uncommitted reset, then fails with the old password. The test keeps a reference to the loaded user. Otherwise SQLAlchemy drops the object, and the test passes without `populate_existing`.
  - [ ] Sign-in first: a reset waits for an uncommitted sign-in, then deletes its session.
- **Audit and grants** (`db`)
  - [ ] A `delete` event without a reason, or with a blank one, is refused by `record_event` and by the database. With a reason it is saved, and `verify-audit` passes.
  - [ ] First set, sign-in, sign-out, and a reset with one live session write exactly the events in the table. `verify-audit` then passes.
  - [ ] After all of those, no password, token or hash of either appears in any event or log line.
  - [ ] If the audit event can't be written, sign-in saves no session.
  - [ ] The grants map in `test_roles.py` includes both tables.
- **Screens** (Vitest)
  - [ ] 401 on load shows sign-in, and 204 shows home.
  - [ ] A wrong password and an unreachable server each show their own message.
- **End to end** (Playwright, built UI)
  - [ ] Sign in, reload and stay signed in, sign out, and see the sign-in page after another reload.
  - [ ] The page sends the policy, an injected inline script doesn't run, and the run above has no policy violations.
  - [ ] At 320 × 568, neither screen scrolls sideways, both buttons are at least 44 px tall, and the password field has text of at least 16 px and `autocomplete="current-password"`.
- **Manual**
  - [ ] `make set-password` shows nothing while you type.
  - [ ] In Chrome under `make dev`, a password manager offers to save and fill the password.

## Existing checks that change

Approved. Vite's `preview` script and settings also go, since sign-in would fail there.

| File | Change |
|---|---|
| `backend/tests/test_health.py` | `test_health_is_the_only_route` is replaced by the stricter route-list test |
| `backend/tests/db/test_roles.py` | `users` and `sessions` added to `EXPECTED_APP_GRANTS` |
| `backend/tests/core/test_audit.py` | `delete` added to the exact set of actions, and to the rule for which actions need a reason |
| `backend/tests/test_gitleaks.py` | The sample path `health.spec.ts` becomes `sign-in.spec.ts` |
| `frontend/src/App.test.tsx` | Tests of the health line are replaced by the screen tests |
| `frontend/e2e/health.spec.ts` | Replaced by `sign-in.spec.ts` |
| `frontend/playwright.config.ts` | Starts its own server on port 8001. `E2E_BASE_URL` goes away |
| `Makefile`, `e2e` target | Self-contained, as below |
| `.github/workflows/ci.yml`, `e2e` job | Gains the `db` job's PostgreSQL service and two database URLs. Loses its build and server steps |

**`make e2e`** needs the database container but not `make dev`:

1. Builds the UI, then sets up and migrates `runway_test` as `make test-db` does.
2. Runs `scripts/set_e2e_password.py`, which calls `set_password` with `E2E_PASSWORD`, a fixed value in the Makefile. It refuses any database whose name doesn't end in `_test`.
3. Runs Playwright through `with_test_database.py`. Its `webServer` starts the API with `UI_DIR` and `APP_ORIGIN=http://localhost:8001`, and never reuses a running server.

## What to keep after the merge

- **`docs/architecture.md`:** a short "Sign-in" section (sessions, the race, public routes, accepted gaps, what isn't audited), the two tables, the `delete` audit action, and FastAPI serving the UI. "No write without an event" in Standards gets the same exceptions as CLAUDE.md.
- **New ADR 0011, "Sign in with one password":** alternatives are passkeys now, and trusting the VPN alone.
- **`CLAUDE.md`:** the two reworded rules.
- **README:** `make set-password`, the new `make e2e`, and using `localhost` in Chrome or Firefox. **`.env.example`:** `APP_ORIGIN`.

## Open questions

None.
