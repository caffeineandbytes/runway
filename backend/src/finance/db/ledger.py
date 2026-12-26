"""The ledger's tables: accounts, transactions, and entries.

Their check constraints, and the check that a transaction's entries are complete and sum to
zero, are only in the migrations.
"""

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    Text,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from finance.db.base import Base


class Account(Base):
    """A money account, a category, or the Opening Balances account."""

    __tablename__ = "accounts"
    __table_args__ = (
        Index(
            "uq_accounts_money_account_name",
            text("lower(name)"),
            unique=True,
            postgresql_where=text("type IN ('checking', 'savings', 'credit_card', 'cash', 'loan')"),
        ),
        Index(
            "uq_accounts_one_opening_balance",
            "type",
            unique=True,
            postgresql_where=text("type = 'opening_balance'"),
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    type: Mapped[str] = mapped_column(Text)
    name: Mapped[str] = mapped_column(Text)
    currency: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Transaction(Base):
    """Two or more entries that sum to zero. Its dates are on its entries."""

    __tablename__ = "transactions"

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    # Untrusted text. Never log it.
    description: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    # How many entries it has. The database rejects a commit where the number differs.
    entry_count: Mapped[int] = mapped_column(SmallInteger)
    # The voided transaction this one replaces.
    replaces_id: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("transactions.id"), unique=True
    )
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Entry(Base):
    """An amount moved into an account (positive) or out of it (negative)."""

    __tablename__ = "entries"
    __table_args__ = (Index("ix_entries_account_id_entry_date", "account_id", "entry_date"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    transaction_id: Mapped[int] = mapped_column(
        BigInteger, ForeignKey("transactions.id"), index=True
    )
    account_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("accounts.id"))
    # In cents.
    amount: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(Text)
    entry_date: Mapped[date] = mapped_column(Date)
