"""Read the upstream demand series from VictoriaMetrics and turn it into a regular grid.

The default query is the producer publish rate (upstream demand). It is configurable through
the `FORECAST_QUERY` environment variable or the `query` argument.
"""
import math
import os
import time

import numpy as np

DEFAULT_QUERY = "sum(rate(chronosml_events_published_total[1m]))"
DEFAULT_LOOKBACK_SECONDS = 7200
DEFAULT_STEP_SECONDS = 30
DEFAULT_VM_URL = "http://victoriametrics:8428"


class SeriesError(Exception):
    """The series could not be read or parsed."""


def validate_vm_url(url):
    """Return `url` without a trailing slash when it is a plain http/https base URL, else raise SeriesError.

    The forecaster sends no credentials, so a URL carrying user information (http://user:pw@host),
    a query string or a fragment is refused, as is any other scheme (file:, ftp:, gopher: ...).
    """
    from urllib.parse import urlsplit
    text = (url or "").strip()
    try:
        parts = urlsplit(text)
        host, _port = parts.hostname, parts.port
    except ValueError as exc:
        raise SeriesError("VM_URL is not a valid URL: %s" % exc) from None
    if parts.scheme.lower() not in ("http", "https"):
        raise SeriesError("VM_URL must use http or https, got %r" % (parts.scheme or text))
    if not host:
        raise SeriesError("VM_URL has no host")
    if parts.username is not None or parts.password is not None:
        raise SeriesError("VM_URL must not contain credentials")
    if parts.query or parts.fragment:
        raise SeriesError("VM_URL must not contain a query string or a fragment")
    return text.rstrip("/")


def query_from_env(environ=None):
    env = os.environ if environ is None else environ
    return env.get("FORECAST_QUERY") or DEFAULT_QUERY


def vm_url_from_env(environ=None):
    env = os.environ if environ is None else environ
    return (env.get("VM_URL") or DEFAULT_VM_URL).rstrip("/")


def _to_float(raw):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def parse_matrix(payload):
    """Parse a Prometheus/VictoriaMetrics `query_range` response into sorted (ts, value) pairs.

    Samples with NaN, +-Inf or unparsable values are dropped. When the response holds several
    series, values with the same timestamp are summed. Duplicated timestamps inside one series
    keep the last sample.
    """
    if not isinstance(payload, dict) or payload.get("status") != "success":
        raise SeriesError("query did not succeed: %r" % (payload.get("error") if isinstance(payload, dict) else payload))
    data = payload.get("data") or {}
    if data.get("resultType") != "matrix":
        raise SeriesError("expected a matrix result, got %r" % data.get("resultType"))
    totals = {}
    for series in data.get("result") or []:
        own = {}
        for pair in series.get("values") or []:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                continue
            ts = _to_float(pair[0])
            val = _to_float(pair[1])
            if ts is None or val is None:
                continue
            own[ts] = val
        for ts, val in own.items():
            totals[ts] = totals.get(ts, 0.0) + val
    return sorted(totals.items())


def to_grid(points, step_seconds=DEFAULT_STEP_SECONDS):
    """Place (ts, value) pairs on a regular grid of `step_seconds` between first and last sample.

    Missing steps (gaps) are filled by linear interpolation. Returns a float numpy array.
    Raises SeriesError when there is no sample.
    """
    if step_seconds <= 0:
        raise SeriesError("step must be positive")
    clean = [(float(t), float(v)) for t, v in points if math.isfinite(t) and math.isfinite(v)]
    if not clean:
        return np.array([], dtype=float)
    clean.sort()
    ts = np.array([t for t, _ in clean])
    vals = np.array([v for _, v in clean])
    n = int(round((ts[-1] - ts[0]) / step_seconds)) + 1
    grid_ts = ts[0] + step_seconds * np.arange(n)
    return np.interp(grid_ts, ts, vals)


def clean_values(values):
    """Return a float array where NaN/Inf are replaced by interpolation (edges by nearest value)."""
    arr = np.asarray(values, dtype=float)
    if arr.size == 0:
        return arr
    ok = np.isfinite(arr)
    if not ok.any():
        return np.array([], dtype=float)
    if ok.all():
        return arr
    idx = np.arange(arr.size)
    return np.interp(idx, idx[ok], arr[ok])


def fetch_series(vm_url=None, query=None, lookback_seconds=DEFAULT_LOOKBACK_SECONDS,
                 step_seconds=DEFAULT_STEP_SECONDS, now=None, client=None, timeout=10.0):
    """Query VictoriaMetrics `/api/v1/query_range` and return the regular-grid values.

    `client` is an injectable httpx-like object (`get(url, params=..., timeout=...)`); `now` is
    an injectable unix time. Returns (values, last_timestamp).
    """
    base = validate_vm_url(vm_url or vm_url_from_env())
    expr = query or query_from_env()
    end = float(time.time() if now is None else now)
    params = {"query": expr, "start": "%.3f" % (end - lookback_seconds),
              "end": "%.3f" % end, "step": "%ds" % step_seconds}
    own = client is None
    if own:
        import httpx  # lazy: keeps pure logic importable without it
        # trust_env=False: no proxy, netrc or environment based credentials; no auth is ever sent.
        client = httpx.Client(trust_env=False, follow_redirects=False)
    try:
        resp = client.get(base + "/api/v1/query_range", params=params, timeout=timeout)
        if resp.status_code != 200:
            raise SeriesError("VictoriaMetrics answered HTTP %s" % resp.status_code)
        try:
            payload = resp.json()
        except ValueError as exc:
            raise SeriesError("invalid JSON from VictoriaMetrics") from exc
    except SeriesError:
        raise
    except Exception as exc:  # network errors
        raise SeriesError("VictoriaMetrics request failed: %s" % exc) from exc
    finally:
        if own:
            client.close()
    points = parse_matrix(payload)
    if not points:
        raise SeriesError("query returned no samples")
    return to_grid(points, step_seconds), points[-1][0]
