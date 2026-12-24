"""finance.core.audit: actors, actions, canonical form, and the event hash.

The hashing API these tests expect: EventFields holds every hashed column (all but id
and hash), canonical_bytes(fields) returns the canonical JSON as UTF-8, and
compute_hash(fields) returns its SHA-256 digest.
"""

import dataclasses
import json
import random
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import cast
from uuid import UUID

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from finance.core.audit import (
    Actor,
    ActorType,
    AuditAction,
    EventFields,
    JsonValue,
    canonical_bytes,
    compute_hash,
    snapshot_time,
)
from finance.core.money import Currency, Money

type Payload = dict[str, JsonValue]

MIN_YEAR = 1901
MAX_YEAR = 2199
# Wider than any real UTC offset, which tops out at ±14 hours.
MAX_OFFSET_MINUTES = 16 * 60
INT_LIMIT = 2**63


# Strategies


def texts(*, min_size: int = 0) -> st.SearchStrategy[str]:
    """Any text PostgreSQL can store: valid UTF-8 (so no lone surrogates) and no NUL."""
    return st.text(st.characters(codec="utf-8", exclude_characters="\x00"), min_size=min_size)


def json_values() -> st.SearchStrategy[JsonValue]:
    """Nested JSON without floats, including ints beyond 64 bits and non-ASCII text."""
    scalars: st.SearchStrategy[JsonValue] = (
        st.none()
        | st.booleans()
        | st.integers(min_value=-INT_LIMIT * 4, max_value=INT_LIMIT * 4)
        | texts()
    )

    def containers(children: st.SearchStrategy[JsonValue]) -> st.SearchStrategy[JsonValue]:
        return st.lists(children, max_size=4) | st.dictionaries(texts(), children, max_size=4)

    return st.recursive(scalars, containers, max_leaves=20)


def payloads() -> st.SearchStrategy[Payload]:
    return st.dictionaries(texts(), json_values(), max_size=6)


def _at_offset(moment: datetime, tz: timezone) -> datetime:
    return moment.replace(tzinfo=tz)


def aware_datetimes() -> st.SearchStrategy[datetime]:
    """Aware datetimes at any offset, with microseconds."""
    naive = st.datetimes(datetime(MIN_YEAR, 1, 1), datetime(MAX_YEAR, 12, 31))  # noqa: DTZ001
    offsets = st.integers(-MAX_OFFSET_MINUTES, MAX_OFFSET_MINUTES).map(
        lambda minutes: timezone(timedelta(minutes=minutes))
    )
    return st.builds(_at_offset, naive, offsets)


def actors() -> st.SearchStrategy[Actor]:
    return st.builds(Actor, st.sampled_from(ActorType), texts(min_size=1))


def is_writable(fields: EventFields) -> bool:
    """What the writer and the database insist on: a payload, and a reason to void or delete."""
    has_payload = fields.before is not None or fields.after is not None
    has_reason = fields.reason is not None and fields.reason.strip() != ""
    needs_reason = fields.action in {AuditAction.VOID, AuditAction.DELETE}
    return has_payload and (has_reason or not needs_reason)


def events() -> st.SearchStrategy[EventFields]:
    return st.builds(
        EventFields,
        hash_version=st.just(1),
        occurred_at=aware_datetimes(),
        actor=actors(),
        action=st.sampled_from(AuditAction),
        record_type=texts(min_size=1),
        record_id=texts(min_size=1),
        before=st.none() | payloads(),
        after=st.none() | payloads(),
        reason=st.none() | texts(),
        correlation_id=st.uuids(),
        prev_hash=st.binary(min_size=32, max_size=32),
    ).filter(is_writable)


# Helpers


def an_event(**changes: object) -> EventFields:
    """A valid event, with any field replaced."""
    fields = EventFields(
        hash_version=1,
        occurred_at=datetime(2026, 12, 17, 8, 30, tzinfo=UTC),
        actor=Actor(ActorType.SYSTEM, "test"),
        action=AuditAction.CREATE,
        record_type="widgets",
        record_id="1",
        before=None,
        after={"name": "a"},
        reason=None,
        correlation_id=UUID("6a1c1f3e-2b8d-4c55-9a77-0e3f5d2b9c41"),
        prev_hash=bytes(32),
    )
    return dataclasses.replace(fields, **changes)


def unchecked(payload: object) -> Payload:
    """Lets a test pass a payload of the wrong type, to check the runtime guard."""
    return cast("Payload", payload)


def from_canonical(data: bytes) -> EventFields:
    """Rebuild an event from its canonical form, as reading it back from storage would."""
    parsed = cast("dict[str, JsonValue]", json.loads(data))
    occurred_at = cast("str", parsed["occurred_at"])
    assert occurred_at.endswith("Z")
    return EventFields(
        hash_version=cast("int", parsed["hash_version"]),
        occurred_at=datetime.fromisoformat(occurred_at),
        actor=Actor(ActorType(cast("str", parsed["actor_type"])), cast("str", parsed["actor_id"])),
        action=AuditAction(cast("str", parsed["action"])),
        record_type=cast("str", parsed["record_type"]),
        record_id=cast("str", parsed["record_id"]),
        before=cast("Payload | None", parsed["before"]),
        after=cast("Payload | None", parsed["after"]),
        reason=cast("str | None", parsed["reason"]),
        correlation_id=UUID(cast("str", parsed["correlation_id"])),
        prev_hash=bytes.fromhex(cast("str", parsed["prev_hash"])),
    )


def reordered(value: JsonValue, rng: random.Random) -> JsonValue:
    """The same value with every dict's keys inserted in a shuffled order."""
    if isinstance(value, dict):
        items = list(value.items())
        rng.shuffle(items)
        return {key: reordered(item, rng) for key, item in items}
    if isinstance(value, list):
        return [reordered(item, rng) for item in value]
    return value


# Each hashed field, with a strategy for a replacement value. hash_version is left out:
# version 1 is the only one, and an unknown version raises (tested below).
FIELD_CHANGES: dict[str, st.SearchStrategy[object]] = {
    "occurred_at": aware_datetimes(),
    "action": st.sampled_from(AuditAction),
    "record_type": texts(min_size=1),
    "record_id": texts(min_size=1),
    "before": st.none() | payloads(),
    "after": st.none() | payloads(),
    "reason": st.none() | texts(),
    "correlation_id": st.uuids(),
    "prev_hash": st.binary(min_size=32, max_size=32),
}


def with_change(fields: EventFields, field: str, data: st.DataObject) -> EventFields:
    """fields with one hashed field given a different value. Actor counts as two fields."""
    if field == "actor_type":
        new_type = data.draw(st.sampled_from(ActorType).filter(lambda t: t != fields.actor.type))
        return dataclasses.replace(fields, actor=Actor(new_type, fields.actor.id))
    if field == "actor_id":
        new_id = data.draw(texts(min_size=1).filter(lambda i: i != fields.actor.id))
        return dataclasses.replace(fields, actor=Actor(fields.actor.type, new_id))
    value = data.draw(FIELD_CHANGES[field])
    # Aware datetimes compare as instants, so the same instant at another offset counts
    # as no change.
    assume(value != getattr(fields, field))
    return dataclasses.replace(fields, **{field: value})


# Properties


@given(events())
def test_canonical_form_survives_a_round_trip(fields: EventFields) -> None:
    """Serialize, parse, rebuild, and serialize again: the same bytes."""
    first = canonical_bytes(fields)
    assert canonical_bytes(from_canonical(first)) == first


@given(events(), st.sampled_from([*FIELD_CHANGES, "actor_type", "actor_id"]), st.data())
def test_changing_any_hashed_field_changes_the_hash(
    fields: EventFields, field: str, data: st.DataObject
) -> None:
    changed = with_change(fields, field, data)
    assume(is_writable(changed))
    assert compute_hash(changed) != compute_hash(fields)


@given(events(), st.randoms(use_true_random=False))
def test_payload_key_order_does_not_change_the_hash(
    fields: EventFields, rng: random.Random
) -> None:
    shuffled = dataclasses.replace(
        fields,
        before=cast("Payload | None", reordered(fields.before, rng)),
        after=cast("Payload | None", reordered(fields.after, rng)),
    )
    assert compute_hash(shuffled) == compute_hash(fields)


@given(events())
def test_hash_is_32_bytes(fields: EventFields) -> None:
    assert len(compute_hash(fields)) == 32


# Examples


def test_a_fixed_event_has_a_fixed_hash() -> None:
    """A regression check on canonical form version 1. Never update these literals: an
    event written under version 1 has to keep verifying. A new form is a new version."""
    fields = EventFields(
        hash_version=1,
        # 08:30 UTC, written at +05:00.
        occurred_at=datetime(2026, 12, 17, 13, 30, tzinfo=timezone(timedelta(hours=5))),
        actor=Actor(ActorType.SYSTEM, "test"),
        action=AuditAction.UPDATE,
        record_type="widgets",
        record_id="42",
        before={"tags": ["a", "b"], "size": {"w": 3, "h": -4}, "name": "Café"},
        after={
            "tags": [],
            "name": "Café ☕",
            "size": {"w": 3, "h": -4},
            "note": None,
            "active": True,
        },
        reason=None,
        correlation_id=UUID("0B6F2C3E-8F4A-4C1D-9E2B-7A5D3C1F0E9A"),
        prev_hash=bytes(range(32)),
    )
    expected = (
        '{"action":"update","actor_id":"test","actor_type":"system",'
        '"after":{"active":true,"name":"Café ☕","note":null,"size":{"h":-4,"w":3},"tags":[]},'
        '"before":{"name":"Café","size":{"h":-4,"w":3},"tags":["a","b"]},'
        '"correlation_id":"0b6f2c3e-8f4a-4c1d-9e2b-7a5d3c1f0e9a","hash_version":1,'
        '"occurred_at":"2026-12-17T08:30:00.000000Z",'
        '"prev_hash":"000102030405060708090a0b0c0d0e0f101112131415161718191a1b1c1d1e1f",'
        '"reason":null,"record_id":"42","record_type":"widgets"}'
    ).encode()
    assert canonical_bytes(fields) == expected
    assert compute_hash(fields) == bytes.fromhex(
        "1343f67f9999748c684d8b383dcfc3042c1741b00f3832ff9fab3df5ab4fa962"
    )


def test_occurred_at_has_six_fractional_digits_and_z() -> None:
    fields = an_event(occurred_at=datetime(2026, 1, 2, 3, 4, 5, 60, tzinfo=UTC))
    assert b'"occurred_at":"2026-01-02T03:04:05.000060Z"' in canonical_bytes(fields)


def test_offset_occurred_at_hashes_the_same_as_utc() -> None:
    utc = an_event(occurred_at=datetime(2026, 12, 17, 8, 30, tzinfo=UTC))
    plus_five = an_event(
        occurred_at=datetime(2026, 12, 17, 13, 30, tzinfo=timezone(timedelta(hours=5)))
    )
    assert compute_hash(plus_five) == compute_hash(utc)


def test_naive_occurred_at_raises() -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - any wording will do
        compute_hash(an_event(occurred_at=datetime(2026, 12, 17, 8, 30)))  # noqa: DTZ001


@pytest.mark.parametrize("version", [0, 2])
def test_unknown_hash_version_raises(version: int) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - any wording will do
        compute_hash(an_event(hash_version=version))


# Money is a frozen dataclass, so json would reject it too; it's listed because callers
# have to convert it to {"amount": ..., "currency": ...} first.
NOT_JSON = {
    "float": 1.5,
    "whole float": 2.0,
    "Decimal": Decimal("1.50"),
    "date": date(2026, 12, 17),
    "Money": Money(150, Currency.USD),
    "tuple": ("a", "b"),
    "set": {"a"},
    "bytes": b"a",
}


@pytest.mark.parametrize("value", NOT_JSON.values(), ids=NOT_JSON.keys())
def test_value_that_is_not_json_raises_type_error(value: object) -> None:
    with pytest.raises(TypeError):
        compute_hash(an_event(after=unchecked({"x": value})))


@pytest.mark.parametrize(
    ("side", "payload"),
    [
        ("before", {"x": 1.5}),
        ("after", {"x": [1, [2, 1.5]]}),
        ("after", {"x": {"y": {"z": 1.5}}}),
    ],
    ids=["before", "nested in a list", "nested in a dict"],
)
def test_float_elsewhere_in_a_payload_raises_type_error(side: str, payload: object) -> None:
    with pytest.raises(TypeError):
        compute_hash(an_event(**{side: unchecked(payload)}))


@pytest.mark.parametrize("key", [True, 1, None, 1.5], ids=["bool", "int", "None", "float"])
def test_key_that_is_not_str_raises_type_error(key: object) -> None:
    # json.dumps would turn True and 1 into "true" and "1", colliding with real str keys.
    with pytest.raises(TypeError):
        compute_hash(an_event(after=unchecked({key: "a"})))
    with pytest.raises(TypeError):
        compute_hash(an_event(after=unchecked({"a": {key: "b"}})))


# PostgreSQL has no NUL in text, and a lone surrogate isn't UTF-8. NUL goes in every place
# an event holds a string. These are functions because Actor itself may reject the string.
UNSTORABLE_EVENTS: dict[str, Callable[[], EventFields]] = {
    "NUL in before key": lambda: an_event(before={"na\x00me": "a"}),
    "NUL in before value": lambda: an_event(before={"name": "a\x00b"}),
    "NUL in after key": lambda: an_event(after={"na\x00me": "a"}),
    "NUL in after value": lambda: an_event(after={"name": "a\x00b"}),
    "NUL in nested value": lambda: an_event(after={"outer": [{"inner": "a\x00"}]}),
    "NUL in nested key": lambda: an_event(after={"outer": {"in\x00ner": 1}}),
    "NUL in actor_id": lambda: an_event(actor=Actor(ActorType.SYSTEM, "te\x00st")),
    "NUL in record_type": lambda: an_event(record_type="widg\x00ets"),
    "NUL in record_id": lambda: an_event(record_id="1\x00"),
    "NUL in reason": lambda: an_event(reason="typo\x00"),
    "lone surrogate in after value": lambda: an_event(after={"name": "a\ud800b"}),
}


@pytest.mark.parametrize("build", UNSTORABLE_EVENTS.values(), ids=UNSTORABLE_EVENTS.keys())
def test_string_that_cannot_be_stored_raises_value_error(build: Callable[[], EventFields]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - any wording will do
        compute_hash(build())


def test_actor_with_empty_id_raises() -> None:
    with pytest.raises(ValueError):  # noqa: PT011 - any wording will do
        Actor(ActorType.SYSTEM, "")


@pytest.mark.parametrize("field", ["record_type", "record_id"])
def test_event_with_an_empty_record_field_raises(field: str) -> None:
    with pytest.raises(ValueError, match=field):
        an_event(**{field: ""})


@given(aware_datetimes())
def test_snapshot_time_is_the_same_at_any_offset(moment: datetime) -> None:
    text = snapshot_time(moment)
    assert text == snapshot_time(moment.astimezone(UTC))
    assert text.endswith("+00:00")
    assert datetime.fromisoformat(text) == moment


def test_naive_snapshot_time_raises() -> None:
    with pytest.raises(ValueError, match="time zone"):
        snapshot_time(datetime(2026, 12, 17, 8, 30))  # noqa: DTZ001


def test_actor_is_frozen() -> None:
    actor = Actor(ActorType.SYSTEM, "test")
    with pytest.raises(dataclasses.FrozenInstanceError):
        actor.id = "other"  # pyright: ignore[reportAttributeAccessIssue]


def test_enums_match_the_database_check_constraints() -> None:
    assert {str(action) for action in AuditAction} == {"create", "update", "void", "delete"}
    assert {str(actor_type) for actor_type in ActorType} == {"user", "import", "model", "system"}


@pytest.mark.parametrize("value", [10**18, -(10**18), 2**63 - 1, -(2**63), 2**64])
def test_large_ints_hash_without_loss(value: int) -> None:
    near = an_event(after={"amount": value})
    neighbour = an_event(after={"amount": value + 1})
    assert compute_hash(near) != compute_hash(neighbour)
    assert canonical_bytes(from_canonical(canonical_bytes(near))) == canonical_bytes(near)
