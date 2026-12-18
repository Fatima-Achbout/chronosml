"""ChronosML event schema v1 and inference API models (CONTRACT sections 2 and 5).

Self-contained module: it only depends on pydantic v2 and the standard library.
Services vendor a byte-identical copy of this file (see README.md).

Error messages are human readable and name the offending field, for example
"features.V3 is missing" or "label must be 0, 1 or null".
"""
import math
import re
import uuid
from datetime import datetime
from typing import Annotated, Any, Dict, List, Literal, Optional, Tuple

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    ValidationError,
    create_model,
    field_validator,
    model_validator,
)

SCHEMA_VERSION = 1
FEATURE_NAMES: List[str] = ["Time"] + ["V%d" % i for i in range(1, 29)]
# Column order used by the model (dataset order: Time, V1..V28, Amount).
MODEL_FEATURES: List[str] = FEATURE_NAMES + ["Amount"]
SOURCES = ("dataset", "drift-injection", "poisoned-test")
DECISIONS = ("fraud", "legit")
ERROR_CODES = ("invalid_request", "validation_error", "internal_error", "not_ready")

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_UUID_RE = re.compile(
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


# ---------------------------------------------------------------- validators
# Field validators raise messages relative to the field ("must be a number");
# format_errors() prefixes them with the field path.


def _number(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("must be a number")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError("must be a number")
    return value


def _uuid_string(value: Any) -> Any:
    if not isinstance(value, str) or not _UUID_RE.match(value):
        raise ValueError("is not a valid UUID string")
    try:
        uuid.UUID(value)
    except ValueError:
        raise ValueError("is not a valid UUID string")
    return value


def _timestamp(value: Any) -> Any:
    if not isinstance(value, str) or not _TS_RE.match(value):
        raise ValueError("must be ISO 8601 UTC with milliseconds and 'Z'")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        raise ValueError("is not a valid date/time")
    return value


def _schema_version(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, int) or value != 1:
        raise ValueError("must be 1")
    return value


def _boolean(value: Any) -> Any:
    if not isinstance(value, bool):
        raise ValueError("must be a boolean")
    return value


def _label(value: Any) -> Any:
    if value is None:
        return value
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 1):
        raise ValueError("must be 0, 1 or null")
    return value


def _object(value: Any) -> Any:
    if not isinstance(value, (dict, BaseModel)):
        raise ValueError("must be an object")
    return value


def _non_empty_string(value: Any) -> Any:
    if not isinstance(value, str) or not value:
        raise ValueError("must be a non-empty string")
    return value


def _choice(options: Tuple[str, ...]):
    def check(value: Any) -> Any:
        if value not in options or not isinstance(value, str):
            raise ValueError("must be one of %s" % ", ".join(options))
        return value

    return check


def _probability(value: Any) -> Any:
    value = _number(value)
    if not 0 <= value <= 1:
        raise ValueError("must be a number between 0 and 1")
    return value


Number = Annotated[float, BeforeValidator(_number)]
Probability = Annotated[float, BeforeValidator(_probability)]
UuidString = Annotated[str, BeforeValidator(_uuid_string)]
Timestamp = Annotated[str, BeforeValidator(_timestamp)]
NonEmptyString = Annotated[str, BeforeValidator(_non_empty_string)]
Flag = Annotated[bool, BeforeValidator(_boolean)]
CheckStatus = Annotated[Literal["ok", "fail"], BeforeValidator(_choice(("ok", "fail")))]


# -------------------------------------------------------------------- models

_STRICT = ConfigDict(extra="ignore")

TransactionFeatures = create_model(
    "TransactionFeatures",
    __config__=ConfigDict(extra="forbid"),
    __doc__="Model input features: exactly Time and V1..V28, all finite numbers.",
    **{name: (Number, ...) for name in FEATURE_NAMES},
)


class TransactionEventV1(BaseModel):
    """Transaction event published on topic `transactions` (CONTRACT section 5)."""

    model_config = _STRICT

    schema_version: Annotated[Literal[1], BeforeValidator(_schema_version)]
    event_id: UuidString
    transaction_id: UuidString
    event_timestamp: Timestamp
    amount: Number
    features: TransactionFeatures
    label_available: Flag
    label: Annotated[Optional[Literal[0, 1]], BeforeValidator(_label)]
    source: Annotated[
        Literal["dataset", "drift-injection", "poisoned-test"],
        BeforeValidator(_choice(SOURCES)),
    ] = None

    _features_obj = field_validator("features", mode="before")(_object)

    @model_validator(mode="after")
    def _label_consistent(self):
        if self.label_available and self.label is None:
            raise ValueError("label must be set when label_available is true")
        if not self.label_available and self.label is not None:
            raise ValueError("label must be null when label_available is false")
        return self


class PredictRequest(BaseModel):
    """POST /predict request body (CONTRACT section 2)."""

    model_config = _STRICT

    transaction_id: UuidString
    features: TransactionFeatures
    amount: Number

    _features_obj = field_validator("features", mode="before")(_object)


class PredictResponse(BaseModel):
    """POST /predict 200 response body (CONTRACT section 2)."""

    model_config = _STRICT

    transaction_id: UuidString
    fraud_score: Probability
    decision: Annotated[Literal["fraud", "legit"], BeforeValidator(_choice(DECISIONS))]
    threshold: Number
    model_version: NonEmptyString
    scored_at: Timestamp

    @model_validator(mode="after")
    def _decision_matches_threshold(self):
        expected = "fraud" if self.fraud_score >= self.threshold else "legit"
        if self.decision != expected:
            raise ValueError(
                "decision must be '%s' for fraud_score >= threshold rule" % expected
            )
        return self


class ReadyChecks(BaseModel):
    """Dependency checks reported by GET /ready."""

    model_config = _STRICT

    model: CheckStatus
    postgres: CheckStatus
    redpanda: CheckStatus


class ReadyResponse(BaseModel):
    """GET /ready body: 200 (status ready) or 503 (status not_ready)."""

    model_config = _STRICT

    status: Annotated[
        Literal["ready", "not_ready"], BeforeValidator(_choice(("ready", "not_ready")))
    ]
    model_version: Optional[NonEmptyString] = None
    model_name: Optional[NonEmptyString] = None
    checks: ReadyChecks

    @model_validator(mode="after")
    def _shape(self):
        values = [self.checks.model, self.checks.postgres, self.checks.redpanda]
        if self.status == "ready":
            if not self.model_version:
                raise ValueError("model_version must be a non-empty string")
            if not self.model_name:
                raise ValueError("model_name must be a non-empty string")
            if any(v != "ok" for v in values):
                raise ValueError("all checks must be 'ok' when ready")
        elif all(v == "ok" for v in values):
            raise ValueError("at least one check must be 'fail' when not ready")
        return self


class ErrorBody(BaseModel):
    model_config = _STRICT

    code: Annotated[
        Literal["invalid_request", "validation_error", "internal_error", "not_ready"],
        BeforeValidator(_choice(ERROR_CODES)),
    ]
    message: NonEmptyString
    request_id: NonEmptyString


class ErrorResponse(BaseModel):
    """Error envelope of every non-2xx API response (CONTRACT section 2)."""

    model_config = _STRICT

    error: ErrorBody


# ------------------------------------------------------------------- helpers


def format_errors(exc: ValidationError) -> List[str]:
    """Turn a pydantic ValidationError into readable messages naming the field."""
    messages = []
    for err in exc.errors():
        loc = [str(part) for part in err["loc"]]
        path = ".".join(loc)
        kind = err["type"]
        if kind == "missing":
            messages.append("%s is missing" % path)
        elif kind == "extra_forbidden":
            messages.append("%s is not an allowed feature" % path)
        else:
            text = err["msg"]
            if text.startswith("Value error, "):
                text = text[len("Value error, "):]
            messages.append("%s %s" % (path, text) if path else text)
    return messages


def validate_event(obj: Any) -> Tuple[Optional[TransactionEventV1], str]:
    """Validate a raw event. Returns (event, "") or (None, error message)."""
    if not isinstance(obj, dict):
        return None, "event must be a JSON object"
    try:
        return TransactionEventV1.model_validate(obj), ""
    except ValidationError as exc:
        return None, "; ".join(format_errors(exc))


__all__ = [
    "SCHEMA_VERSION",
    "FEATURE_NAMES",
    "MODEL_FEATURES",
    "SOURCES",
    "DECISIONS",
    "ERROR_CODES",
    "TransactionFeatures",
    "TransactionEventV1",
    "PredictRequest",
    "PredictResponse",
    "ReadyChecks",
    "ReadyResponse",
    "ErrorBody",
    "ErrorResponse",
    "format_errors",
    "validate_event",
]
