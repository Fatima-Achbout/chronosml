"""T-035: live evaluation of the stale-forecast fallback queries on VictoriaMetrics.

Proves the CONTRACT section 4 stale rule with real query evaluation: a stale, negative, NaN or
missing forecast must yield an EMPTY result (KEDA ignoreNullValues then contributes 0 and the lag
trigger takes over). The queries are extracted from the rendered inference-api ScaledObject, never
copied by hand.

CAVEAT: the data is synthetic and the test runs on a single VictoriaMetrics container, not in a
cluster. It proves the query semantics only, not KEDA scaling behaviour or any measurement.
"""
import math
import time
from functools import lru_cache

import pytest
import yaml

from tests._lib import helm, vm

pytestmark = pytest.mark.live

CHART = "infrastructure/helm/chronosml-service"
VALUES = "gitops/envs/local/values-inference-api.yaml"
FORECAST_METRIC = "chronosml_forecast_requests_per_second"
TIMESTAMP_METRIC = "chronosml_forecast_timestamp_seconds"
LAG_METRIC = "chronosml_consumer_lag"
FORECAST_LABELS = '{horizon="5m"}'
LAG_LABELS = '{topic="transactions",group="inference-api"}'


@lru_cache(maxsize=None)
def scaled_object():
    rendered = helm.template(CHART, "inference-api", "chronosml-app", [VALUES])
    found = [d for d in yaml.safe_load_all(rendered) if d and d["kind"] == "ScaledObject"]
    assert len(found) == 1
    return found[0]["spec"]


def trigger(name):
    return next(t for t in scaled_object()["triggers"] if t["name"] == name)["metadata"]


def forecast_query():
    return trigger("forecast")["query"]


def lag_query():
    return trigger("lag")["query"]


def expected_replicas(value, target, min_r, max_r):
    """Replicas KEDA computes for a Prometheus trigger (HPA AverageValue semantics):
    desired = ceil(value / threshold), then clamped to [minReplicaCount, maxReplicaCount].
    An empty query result (ignoreNullValues) counts as value 0, i.e. no forecast-driven scaling.
    """
    return max(min_r, min(max_r, math.ceil(value / target)))


def now_ms():
    return int(time.time() * 1000)


def forecast_lines(value, ts_value, sample_ms):
    """Forecast value and its publication timestamp (a value in seconds), both sampled at sample_ms."""
    return [
        "%s%s %s %d" % (FORECAST_METRIC, FORECAST_LABELS, value, sample_ms),
        "%s %s %d" % (TIMESTAMP_METRIC, ts_value, sample_ms),
    ]


def scalar(result):
    assert len(result) == 1, result
    return float(result[0]["value"][1])


def run_case(lines, query, wait_for):
    with vm.running() as server:
        if lines:
            server.import_lines(lines)
            for expr in wait_for:
                server.wait_for(expr)
        return server.query(query)


def test_queries_come_from_rendered_scaledobject():
    assert "time()" in forecast_query() and ">= 0" in forecast_query()
    assert LAG_METRIC in lag_query()


def test_fresh_forecast_is_returned():
    now = now_ms()
    lines = forecast_lines(250, now // 1000, now)
    assert scalar(run_case(lines, forecast_query(), [FORECAST_METRIC])) == 250


def test_forecast_exactly_at_stale_limit_is_returned():
    now = now_ms()
    lines = forecast_lines(250, now // 1000 - 60, now)
    assert scalar(run_case(lines, forecast_query(), [FORECAST_METRIC])) == 250


def test_stale_forecast_is_empty():
    now = now_ms()
    lines = forecast_lines(250, now // 1000 - 300, now)
    assert run_case(lines, forecast_query(), [FORECAST_METRIC]) == []


def test_negative_forecast_is_empty():
    now = now_ms()
    lines = forecast_lines(-5, now // 1000, now)
    assert run_case(lines, forecast_query(), [FORECAST_METRIC]) == []


def test_nan_forecast_is_empty():
    now = now_ms()
    lines = forecast_lines("NaN", now // 1000, now)
    assert run_case(lines, forecast_query(), [TIMESTAMP_METRIC]) == []


def test_absent_forecast_series_is_empty():
    now = now_ms()
    # Only the timestamp series exists (fresh); the forecast value series is absent.
    lines = ["%s %d %d" % (TIMESTAMP_METRIC, now // 1000, now)]
    assert run_case(lines, forecast_query(), [TIMESTAMP_METRIC]) == []


def test_absent_everything_is_empty():
    assert run_case([], forecast_query(), []) == []


@pytest.mark.parametrize("forecast_state", ["fresh", "stale", "negative", "nan", "absent"])
def test_lag_query_independent_of_forecast(forecast_state):
    now = now_ms()
    lines = ["%s%s 1500 %d" % (LAG_METRIC, LAG_LABELS, now)]
    if forecast_state == "fresh":
        lines += forecast_lines(250, now // 1000, now)
    elif forecast_state == "stale":
        lines += forecast_lines(250, now // 1000 - 300, now)
    elif forecast_state == "negative":
        lines += forecast_lines(-5, now // 1000, now)
    elif forecast_state == "nan":
        lines += forecast_lines("NaN", now // 1000, now)
    assert scalar(run_case(lines, lag_query(), [LAG_METRIC])) == 1500


@pytest.mark.parametrize("forecast, replicas", [(250, 3), (1000, 4)])
def test_replicas_keda_would_compute(forecast, replicas):
    spec = scaled_object()
    target = float(trigger("forecast")["threshold"])
    now = now_ms()
    lines = forecast_lines(forecast, now // 1000, now)
    value = scalar(run_case(lines, forecast_query(), [FORECAST_METRIC]))
    assert value == forecast
    # Formula: ceil(value / threshold) clamped to [minReplicaCount, maxReplicaCount]
    # (threshold 100, min 1, max 4: 250 -> ceil(2.5) = 3; 1000 -> 10 clamped to 4).
    assert expected_replicas(value, target, spec["minReplicaCount"], spec["maxReplicaCount"]) == replicas


def test_empty_forecast_contributes_no_replicas():
    spec = scaled_object()
    assert expected_replicas(0, float(trigger("forecast")["threshold"]),
                             spec["minReplicaCount"], spec["maxReplicaCount"]) == spec["minReplicaCount"]
