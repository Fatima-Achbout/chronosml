"""Stdlib validators for the CONTRACT payloads (sections 2 and 5).

Every validate_* function returns a list of error strings (empty list = valid).
"""
import math
import re
import uuid
from datetime import datetime

FEATURE_NAMES = ["Time"] + ["V%d" % i for i in range(1, 29)]
SOURCES = ("dataset", "drift-injection", "poisoned-test")
DECISIONS = ("fraud", "legit")
ERROR_CODES = {
    400: "invalid_request",
    422: "validation_error",
    500: "internal_error",
    503: "not_ready",
}
_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _is_number(value):
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def _check_uuid(obj, field, errors, prefix=""):
    value = obj.get(field)
    name = prefix + field
    if field not in obj:
        errors.append("%s is missing" % name)
    elif not isinstance(value, str) or not _UUID_RE.match(value):
        errors.append("%s is not a valid UUID string" % name)
    else:
        try:
            uuid.UUID(value)
        except ValueError:
            errors.append("%s is not a valid UUID string" % name)


def _check_timestamp(obj, field, errors):
    if field not in obj:
        errors.append("%s is missing" % field)
        return
    value = obj[field]
    if not isinstance(value, str) or not _TS_RE.match(value):
        errors.append("%s must be ISO 8601 UTC with milliseconds and 'Z'" % field)
        return
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ")
    except ValueError:
        errors.append("%s is not a valid date/time" % field)


def _check_number(obj, field, errors, prefix=""):
    if field not in obj:
        errors.append("%s%s is missing" % (prefix, field))
    elif not _is_number(obj[field]):
        errors.append("%s%s must be a number" % (prefix, field))


def _check_features(obj, errors):
    if "features" not in obj:
        errors.append("features is missing")
        return
    features = obj["features"]
    if not isinstance(features, dict):
        errors.append("features must be an object")
        return
    for name in FEATURE_NAMES:
        if name not in features:
            errors.append("features.%s is missing" % name)
        elif not _is_number(features[name]):
            errors.append("features.%s must be a number" % name)
    for name in features:
        if name not in FEATURE_NAMES:
            errors.append("features.%s is not an allowed feature" % name)


def validate_event(obj):
    """Validate a transaction event (CONTRACT section 5)."""
    if not isinstance(obj, dict):
        return ["event must be a JSON object"]
    errors = []
    if "schema_version" not in obj:
        errors.append("schema_version is missing")
    elif (
        isinstance(obj["schema_version"], bool)
        or not isinstance(obj["schema_version"], int)
        or obj["schema_version"] != 1
    ):
        errors.append("schema_version must be 1")
    _check_uuid(obj, "event_id", errors)
    _check_uuid(obj, "transaction_id", errors)
    _check_timestamp(obj, "event_timestamp", errors)
    _check_number(obj, "amount", errors)
    _check_features(obj, errors)

    available = obj.get("label_available")
    if "label_available" not in obj:
        errors.append("label_available is missing")
    elif not isinstance(available, bool):
        errors.append("label_available must be a boolean")

    if "label" not in obj:
        errors.append("label is missing")
    else:
        label = obj["label"]
        label_ok = label is None or (
            isinstance(label, int) and not isinstance(label, bool) and label in (0, 1)
        )
        if not label_ok:
            errors.append("label must be 0, 1 or null")
        elif isinstance(available, bool):
            if available and label is None:
                errors.append("label must be set when label_available is true")
            if not available and label is not None:
                errors.append("label must be null when label_available is false")

    if "source" in obj and obj["source"] not in SOURCES:
        errors.append("source must be one of %s" % ", ".join(SOURCES))
    return errors


def validate_predict_request(obj):
    """Validate a POST /predict request body (CONTRACT section 2)."""
    if not isinstance(obj, dict):
        return ["request must be a JSON object"]
    errors = []
    _check_uuid(obj, "transaction_id", errors)
    _check_features(obj, errors)
    _check_number(obj, "amount", errors)
    return errors


def validate_predict_response(obj):
    """Validate a POST /predict 200 response body (CONTRACT section 2)."""
    if not isinstance(obj, dict):
        return ["response must be a JSON object"]
    errors = []
    _check_uuid(obj, "transaction_id", errors)
    score = obj.get("fraud_score")
    if "fraud_score" not in obj:
        errors.append("fraud_score is missing")
    elif not _is_number(score) or not 0 <= score <= 1:
        errors.append("fraud_score must be a number between 0 and 1")
    if "threshold" not in obj:
        errors.append("threshold is missing")
    elif not _is_number(obj["threshold"]):
        errors.append("threshold must be a number")
    if "decision" not in obj:
        errors.append("decision is missing")
    elif obj["decision"] not in DECISIONS:
        errors.append("decision must be 'fraud' or 'legit'")
    elif _is_number(score) and _is_number(obj.get("threshold")):
        expected = "fraud" if score >= obj["threshold"] else "legit"
        if obj["decision"] != expected:
            errors.append("decision must be '%s' for fraud_score >= threshold rule" % expected)
    if "model_version" not in obj:
        errors.append("model_version is missing")
    elif not isinstance(obj["model_version"], str) or not obj["model_version"]:
        errors.append("model_version must be a non-empty string")
    _check_timestamp(obj, "scored_at", errors)
    return errors


def validate_error(obj, status=None):
    """Validate the error envelope (CONTRACT section 2); optionally check code vs status."""
    if not isinstance(obj, dict):
        return ["error response must be a JSON object"]
    errors = []
    err = obj.get("error")
    if not isinstance(err, dict):
        return ["error must be an object"]
    for field in ("code", "message", "request_id"):
        if field not in err:
            errors.append("error.%s is missing" % field)
        elif not isinstance(err[field], str) or not err[field]:
            errors.append("error.%s must be a non-empty string" % field)
    code = err.get("code")
    if isinstance(code, str) and code not in ERROR_CODES.values():
        errors.append("error.code must be one of %s" % ", ".join(sorted(ERROR_CODES.values())))
    if status is not None and code != ERROR_CODES.get(status):
        errors.append("error.code must be '%s' for status %s" % (ERROR_CODES.get(status), status))
    return errors


def _check_checks(obj, errors, expected_keys):
    checks = obj.get("checks")
    if not isinstance(checks, dict):
        errors.append("checks must be an object")
        return checks
    for key in expected_keys:
        if key not in checks:
            errors.append("checks.%s is missing" % key)
        elif checks[key] not in ("ok", "fail"):
            errors.append("checks.%s must be 'ok' or 'fail'" % key)
    return checks


def validate_ready_200(obj):
    """Validate GET /ready 200 body (CONTRACT section 2)."""
    if not isinstance(obj, dict):
        return ["response must be a JSON object"]
    errors = []
    if obj.get("status") != "ready":
        errors.append("status must be 'ready'")
    for field in ("model_version", "model_name"):
        if not isinstance(obj.get(field), str) or not obj.get(field):
            errors.append("%s must be a non-empty string" % field)
    checks = _check_checks(obj, errors, ("model", "postgres", "redpanda"))
    if isinstance(checks, dict) and any(v != "ok" for v in checks.values()):
        errors.append("all checks must be 'ok' when ready")
    return errors


def validate_ready_503(obj):
    """Validate GET /ready 503 body (CONTRACT section 2)."""
    if not isinstance(obj, dict):
        return ["response must be a JSON object"]
    errors = []
    if obj.get("status") != "not_ready":
        errors.append("status must be 'not_ready'")
    checks = _check_checks(obj, errors, ("model", "postgres", "redpanda"))
    if isinstance(checks, dict) and all(v == "ok" for v in checks.values()):
        errors.append("at least one check must be 'fail' when not ready")
    return errors
