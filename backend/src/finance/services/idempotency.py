"""Doing a write once, however many times the client sends it."""

import hashlib
from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from finance.db.idempotency import IdempotencyKey


class IdempotencyKeyReusedError(Exception):
    """The key was already used for a different request."""


def run_once(  # noqa: PLR0913 - every argument is required, by design
    session: Session,
    *,
    key: UUID,
    operation: str,
    request: str,
    now: datetime,
    write: Callable[[], str],
) -> str:
    """The response from write, or the stored one if this request was already done.

    Call it before any other statement in the database transaction. request is JSON holding
    everything the client sent that affects the write, path parameters included.

    If write raises, the caller must roll back. Otherwise the key is saved without a response.
    """
    request_hash = hashlib.sha256(request.encode()).digest()
    # If another transaction has just inserted this key, this waits for it to finish.
    claimed = session.scalar(
        insert(IdempotencyKey)
        .values(key=key, operation=operation, request_hash=request_hash, created_at=now)
        .on_conflict_do_nothing()
        .returning(IdempotencyKey.key)
    )
    if claimed is not None:
        response = write()
        session.execute(
            update(IdempotencyKey).where(IdempotencyKey.key == key).values(response=response)
        )
        return response

    stored_operation, stored_hash, stored_response = session.execute(
        select(
            IdempotencyKey.operation, IdempotencyKey.request_hash, IdempotencyKey.response
        ).where(IdempotencyKey.key == key)
    ).one()
    if (stored_operation, stored_hash) != (operation, request_hash):
        raise IdempotencyKeyReusedError("the key was already used for a different request")
    if stored_response is None:
        raise RuntimeError("the key was saved without a response")
    return stored_response
