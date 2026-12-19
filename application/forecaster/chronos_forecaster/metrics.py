"""Forecaster state and Prometheus text exposition (CONTRACT section 4)."""
import threading
from typing import Optional

SERVICE = "forecaster"
HORIZON = "5m"
ERROR_TYPES = ("validation", "model", "db", "kafka", "internal")


class ForecastState:
    """Thread-safe holder of the last published forecast, its timestamp and the error counters.

    Before the first publication neither the forecast gauge nor the timestamp gauge is exposed.
    A failed refresh never touches the value or the timestamp.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._value: Optional[float] = None
        self._timestamp: Optional[float] = None
        self._model: Optional[str] = None
        self._vm_answered = False
        self._errors = {name: 0 for name in ERROR_TYPES}

    def publish(self, value: float, timestamp: float, model: str) -> None:
        with self._lock:
            self._value = float(value)
            self._timestamp = float(timestamp)
            self._model = model
            self._vm_answered = True

    def inc_error(self, error_type: str, count: int = 1) -> None:
        if error_type not in ERROR_TYPES:
            raise ValueError("unknown error type: %s" % error_type)
        with self._lock:
            self._errors[error_type] += count

    def errors(self, error_type: str) -> int:
        with self._lock:
            return self._errors[error_type]

    @property
    def value(self) -> Optional[float]:
        with self._lock:
            return self._value

    @property
    def timestamp(self) -> Optional[float]:
        with self._lock:
            return self._timestamp

    @property
    def model(self) -> Optional[str]:
        with self._lock:
            return self._model

    @property
    def vm_answered(self) -> bool:
        with self._lock:
            return self._vm_answered

    def render(self) -> str:
        with self._lock:
            value, timestamp = self._value, self._timestamp
            errors = dict(self._errors)
        lines = []
        if value is not None and timestamp is not None:
            lines += [
                "# HELP chronosml_forecast_requests_per_second Events per second predicted for now + 5 minutes (synthetic demo traffic).",
                "# TYPE chronosml_forecast_requests_per_second gauge",
                'chronosml_forecast_requests_per_second{horizon="%s"} %s' % (HORIZON, repr(value)),
                "# HELP chronosml_forecast_timestamp_seconds Unix time of the last successful forecast publication.",
                "# TYPE chronosml_forecast_timestamp_seconds gauge",
                "chronosml_forecast_timestamp_seconds %s" % repr(timestamp),
            ]
        lines += [
            "# HELP chronosml_errors_total Errors by service and type.",
            "# TYPE chronosml_errors_total counter",
        ]
        for name in ERROR_TYPES:
            lines.append('chronosml_errors_total{service="%s",type="%s"} %d' % (SERVICE, name, errors[name]))
        return "\n".join(lines) + "\n"
