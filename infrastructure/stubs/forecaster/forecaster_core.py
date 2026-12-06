# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
"""Forecaster stub core: configuration, signal modes and the Prometheus text renderer.

No forecasting model. It only publishes a scripted signal so KEDA and the stale-signal
fallback can be tested. Standard library only.
"""
import csv
import math
import threading
import time

MODES = ("constant", "schedule", "stale", "nan", "negative", "missing")
STALE_AGE_SECONDS = 600
DEFAULT_VALUE = 50.0
DEFAULT_REFRESH_SECONDS = 30.0
NEGATIVE_VALUE = -1.0

FORECAST_METRIC = "chronosml_forecast_requests_per_second"
TIMESTAMP_METRIC = "chronosml_forecast_timestamp_seconds"
ERRORS_METRIC = "chronosml_errors_total"


class ConfigError(Exception):
    """Invalid or missing configuration."""


def _positive_float(env, name, default):
    raw = env.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError("%s must be a number, got %r" % (name, raw))
    if not math.isfinite(value):
        raise ConfigError("%s must be finite, got %r" % (name, raw))
    return value


def load_schedule(path):
    """Read a CSV of 'offset_seconds,value' (optional header). Returns a sorted list of tuples."""
    rows = []
    try:
        with open(path, newline="", encoding="utf-8") as fh:
            for lineno, row in enumerate(csv.reader(fh), start=1):
                if not row or not "".join(row).strip():
                    continue
                if lineno == 1 and row[0].strip() == "offset_seconds":
                    continue
                if len(row) != 2:
                    raise ConfigError("%s line %d: expected 'offset_seconds,value'" % (path, lineno))
                try:
                    offset, value = float(row[0]), float(row[1])
                except ValueError:
                    raise ConfigError("%s line %d: non numeric field" % (path, lineno))
                if not (math.isfinite(offset) and offset >= 0 and math.isfinite(value)):
                    raise ConfigError("%s line %d: offset must be >= 0 and values finite" % (path, lineno))
                rows.append((offset, value))
    except OSError as exc:
        raise ConfigError("cannot read STUB_FORECAST_SCHEDULE %s: %s" % (path, exc))
    if not rows:
        raise ConfigError("STUB_FORECAST_SCHEDULE %s has no data rows" % path)
    return sorted(rows)


def load_env(env):
    """Validate the environment. Returns a config dict."""
    mode = (env.get("STUB_FORECAST_MODE") or "constant").strip()
    if mode not in MODES:
        raise ConfigError("STUB_FORECAST_MODE must be one of %s, got %r" % (", ".join(MODES), mode))
    refresh = _positive_float(env, "FORECAST_REFRESH_SECONDS", DEFAULT_REFRESH_SECONDS)
    if refresh <= 0:
        raise ConfigError("FORECAST_REFRESH_SECONDS must be > 0")
    value = _positive_float(env, "STUB_FORECAST_VALUE", DEFAULT_VALUE)
    if value < 0:
        raise ConfigError("STUB_FORECAST_VALUE must be >= 0 (use mode 'negative' for invalid values)")
    schedule = None
    if mode == "schedule":
        path = (env.get("STUB_FORECAST_SCHEDULE") or "").strip()
        if not path:
            raise ConfigError("STUB_FORECAST_SCHEDULE is required when STUB_FORECAST_MODE=schedule")
        schedule = load_schedule(path)
    return {"mode": mode, "value": value, "refresh": refresh, "schedule": schedule}


def schedule_value(schedule, elapsed):
    """Value of the last row whose offset <= elapsed (first row before the first offset)."""
    current = schedule[0][1]
    for offset, value in schedule:
        if offset <= elapsed:
            current = value
        else:
            break
    return current


def signal(cfg, start, now, last_refresh):
    """Return (value or None, timestamp) for the configured mode.

    value None means the forecast gauge is not exposed (mode 'missing').
    """
    mode = cfg["mode"]
    if mode == "stale":
        return cfg["value"], start - STALE_AGE_SECONDS
    if mode == "nan":
        return float("nan"), last_refresh
    if mode == "negative":
        return NEGATIVE_VALUE, last_refresh
    if mode == "missing":
        return None, last_refresh
    if mode == "schedule":
        return schedule_value(cfg["schedule"], now - start), last_refresh
    return cfg["value"], last_refresh


def format_number(value):
    if math.isnan(value):
        return "NaN"
    if math.isinf(value):
        return "+Inf" if value > 0 else "-Inf"
    return repr(float(value))


def render_metrics(value, timestamp, errors=0):
    """Prometheus text format. value None omits the forecast gauge (missing mode)."""
    lines = []
    if value is not None:
        lines += [
            "# HELP %s Forecast requests per second, 5 minutes ahead (STUB signal)." % FORECAST_METRIC,
            "# TYPE %s gauge" % FORECAST_METRIC,
            '%s{horizon="5m"} %s' % (FORECAST_METRIC, format_number(value)),
        ]
    lines += [
        "# HELP %s Unix time at which the forecast was last produced." % TIMESTAMP_METRIC,
        "# TYPE %s gauge" % TIMESTAMP_METRIC,
        "%s %s" % (TIMESTAMP_METRIC, format_number(float(timestamp))),
        "# HELP %s Errors by service." % ERRORS_METRIC,
        "# TYPE %s counter" % ERRORS_METRIC,
        '%s{service="forecaster"} %d' % (ERRORS_METRIC, errors),
    ]
    return "\n".join(lines) + "\n"


class State:
    """Mutable runtime state shared by the refresh thread and the HTTP handler."""

    def __init__(self, cfg, clock=time.time):
        self.cfg = cfg
        self.clock = clock
        self.start = clock()
        self.last_refresh = self.start
        self.errors = 0
        self._lock = threading.Lock()

    def refresh(self):
        with self._lock:
            self.last_refresh = self.clock()

    def count_error(self):
        with self._lock:
            self.errors += 1

    def metrics_text(self):
        with self._lock:
            value, ts = signal(self.cfg, self.start, self.clock(), self.last_refresh)
            return render_metrics(value, ts, self.errors)
