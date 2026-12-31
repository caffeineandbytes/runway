"""Listing money accounts with their balances, and adding one."""

import re
import unicodedata
from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
)

from finance.api.auth import require_session, session_factory
from finance.api.idempotency import IdempotencyKey
from finance.core.audit import Actor, ActorType
from finance.core.ledger import MAX_AMOUNT, AccountType
from finance.core.money import Currency, Money
from finance.services import accounts
from finance.services.idempotency import IdempotencyKeyReusedError, run_once
from finance.services.sessions import SignedIn

router = APIRouter()

# Validators here raise fixed text, because a 422 answer includes it and must never repeat
# what was sent.


def _refuse_control_characters(name: str) -> str:
    if any(unicodedata.category(character) == "Cc" for character in name):
        raise ValueError("must not contain control characters")
    return name


def _require_date_text(value: object) -> str:
    """Pydantic alone would also take a number, or text holding one, as a timestamp."""
    # Not \d, which matches digits from other scripts too.
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        raise ValueError("must be a date written as YYYY-MM-DD")
    return value


# Pydantic refuses lone surrogates itself.
AccountName = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(_refuse_control_characters),
]

# For requests only: it takes nothing but text, so a response built from a date would fail.
# The range catches a half-typed year, such as 0024.
CalendarDate = Annotated[
    date,
    Field(ge=date(1970, 1, 1), le=date(2100, 12, 31)),
    BeforeValidator(_require_date_text),
]

# A type statement, so the generated client gives it a name.
type MoneyAccountType = Literal["checking", "savings", "credit_card", "cash", "loan"]


class MoneyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    amount: Annotated[int, Field(strict=True, ge=-MAX_AMOUNT, le=MAX_AMOUNT)]
    # Not the Currency enum: it also has a test-only currency.
    currency: Literal["USD"]


class OpeningBalanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    balance: MoneyRequest
    date: CalendarDate


class CreateAccountRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: AccountName
    type: MoneyAccountType
    opening_balance: OpeningBalanceRequest | None


class MoneyResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    # No limit: a balance is a sum, so it can be past MAX_AMOUNT.
    amount: int
    currency: Literal["USD"]


class AccountResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    type: MoneyAccountType


class AccountBalanceResponse(BaseModel):
    id: int
    name: str
    type: MoneyAccountType
    balance: MoneyResponse


class AccountListResponse(BaseModel):
    as_of: date
    accounts: list[AccountBalanceResponse]


class CreateAccountConflict(BaseModel):
    detail: Literal["account_name_taken", "idempotency_key_reused"]


@router.get("/accounts", operation_id="listAccounts")
def list_accounts(as_of: CalendarDate, request: Request) -> AccountListResponse:
    with session_factory(request)() as session:
        balances = accounts.list_balances(session, as_of=as_of)
    return AccountListResponse(
        as_of=as_of, accounts=[_account_balance_response(item) for item in balances]
    )


@router.post(
    "/accounts",
    operation_id="createAccount",
    status_code=201,
    responses={409: {"model": CreateAccountConflict}},
)
def create_account(
    body: CreateAccountRequest,
    key: IdempotencyKey,
    signed_in: Annotated[SignedIn, Depends(require_session)],
    request: Request,
) -> AccountResponse:
    now = datetime.now(UTC)
    with session_factory(request)() as session:

        def write() -> str:
            created = accounts.create_account(
                session,
                name=body.name,
                account_type=AccountType(body.type),
                opening=_opening_balance(body.opening_balance),
                actor=Actor(ActorType.USER, str(signed_in.user_id)),
                now=now,
                correlation_id=uuid4(),
            )
            return AccountResponse.model_validate(created).model_dump_json()

        try:
            response = run_once(
                session,
                key=key,
                operation="createAccount",
                request=body.model_dump_json(),
                now=now,
                write=write,
            )
        except accounts.AccountNameTakenError as error:
            session.rollback()
            raise HTTPException(status_code=409, detail="account_name_taken") from error
        except IdempotencyKeyReusedError as error:
            session.rollback()
            raise HTTPException(status_code=409, detail="idempotency_key_reused") from error
        session.commit()
    # The same path for a first answer and a repeated one, so they can't differ.
    return AccountResponse.model_validate_json(response)


def _opening_balance(opening: OpeningBalanceRequest | None) -> accounts.OpeningBalance | None:
    if opening is None:
        return None
    balance = Money(opening.balance.amount, Currency(opening.balance.currency))
    return accounts.OpeningBalance(balance, opening.date)


def _account_balance_response(item: accounts.AccountBalance) -> AccountBalanceResponse:
    account = AccountResponse.model_validate(item.account)
    return AccountBalanceResponse(
        id=account.id,
        name=account.name,
        type=account.type,
        balance=MoneyResponse.model_validate(item.balance),
    )
