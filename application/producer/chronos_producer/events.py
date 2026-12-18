"""Dataset row -> TransactionEventV1 dict (CONTRACT section 5). Every event is validated."""
import random
import uuid
from datetime import datetime, timezone
from typing import Callable, Dict, Mapping, Optional

from .schemas import FEATURE_NAMES, SCHEMA_VERSION, validate_event


class EventError(ValueError):
    """The row cannot be turned into a valid event."""


def default_rng() -> random.Random:
    return random.SystemRandom()


def new_uuid4(rng: random.Random) -> str:
    return str(uuid.UUID(int=rng.getrandbits(128), version=4))


def format_timestamp(moment: datetime) -> str:
    """UTC ISO 8601 with milliseconds and 'Z', e.g. 2026-12-06T10:15:30.123Z."""
    moment = moment.astimezone(timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _number(row: Mapping[str, str], name: str) -> float:
    try:
        return float(row[name])
    except (KeyError, TypeError, ValueError):
        raise EventError("column %s is missing or not a number" % name)


def build_event(
    row: Mapping[str, str],
    rng: Optional[random.Random] = None,
    now: Optional[Callable[[], datetime]] = None,
    source: str = "dataset",
) -> Dict[str, object]:
    """Build and validate the event of one dataset row. Raises EventError."""
    rng = rng or default_rng()
    now = now or _utc_now
    features = {name: _number(row, name) for name in FEATURE_NAMES}
    amount = _number(row, "Amount")
    label_value = _number(row, "Class")
    if label_value not in (0.0, 1.0):
        raise EventError("column Class must be 0 or 1")
    event = {
        "schema_version": SCHEMA_VERSION,
        "event_id": new_uuid4(rng),
        "transaction_id": new_uuid4(rng),
        "event_timestamp": format_timestamp(now()),
        "amount": amount,
        "features": features,
        "label_available": True,
        "label": int(label_value),
        "source": source,
    }
    _, error = validate_event(event)
    if error:
        raise EventError(error)
    return event
