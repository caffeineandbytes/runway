"""Doing a write once, however many times the client sends it."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID

from sqlalchemy.orm import Session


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
    """The response from write, or the stored one if this request was already done."""
    raise NotImplementedError
