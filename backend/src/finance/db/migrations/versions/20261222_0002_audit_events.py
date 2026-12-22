"""Audit log: the audit_events table. The app role may read and insert, never change.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The 29 characters Python's str.strip() removes, so the database and the audit writer
# agree on what a blank reason is. Raw strings: PostgreSQL reads these escapes, not Python.
BLANK_CHARACTERS = (
    r"\u0009\u000A\u000B\u000C\u000D"
    r"\u001C\u001D\u001E\u001F\u0020"
    r"\u0085\u00A0\u1680"
    r"\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200A"
    r"\u2028\u2029\u202F\u205F\u3000"
)


def upgrade() -> None:
    # op.f marks a name as final, so the naming convention doesn't prefix it again.
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("actor_type", sa.Text(), nullable=False),
        sa.Column("actor_id", sa.Text(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("record_type", sa.Text(), nullable=False),
        sa.Column("record_id", sa.Text(), nullable=False),
        sa.Column("before", postgresql.JSONB(), nullable=True),
        sa.Column("after", postgresql.JSONB(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("correlation_id", sa.Uuid(), nullable=False),
        sa.Column("hash_version", sa.SmallInteger(), nullable=False),
        sa.Column("prev_hash", sa.LargeBinary(), nullable=False),
        sa.Column("hash", sa.LargeBinary(), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
        # Two events can't follow the same one, so the chain can't fork.
        sa.UniqueConstraint("prev_hash", name=op.f("uq_audit_events_prev_hash")),
        sa.UniqueConstraint("hash", name=op.f("uq_audit_events_hash")),
        sa.CheckConstraint(
            "actor_type IN ('user', 'import', 'model', 'system')",
            name=op.f("ck_audit_events_actor_type"),
        ),
        sa.CheckConstraint(
            "action IN ('create', 'update', 'void')",
            name=op.f("ck_audit_events_action"),
        ),
        # IS NOT NULL is needed: a check that comes out NULL passes, and btrim(NULL) is NULL.
        sa.CheckConstraint(
            "action <> 'void'"
            f" OR (reason IS NOT NULL AND btrim(reason, E'{BLANK_CHARACTERS}') <> '')",
            name=op.f("ck_audit_events_void_reason"),
        ),
        sa.CheckConstraint(
            "before IS NOT NULL OR after IS NOT NULL",
            name=op.f("ck_audit_events_before_or_after"),
        ),
        sa.CheckConstraint("hash_version = 1", name=op.f("ck_audit_events_hash_version")),
        sa.CheckConstraint(
            "octet_length(prev_hash) = 32", name=op.f("ck_audit_events_prev_hash_length")
        ),
        sa.CheckConstraint("octet_length(hash) = 32", name=op.f("ck_audit_events_hash_length")),
    )
    # Insert-only: no UPDATE or DELETE. The identity column needs no sequence grant.
    op.execute("GRANT SELECT, INSERT ON audit_events TO runway_app")


def downgrade() -> None:
    op.drop_table("audit_events")
