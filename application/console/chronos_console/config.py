"""Environment configuration (CONTRACT section 3 names). Fails fast; never prints values."""
from dataclasses import dataclass, field
from typing import Dict, Mapping
from urllib.parse import urlsplit

REQUIRED_ENV = ("POSTGRES_HOST", "POSTGRES_PORT", "POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "VM_URL",
                "INFERENCE_URL")
DEFAULT_THRESHOLD = 0.5
LOG_LEVELS = ("CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG")
# Tools the interface can link to. The address is the one the browser uses, so it is optional.
LINK_ENV = {"grafana": "LINK_GRAFANA", "mlflow": "LINK_MLFLOW", "prefect": "LINK_PREFECT", "argocd": "LINK_ARGOCD"}


class ConfigError(Exception):
    """A variable is missing or invalid. The message names variables, never values."""


@dataclass(frozen=True)
class Config:
    postgres_host: str
    postgres_port: int
    postgres_user: str
    postgres_password: str = field(repr=False)
    postgres_db: str
    vm_url: str
    inference_url: str
    fraud_threshold: float = DEFAULT_THRESHOLD
    links: Dict[str, str] = field(default_factory=dict)
    log_level: str = "INFO"


def _http_url(name: str, value: str) -> str:
    try:
        parts = urlsplit(value)
        valid = parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
    except ValueError:
        valid = False
    if not valid:
        raise ConfigError(name + " must be an http or https address without credentials")
    return value.rstrip("/")


def load_config(environ: Mapping[str, str]) -> Config:
    """Validate `environ`. Every missing variable is named in one error message."""

    def get(name: str) -> str:
        return str(environ.get(name) or "").strip()

    missing = [name for name in REQUIRED_ENV if not get(name)]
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
        postgres_host=get("POSTGRES_HOST"),
        postgres_port=port,
        postgres_user=get("POSTGRES_USER"),
        postgres_password=str(environ.get("POSTGRES_PASSWORD") or ""),
        postgres_db=get("POSTGRES_DB"),
        vm_url=_http_url("VM_URL", get("VM_URL")),
        inference_url=_http_url("INFERENCE_URL", get("INFERENCE_URL")),
        fraud_threshold=threshold,
        links={tool: _http_url(name, get(name)) for tool, name in LINK_ENV.items() if get(name)},
        log_level=level,
    )
