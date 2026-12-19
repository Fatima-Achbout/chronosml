"""Forecasting models: numpy baseline, statsmodels ARIMA (lazy) and the select() policy."""
import math
import warnings
from dataclasses import dataclass

import numpy as np

from .series import DEFAULT_STEP_SECONDS, clean_values

HORIZON_SECONDS = 300
DEFAULT_MIN_POINTS = 60
DEFAULT_ARIMA_ORDER = (2, 1, 1)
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


def select(values, step_seconds=DEFAULT_STEP_SECONDS, horizon_seconds=HORIZON_SECONDS,
           min_points=DEFAULT_MIN_POINTS, arima=None, baseline=None):
    """ARIMA when there are at least `min_points`, the fit converges and the result is finite.

    Otherwise the baseline. The value is never negative or NaN; ForecastError is raised when
    even the baseline has no usable data (the caller must then not publish).
    """
    arr = clean_values(values)
    baseline = baseline or BaselineForecaster()
    arima = arima or ArimaForecaster()
    reason = ""
    if arr.size < min_points:
        reason = "series too short (%d < %d points)" % (arr.size, min_points)
    else:
        try:
            return ForecastResult(arima.forecast(arr, step_seconds, horizon_seconds), arima.name)
        except ImportError as exc:
            reason = "statsmodels unavailable: %s" % exc
        except ForecastError as exc:
            reason = "arima failed: %s" % exc
    value = baseline.forecast(arr, step_seconds, horizon_seconds)
    return ForecastResult(value, baseline.name, reason)
