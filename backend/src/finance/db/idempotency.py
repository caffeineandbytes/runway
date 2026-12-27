"""The idempotency_keys table: one row for each write request, so a retry can't save twice."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, LargeBinary, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from finance.db.base import Base


class IdempotencyKey(Base):
    """A key a client sent with a write, and the response it got. Kept for good."""

    __tablename__ = "idempotency_keys"

    key: Mapped[UUID] = mapped_column(Uuid, primary_key=True)
    # The route's operation ID, such as createAccount.
    operation: Mapped[str] = mapped_column(Text)
    # SHA-256 of the validated request.
    request_hash: Mapped[bytes] = mapped_column(LargeBinary)
    # The response body as JSON. Null only inside the transaction that is doing the write.
    response: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
