"""Ledger: accounts, transactions, entries, the balance check, and idempotency keys.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The 29 characters Python's str.strip() removes, the same list as in 0002. Raw strings:
# PostgreSQL reads these escapes, not Python.
BLANK_CHARACTERS = (
    r"\u0009\u000A\u000B\u000C\u000D"
    r"\u001C\u001D\u001E\u001F\u0020"
    r"\u0085\u00A0\u1680"
    r"\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A"
    r"\u2028\u2029\u202F\u205F\u3000"
)


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
        sa.CheckConstraint(
            "type IN ('checking', 'savings', 'credit_card', 'cash', 'loan',"
            " 'expense', 'income', 'opening_balance')",
            name=op.f("ck_accounts_type"),
        ),
        sa.CheckConstraint(
            f"btrim(name, E'{BLANK_CHARACTERS}') <> ''", name=op.f("ck_accounts_name")
        ),
        sa.CheckConstraint("currency = 'USD'", name=op.f("ck_accounts_currency")),
    )
    # Money accounts only: a category may share a name with one.
    op.create_index(
        "uq_accounts_money_account_name",
        "accounts",
        [sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("type IN ('checking', 'savings', 'credit_card', 'cash', 'loan')"),
    )
    op.create_index(
        "uq_accounts_one_opening_balance",
        "accounts",
        ["type"],
        unique=True,
        postgresql_where=sa.text("type = 'opening_balance'"),
    )
    op.execute("GRANT SELECT, INSERT ON accounts TO runway_app")

    op.create_table(
        "transactions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("entry_count", sa.SmallInteger(), nullable=False),
        sa.Column("replaces_id", sa.BigInteger(), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_transactions")),
        # A transaction has at most one replacement.
        sa.UniqueConstraint("replaces_id", name=op.f("uq_transactions_replaces_id")),
        sa.ForeignKeyConstraint(
            ["replaces_id"],
            ["transactions.id"],
            name=op.f("fk_transactions_replaces_id_transactions"),
        ),
        sa.CheckConstraint(
            f"btrim(description, E'{BLANK_CHARACTERS}') <> ''",
            name=op.f("ck_transactions_description"),
        ),
        sa.CheckConstraint("status IN ('pending', 'posted')", name=op.f("ck_transactions_status")),
        sa.CheckConstraint("entry_count >= 2", name=op.f("ck_transactions_entry_count")),
    )
    op.execute("GRANT SELECT, INSERT ON transactions TO runway_app")

    op.create_table(
        "entries",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("transaction_id", sa.BigInteger(), nullable=False),
        sa.Column("account_id", sa.BigInteger(), nullable=False),
        # Cents. The limit is 10 billion dollars either way.
        sa.Column("amount", sa.BigInteger(), nullable=False),
        sa.Column("currency", sa.Text(), nullable=False),
        sa.Column("entry_date", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_entries")),
        sa.ForeignKeyConstraint(
            ["transaction_id"],
            ["transactions.id"],
            name=op.f("fk_entries_transaction_id_transactions"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"], ["accounts.id"], name=op.f("fk_entries_account_id_accounts")
        ),
        sa.CheckConstraint(
            "amount <> 0 AND amount BETWEEN -1000000000000 AND 1000000000000",
            name=op.f("ck_entries_amount"),
        ),
        sa.CheckConstraint("currency = 'USD'", name=op.f("ck_entries_currency")),
    )
    op.create_index(op.f("ix_entries_transaction_id"), "entries", ["transaction_id"])
    op.create_index(
        op.f("ix_entries_account_id_entry_date"), "entries", ["account_id", "entry_date"]
    )
    # Insert-only: no UPDATE or DELETE.
    op.execute("GRANT SELECT, INSERT ON entries TO runway_app")

    # The sum ignores currency, because only USD can be stored. The error has no amounts,
    # since errors can end up in logs. The empty search_path and the public. prefixes mean
    # the caller's search_path can't point the check at other tables.
    op.execute(
        """
        CREATE FUNCTION public.check_transaction_balance() RETURNS trigger
        LANGUAGE plpgsql
        SET search_path = ''
        AS $$
        DECLARE
            checked_id bigint;
            expected_count bigint;
            actual_count bigint;
            total numeric;
        BEGIN
            IF TG_TABLE_NAME = 'transactions' THEN
                checked_id := NEW.id;
            ELSE
                checked_id := NEW.transaction_id;
            END IF;

            SELECT t.entry_count INTO expected_count
            FROM public.transactions t WHERE t.id = checked_id;

            SELECT count(*), coalesce(sum(e.amount), 0) INTO actual_count, total
            FROM public.entries e WHERE e.transaction_id = checked_id;

            IF actual_count IS DISTINCT FROM expected_count OR total <> 0 THEN
                RAISE EXCEPTION 'transaction entries are incomplete or do not sum to zero'
                    USING ERRCODE = 'check_violation', CONSTRAINT = 'transactions_balance';
            END IF;
            RETURN NULL;
        END;
        $$
        """
    )
    # Deferred to commit, because entries go in one at a time. The first trigger catches a
    # transaction with no entries, the second entries added to a committed transaction.
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER transactions_balance
        AFTER INSERT ON transactions
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.check_transaction_balance()
        """
    )
    op.execute(
        """
        CREATE CONSTRAINT TRIGGER entries_balance
        AFTER INSERT ON entries
        DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION public.check_transaction_balance()
        """
    )

    op.create_table(
        "idempotency_keys",
        sa.Column("key", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        # Null only inside the transaction that is doing the write.
        sa.Column("response", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_idempotency_keys")),
        sa.CheckConstraint(
            "octet_length(request_hash) = 32", name=op.f("ck_idempotency_keys_request_hash_length")
        ),
    )
    # UPDATE fills in the response after the key is claimed. No DELETE: keys are kept for good.
    op.execute("GRANT SELECT, INSERT, UPDATE ON idempotency_keys TO runway_app")

    # No audit events: this migration is the record of these rows.
    op.execute(
        """
        INSERT INTO accounts (type, name, currency, created_at) VALUES
            ('opening_balance', 'Opening Balances', 'USD', now()),
            ('expense', 'Housing', 'USD', now()),
            ('expense', 'Loan Interest', 'USD', now()),
            ('expense', 'Groceries', 'USD', now()),
            ('expense', 'Restaurants', 'USD', now()),
            ('expense', 'Household', 'USD', now()),
            ('expense', 'Utilities', 'USD', now()),
            ('expense', 'Insurance', 'USD', now()),
            ('expense', 'Transportation', 'USD', now()),
            ('expense', 'Health', 'USD', now()),
            ('expense', 'Pets', 'USD', now()),
            ('expense', 'Personal Care', 'USD', now()),
            ('expense', 'Fitness', 'USD', now()),
            ('expense', 'Subscriptions', 'USD', now()),
            ('expense', 'Shopping', 'USD', now()),
            ('expense', 'Entertainment', 'USD', now()),
            ('expense', 'Travel', 'USD', now()),
            ('expense', 'Gifts and Donations', 'USD', now()),
            ('expense', 'Taxes', 'USD', now()),
            ('expense', 'Fees and Card Interest', 'USD', now()),
            ('expense', 'Other', 'USD', now()),
            ('income', 'Salary', 'USD', now()),
            ('income', 'Interest', 'USD', now()),
            ('income', 'Other Income', 'USD', now())
        """
    )


def downgrade() -> None:
    op.drop_table("idempotency_keys")
    op.execute("DROP TRIGGER entries_balance ON entries")
    op.execute("DROP TRIGGER transactions_balance ON transactions")
    op.execute("DROP FUNCTION public.check_transaction_balance()")
    op.drop_table("entries")
    op.drop_table("transactions")
    op.drop_table("accounts")
