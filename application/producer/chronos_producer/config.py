"""Environment configuration (CONTRACT section 3). Fails fast; never prints values."""
from dataclasses import dataclass
from typing import Mapping, Optional, Sequence

from .profiles import PROFILE_NORMAL, PROFILES

REQUIRED_ENV = ("KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS", "PRODUCER_RATE_EPS", "DATASET_PATH")
# --from-jsonl publishes a file once: no dataset and no rate needed.
JSONL_REQUIRED_ENV = ("KAFKA_BOOTSTRAP_SERVERS", "TOPIC_TRANSACTIONS")
LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")


class ConfigError(Exception):
    """A required variable is missing or invalid. The message never contains values."""


@dataclass(frozen=True)
class Config:
    bootstrap_servers: str
    topic: str
    rate_eps: Optional[float]
    dataset_path: str
    log_level: str
    profile: str = "normal"
    rate_schedule_path: Optional[str] = None


def load_config(environ: Mapping[str, str], required: Sequence[str] = REQUIRED_ENV) -> Config:
    """Validate `environ` and return the configuration.

    Every missing (unset or blank) variable is named in one error message.
    """
    def get(name: str) -> str:
        return str(environ.get(name) or "").strip()

    missing = [name for name in required if not get(name)]
    if missing:
        raise ConfigError("missing required environment variable(s): " + ", ".join(missing))

    rate = None
    if "PRODUCER_RATE_EPS" in required:
        try:
            rate = float(get("PRODUCER_RATE_EPS"))
        except ValueError:
            rate = float("nan")
        if not (rate > 0) or rate == float("inf"):
            raise ConfigError("PRODUCER_RATE_EPS must be a finite number greater than 0")

    level = get("LOG_LEVEL").upper() or "INFO"
    if level not in LOG_LEVELS:
        raise ConfigError("LOG_LEVEL must be one of " + ", ".join(LOG_LEVELS))

    profile = get("PRODUCER_PROFILE").lower() or PROFILE_NORMAL
    if profile not in PROFILES:
        raise ConfigError("PRODUCER_PROFILE must be one of " + ", ".join(PROFILES))

    return Config(
        bootstrap_servers=get("KAFKA_BOOTSTRAP_SERVERS"),
        topic=get("TOPIC_TRANSACTIONS"),
        rate_eps=rate,
        dataset_path=get("DATASET_PATH"),
        log_level=level,
        profile=profile,
        rate_schedule_path=get("PRODUCER_RATE_SCHEDULE") or None,
    )
