"""Money accounts: adding them, and their balances."""

from dataclasses import dataclass
from datetime import date, datetime
from uuid import UUID

from psycopg import errors
from sqlalchemy import BigInteger, case, cast, func, insert, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from finance.core.audit import Actor, AuditAction, snapshot_time
from finance.core.dates import require_date
from finance.core.ledger import (
    MONEY_ACCOUNT_TYPES,
    AccountType,
    NewEntry,
    TransactionStatus,
    check_limit,
)
from finance.core.money import Currency, Money
from finance.db.audit import record_event
from finance.db.ledger import Account, Entry, Transaction
from finance.services.ledger import insert_transaction, record_transaction_created, require_usd

# The order accounts are listed in.
TYPE_ORDER = {
    AccountType.CHECKING: 1,
    AccountType.SAVINGS: 2,
    AccountType.CASH: 3,
    AccountType.CREDIT_CARD: 4,
    AccountType.LOAN: 5,
}


class AccountNameTakenError(Exception):
    """Another money account has this name. The caller must roll back."""


@dataclass(frozen=True, slots=True)
class OpeningBalance:
    """An account's balance at the end of a day. Negative when money is owed."""

    balance: Money
    on: date

    def __post_init__(self) -> None:
        """Raise TypeError for a balance that isn't Money, or a datetime."""
        if type(self.balance) is not Money:
            raise TypeError("balance must be Money")
        require_date(self.on, "on")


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
    if account_type not in MONEY_ACCOUNT_TYPES:
        raise ValueError("not a money account type")
    # Checked here because PostgreSQL's error for a rejected row quotes the whole row.
    if not name.strip():
        raise ValueError("an account needs a name")
    if opening is not None and opening.balance.amount == 0:
        opening = None  # A zero balance adds no transaction.
    if opening is not None:
        # Checked before the account goes in, so a refusal leaves nothing behind.
        require_usd(opening.balance)
        check_limit(opening.balance)

    # Every row goes in before the first event, because writing an event locks the audit
    # log, and the ledger is always locked before it.
    account_id = _insert_account(session, name, account_type, now)
    transaction_id = None
    if opening is not None:
        transaction_id = _insert_opening_balance(session, account_id, opening, now)

    record_event(
        session,
        actor=actor,
        action=AuditAction.CREATE,
        record_type="accounts",
        record_id=str(account_id),
        before=None,
        after={
            "type": account_type.value,
            "name": name,
            "currency": Currency.USD.value,
            "created_at": snapshot_time(now),
        },
        reason=None,
        correlation_id=correlation_id,
        occurred_at=now,
    )
    if transaction_id is not None:
        record_transaction_created(
            session, transaction_id, actor=actor, now=now, correlation_id=correlation_id
        )
    return AccountSummary(id=account_id, name=name, type=account_type)


def list_balances(session: Session, *, as_of: date) -> list[AccountBalance]:
    """Every money account and its balance at the end of as_of. Pending transactions count."""
    require_date(as_of, "as_of")
    entries_total = (
        select(func.coalesce(func.sum(Entry.amount), 0))
        .join(Transaction, Transaction.id == Entry.transaction_id)
        .where(
            Entry.account_id == Account.id,
            Entry.entry_date <= as_of,
            Transaction.voided_at.is_(None),
        )
        .correlate(Account)
        .scalar_subquery()
    )
    rows = session.execute(
        # The cast is because PostgreSQL's sum of bigints is a numeric, not an integer.
        select(
            Account.id,
            Account.name,
            Account.type,
            Account.currency,
            cast(entries_total, BigInteger),
        )
        .where(Account.type.in_(MONEY_ACCOUNT_TYPES))
        .order_by(case(TYPE_ORDER, value=Account.type), func.lower(Account.name), Account.id)
    )
    return [
        AccountBalance(
            account=AccountSummary(id=account_id, name=name, type=AccountType(type_)),
            balance=Money(cents, Currency(currency)),
        )
        for account_id, name, type_, currency, cents in rows
    ]


def _insert_account(session: Session, name: str, account_type: AccountType, now: datetime) -> int:
    try:
        # Not session.add and flush: after a failed flush, the session's next error would
        # repeat PostgreSQL's message, which quotes the name.
        return session.execute(
            insert(Account)
            .values(type=account_type.value, name=name, currency=Currency.USD.value, created_at=now)
            .returning(Account.id)
        ).scalar_one()
    except IntegrityError as error:
        cause = error.orig
        if (
            isinstance(cause, errors.UniqueViolation)
            and cause.diag.constraint_name == "uq_accounts_money_account_name"
        ):
            # `from None`: PostgreSQL's own message quotes the name.
            raise AccountNameTakenError("another account has this name") from None
        raise


def _insert_opening_balance(
    session: Session, account_id: int, opening: OpeningBalance, now: datetime
) -> int:
    opening_balances_id = session.execute(
        select(Account.id).where(Account.type == AccountType.OPENING_BALANCE.value)
    ).scalar_one()
    return insert_transaction(
        session,
        description="Opening balance",
        status=TransactionStatus.POSTED,
        entries=[
            NewEntry(account_id, opening.balance, opening.on),
            NewEntry(opening_balances_id, -opening.balance, opening.on),
        ],
        now=now,
    )
