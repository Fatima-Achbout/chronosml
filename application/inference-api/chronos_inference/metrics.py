"""Prometheus text exposition with the standard library (CONTRACT section 4).

Exposes every inference-api metric of the contract with its exact name, labels and
the latency buckets. Counters for the consumer side (events consumed, lag, database
write duration) exist so the Kafka and PostgreSQL layer can feed them; they stay at
zero until that layer runs.
"""
import threading
from typing import Dict, Optional, Tuple

SERVICE = "inference-api"
ERROR_TYPES = ("validation", "model", "db", "kafka", "internal")
DECISION_LABELS = ("fraud", "legit")
BUCKETS = (0.001, 0.0025, 0.005, 0.01, 0.02, 0.05, 0.1, 0.25, 0.5, 1)
KNOWN_PATHS = ("/health", "/ready", "/predict", "/metrics")
OTHER_PATH = "other"


def _esc(value) -> str:
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _labels(**kw) -> str:
    return ",".join('%s="%s"' % (k, _esc(v)) for k, v in kw.items())


class _Histogram:
    def __init__(self):
        self.counts = [0] * len(BUCKETS)
        self.total = 0.0
        self.n = 0

    def observe(self, value: float) -> None:
        for i, bound in enumerate(BUCKETS):
            if value <= bound:
                self.counts[i] += 1
        self.total += value
        self.n += 1

    def lines(self, name: str, label_str: str):
        prefix = label_str + "," if label_str else ""
        out = ['%s_bucket{%sle="%s"} %d' % (name, prefix, "%g" % bound, count) for bound, count in zip(BUCKETS, self.counts)]
        out.append('%s_bucket{%sle="+Inf"} %d' % (name, prefix, self.n))
        suffix = "{%s}" % label_str if label_str else ""
        out.append("%s_sum%s %s" % (name, suffix, repr(float(self.total))))
        out.append("%s_count%s %d" % (name, suffix, self.n))
        return out


class Metrics:
    """Thread-safe registry of the inference-api metrics."""

    def __init__(self, topic: str = "transactions", group: str = "inference-api"):
        self._lock = threading.Lock()
        self._topic, self._group = topic, group
        self._http: Dict[Tuple[str, str, str], int] = {}
        self._http_duration: Dict[Tuple[str, str], _Histogram] = {}
        self._errors = {name: 0 for name in ERROR_TYPES}
        self._consumed = {topic: 0}
        self._lag = {(topic, group): 0}
        self._inference: Dict[str, _Histogram] = {}
        self._predictions: Dict[Tuple[str, str], int] = {}
        self._db_write = _Histogram()
        self._model: Optional[Tuple[str, str, str]] = None

    # -- model ------------------------------------------------------------
    def set_model(self, name: str, version: str, sha256: str) -> None:
        """Declare the active model: chronosml_model_info and zero-valued series."""
        with self._lock:
            self._model = (name, version, sha256)
            self._inference.setdefault(version, _Histogram())
            for decision in DECISION_LABELS:
                self._predictions.setdefault((decision, version), 0)

    # -- recording --------------------------------------------------------
    def observe_http(self, method: str, path: str, status: int, seconds: float) -> None:
        path = path if path in KNOWN_PATHS else OTHER_PATH
        with self._lock:
            key = (method, path, str(status))
            self._http[key] = self._http.get(key, 0) + 1
            self._http_duration.setdefault((method, path), _Histogram()).observe(seconds)

    def inc_error(self, error_type: str) -> None:
        if error_type not in ERROR_TYPES:
            raise ValueError("unknown error type: %s" % error_type)
        with self._lock:
            self._errors[error_type] += 1

    def observe_inference(self, model_version: str, decision: str, seconds: float) -> None:
        with self._lock:
            self._inference.setdefault(model_version, _Histogram()).observe(seconds)
            key = (decision, model_version)
            self._predictions[key] = self._predictions.get(key, 0) + 1

    def inc_consumed(self, count: int = 1) -> None:
        with self._lock:
            self._consumed[self._topic] += count

    def set_lag(self, value: int) -> None:
        with self._lock:
            self._lag[(self._topic, self._group)] = value

    def observe_db_write(self, seconds: float) -> None:
        with self._lock:
            self._db_write.observe(seconds)

    # -- reading ----------------------------------------------------------
    def errors(self, error_type: str) -> int:
        with self._lock:
            return self._errors[error_type]

    def render(self) -> str:
        with self._lock:
            out = ["# HELP chronosml_http_requests_total HTTP requests.", "# TYPE chronosml_http_requests_total counter"]
            for (method, path, status), v in sorted(self._http.items()):
                out.append("chronosml_http_requests_total{%s} %d" % (_labels(method=method, path=path, status=status), v))
            out += [
                "# HELP chronosml_http_request_duration_seconds HTTP request duration.",
                "# TYPE chronosml_http_request_duration_seconds histogram",
            ]
            for (method, path), hist in sorted(self._http_duration.items()):
                out += hist.lines("chronosml_http_request_duration_seconds", _labels(method=method, path=path))
            out += ["# HELP chronosml_errors_total Errors by service and type.", "# TYPE chronosml_errors_total counter"]
            for name in ERROR_TYPES:
                out.append("chronosml_errors_total{%s} %d" % (_labels(service=SERVICE, type=name), self._errors[name]))
            out += [
                "# HELP chronosml_events_consumed_total Events consumed from the broker.",
                "# TYPE chronosml_events_consumed_total counter",
            ]
            for topic, v in sorted(self._consumed.items()):
                out.append("chronosml_events_consumed_total{%s} %d" % (_labels(topic=topic), v))
            out += ["# HELP chronosml_consumer_lag Consumer lag in messages.", "# TYPE chronosml_consumer_lag gauge"]
            for (topic, group), v in sorted(self._lag.items()):
                out.append("chronosml_consumer_lag{%s} %d" % (_labels(topic=topic, group=group), v))
            out += [
                "# HELP chronosml_inference_duration_seconds Model scoring duration.",
                "# TYPE chronosml_inference_duration_seconds histogram",
            ]
            for version, hist in sorted(self._inference.items()):
                out += hist.lines("chronosml_inference_duration_seconds", _labels(model_version=version))
            out += [
                "# HELP chronosml_predictions_total Predictions by decision and model version.",
                "# TYPE chronosml_predictions_total counter",
            ]
            for (decision, version), v in sorted(self._predictions.items()):
                out.append("chronosml_predictions_total{%s} %d" % (_labels(decision=decision, model_version=version), v))
            out += [
                "# HELP chronosml_model_info Active model (always 1). Absent when no model is loaded.",
                "# TYPE chronosml_model_info gauge",
            ]
            if self._model:
                name, version, sha = self._model
                out.append("chronosml_model_info{%s} 1" % _labels(model_name=name, model_version=version, model_sha256=sha))
            out += [
                "# HELP chronosml_db_write_duration_seconds PostgreSQL decision write duration.",
                "# TYPE chronosml_db_write_duration_seconds histogram",
            ]
            out += self._db_write.lines("chronosml_db_write_duration_seconds", "")
        return "\n".join(out) + "\n"
