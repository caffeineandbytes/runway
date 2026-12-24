"""Audit actors, actions, canonical form, and the event hash.

Errors here never quote a value: audit payloads are private.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from typing import cast
from uuid import UUID

HASH_VERSION = 1
"""The version new events are written with."""

FIRST_PREV_HASH = bytes(32)
"""What the first event has in place of a previous event's hash."""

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
    DELETE = "delete"


@dataclass(frozen=True, slots=True)
class Actor:
    """Who or what made a change."""

    type: ActorType
    id: str

    def __post_init__(self) -> None:
        if not self.id:
            raise ValueError("actor id must not be empty")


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

    def __post_init__(self) -> None:
        if not self.record_type:
            raise ValueError("record_type must not be empty")
        if not self.record_id:
            raise ValueError("record_id must not be empty")


def snapshot_time(moment: datetime) -> str:
    """A time as a snapshot holds it: ISO 8601 in UTC.

    PostgreSQL returns times in UTC, so without this a time written at another offset would
    look different in the next event's before.
    """
    if moment.utcoffset() is None:
        raise ValueError("a snapshot time must have a time zone")
    return moment.astimezone(UTC).isoformat()


def canonical_bytes(fields: EventFields) -> bytes:
    """The event's canonical JSON, as UTF-8, in the form its hash_version names.

    Raises TypeError for a payload that isn't a JsonValue, and ValueError for an unknown
    version, a naive occurred_at, or a string PostgreSQL can't store.
    """
    # Never change version 1, or events already written with it stop verifying. To change
    # what is hashed, add a version.
    if fields.hash_version != 1:
        raise ValueError("unknown hash_version")
    return _canonical_bytes_v1(fields)


def _canonical_bytes_v1(fields: EventFields) -> bytes:
    document: dict[str, JsonValue] = {
        "hash_version": fields.hash_version,
        "occurred_at": _utc_text(fields.occurred_at),
        "actor_type": fields.actor.type.value,
        "actor_id": fields.actor.id,
        "action": fields.action.value,
        "record_type": fields.record_type,
        "record_id": fields.record_id,
        "before": fields.before,
        "after": fields.after,
        "reason": fields.reason,
        "correlation_id": str(fields.correlation_id),
        "prev_hash": fields.prev_hash.hex(),
    }
    _check_json(document)
    text = json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return text.encode("utf-8")


def _utc_text(moment: datetime) -> str:
    """ISO 8601 in UTC, always with six fractional digits and a Z."""
    if moment.utcoffset() is None:
        raise ValueError("occurred_at must have a time zone")
    utc = moment.astimezone(UTC)
    return utc.replace(tzinfo=None).isoformat(timespec="microseconds") + "Z"


def _check_json(value: object) -> None:
    """Raise unless value is a JsonValue that PostgreSQL can store.

    json.dumps alone is too lenient: it accepts floats and tuples, and turns the keys
    True and 1 into "true" and "1".
    """
    if isinstance(value, str):
        _check_text(value)
    elif isinstance(value, dict):
        for key, item in cast("dict[object, object]", value).items():
            if not isinstance(key, str):
                raise TypeError(f"JSON keys must be str, not {type(key).__name__}")
            _check_text(key)
            _check_json(item)
    elif isinstance(value, list):
        for item in cast("list[object]", value):
            _check_json(item)
    elif value is not None and not isinstance(value, int):  # bool is an int
        raise TypeError(f"{type(value).__name__} is not allowed in an audit event")


def _check_text(text: str) -> None:
    if "\x00" in text:
        raise ValueError("audit text must not contain a NUL character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # `from None`: the original error holds the whole string.
        raise ValueError("audit text must not contain a lone surrogate") from None


def compute_hash(fields: EventFields) -> bytes:
    """SHA-256 of the event's canonical form."""
    return hashlib.sha256(canonical_bytes(fields)).digest()
