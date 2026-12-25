# Spec 05a-3: API

Part 3 of 4 of [chunk 5a](05a-ledger-and-accounts.md) · Closest review: yes.

This file is deleted before the chunk merges into `main`, so code, comments, and docs never cite it.

Facts marked _(checked)_ were tried on PostgreSQL 18, or tried or read in the installed libraries, on 2026-12-24.

## What this part covers

- **Builds:** `listAccounts` and `createAccount`, the `Idempotency-Key` header, and the regenerated TypeScript client.
- **Out of scope:**
  - Any screen, and serving the UI's pages (part 4).
  - An endpoint that lists categories, and any route for transactions or for renaming an account (5b).

**Relies on part 2**, which owns these:

- `finance.core.ledger`: `AccountType`, `MONEY_ACCOUNT_TYPES` (checking, savings, credit card, cash, loan), and `MAX_AMOUNT` (`1_000_000_000_000` cents).
- `finance.services.accounts`:
  - `create_account(session, *, name: str, account_type: AccountType, opening: OpeningBalance | None, actor, now, correlation_id) -> AccountSummary`
  - `list_balances(session, *, as_of: date) -> list[AccountBalance]`, already in display order
  - `OpeningBalance(balance: Money, on: date)`, `AccountSummary(id, name, type)`, `AccountBalance(account, balance)`
  - `AccountNameTakenError`, after which the caller must roll back
- `finance.services.idempotency`:
  - `run_once(session, *, key: UUID, operation: str, request: str, now: datetime, write: Callable[[], str]) -> str`. It must come before any other statement in the request's transaction. A replay returns the stored response without calling `write`.
  - `IdempotencyKeyReusedError`
- Services never commit. The route commits. A rollback removes the key with the change, so the same key can be used again, even with a corrected body.

**Relies on part 1** for the four tables, the seeded Opening Balances account and starter categories, and the `clean_ledger` test fixture.

## Decisions

| Question                     | Decision                                      | Why                                                               |
| ---------------------------- | --------------------------------------------- | ----------------------------------------------------------------- |
| Which sign does the API use? | The ledger's: a card with $40 owed is `-4000` | One convention everywhere. Only the form converts                 |
| Who supplies today's date?   | The browser sends `as_of`                     | The server runs in UTC, which is already tomorrow on a US evening |

## HTTP interface

Both routes are in `finance.api.accounts`, on the protected router.

| Method | Path                             | Operation ID    | Success |
| ------ | -------------------------------- | --------------- | ------- |
| `GET`  | `/api/accounts?as_of=2026-12-24` | `listAccounts`  | 200     |
| `POST` | `/api/accounts`                  | `createAccount` | 201     |

**`listAccounts` response.** `as_of` is required.

```json
{
  "as_of": "2026-12-24",
  "accounts": [
    {
      "id": 21,
      "name": "Everyday",
      "type": "checking",
      "balance": { "amount": 123456, "currency": "USD" }
    },
    {
      "id": 22,
      "name": "Visa",
      "type": "credit_card",
      "balance": { "amount": -4000, "currency": "USD" }
    }
  ]
}
```

**`createAccount` request**, with an `Idempotency-Key` header. All three fields are required; `opening_balance` may be null.

```json
{
  "name": "Visa",
  "type": "credit_card",
  "opening_balance": {
    "balance": { "amount": -4000, "currency": "USD" },
    "date": "2026-12-24"
  }
}
```

**Response:** `{"id": 22, "name": "Visa", "type": "credit_card"}`. It has no balance, because a balance needs an `as_of`. The UI reloads the list.

**Validation:**

- `name`: surrounding whitespace is stripped, then 1 to 100 characters, none in Unicode category Cc (control characters).
- `type`: one of the five money account types.
- `amount`: a strict integer within ±`MAX_AMOUNT`. `12.0`, `"12"`, and `true` are refused. The limit is for requests only: a balance in a response is a sum and can be larger.
- `currency`: only `USD`; anything else answers 422. The request model can't use the `Currency` enum, because its test-only `XTS` would pass and then break the database check, a 500.
- `date` and `as_of`: only the text `YYYY-MM-DD`, from 1970-01-01 to 2100-12-31. Both use one type, `CalendarDate`, whose `BeforeValidator` checks the text. Without it Pydantic takes `0`, `"86400"`, and `as_of=1766534400` as dates _(checked)_. The range catches a half-typed year such as 0024.
- A future `date` is allowed, although the form refuses one. The server runs in UTC, so today's date for a user ahead of UTC can look like tomorrow's. Only the browser knows the user's date.
- Unknown fields are refused.

**Errors:** as in the sign-in chunk, 401 `not_signed_in`, 403 `wrong_origin`, and 500 `internal_error`, plus:

| Status | `detail`                 | When                                                   |
| ------ | ------------------------ | ------------------------------------------------------ |
| 409    | `account_name_taken`     | A money account has this name, ignoring case           |
| 409    | `idempotency_key_reused` | The key was saved with a different request             |
| 422    | FastAPI's list           | Bad input, or a missing or malformed `Idempotency-Key` |

**The key** is a UUID the browser makes. `finance.api.idempotency` defines `IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]`, and every write route takes one. Keys are global, because there is one user. `createAccount` has no path parameters, so it passes `body.model_dump_json()` as `request`. Whitespace and key order in the original JSON then don't matter.

**The answer** takes one path, first time or replay. `write` returns the response model's `model_dump_json()`. The route passes what `run_once` returns to the model's `model_validate_json` and returns the result, so a replay also answers 201.

A deploy that changes a request or response shape between a write and its retry could make the retry fail. It still can't save twice, so this is accepted.

## TypeScript client

Run `make api-types` and commit `frontend/openapi.json` and `frontend/src/api/schema.d.ts`. `make check` fails if they are out of date.

## Acceptance tests

Numbers are shared with the other parts, so this list has gaps. Tests with a database are marked `db` and use `clean_ledger`, which empties the ledger and keeps the seed rows.

**Accounts and idempotency (`tests/db/test_accounts.py`, `tests/db/test_idempotency.py`)**

- **6.** Over HTTP, checking with `123456`, a card with `-4000`, and a loan with `-2500000` are listed in that order with those balances. The test adds them in the reverse order, so sorting by ID would fail. The day before the opening date, all three show 0.
- **8.** In `tests/test_routes.py`, without a database: with `require_session` overridden, every write route except `signIn` and `signOut` answers 422 naming the `Idempotency-Key` header when it is missing.
- **9.** A map of sample requests covers every write route except those two, and a route missing from the map fails the test. Each sample is sent twice with one key. Both answers match, status included, and the second adds no rows to any table, `audit_events` included.
- **10.** The same key with a different body answers 409 `idempotency_key_reused` and saves nothing.
- **12.** With "Visa" saved, "VISA" is refused with `account_name_taken` and leaves no key behind. The same key with a new name then works.
- **14.** If the second event fails, the answer is 500 and no new account, transaction, entry, key, or event remains. The test uses `monkeypatch` to make `finance.services.ledger.record_event` raise `AuditWriteError`. The account's event goes through `finance.services.accounts.record_event`, so it is still written first. Both modules must import `record_event` by name, as `services/sessions.py` does.
- **15.** `createAccount` answers 422 for `12.0`, an amount past the limit, `EUR`, `XTS`, a blank name, a name with a NUL character, type `expense`, and the dates `0`, `"86400"`, and year 0024. `listAccounts` answers 422 for `as_of=1766534400` and for year 0024.

- **16b.** `listAccounts` returns neither the Opening Balances account nor any starter category. (16a, in part 1, checks that they exist.)

## Docs to update

- **`docs/architecture.md`:** under Ledger, that `as_of` comes from the browser; in the Idempotency section part 2 added, that every write route takes the key in the `Idempotency-Key` header.
