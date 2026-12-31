"""The header that makes a write safe to send again."""

from typing import Annotated
from uuid import UUID

from fastapi import Header

# Every write route takes one, except sign-in and sign-out.
IdempotencyKey = Annotated[UUID, Header(alias="Idempotency-Key")]
