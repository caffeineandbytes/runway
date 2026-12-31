# Spec 05a-3: API

Part 3 of 4 of [chunk 5a](05a-ledger-and-accounts.md) · Closest review: yes.

This file is deleted before the chunk merges into `main`, so code, comments, and docs never cite it.

Facts marked _(checked)_ were tried on PostgreSQL 18, or tried or read in the installed libraries, on 2026-12-24 or 2026-12-29.

## What this part covers

- **Builds:** `listAccounts` and `createAccount`, the `Idempotency-Key` header, an app-wide handler for 422 answers, and the regenerated TypeScript client.
- **Out of scope:**
  - Any screen, and serving the UI's pages (part 4).
  - An endpoint that lists categories, and any route for transactions (5b).
  - Renaming an account, changing its opening balance, or removing it (5c).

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

**Models.** Their names appear in the generated client:

| Name                     | Fields                                                                             |
| ------------------------ | ---------------------------------------------------------------------------------- |
| `CreateAccountRequest`   | `name`, `type: MoneyAccountType`, `opening_balance: OpeningBalanceRequest \| None` |
| `OpeningBalanceRequest`  | `balance: MoneyRequest`, `date`                                                    |
| `MoneyRequest`           | `amount`, within the limit, and `currency: Literal["USD"]`                         |
| `AccountResponse`        | `id`, `name`, `type: MoneyAccountType`                                             |
| `AccountListResponse`    | `as_of: date`, `accounts: list[AccountBalanceResponse]`                            |
| `AccountBalanceResponse` | `id`, `name`, `type: MoneyAccountType`, `balance: MoneyResponse`                   |
| `MoneyResponse`          | `amount`, with no limit, and `currency: Literal["USD"]`                            |
| `CreateAccountConflict`  | `detail: Literal["account_name_taken", "idempotency_key_reused"]`                  |

`MoneyAccountType` is `type MoneyAccountType = Literal["checking", "savings", "credit_card", "cash", "loan"]`. Written as a `type` statement, it gets its own name in the client _(checked)_. Requests and responses share it and `Literal["USD"]`, so the client never offers `expense` or `opening_balance` as a type, or `XTS` as a currency. Money has two models because only requests have the `MAX_AMOUNT` limit.

**Validation:**

- `name`: surrounding whitespace is stripped, then 1 to 100 characters, none in Unicode category Cc (control characters) or Cs (surrogates).
- `type`: a `MoneyAccountType`.
- `amount`: a strict integer within ±`MAX_AMOUNT`. `12.0`, `"12"`, and `true` are refused. The limit is for requests only: a balance in a response is a sum and can be larger.
- `currency`: only `USD`; anything else answers 422. The models can't use the `Currency` enum: in a request, its test-only `XTS` would pass and then break the database check, a 500.
- `date` and `as_of`: only the text `YYYY-MM-DD`, from 1970-01-01 to 2100-12-31. Both use one type, `CalendarDate`, whose `BeforeValidator` checks the text. Without it Pydantic takes `0`, `"86400"`, and `as_of=1766534400` as dates _(checked)_. The check matches ASCII digits only (`[0-9]`), because Python's `\d` also matches digits from other scripts _(checked)_. The range catches a half-typed year such as 0024. `CalendarDate` is for requests only: its validator accepts only text, so a response built from a `date` would fail _(checked)_.
- A future `date` is allowed, although the form refuses one. The server runs in UTC, so today's date for a user ahead of UTC can look like tomorrow's. Only the browser knows the user's date.
- Unknown fields in the request body are refused, in nested objects too. Unknown query parameters are ignored.

**Errors:** as in the sign-in chunk, 401 `not_signed_in`, 403 `wrong_origin`, and 500 `internal_error`, plus:

| Status | `detail`                 | When                                                   |
| ------ | ------------------------ | ------------------------------------------------------ |
| 400    | FastAPI's text           | A body that can't be read (see below)                  |
| 409    | `account_name_taken`     | A money account has this name, ignoring case           |
| 409    | `idempotency_key_reused` | The key was saved with a different request             |
| 422    | A list of errors         | Bad input, or a missing or malformed `Idempotency-Key` |

**The 409s are declared** on `createAccount` with `responses={409: {"model": CreateAccountConflict}}`, so the client can compare `error.detail` with either value, and a misspelled one doesn't compile _(checked)_. 400, 401, 403, and 500 stay undeclared, as on the session routes.

**A body that can't be read:** most invalid UTF-8, a number of more than 4,300 digits, or extreme nesting gets FastAPI's own 400, "There was an error parsing the body" _(checked)_. Accepted. Other malformed JSON gets a 422 of type `json_invalid` _(checked)_.

**422 answers** come from one `RequestValidationError` handler in `finance.api.errors`, which `create_app` adds for every route, sign-in included:

```json
{ "detail": [{ "type": "string_too_short", "loc": ["body", "name"], "msg": "String should have at least 1 character" }] }
```

- Each error has only `type`, `loc`, and `msg`. FastAPI's default adds `input` and `ctx`, which repeat names and amounts. The generated client still lists both as optional on `ValidationError`, although the handler never sends them _(checked)_. Accepted.
- The JSON is ASCII-escaped (`json.dumps` with its default `ensure_ascii`), and `allow_nan=False` means it can never hold a `NaN`. Starlette's `JSONResponse` can't encode `NaN`, `Infinity`, `1e400`, or a lone surrogate, so repeating one is a 500. `POST /api/session` with `{"password": NaN}` does that today _(checked)_.
- A lone surrogate in the sign-in password still answers 500. It passes validation, and then argon2 can't encode it _(checked)_. Accepted, and not fixed here.
- **Rule: `msg` never repeats a value.** A custom validator raises fixed text, never the value. Pydantic's own messages for the types used here state the rule, not the value _(checked)_, with one exception: a malformed UUID's message quotes one character of the key. Accepted. A discriminated union's message quotes the tag it was sent _(checked)_, so a request model can't use one.
- `loc` names the field, so for an unknown field it repeats the name the client sent. Accepted.

**The key** is a UUID the browser makes. `finance.api.idempotency` defines `IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]`, and every write route takes one. Keys are global, because there is one user. `createAccount` has no path parameters, so it passes `body.model_dump_json()` as `request`. Whitespace and key order in the original JSON then don't matter.

**The steps of `createAccount`:**

1. `require_session` finds the user, in a database session of its own that it commits. The route takes its `SignedIn` as `signed_in`.
2. The route opens a second session with `session_factory`. `run_once` is the first statement in it.
3. `write` calls `create_account` with the actor `Actor(ActorType.USER, str(signed_in.user_id))`.
4. The route commits, then answers. A failed commit therefore can't answer 201.
5. `AccountNameTakenError` and `IdempotencyKeyReusedError` each roll back and answer their 409.

**The answer** takes one path, first time or replay. `write` returns the response model's `model_dump_json()`. The route passes what `run_once` returns to the model's `model_validate_json` and returns the result, so a replay also answers 201.

A deploy that changes a request or response shape between a write and its retry could make the retry fail. It still can't save twice, so this is accepted.

## TypeScript client

Run `make api-types` and commit `frontend/openapi.json` and `frontend/src/api/schema.d.ts`. `make check` fails if they are out of date.

## Acceptance tests

Numbers are shared with the other parts, so this list has gaps. Tests with a database are marked `db`.

**Fixtures for the HTTP tests with a database.** All but `signed_in_device` exist:

- `clean_ledger` empties the ledger and the idempotency keys, and keeps the seed rows. It doesn't empty `audit_events`.
- `new_device` makes a browser that isn't signed in. It uses `clean_sign_in`, which empties `users`, `sessions`, and `audit_events`.
- To sign in: `save_password(app_sessions, OLD_PASSWORD)`, then `signed_in_token(device, OLD_PASSWORD)`, both from `sign_in_support.py`. The device keeps the cookie. A new fixture in `tests/db/conftest.py`, `signed_in_device`, does both, and both test files use it.
- Both steps write audit events, so tests 9 and 14 compare row counts with those taken after sign-in, not with zero. `count_rows` is in `ledger_support.py`.

**The route list.** Tests 8 and 9 both need it, but `tests/db` can't import it from `tests/test_routes.py`: Ruff bans `..` imports, and basedpyright can't resolve `from tests.test_routes import` _(checked)_. So, with no change to either's settings _(checked)_:

- `RouteCall`, `every_route`, and `READ_METHODS` move unchanged from `tests/test_routes.py` to a new `tests/route_support.py`. `test_routes.py` imports them with `from .route_support import`.
- `tests/conftest.py` imports them the same way and adds the fixture `keyed_write_routes`, a `Callable[[FastAPI], list[tuple[str, str, str]]]`. It returns the operation ID, method, and path of every write route except `signIn` and `signOut`. It fails on a write route that has no operation ID, rather than skipping it. Pytest gives it to both files, and the plain tuple means neither needs to import a type.

**With a database (`tests/db/test_accounts.py` for 6, 6a, 12, and 14; `tests/db/test_idempotency.py` for 9 and 10)**

- **6.** Over HTTP, checking accounts "alpha" with `123456` and "Beta" with none, savings with `500000`, cash with `2000`, a card with `-4000`, and a loan with `-2500000` are listed in that order with those balances. Each `createAccount` answers 201 with exactly `id`, `name`, and `type`. The first name is sent as `"  alpha "` and comes back as `"alpha"`. The test compares the complete list, so the Opening Balances account or a starter category in it would fail. It adds the six in the reverse order, so sorting by ID would fail, and so would a name order that puts capitals first. The day before the opening date, all six show 0.
- **6a.** The audit event for an account added over HTTP names the signed-in user: `actor_type` is `user`, and `actor_id` is the ID in `users`.
- **9.** The keys of a map of sample requests must equal the operation IDs from `keyed_write_routes`, so a missing route, a stale entry, or an empty route list fails the test. Each sample is sent twice with one key. The first answer is 2xx (201 for `createAccount`), and the first send adds exactly one `idempotency_keys` row. Both answers match, status included, and the second adds no rows to any table, `audit_events` included.
- **10.** The same key with a different body answers 409 `idempotency_key_reused` and saves nothing.
- **12.** With "Visa" saved, "VISA" is refused with `account_name_taken` and leaves no key behind. The same key with a new name then works.
- **14.** If the second event fails, the answer is 500 and the counts of accounts, transactions, entries, keys, and events are what they were after sign-in. The test uses `monkeypatch` to make `finance.services.ledger.record_event` raise `AuditWriteError`. The account's event goes through `finance.services.accounts.record_event`, so it is still written first. Both modules must import `record_event` by name, as `services/sessions.py` does.

**Without a database (`tests/test_routes.py`)**, with `require_session` overridden through `app.dependency_overrides`:

- **8.** `keyed_write_routes` includes `createAccount`. Every route in `keyed_write_routes` answers 422 with an error whose `loc` is `["header", "Idempotency-Key"]` when the header is missing.
- **15.** Each case starts from one valid request, changes one thing, and gets a 422 whose only error has a `loc` naming that field:
  - **`createAccount`:**
    - amount: `12.0`, `NaN`, and one past the limit in each direction
    - currency: `XTS`
    - name: blank, one of 101 characters, one with a NUL character, and one with a lone surrogate
    - type: `expense`
    - date: `0`, `"86400"`, year 0024, and `2101-01-01`
    - an unknown field, at the top level, in `opening_balance`, and in its `balance`
    - a malformed `Idempotency-Key`
  - **`listAccounts`:** `as_of=1766534400`, year 0024, and `2101-01-01`.
  - **Sign-in:** a `NaN` password answers 422 in the handler's shape, not 500.
  - **No repeated input:** the name "Quokka" followed by a NUL, the amount `1000000000001`, and the date `"86400"` are each refused. Each error has exactly `type`, `loc`, and `msg`. `Quokka`, `1000000000001`, and `86400` are each absent from their response's text.

  `NaN` and the surrogate must be sent as raw JSON text (`content=`) with `Content-Type: application/json`, because the test client's `json=` refuses to encode them _(checked)_. Without that header FastAPI doesn't parse the body, and the error's `loc` is only `["body"]` _(checked)_. Write the surrogate as the escape `\ud800`.

## Docs to update

- **`docs/architecture.md`:**
  - Under Ledger, that `as_of` comes from the browser.
  - In the Idempotency section part 2 added, that every write route takes the key in the `Idempotency-Key` header.
  - On validation errors:
    - A 422 holds only `type`, `loc`, and `msg`, and `msg` never repeats a submitted value.
    - Custom validators raise fixed text.
    - Request models use no discriminated unions, because their errors quote the input.
    - Two accepted exceptions: a malformed UUID's `msg` quotes one character of it, and `loc` repeats the name of an unknown field.
- **`docs/sign-in.md`:** under Accepted gaps, replace the line saying a 422 repeats a malformed sign-in body, which the handler makes untrue. The new line says that a lone surrogate in the sign-in password answers 500, because argon2 can't encode it. Keep the rule never to log 422 bodies, because `loc` can repeat a field name the client sent.
