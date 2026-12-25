"""Read-only queries on VictoriaMetrics and on the inference API (CONTRACT sections 2 and 4)."""
import math
import time
from typing import Any, Dict, List, Optional

import httpx

TIMEOUT_SECONDS = 4.0
# Period -> (seconds, step). The step keeps every chart under 250 points.
RANGES = {"5m": (300, 5), "15m": (900, 15), "1h": (3600, 15), "24h": (86400, 360), "7d": (604800, 2700)}
HISTORY_CELLS = 60  # cells of the availability and alert strips
FORECAST_HORIZON_SECONDS = 300
FORECAST_MAX_AGE_SECONDS = 120  # CONTRACT section 4: an older forecast is ignored

_APP = 'namespace!="chronosml-test"'  # the chaos namespace is not production; Compose has no namespace label
_PREDICT = 'chronosml_http_request_duration_seconds_bucket{path="/predict",%s}' % _APP
SERIES = {
    "rate": "sum(rate(chronosml_events_consumed_total{%s}[1m]))" % _APP,
    "forecast": 'max(chronosml_forecast_requests_per_second{horizon="5m"})',
    "scoring_p99": "histogram_quantile(0.99, sum by (le) (rate(chronosml_inference_duration_seconds_bucket{%s}[1m])))" % _APP,
    "lag": "max(chronosml_consumer_lag{%s})" % _APP,
    "replicas": 'count(up{service="inference-api",%s} == 1)' % _APP,
}
CURRENT = {
    "rate": SERIES["rate"],
    "forecast": SERIES["forecast"],
    "forecast_age": "min(time() - chronosml_forecast_timestamp_seconds)",
    "latency_p99": "histogram_quantile(0.99, sum by (le) (rate(%s[5m])))" % _PREDICT,
    "scoring_p99": "histogram_quantile(0.99, sum by (le) (rate(chronosml_inference_duration_seconds_bucket{%s}[5m])))" % _APP,
    "lag": SERIES["lag"],
    "replicas": SERIES["replicas"],
}
QUALITY = {
    "drift_detected": "max(last_over_time(chronosml_drift_detected[1d]))",
    "drift_share": "max(last_over_time(chronosml_drift_share_drifted_columns[1d]))",
    "drift_last_run": "max(last_over_time(chronosml_drift_last_run_timestamp_seconds[1d]))",
    "data_quality_alerts": "max(last_over_time(chronosml_data_quality_alerts[1d]))",
    "performance_alert": "max(last_over_time(chronosml_model_performance_alert[1d]))",
}


class MonitoringError(Exception):
    """VictoriaMetrics did not give a usable answer."""


class InferenceError(Exception):
    """The inference API did not answer."""


def _number(raw: Any) -> Optional[float]:
    value = float(raw)
    return value if math.isfinite(value) else None


class Monitoring:
    def __init__(self, vm_url: str, client: Optional[httpx.Client] = None):
        self._url = vm_url
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)

    def _get(self, path: str, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        try:
            response = self._client.get(self._url + path, params=params)
            response.raise_for_status()
            return response.json()["data"]["result"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            raise MonitoringError("metrics query failed: " + type(exc).__name__) from None

    def value(self, query: str) -> Optional[float]:
        result = self._get("/api/v1/query", {"query": query})
        return _number(result[0]["value"][1]) if result else None

    def values(self, queries: Dict[str, str]) -> Dict[str, Optional[float]]:
        return {name: self.value(query) for name, query in queries.items()}

    def current(self) -> Dict[str, Optional[float]]:
        values = self.values(CURRENT)
        age, forecast = values.pop("forecast_age"), values["forecast"]
        if forecast is not None and (forecast < 0 or age is None or age > FORECAST_MAX_AGE_SECONDS):
            values["forecast"] = None
        return values

    def quality(self) -> Dict[str, Optional[float]]:
        return self.values(QUALITY)

    def series(self, period: str, now: float) -> Dict[str, List[List[float]]]:
        seconds, step = RANGES[period]
        end = int(now // step) * step
        result = {}
        for name, query in SERIES.items():
            start = end - seconds - (FORECAST_HORIZON_SECONDS if name == "forecast" else 0)
            rows = self._get("/api/v1/query_range", {"query": query, "start": start, "end": end, "step": step})
            points = [[float(t), _number(v)] for t, v in rows[0]["values"]] if rows else []
            if name == "forecast":  # shown at the moment it announces, not when it was published
                points = [[t + FORECAST_HORIZON_SECONDS, v] for t, v in points]
            result[name] = [p for p in points if p[1] is not None]
        return result

    def history(self, period: str, now: float) -> Dict[str, Any]:
        """Availability of each service and state of each alert, in equal cells over the period."""
        seconds = RANGES[period][0]
        step = seconds // HISTORY_CELLS
        end = int(now // step) * step

        def read(query: str, label: str) -> Dict[str, List[List[float]]]:
            rows = self._get("/api/v1/query_range", {"query": query, "start": end - seconds + step, "end": end, "step": step})
            return {row["metric"].get(label, ""): [[float(t), float(v)] for t, v in row["values"]] for row in rows}

        return {"now": end, "seconds": seconds, "step": step,
                "services": read('avg by (service) (avg_over_time(up{service!="",%s}[%ds]))' % (_APP, step), "service"),
                "alerts": read('max by (alertname) (max_over_time(ALERTS{alertstate="firing"}[%ds]))' % step, "alertname"),
                "drift": read("max(last_over_time(chronosml_drift_share_drifted_columns[%ds]))" % step, "").get("", [])}

    def services(self) -> List[Dict[str, Any]]:
        found: Dict[str, Dict[str, Any]] = {}
        for row in self._get("/api/v1/query", {"query": 'up{service!=""}'}):
            labels = row["metric"]
            if labels.get("namespace") == "chronosml-test":
                continue
            item = found.setdefault(labels["service"], {"service": labels["service"], "up": 0, "total": 0})
            item["total"] += 1
            item["up"] += int(float(row["value"][1]) == 1)
        # Grafana belongs to an optional profile: when it is stopped, that is a choice and not a failure.
        return sorted((s for s in found.values() if s["service"] != "grafana" or s["up"]), key=lambda s: s["service"])

    def alerts(self) -> List[Dict[str, str]]:
        found = {}
        for row in self._get("/api/v1/query", {"query": 'ALERTS{alertstate="firing"}'}):
            labels = row["metric"]
            item = {"name": labels.get("alertname", ""), "severity": labels.get("severity", "info"),
                    "service": labels.get("service", "")}
            found[(item["name"], item["service"])] = item
        order = {"critical": 0, "warning": 1}
        return sorted(found.values(), key=lambda a: (order.get(a["severity"], 2), a["name"], a["service"]))


class Inference:
    def __init__(self, url: str, client: Optional[httpx.Client] = None):
        self._url = url
        self._client = client or httpx.Client(timeout=TIMEOUT_SECONDS)

    def ready(self) -> Dict[str, Any]:
        try:
            response = self._client.get(self._url + "/ready")
            body = response.json()
            return {"reachable": True, "ready": response.status_code == 200, "model_name": body.get("model_name"),
                    "model_version": body.get("model_version"), "checks": body.get("checks") or {}}
        except (httpx.HTTPError, ValueError, AttributeError):
            return {"reachable": False, "ready": False, "model_name": None, "model_version": None, "checks": {}}

    def predict(self, body: bytes):
        """Send the request to POST /predict unchanged. Returns (status, JSON body, milliseconds)."""
        started = time.perf_counter()
        try:
            response = self._client.post(self._url + "/predict", content=body,
                                         headers={"content-type": "application/json"})
            return response.status_code, response.json(), (time.perf_counter() - started) * 1000
        except (httpx.HTTPError, ValueError) as exc:
            raise InferenceError("inference-api did not answer: " + type(exc).__name__) from None
