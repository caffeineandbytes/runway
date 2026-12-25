"""Sign-in sessions: create, authenticate, sign out, and end them all."""

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, delete, not_, or_, select, update
from sqlalchemy.orm import Session

from finance.core.audit import Actor, ActorType, AuditAction, JsonValue, snapshot_time
from finance.db.audit import record_event
from finance.db.sessions import SignInSession

# A session ends at whichever comes first.
MAX_AGE = timedelta(days=30)
MAX_UNUSED = timedelta(days=7)

# How stale last_used_at may get, so that most requests don't write to the database.
LAST_USED_PRECISION = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class SignedIn:
    session_id: int
    user_id: int


def create_session(session: Session, user_id: int, *, now: datetime, correlation_id: UUID) -> str:
    """Add a session for a user who has proved who they are. Returns the cookie's token."""
    _delete_expired(session, now)
    token = secrets.token_urlsafe(32)
    created = SignInSession(
        token_hash=_hash_token(token), user_id=user_id, created_at=now, last_used_at=now
    )
    session.add(created)
    session.flush()  # Assigns the ID.
    record_event(
        session,
        actor=_user(user_id),
        action=AuditAction.CREATE,
        record_type="sessions",
        record_id=str(created.id),
        before=None,
        after=_snapshot(user_id, now),
        reason=None,
        correlation_id=correlation_id,
        occurred_at=now,
    )
    return token


def authenticate(session: Session, token: str, *, now: datetime) -> SignedIn | None:
    """The live session this token belongs to, if any. Notes that it was used."""
    found = session.execute(
        select(SignInSession.id, SignInSession.user_id, SignInSession.last_used_at).where(
            SignInSession.token_hash == _hash_token(token), not_(_has_expired(now))
        )
    ).one_or_none()
    if found is None:
        return None
    session_id, user_id, last_used_at = found
    if now - last_used_at > LAST_USED_PRECISION:
        # A plain UPDATE, because another request may have just deleted the row. It then
        # changes nothing, where saving a changed object would raise an error.
        session.execute(
            update(SignInSession).where(SignInSession.id == session_id).values(last_used_at=now)
        )
    return SignedIn(session_id=session_id, user_id=user_id)


def sign_out(session: Session, signed_in: SignedIn, *, now: datetime, correlation_id: UUID) -> None:
    """Delete this session. Does nothing if it is already gone."""
    # RETURNING gives the row only to the statement that removed it, so two requests that
    # sign out the same session can't both record it.
    created_at = session.scalar(
        delete(SignInSession)
        .where(SignInSession.id == signed_in.session_id)
        .returning(SignInSession.created_at)
    )
    if created_at is None:
        return
    record_event(
        session,
        actor=_user(signed_in.user_id),
        action=AuditAction.DELETE,
        record_type="sessions",
        record_id=str(signed_in.session_id),
        before=_snapshot(signed_in.user_id, created_at),
        after=None,
        reason="signed out",
        correlation_id=correlation_id,
        occurred_at=now,
    )


def end_all_sessions(
    session: Session, *, actor: Actor, reason: str, now: datetime, correlation_id: UUID
) -> None:
    """Delete every session. Only the live ones get an audit event."""
    _delete_expired(session, now)
    # All of them are deleted before the first event, because writing an event locks the
    # audit log, and sessions are always locked before it.
    ended = session.execute(
        delete(SignInSession).returning(
            SignInSession.id, SignInSession.user_id, SignInSession.created_at
        )
    ).all()
    for session_id, user_id, created_at in ended:
        record_event(
            session,
            actor=actor,
            action=AuditAction.DELETE,
            record_type="sessions",
            record_id=str(session_id),
            before=_snapshot(user_id, created_at),
            after=None,
            reason=reason,
            correlation_id=correlation_id,
            occurred_at=now,
        )


def _has_expired(now: datetime) -> ColumnElement[bool]:
    return or_(
        SignInSession.created_at <= now - MAX_AGE,
        SignInSession.last_used_at <= now - MAX_UNUSED,
    )


def _delete_expired(session: Session, now: datetime) -> None:
    session.execute(delete(SignInSession).where(_has_expired(now)))


def _hash_token(token: str) -> bytes:
    # A fast hash is enough: unlike a password, the token is random and can't be guessed.
    return hashlib.sha256(token.encode()).digest()


def _user(user_id: int) -> Actor:
    return Actor(ActorType.USER, str(user_id))


def _snapshot(user_id: int, created_at: datetime) -> dict[str, JsonValue]:
    """What an audit event may hold about a session. Never the token or its hash."""
    return {"user_id": user_id, "created_at": snapshot_time(created_at)}
