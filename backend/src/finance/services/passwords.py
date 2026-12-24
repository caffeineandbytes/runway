"""Set and check the password, and sign in with it."""

from datetime import datetime
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.orm import Session

from finance.core.audit import Actor, ActorType, AuditAction, JsonValue, snapshot_time
from finance.db.audit import record_event
from finance.db.users import USER_ID, User
from finance.services.sessions import create_session, end_all_sessions

MIN_PASSWORD_LENGTH = 15

_hasher = PasswordHasher()


def password_problem(password: str) -> str | None:
    """Why this password can't be set, or None if it can. Never quotes the password."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"The password must be at least {MIN_PASSWORD_LENGTH} characters long."
    # ASCII only, so that every keyboard sends the same bytes for it.
    if not (password.isascii() and password.isprintable()):
        return "The password can only have unaccented letters, digits, spaces, and symbols."
    return None


def set_password(session: Session, password: str, *, now: datetime, correlation_id: UUID) -> None:
    """Set the password, or replace it, and sign out every device."""
    actor = Actor(ActorType.SYSTEM, "set-password")
    password_hash = _hasher.hash(password)
    user = _lock_user(session)
    if user is None:
        action, before = AuditAction.CREATE, None
        user = User(
            id=USER_ID, password_hash=password_hash, created_at=now, password_changed_at=now
        )
        session.add(user)
    else:
        action, before = AuditAction.UPDATE, _snapshot(user)
        user.password_hash = password_hash
        user.password_changed_at = now
    session.flush()
    # After the lock, and as a separate statement: a sign-in that held the lock first has
    # committed by now, so this sees its session and ends it.
    end_all_sessions(
        session, actor=actor, reason="password reset", now=now, correlation_id=correlation_id
    )
    record_event(
        session,
        actor=actor,
        action=action,
        record_type="users",
        record_id=str(USER_ID),
        before=before,
        after=_snapshot(user),
        reason=None,
        correlation_id=correlation_id,
        occurred_at=now,
    )


def check_password(session: Session, password: str) -> int | None:
    """The user's ID if the password is right. Holds a lock on the user until commit."""
    user = _lock_user(session)
    if user is None:
        return None
    try:
        _hasher.verify(user.password_hash, password)
    except VerifyMismatchError:
        return None
    return user.id


def sign_in_with_password(
    session: Session, password: str, *, now: datetime, correlation_id: UUID
) -> str | None:
    """Start a session if the password is right. Returns the cookie's token."""
    user_id = check_password(session, password)
    if user_id is None:
        return None
    return create_session(session, user_id, now=now, correlation_id=correlation_id)


def _lock_user(session: Session) -> User | None:
    """The user, locked until commit, so a sign-in and a reset can't overlap."""
    return session.scalar(
        select(User)
        .where(User.id == USER_ID)
        .with_for_update()
        # Without this, a user this Session had already loaded would keep its old hash,
        # even though the query waited for a reset to finish.
        .execution_options(populate_existing=True)
    )


def _snapshot(user: User) -> dict[str, JsonValue]:
    """What an audit event may hold about the user. Never the password's hash."""
    return {
        "created_at": snapshot_time(user.created_at),
        "password_changed_at": snapshot_time(user.password_changed_at),
    }
