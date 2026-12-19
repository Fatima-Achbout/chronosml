"""Environment configuration of the forecaster service (CONTRACT section 3)."""
from dataclasses import dataclass
from typing import Mapping

from .series import DEFAULT_QUERY, DEFAULT_VM_URL, SeriesError, validate_vm_url

DEFAULT_REFRESH_SECONDS = 30.0
DEFAULT_VM_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_DATA_AGE_SECONDS = 300.0
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


class ConfigError(Exception):
    """An environment variable has an invalid value."""


@dataclass(frozen=True)
class Config:
    vm_url: str
    refresh_seconds: float
    query: str
    max_data_age_seconds: float
    log_level: str
    vm_timeout_seconds: float = DEFAULT_VM_TIMEOUT_SECONDS


def _vm_url(environ):
    try:
        return validate_vm_url(environ.get("VM_URL") or DEFAULT_VM_URL)
    except SeriesError as exc:
        raise ConfigError(str(exc)) from None


def _positive(environ, name, default):
    raw = (environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError("%s must be a number, got %r" % (name, raw)) from None
    if not value > 0 or value == float("inf"):
        raise ConfigError("%s must be a positive finite number, got %r" % (name, raw))
    return value


def load_config(environ: Mapping[str, str]) -> Config:
    """Read the configuration. Defaults are the CONTRACT section 3 values.

    `FORECAST_QUERY` and `FORECAST_MAX_DATA_AGE_SECONDS` are optional extras (ADR-0004 series);
    a series whose newest sample is older than the maximum age is not forecast.
    """
    level = (environ.get("LOG_LEVEL") or "INFO").strip().upper()
    if level not in LOG_LEVELS:
        raise ConfigError("LOG_LEVEL must be one of %s, got %r" % (", ".join(LOG_LEVELS), level))
    return Config(
        vm_url=_vm_url(environ),
        refresh_seconds=_positive(environ, "FORECAST_REFRESH_SECONDS", DEFAULT_REFRESH_SECONDS),
        query=(environ.get("FORECAST_QUERY") or DEFAULT_QUERY).strip(),
        max_data_age_seconds=_positive(environ, "FORECAST_MAX_DATA_AGE_SECONDS", DEFAULT_MAX_DATA_AGE_SECONDS),
        log_level=level,
        vm_timeout_seconds=_positive(environ, "FORECAST_VM_TIMEOUT_SECONDS", DEFAULT_VM_TIMEOUT_SECONDS),
    )
