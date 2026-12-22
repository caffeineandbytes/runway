"""Audit actors, actions, canonical form, and the event hash.

Stub: names and types only. Nothing is implemented yet.
"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from uuid import UUID

# No float: JSON floats don't round-trip exactly, and money is never a float.
type JsonValue = str | int | bool | list[JsonValue] | dict[str, JsonValue] | None


class ActorType(StrEnum):
    USER = "user"
    IMPORT = "import"
    MODEL = "model"
    SYSTEM = "system"


class AuditAction(StrEnum):
    CREATE = "create"
    UPDATE = "update"
    VOID = "void"


@dataclass(frozen=True, slots=True)
class Actor:
    """Who or what made a change."""

    type: ActorType
    id: str


@dataclass(frozen=True, slots=True)
class EventFields:
    """Every hashed column of an audit event: all but id and hash."""

    hash_version: int
    occurred_at: datetime
    actor: Actor
    action: AuditAction
    record_type: str
    record_id: str
    before: dict[str, JsonValue] | None
    after: dict[str, JsonValue] | None
    reason: str | None
    correlation_id: UUID
    prev_hash: bytes


def canonical_bytes(fields: EventFields) -> bytes:
    """The event's canonical JSON, as UTF-8."""
    raise NotImplementedError


def compute_hash(fields: EventFields) -> bytes:
    """SHA-256 of the event's canonical form."""
    raise NotImplementedError
