"""Environment configuration (CONTRACT section 3). Fails fast; never prints values."""
from dataclasses import dataclass, field
from typing import Mapping

REQUIRED_ENV = (
    "KAFKA_BOOTSTRAP_SERVERS",
    "TOPIC_TRANSACTIONS",
    "TOPIC_TRANSACTIONS_DLQ",
    "KAFKA_CONSUMER_GROUP",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
)
DEFAULT_THRESHOLD = 0.5
DEFAULT_TRACKING_URI = "http://mlflow:5000"  # CONTRACT section 3 default
LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")


class ConfigError(Exception):
    """A variable is missing or invalid. The message names variables, never values."""


@dataclass(frozen=True)
class Config:
    kafka_bootstrap_servers: str
    topic: str
    dlq_topic: str
    consumer_group: str
    postgres_host: str
    postgres_port: int
    postgres_user: str
    postgres_password: str = field(repr=False)
    postgres_db: str = ""
    model_uri: str = ""
    model_path: str = ""
    mlflow_tracking_uri: str = ""
    fraud_threshold: float = DEFAULT_THRESHOLD
    log_level: str = "INFO"


def load_config(environ: Mapping[str, str]) -> Config:
    """Validate `environ` and return the configuration.

    Every missing (unset or blank) variable is named in one error message.
    MODEL_URI is optional; MODEL_PATH is required when MODEL_URI is empty and
    is the fallback otherwise.
    """

    def get(name: str) -> str:
        return str(environ.get(name) or "").strip()

    missing = [name for name in REQUIRED_ENV if not get(name)]
    if not get("MODEL_URI") and not get("MODEL_PATH"):
        missing.append("MODEL_PATH")
    if missing:
        raise ConfigError("missing required environment variable(s): " + ", ".join(missing))

    try:
        port = int(get("POSTGRES_PORT"))
    except ValueError:
        port = 0
    if not 1 <= port <= 65535:
        raise ConfigError("POSTGRES_PORT must be an integer between 1 and 65535")

    raw = get("FRAUD_THRESHOLD")
    try:
        threshold = float(raw) if raw else DEFAULT_THRESHOLD
    except ValueError:
        threshold = float("nan")
    if not 0.0 <= threshold <= 1.0:  # also false for NaN
        raise ConfigError("FRAUD_THRESHOLD must be a number between 0 and 1")

    level = get("LOG_LEVEL").upper() or "INFO"
    if level not in LOG_LEVELS:
        raise ConfigError("LOG_LEVEL must be one of " + ", ".join(LOG_LEVELS))

    return Config(
        kafka_bootstrap_servers=get("KAFKA_BOOTSTRAP_SERVERS"),
        topic=get("TOPIC_TRANSACTIONS"),
        dlq_topic=get("TOPIC_TRANSACTIONS_DLQ"),
        consumer_group=get("KAFKA_CONSUMER_GROUP"),
        postgres_host=get("POSTGRES_HOST"),
        postgres_port=port,
        postgres_user=get("POSTGRES_USER"),
        postgres_password=str(environ.get("POSTGRES_PASSWORD") or ""),
        postgres_db=get("POSTGRES_DB"),
        model_uri=get("MODEL_URI"),
        model_path=get("MODEL_PATH"),
        mlflow_tracking_uri=get("MLFLOW_TRACKING_URI") or DEFAULT_TRACKING_URI,
        fraud_threshold=threshold,
        log_level=level,
    )
