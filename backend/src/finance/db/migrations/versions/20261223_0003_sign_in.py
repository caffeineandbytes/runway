"""Sign-in: the users and sessions tables, and the delete audit action.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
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
HAS_REASON = f"(reason IS NOT NULL AND btrim(reason, E'{BLANK_CHARACTERS}') <> '')"


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("password_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_users")),
        # There is only ever one user.
        sa.CheckConstraint("id = 1", name=op.f("ck_users_only_one")),
    )
    # UPDATE also lets the app lock the row with SELECT ... FOR UPDATE.
    op.execute("GRANT SELECT, INSERT, UPDATE ON users TO runway_app")

    op.create_table(
        "sessions",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sessions")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_sessions_token_hash")),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name=op.f("fk_sessions_user_id_users")),
    )
    # DELETE, which financial tables never get, because these rows expire.
    op.execute("GRANT SELECT, INSERT, UPDATE, DELETE ON sessions TO runway_app")

    op.drop_constraint(op.f("ck_audit_events_action"), "audit_events", type_="check")
    op.create_check_constraint(
        op.f("ck_audit_events_action"),
        "audit_events",
        "action IN ('create', 'update', 'void', 'delete')",
    )
    op.drop_constraint(op.f("ck_audit_events_void_reason"), "audit_events", type_="check")
    op.create_check_constraint(
        op.f("ck_audit_events_void_or_delete_reason"),
        "audit_events",
        f"action NOT IN ('void', 'delete') OR {HAS_REASON}",
    )


def downgrade() -> None:
    # Fails, and rolls back, if any delete event exists: the old constraint can't hold it,
    # and audit events are never removed to make room.
    op.drop_constraint(op.f("ck_audit_events_action"), "audit_events", type_="check")
    op.create_check_constraint(
        op.f("ck_audit_events_action"),
        "audit_events",
        "action IN ('create', 'update', 'void')",
    )
    op.drop_constraint(op.f("ck_audit_events_void_or_delete_reason"), "audit_events", type_="check")
    op.create_check_constraint(
        op.f("ck_audit_events_void_reason"),
        "audit_events",
        f"action <> 'void' OR {HAS_REASON}",
    )
    op.drop_table("sessions")
    op.drop_table("users")
