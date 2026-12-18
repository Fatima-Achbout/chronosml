"""Prometheus text exposition with the standard library (CONTRACT section 4)."""
import threading
from typing import Dict

SERVICE = "producer"
ERROR_TYPES = ("validation", "model", "db", "kafka", "internal")


def _escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


class Metrics:
    """Thread-safe counters: chronosml_events_published_total and chronosml_errors_total."""

    def __init__(self, topic: str):
        self._lock = threading.Lock()
        self._published: Dict[str, int] = {topic: 0}
        self._errors: Dict[str, int] = {name: 0 for name in ERROR_TYPES}

    def inc_published(self, topic: str, count: int = 1) -> None:
        with self._lock:
            self._published[topic] = self._published.get(topic, 0) + count

    def inc_error(self, error_type: str, count: int = 1) -> None:
        if error_type not in ERROR_TYPES:
            raise ValueError("unknown error type: %s" % error_type)
        with self._lock:
            self._errors[error_type] += count

    def published(self, topic: str) -> int:
        with self._lock:
            return self._published.get(topic, 0)

    def errors(self, error_type: str) -> int:
        with self._lock:
            return self._errors[error_type]

    def render(self) -> str:
        with self._lock:
            published = dict(self._published)
            errors = dict(self._errors)
        lines = [
            "# HELP chronosml_events_published_total Events acknowledged by the broker.",
            "# TYPE chronosml_events_published_total counter",
        ]
        for topic in sorted(published):
            lines.append('chronosml_events_published_total{topic="%s"} %d' % (_escape(topic), published[topic]))
        lines += [
            "# HELP chronosml_errors_total Errors by service and type.",
            "# TYPE chronosml_errors_total counter",
        ]
        for name in ERROR_TYPES:
            lines.append('chronosml_errors_total{service="%s",type="%s"} %d' % (SERVICE, name, errors[name]))
        return "\n".join(lines) + "\n"
