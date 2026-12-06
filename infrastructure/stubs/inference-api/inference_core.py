# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""Stdlib-only core of the inference-api STUB.

Validation (CONTRACT section 5), deterministic scoring (NOT XGBoost), error
mapping (section 2), metrics rendering (section 4) and SQL text (section 6).
This module carries its own copy of the validation rules: it cannot import tests/.
"""
import hashlib
import json
import math
import re
import threading
import uuid
from datetime import datetime, timezone

SERVICE = "inference-api"
MODEL_NAME = "chronosml-fraud"
MODEL_VERSION = "stub-0"
DEFAULT_THRESHOLD = 0.5
FEATURE_NAMES = ["Time"] + ["V%d" % i for i in range(1, 29)]
SOURCES = ("dataset", "drift-injection", "poisoned-test")
ERROR_TYPES = ("validation", "model", "db", "kafka", "internal")
BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1)
KNOWN_PATHS = ("/health", "/ready", "/predict", "/metrics")
REQUIRED_ENV = (
    "KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "TOPIC_TRANSACTIONS_DLQ", "KAFKA_CONSUMER_GROUP",
    "POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB",
)

# Fixed linear model of the STUB. Not trained, not XGBoost.
COEFFICIENTS = {
    "intercept": -2.0,
    "amount": 0.002,
    "features": {"V4": 0.2, "V10": -0.15, "V11": 0.15, "V12": -0.2, "V14": -0.3, "V17": -0.2},
}
MODEL_SHA256 = hashlib.sha256(
    json.dumps(COEFFICIENTS, sort_keys=True, separators=(",", ":")).encode("utf-8")
).hexdigest()

INSERT_SQL = (
    "INSERT INTO decisions (transaction_id, event_id, features_ref, fraud_score, decision, "
    "model_version, label, event_timestamp) VALUES (%s, %s, %s, %s, %s, %s, %s, %s) "
    "ON CONFLICT (transaction_id) DO NOTHING"
)

_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$")
_UUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


class ConfigError(Exception):
    """Raised when a required environment variable is missing or invalid."""


def load_env(environ, required=REQUIRED_ENV):
    missing = [n for n in required if not str(environ.get(n, "")).strip()]
    if missing:
        raise ConfigError("missing required environment variable(s): " + ", ".join(missing))
    try:
        pg_port = int(environ["POSTGRES_PORT"].strip())
    except ValueError:
        raise ConfigError("POSTGRES_PORT must be an integer, got %r" % environ["POSTGRES_PORT"])
    raw = (environ.get("FRAUD_THRESHOLD") or "").strip() or str(DEFAULT_THRESHOLD)
    try:
        threshold = float(raw)
    except ValueError:
        raise ConfigError("FRAUD_THRESHOLD must be a number between 0 and 1, got %r" % raw)
    if not 0 <= threshold <= 1:
        raise ConfigError("FRAUD_THRESHOLD must be a number between 0 and 1, got %r" % raw)
    return {
        "bootstrap": environ["KAFKA_BOOTSTRAP_SERVERS"].strip(),
        "topic": environ["TOPIC_TRANSACTIONS"].strip(),
        "dlq_topic": environ["TOPIC_TRANSACTIONS_DLQ"].strip(),
        "group": environ["KAFKA_CONSUMER_GROUP"].strip(),
        "pg_host": environ["POSTGRES_HOST"].strip(),
        "pg_port": pg_port,
        "pg_user": environ["POSTGRES_USER"].strip(),
        "pg_password": environ["POSTGRES_PASSWORD"],
        "pg_db": environ["POSTGRES_DB"].strip(),
        "threshold": threshold,
        "log_level": (environ.get("LOG_LEVEL") or "INFO").strip().upper(),
    }


# ---------------------------------------------------------------- validation
def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _check_uuid(obj, field, errors):
    if field not in obj:
        errors.append("%s is missing" % field)
    elif not isinstance(obj[field], str) or not _UUID_RE.match(obj[field]):
        errors.append("%s is not a valid UUID string" % field)


def _check_number(obj, field, errors):
    if field not in obj:
        errors.append("%s is missing" % field)
    elif not _is_number(obj[field]):
        errors.append("%s must be a number" % field)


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
    """CONTRACT section 5. Returns a list of error strings (empty = valid)."""
    if not isinstance(obj, dict):
        return ["event must be a JSON object"]
    errors = []
    sv = obj.get("schema_version")
    if "schema_version" not in obj:
        errors.append("schema_version is missing")
    elif isinstance(sv, bool) or not isinstance(sv, int) or sv != 1:
        errors.append("schema_version must be 1")
    _check_uuid(obj, "event_id", errors)
    _check_uuid(obj, "transaction_id", errors)
    ts = obj.get("event_timestamp")
    if "event_timestamp" not in obj:
        errors.append("event_timestamp is missing")
    elif not isinstance(ts, str) or not _TS_RE.match(ts):
        errors.append("event_timestamp must be ISO 8601 UTC with milliseconds and 'Z'")
    else:
        try:
            datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S.%fZ")
        except ValueError:
            errors.append("event_timestamp is not a valid date/time")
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
        if not (label is None or (isinstance(label, int) and not isinstance(label, bool) and label in (0, 1))):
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
    """CONTRACT section 2 request body."""
    if not isinstance(obj, dict):
        return ["request must be a JSON object"]
    errors = []
    _check_uuid(obj, "transaction_id", errors)
    _check_features(obj, errors)
    _check_number(obj, "amount", errors)
    return errors


# ------------------------------------------------------------------- scoring
def score_transaction(features, amount):
    """Deterministic logistic of a fixed linear combination (STUB, no ML)."""
    z = COEFFICIENTS["intercept"] + COEFFICIENTS["amount"] * float(amount)
    for name, coef in COEFFICIENTS["features"].items():
        z += coef * float(features[name])
    z = max(-50.0, min(50.0, z))
    return round(1.0 / (1.0 + math.exp(-z)), 6)


def decide(score, threshold):
    """'fraud' if score >= threshold (boundary included), else 'legit'."""
    return "fraud" if score >= threshold else "legit"


def utc_timestamp_ms(now=None):
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)


def new_request_id():
    return uuid.uuid4().hex[:8]


# ---------------------------------------------------------------- HTTP logic
def error_body(code, message, request_id):
    return {"error": {"code": code, "message": message, "request_id": request_id}}


def predict(raw, threshold, request_id, model_loaded=True, now=None):
    """Handle a POST /predict body. Returns (status, body dict, decision-or-None)."""
    if not model_loaded:
        return 503, error_body("not_ready", "model is not loaded", request_id), None
    try:
        obj = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (ValueError, UnicodeDecodeError) as exc:
        return 400, error_body("invalid_request", "malformed JSON: %s" % exc, request_id), None
    errors = validate_predict_request(obj)
    if errors:
        return 422, error_body("validation_error", "; ".join(errors[:5]), request_id), None
    score = score_transaction(obj["features"], obj["amount"])
    decision = decide(score, threshold)
    body = {
        "transaction_id": obj["transaction_id"],
        "fraud_score": score,
        "decision": decision,
        "threshold": threshold,
        "model_version": MODEL_VERSION,
        "scored_at": utc_timestamp_ms(now),
    }
    return 200, body, decision


def ready_body(checks):
    """CONTRACT section 2 /ready. Returns (status, body)."""
    if all(v == "ok" for v in checks.values()):
        return 200, {"status": "ready", "model_version": MODEL_VERSION, "model_name": MODEL_NAME, "checks": dict(checks)}
    return 503, {"status": "not_ready", "checks": dict(checks)}


# ------------------------------------------------------------------- metrics
class Histogram:
    def __init__(self):
        self.counts = [0] * len(BUCKETS)
        self.total = 0.0
        self.n = 0

    def observe(self, value):
        for i, bound in enumerate(BUCKETS):
            if value <= bound:
                self.counts[i] += 1
        self.total += value
        self.n += 1


def _esc(value):
    return str(value).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")


def _labels(**kw):
    return ",".join('%s="%s"' % (k, _esc(v)) for k, v in kw.items())


class Metrics:
    """Thread-safe in-memory registry for the section 4 inference-api metrics."""

    def __init__(self, topic="transactions", group="inference-api"):
        self.lock = threading.Lock()
        self.topic, self.group = topic, group
        self.http_requests = {}
        self.http_duration = {}
        self.errors = {t: 0 for t in ERROR_TYPES}
        self.consumed = {topic: 0}
        self.lag = {(topic, group): 0}
        self.inference = {MODEL_VERSION: Histogram()}
        self.predictions = {}
        self.db_write = Histogram()

    def observe_http(self, method, path, status, seconds):
        path = path if path in KNOWN_PATHS else "other"
        with self.lock:
            key = (method, path, str(status))
            self.http_requests[key] = self.http_requests.get(key, 0) + 1
            self.http_duration.setdefault((method, path), Histogram()).observe(seconds)

    def inc_error(self, etype):
        with self.lock:
            self.errors[etype] = self.errors.get(etype, 0) + 1

    def inc_consumed(self):
        with self.lock:
            self.consumed[self.topic] += 1

    def set_lag(self, value):
        with self.lock:
            self.lag[(self.topic, self.group)] = value

    def observe_inference(self, seconds, decision):
        with self.lock:
            self.inference.setdefault(MODEL_VERSION, Histogram()).observe(seconds)
            key = (decision, MODEL_VERSION)
            self.predictions[key] = self.predictions.get(key, 0) + 1

    def observe_db_write(self, seconds):
        with self.lock:
            self.db_write.observe(seconds)

    def render(self):
        return render_metrics(self)


def _hist_lines(name, label_str, hist):
    prefix = label_str + "," if label_str else ""
    out = []
    for bound, count in zip(BUCKETS, hist.counts):
        out.append('%s_bucket{%sle="%s"} %d' % (name, prefix, "%g" % bound, count))
    out.append('%s_bucket{%sle="+Inf"} %d' % (name, prefix, hist.n))
    suffix = "{%s}" % label_str if label_str else ""
    out.append("%s_sum%s %s" % (name, suffix, repr(float(hist.total))))
    out.append("%s_count%s %d" % (name, suffix, hist.n))
    return out


def render_metrics(m):
    with m.lock:
        L = []
        L += ["# HELP chronosml_http_requests_total HTTP requests.", "# TYPE chronosml_http_requests_total counter"]
        for (method, path, status), v in sorted(m.http_requests.items()):
            L.append("chronosml_http_requests_total{%s} %d" % (_labels(method=method, path=path, status=status), v))
        L += ["# HELP chronosml_http_request_duration_seconds HTTP request duration.",
              "# TYPE chronosml_http_request_duration_seconds histogram"]
        for (method, path), h in sorted(m.http_duration.items()):
            L += _hist_lines("chronosml_http_request_duration_seconds", _labels(method=method, path=path), h)
        L += ["# HELP chronosml_errors_total Errors by service and type.", "# TYPE chronosml_errors_total counter"]
        for etype in sorted(m.errors):
            L.append("chronosml_errors_total{%s} %d" % (_labels(service=SERVICE, type=etype), m.errors[etype]))
        L += ["# HELP chronosml_events_consumed_total Events consumed from the broker.",
              "# TYPE chronosml_events_consumed_total counter"]
        for topic, v in sorted(m.consumed.items()):
            L.append("chronosml_events_consumed_total{%s} %d" % (_labels(topic=topic), v))
        L += ["# HELP chronosml_consumer_lag Consumer lag in messages.", "# TYPE chronosml_consumer_lag gauge"]
        for (topic, group), v in sorted(m.lag.items()):
            L.append("chronosml_consumer_lag{%s} %d" % (_labels(topic=topic, group=group), v))
        L += ["# HELP chronosml_inference_duration_seconds Scoring duration.",
              "# TYPE chronosml_inference_duration_seconds histogram"]
        for mv, h in sorted(m.inference.items()):
            L += _hist_lines("chronosml_inference_duration_seconds", _labels(model_version=mv), h)
        L += ["# HELP chronosml_predictions_total Predictions by decision.", "# TYPE chronosml_predictions_total counter"]
        for (decision, mv), v in sorted(m.predictions.items()):
            L.append("chronosml_predictions_total{%s} %d" % (_labels(decision=decision, model_version=mv), v))
        L += ["# HELP chronosml_model_info Active model (always 1). STUB model.", "# TYPE chronosml_model_info gauge",
              "chronosml_model_info{%s} 1" % _labels(model_name=MODEL_NAME, model_version=MODEL_VERSION, model_sha256=MODEL_SHA256)]
        L += ["# HELP chronosml_db_write_duration_seconds PostgreSQL decision write duration.",
              "# TYPE chronosml_db_write_duration_seconds histogram"]
        L += _hist_lines("chronosml_db_write_duration_seconds", "", m.db_write)
    return "\n".join(L) + "\n"


# ------------------------------------------------------------------ consumer
def features_ref(topic, partition, offset):
    return "kafka:%s:%d:%d" % (topic, partition, offset)


def process_event(raw, topic, partition, offset, threshold):
    """Validate and score one consumed message value.

    Returns ("invalid", error_text) or ("ok", params) where params is the
    INSERT_SQL parameter tuple.
    """
    try:
        event = json.loads(raw.decode("utf-8") if isinstance(raw, (bytes, bytearray)) else raw)
    except (ValueError, UnicodeDecodeError) as exc:
        return "invalid", "malformed JSON: %s" % exc
    errors = validate_event(event)
    if errors:
        return "invalid", "; ".join(errors[:5])
    score = score_transaction(event["features"], event["amount"])
    params = (
        event["transaction_id"], event["event_id"], features_ref(topic, partition, offset),
        score, decide(score, threshold), MODEL_VERSION, event["label"], event["event_timestamp"],
    )
    return "ok", params
