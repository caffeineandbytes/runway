# 0011. Sign in with one password

**Status:** Accepted · **Date:** 2026-12-23

## Context

The app has one user and runs on a home server, reachable only over a private VPN ([0005](0005-single-user-on-a-private-network.md)). It will hold a full financial history, so being on the VPN shouldn't be enough to open it. The user also needs a way back in that doesn't depend on email or another service.

## Decision

- **One strong password**, at least 15 characters, stored only as an Argon2 hash. There are no rules about digits or symbols.
- **`make set-password` on the server** sets it. Running it again is the recovery path: it replaces the password and signs out every device.
- **Sessions are rows in PostgreSQL.** The browser holds a random token in a cookie, and the table holds only its hash, so a session can be ended at once.
- **Creating a session is separate from checking a password**, so another way to sign in can be added later without changing sessions.

## Alternatives considered

- **Passkeys now:** Nothing to remember, and they can't be phished. But a passkey is tied to the site's address, which isn't chosen until deployment, and losing every device would still need a recovery path. They can be added beside the password later.
- **Trusting the VPN alone:** Nothing to build. Any device on the VPN, or anyone holding an unlocked one, could then read and change everything, and the audit log couldn't say who made a change.

## Consequences

- Recovery needs a shell on the server.
- There is no rate limiting. That is acceptable for a long password on a private network, and should be reconsidered if the app is ever reachable from the internet.
- Every request from a signed-in device reads the database once to check its session.
