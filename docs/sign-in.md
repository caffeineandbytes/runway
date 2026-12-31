# Sign-in

Part of the [architecture](architecture.md).

One user, one password. `make set-password` on the server stores it as an Argon2 hash. Running it again is the recovery path: it replaces the password and signs out every device.

## Signing in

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

## Every request after that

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

## Setting or resetting the password

Setting it the first time and resetting it are the same command. The first time, there is no old hash or session to replace.

```mermaid
sequenceDiagram
  actor You
  participant C as make set-password
  participant D as PostgreSQL

  You->>C: Type the new password twice, hidden
  C->>C: At least 15 allowed characters, and both match?
  Note over C: If not, stop. Nothing changes
  C->>C: Hash it with Argon2
  C->>D: Lock the user, so no sign-in can overlap
  C->>D: Save the new hash
  C->>D: Delete every session
  C->>D: Add audit events
  C->>D: Commit all of it together
  C-->>You: Password set. All devices are signed out
```

## Rules

- **Sessions:** each signed-in device has a row in `sessions` and a random token in its cookie. The table holds only the token's hash. A session ends 30 days after sign-in or 7 days after its last use, whichever comes first.
- **Signing out** deletes the row, so a copy of the cookie stops working too.
- **Every route needs a session** unless it is on the public router in `api/app.py`: only `getHealth` and `signIn`. The built UI's files are public too. A test lists every route and checks this.
- **Cross-site requests:** the cookie is `SameSite=Strict`, and every write must come from exactly `APP_ORIGIN`. No token is needed.
- **One middleware** checks the origin, turns unexpected errors into a 500 without logging their message, and adds the security headers to every response: the content security policy, `nosniff`, and a `same-origin` referrer policy. Not `no-referrer`, which can make browsers send `Origin: null` on the app's own writes.
- **Signing in while the password is being reset:** both lock the `users` row first and hold it until they commit. If the reset is first, sign-in then reads the new hash and the old password fails. If sign-in is first, the reset then deletes the session it made.
- **Lock order:** `users`, then `sessions`, then the audit log. Finish all deletes before the first `record_event`.
- **Not audited:** a session's last-used time, and deleting expired sessions. A failed sign-in changes nothing, so it isn't audited either.

## Accepted gaps

- No rate limiting. A long password and a private VPN make guessing impractical, but someone on the VPN could slow sign-in by flooding it.
- `make set-password` can't tell a long password from a good one.
- Recovery needs a shell on the server. An unlocked, signed-in device has full access until its session ends or the password is reset.
- Someone who takes over the API process could replace the password hash. They could already read all the data.
- `make dev` doesn't send the content security policy, because Vite's live reload needs inline scripts. The end-to-end tests use the built UI, which does.
- Safari may refuse the `Secure` cookie on `http://localhost`. Develop in Chrome or Firefox.
- A lone surrogate in the sign-in password answers 500, because argon2 can't encode it.
- A 422 can repeat a field name the client sent, in `loc`, so never log 422 bodies.
