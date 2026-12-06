# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""Stdlib-only core of the producer STUB: event building, env loading, metrics text."""
import uuid
from datetime import datetime, timezone

SCHEMA_VERSION = 1
SERVICE = "producer"
FEATURE_NAMES = ["Time"] + ["V%d" % i for i in range(1, 29)]
REQUIRED_ENV = ("KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "DATASET_PATH", "PRODUCER_RATE_EPS")
JSONL_REQUIRED_ENV = ("KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS")
ERROR_TYPES = ("validation", "model", "db", "kafka", "internal")


class ConfigError(Exception):
    """Raised when a required environment variable is missing or invalid."""


def load_env(environ, required=REQUIRED_ENV):
    """Validate and return the configuration. Names every missing variable."""
    missing = [name for name in required if not str(environ.get(name, "")).strip()]
    if missing:
        raise ConfigError("missing required environment variable(s): " + ", ".join(missing))
    cfg = {
        "bootstrap": environ["KAFKA_BOOTSTRAP_SERVERS"].strip(),
        "topic": environ["TOPIC_TRANSACTIONS"].strip(),
        "log_level": (environ.get("LOG_LEVEL") or "INFO").strip().upper(),
        "dataset_path": (environ.get("DATASET_PATH") or "").strip(),
        "rate_eps": None,
    }
    if "PRODUCER_RATE_EPS" in required:
        raw = environ["PRODUCER_RATE_EPS"].strip()
        try:
            rate = float(raw)
        except ValueError:
            raise ConfigError("PRODUCER_RATE_EPS must be a positive number, got %r" % raw)
        if not rate > 0 or rate == float("inf"):
            raise ConfigError("PRODUCER_RATE_EPS must be a positive number, got %r" % raw)
        cfg["rate_eps"] = rate
    return cfg


def utc_timestamp_ms(now=None):
    now = now or datetime.now(timezone.utc)
    now = now.astimezone(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (now.microsecond // 1000)


def row_to_event(row, now=None):
    """Build a CONTRACT section 5 event from a dataset CSV row (dict of strings)."""
    features = {name: float(row[name]) for name in FEATURE_NAMES}
    label = int(float(row["Class"]))
    if label not in (0, 1):
        raise ValueError("Class must be 0 or 1, got %r" % row["Class"])
    return {
        "schema_version": SCHEMA_VERSION,
        "event_id": str(uuid.uuid4()),
        "transaction_id": str(uuid.uuid4()),
        "event_timestamp": utc_timestamp_ms(now),
        "amount": float(row["Amount"]),
        "features": features,
        "label_available": True,
        "label": label,
        "source": "dataset",
    }


def render_metrics(published, errors):
    """Prometheus text. published: {topic: int}; errors: {type: int}."""
    lines = [
        "# HELP chronosml_events_published_total Events published to the broker.",
        "# TYPE chronosml_events_published_total counter",
    ]
    for topic in sorted(published):
        lines.append('chronosml_events_published_total{topic="%s"} %d' % (topic, published[topic]))
    lines += [
        "# HELP chronosml_errors_total Errors by service and type.",
        "# TYPE chronosml_errors_total counter",
    ]
    merged = {t: 0 for t in ERROR_TYPES}
    merged.update(errors)
    for etype in sorted(merged):
        lines.append('chronosml_errors_total{service="%s",type="%s"} %d' % (SERVICE, etype, merged[etype]))
    return "\n".join(lines) + "\n"
