"""Forecasting models: numpy baseline, statsmodels ARIMA (lazy) and the select() policy."""
import math
import warnings
from dataclasses import dataclass

import numpy as np

from .series import DEFAULT_STEP_SECONDS, clean_values

HORIZON_SECONDS = 300
DEFAULT_MIN_POINTS = 60
# (0, 2, 1) extrapolates a local trend. With one differencing the forecast falls back to the
# current rate, so it never announces a ramp (ADR-0004).
DEFAULT_ARIMA_ORDER = (0, 2, 1)
RISING_STEPS = 3
RISING_MIN_RATIO = 0.05
BASELINE_WINDOW = 20


class ForecastError(Exception):
    """A model could not produce a usable forecast; the caller must not publish."""


def horizon_steps(horizon_seconds=HORIZON_SECONDS, step_seconds=DEFAULT_STEP_SECONDS):
    """Number of grid steps to reach the horizon (300 s / 30 s = 10)."""
    if step_seconds <= 0 or horizon_seconds <= 0:
        raise ValueError("horizon and step must be positive")
    return int(math.ceil(horizon_seconds / step_seconds))


def _finalize(value):
    value = float(value)
    if not math.isfinite(value):
        raise ForecastError("non-finite forecast")
    return max(0.0, value)


def rising_trend(values, step_seconds=DEFAULT_STEP_SECONDS, horizon_seconds=HORIZON_SECONDS):
    """Linear projection of the last steps when the demand clearly rises, else None.

    "Clearly" means `RISING_STEPS` consecutive increases, each above `RISING_MIN_RATIO` of the
    last value. A long history of flat demand makes the ARIMA fit smooth out the start of a ramp;
    this rule reacts to it within a few samples.
    """
    arr = clean_values(values)
    if arr.size <= RISING_STEPS:
        return None
    last = float(arr[-1])
    increases = np.diff(arr[-(RISING_STEPS + 1):])
    if last <= 0 or not (increases > RISING_MIN_RATIO * last).all():
        return None
    return _finalize(last + float(increases.mean()) * horizon_steps(horizon_seconds, step_seconds))


class BaselineForecaster:
    """Last value plus a linear trend fitted on a recent window, clipped at 0."""

    name = "baseline"

    def __init__(self, window=BASELINE_WINDOW):
        if window < 2:
            raise ValueError("window must be at least 2")
        self.window = window

    def forecast(self, values, step_seconds=DEFAULT_STEP_SECONDS, horizon_seconds=HORIZON_SECONDS):
        arr = clean_values(values)
        if arr.size == 0:
            raise ForecastError("no usable data point")
        steps = horizon_steps(horizon_seconds, step_seconds)
        last = float(arr[-1])
        recent = arr[-self.window:]
        if recent.size < 2:
            return _finalize(last)
        x = np.arange(recent.size, dtype=float)
        slope = float(np.polyfit(x, recent, 1)[0])
        return _finalize(last + slope * steps)


class ArimaForecaster:
    """ARIMA point forecast at now + horizon. statsmodels is imported lazily (image only)."""

    name = "arima"

    def __init__(self, order=DEFAULT_ARIMA_ORDER, maxiter=50):
        if len(order) != 3:
            raise ValueError("order must be (p, d, q)")
        self.order = tuple(int(o) for o in order)
        self.maxiter = maxiter

    @staticmethod
    def _load():
        from statsmodels.tsa.arima.model import ARIMA  # noqa: PLC0415
        return ARIMA

    def forecast(self, values, step_seconds=DEFAULT_STEP_SECONDS, horizon_seconds=HORIZON_SECONDS):
        arr = clean_values(values)
        if arr.size == 0:
            raise ForecastError("no usable data point")
        steps = horizon_steps(horizon_seconds, step_seconds)
        arima_cls = self._load()  # ImportError propagates to select()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                result = arima_cls(arr, order=self.order).fit(method_kwargs={"maxiter": self.maxiter})
                retvals = getattr(result, "mle_retvals", None) or {}
                if retvals and not retvals.get("converged", True):
                    raise ForecastError("ARIMA fit did not converge")
                point = np.asarray(result.forecast(steps=steps), dtype=float)[-1]
        except ForecastError:
            raise
        except Exception as exc:
            raise ForecastError("ARIMA fit failed: %s" % exc) from exc
        return _finalize(point)


@dataclass(frozen=True)
class ForecastResult:
    value: float
    model: str
    reason: str = ""


def _with_trend(arr, value, name, reason, step_seconds, horizon_seconds):
    def note(text):
        return "; ".join(r for r in (reason, text) if r)

    trend = rising_trend(arr, step_seconds, horizon_seconds)
    if trend is not None and trend > value:
        return ForecastResult(trend, name, note("raised to the rising trend"))
    current = _finalize(arr[-1])
    if value < current:
        return ForecastResult(current, name, note("kept at the current rate"))
    return ForecastResult(value, name, reason)


def select(values, step_seconds=DEFAULT_STEP_SECONDS, horizon_seconds=HORIZON_SECONDS,
           min_points=DEFAULT_MIN_POINTS, arima=None, baseline=None):
    """ARIMA when there are at least `min_points`, the fit converges and the result is finite.

    Otherwise the baseline. A clearly rising demand raises the forecast to its linear projection
    (`rising_trend`): too many pods for a few minutes cost less than a late scale-up; the
    maximum number of replicas bounds the excess. For the same reason a predicted fall is not
    published: the value stays at the current rate until the demand really falls.
    It is never negative or NaN; ForecastError is raised when even the baseline has no usable
    data (the caller must then not publish).
    """
    arr = clean_values(values)
    baseline = baseline or BaselineForecaster()
    arima = arima or ArimaForecaster()
    reason = ""
    if arr.size < min_points:
        reason = "series too short (%d < %d points)" % (arr.size, min_points)
    else:
        try:
            return _with_trend(arr, arima.forecast(arr, step_seconds, horizon_seconds), arima.name, "",
                               step_seconds, horizon_seconds)
        except ImportError as exc:
            reason = "statsmodels unavailable: %s" % exc
        except ForecastError as exc:
            reason = "arima failed: %s" % exc
    value = baseline.forecast(arr, step_seconds, horizon_seconds)
    return _with_trend(arr, value, baseline.name, reason, step_seconds, horizon_seconds)
