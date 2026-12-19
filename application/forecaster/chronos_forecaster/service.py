"""Refresh loop: fetch the series, forecast, publish only a valid value.

IO is injected (`fetch`, `forecast`, `clock`), so the logic is testable without VictoriaMetrics.
On any failure the previous value stays and the timestamp does NOT advance, so the Engineer 1
stale rule (CONTRACT section 4: age above 120 s) switches KEDA to the consumer-lag fallback.
"""
import logging
import math
import threading
import time
from typing import Callable, Optional, Tuple

from .metrics import ForecastState
from .models import ForecastError, select
from .series import DEFAULT_STEP_SECONDS, SeriesError, fetch_series

log = logging.getLogger("forecaster")

Fetch = Callable[[], Tuple[object, float]]
MAX_FUTURE_SKEW_SECONDS = 60.0


class Refresher:
    def __init__(self, state: ForecastState, fetch: Fetch, max_data_age_seconds: float,
                 forecast=select, clock: Callable[[], float] = time.time,
                 step_seconds: int = DEFAULT_STEP_SECONDS):
        self.state = state
        self._fetch = fetch
        self._forecast = forecast
        self._clock = clock
        self._max_age = max_data_age_seconds
        self._step = step_seconds

    def run_once(self) -> bool:
        """One refresh. Returns True when a value was published."""
        try:
            values, last_ts = self._fetch()
        except SeriesError as exc:
            return self._fail("internal", "cannot read the series: %s" % exc)
        except Exception as exc:  # noqa: BLE001 - the loop must survive anything
            return self._fail("internal", "unexpected fetch error: %s" % type(exc).__name__)

        now = self._clock()
        age = now - float(last_ts)
        if age < -MAX_FUTURE_SKEW_SECONDS:
            return self._fail("internal", "newest sample is %.0f s in the future (maximum %.0f s)" % (-age, MAX_FUTURE_SKEW_SECONDS))
        if age > self._max_age:
            return self._fail("internal", "newest sample is %.0f s old (maximum %.0f s)" % (age, self._max_age))

        try:
            result = self._forecast(values, step_seconds=self._step)
        except ForecastError as exc:
            return self._fail("model", "no usable forecast: %s" % exc)
        except Exception as exc:  # noqa: BLE001
            return self._fail("model", "unexpected forecast error: %s" % type(exc).__name__)

        value = result.value
        if not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            return self._fail("model", "invalid forecast value %r from %s" % (value, result.model))

        self.state.publish(value, self._clock(), result.model)
        extra = " (%s)" % result.reason if result.reason else ""
        log.info("forecast published model=%s value=%.4f points=%d%s", result.model, value, len(values), extra)
        return True

    def _fail(self, error_type: str, message: str) -> bool:
        self.state.inc_error(error_type)
        log.warning("forecast not published, previous value kept: %s", message)
        return False


def make_fetch(cfg, client=None) -> Fetch:
    def fetch():
        return fetch_series(vm_url=cfg.vm_url, query=cfg.query, client=client,
                            timeout=getattr(cfg, "vm_timeout_seconds", 10.0))
    return fetch


def run_loop(refresher: Refresher, refresh_seconds: float, stop: threading.Event,
             on_error: Optional[Callable[[Exception], None]] = None) -> None:
    """Refresh immediately, then every `refresh_seconds` until `stop` is set."""
    while not stop.is_set():
        try:
            refresher.run_once()
        except Exception as exc:  # noqa: BLE001 - defensive: run_once already catches its failures
            refresher.state.inc_error("internal")
            log.error("refresh loop error: %s", type(exc).__name__)
            if on_error:
                on_error(exc)
        stop.wait(refresh_seconds)
