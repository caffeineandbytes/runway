"""Money accounts: adding them, and their balances."""

from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from sqlalchemy.orm import Session

from finance.core.audit import Actor
from finance.core.ledger import AccountType
from finance.core.money import Money


class AccountNameTakenError(Exception):
    """Another money account has this name. The caller must roll back."""


@dataclass(frozen=True, slots=True)
class OpeningBalance:
    """An account's balance at the end of a day. Negative when money is owed."""

    balance: Money
    on: date


@dataclass(frozen=True, slots=True)
class AccountSummary:
    id: int
    name: str
    type: AccountType


@dataclass(frozen=True, slots=True)
class AccountBalance:
    account: AccountSummary
    balance: Money


def create_account(  # noqa: PLR0913 - every argument is required, by design
    session: Session,
    *,
    name: str,
    account_type: AccountType,
    opening: OpeningBalance | None,
    actor: Actor,
    now: datetime,
    correlation_id: UUID,
) -> AccountSummary:
    """Add a money account, with its opening balance if it has one."""
    raise NotImplementedError


def list_balances(session: Session, *, as_of: date) -> list[AccountBalance]:
    """Every money account and its balance at the end of as_of."""
    raise NotImplementedError
