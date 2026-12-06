#!/usr/bin/env python3
"""Capture Scenario 3 scaling evidence from VictoriaMetrics (T-039).

Standard library only. Queries /api/v1/query_range for the autoscaling series, writes one CSV per
series plus summary.md (fields of docs/evidence/scenario-3-predictive-scaling.md) into --out-dir.
Values the script cannot measure (hardware, load profile) stay 'TODO(measure)'. Nothing is
estimated: a series with no data in the window is reported as such.

Exit codes: 0 success, 1 query/VM/kubectl error, 2 invalid arguments.

Example:
  python infrastructure/scripts/capture_scaling_evidence.py --vm-url http://127.0.0.1:8428 \
    --start 2026-12-06T15:00:00Z --end 2026-12-06T15:20:00Z --test-id SC3-20261206-01 \
    --out-dir out/SC3-20261206-01 --kubectl-events
"""
import argparse
import csv
import json
import math
import re
import statistics
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

PLACEHOLDER = "TODO(measure)"
TEST_ID_RE = re.compile(r"^(SC1|SC2|SC3|LOAD|CHAOS|E2E)-[0-9]{8}-[0-9]{2}$")  # docs/evidence/README.md
STEP_RE = re.compile(r"^[1-9][0-9]*[smh]$")
P99_OBJECTIVE_SECONDS = 0.02  # demonstration objective, project.txt section 5
DEFAULT_LAG_THRESHOLD = 100.0  # keda.lag.threshold in the chart values (assumption, configurable)
REQUEST_TIMEOUT_SECONDS = 15

_READY = 'count(up{job="kubernetes-pods",service="inference-api"} == 1)'
_BUCKET = 'chronosml_http_request_duration_seconds_bucket{path="/predict"}'


def _quantile(q):
    # Same expression as the dashboard; $__rate_interval is replaced by a fixed 1m window.
    return "histogram_quantile(%s, sum by (le) (rate(%s[1m])))" % (q, _BUCKET)


# Series name -> PromQL. Expressions equal the ones of chronosml-autoscaling.json where they overlap.
QUERIES = {
    "forecast": 'chronosml_forecast_requests_per_second{horizon="5m"}',
    "forecast_age": "time() - chronosml_forecast_timestamp_seconds",
    "consumed_rate": "sum(rate(chronosml_events_consumed_total[1m]))",
    "consumer_lag": "sum by (topic, group) (chronosml_consumer_lag)",
    "ready_pods": _READY,
    "latency_p50": _quantile("0.5"),
    "latency_p95": _quantile("0.95"),
    "latency_p99": _quantile("0.99"),
    "error_ratio_5xx": (
        'sum(rate(chronosml_http_requests_total{path="/predict",status=~"5.."}[1m]))'
        ' / sum(rate(chronosml_http_requests_total{path="/predict"}[1m]))'),
}

KUBECTL_EVENTS_CMD = ["kubectl", "get", "events", "-n", "chronosml-app",
                      "--field-selector", "involvedObject.kind=ScaledObject", "-o", "json"]


class CaptureError(Exception):
    pass


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_time(text):
    value = text.strip()
    if value.endswith(("Z", "z")):
        value = value[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        raise argparse.ArgumentTypeError("not an ISO 8601 UTC timestamp: %r" % text)
    if parsed.tzinfo is None:
        raise argparse.ArgumentTypeError("timestamp needs a UTC offset or 'Z': %r" % text)
    return parsed.astimezone(timezone.utc)


def query_range(vm_url, query, start, end, step):
    params = urllib.parse.urlencode({"query": query, "start": "%d" % start.timestamp(),
                                     "end": "%d" % end.timestamp(), "step": step})
    url = vm_url.rstrip("/") + "/api/v1/query_range?" + params
    try:
        with urllib.request.urlopen(url, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise CaptureError("HTTP %s for query %s" % (exc.code, query))
    except (urllib.error.URLError, OSError) as exc:
        raise CaptureError("VictoriaMetrics unreachable at %s: %s" % (vm_url, exc))
    try:
        doc = json.loads(body)
    except ValueError:
        raise CaptureError("response is not JSON for query %s" % query)
    if not isinstance(doc, dict) or doc.get("status") != "success":
        raise CaptureError("query failed (%s): %s" % (query, doc.get("error") if isinstance(doc, dict) else doc))
    data = doc.get("data") or {}
    if data.get("resultType") != "matrix":
        raise CaptureError("unexpected resultType %r for query %s" % (data.get("resultType"), query))
    return data.get("result") or []


def flatten(result):
    """Rows (timestamp, labels, value) of all series, NaN samples dropped, sorted by time."""
    rows = []
    for series in result:
        labels = ",".join("%s=%s" % kv for kv in sorted((series.get("metric") or {}).items()))
        for ts, raw in series.get("values", []):
            value = float(raw)
            if not math.isnan(value):
                rows.append((float(ts), labels, value))
    rows.sort(key=lambda r: (r[0], r[1]))
    return rows


def combined(rows):
    """One value per timestamp (sum over series): [(ts, value)]."""
    totals = {}
    for ts, _, value in rows:
        totals[ts] = totals.get(ts, 0.0) + value
    return sorted(totals.items())


def first_increase(points):
    for (_, prev), (ts, value) in zip(points, points[1:]):
        if value > prev:
            return ts
    return None


def first_above(points, threshold):
    for ts, value in points:
        if value > threshold:
            return ts
    return None


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(["timestamp", "labels", "value"])
        for ts, labels, value in rows:
            writer.writerow([iso(ts), labels, repr(value)])


def _when(ts, none_text):
    return iso(ts) if ts is not None else none_text


def _ms(seconds):
    return "%.3f ms" % (seconds * 1000.0)


def _latency_line(label, points):
    if not points:
        return "- %s: no data in window" % label
    values = [v for _, v in points]
    return "- %s: max %s, median %s (of %d samples of the rolling 1m quantile series)" % (
        label, _ms(max(values)), _ms(statistics.median(values)), len(values))


def build_summary(args, start, end, captured_at, series, lag_threshold):
    pods = combined(series["ready_pods"])
    lag = combined(series["consumer_lag"])
    p99 = combined(series["latency_p99"])
    err = combined(series["error_ratio_5xx"])
    no_data = "no data in window"
    lines = [
        "# Scenario 3 scaling evidence capture",
        "",
        "- Test ID: %s" % args.test_id,
        "- Start (UTC, ISO 8601): %s" % iso(start.timestamp()),
        "- End (UTC, ISO 8601): %s" % iso(end.timestamp()),
        "- Window duration: %d s" % int(end.timestamp() - start.timestamp()),
        "- Step: %s" % args.step,
        "- Source URL: %s" % args.vm_url,
        "- Captured at (UTC): %s" % iso(captured_at.timestamp()),
        "- Executed by: %s" % PLACEHOLDER,
        "",
        "## Hardware and tools",
        "",
        "- CPU: %s" % PLACEHOLDER,
        "- RAM: %s" % PLACEHOLDER,
        "- OS: %s" % PLACEHOLDER,
        "- Docker / Kind resources: %s" % PLACEHOLDER,
        "- Load tool and version: %s" % PLACEHOLDER,
        "- Load profile: %s" % PLACEHOLDER,
        "- Forecaster (real E2 or stub in schedule mode): %s" % PLACEHOLDER,
        "- Run (A reactive, keda.forecast.enabled=false / B forecast-assisted): %s" % PLACEHOLDER,
        "",
        "## Scaling behaviour (computed from the captured series)",
        "",
        "- Computed max replicas: %s" % (("%g" % max(v for _, v in pods)) if pods else no_data),
        "- Computed min replicas: %s" % (("%g" % min(v for _, v in pods)) if pods else no_data),
        "- Time of first replica increase: %s" % (
            _when(first_increase(pods), "none in window") if pods else no_data),
        "- Consumer lag threshold used: %g (messages, --lag-threshold)" % lag_threshold,
        "- Time lag first exceeded its threshold: %s" % (
            _when(first_above(lag, lag_threshold), "never in window") if lag else no_data),
        "- Time p99 first exceeded 20 ms: %s" % (
            _when(first_above(p99, P99_OBJECTIVE_SECONDS), "never in window") if p99 else no_data),
        "",
        "## Latency results (/predict, whole window)",
        "",
        _latency_line("p50", combined(series["latency_p50"])),
        _latency_line("p95", combined(series["latency_p95"])),
        _latency_line("p99", p99),
        "- Maximum 5xx ratio: %s" % (("%.6f" % max(v for _, v in err)) if err else no_data),
        "- Throughput: %s" % PLACEHOLDER,
        "",
        "## Files",
        "",
    ]
    lines += ["- %s.csv" % name for name in QUERIES]
    if args.kubectl_events:
        lines.append("- kubectl-events.json")
    lines += ["", "## Queries", ""]
    lines += ["- `%s`: `%s`" % (name, expr) for name, expr in QUERIES.items()]
    lines += ["", "## Verdict", "",
              "NOT JUDGED: compare run A and run B manually (docs/runbooks/scenario-3-predictive-scaling.md).", ""]
    return "\n".join(lines)


def capture_kubectl_events(out_dir):
    try:
        res = subprocess.run(KUBECTL_EVENTS_CMD, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise CaptureError("kubectl failed: %s" % exc)
    if res.returncode != 0:
        raise CaptureError("kubectl exited %d: %s" % (res.returncode, res.stderr.strip()))
    (out_dir / "kubectl-events.json").write_text(res.stdout, encoding="utf-8")


def test_id_arg(text):
    if not TEST_ID_RE.match(text):
        raise argparse.ArgumentTypeError("test id %r does not match %s" % (text, TEST_ID_RE.pattern))
    return text


def step_arg(text):
    if not STEP_RE.match(text):
        raise argparse.ArgumentTypeError("step %r must look like 15s, 1m or 1h" % text)
    return text


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--vm-url", required=True, help="VictoriaMetrics base URL, e.g. http://127.0.0.1:8428")
    p.add_argument("--start", required=True, type=parse_time, help="window start, ISO 8601 UTC")
    p.add_argument("--end", required=True, type=parse_time, help="window end, ISO 8601 UTC")
    p.add_argument("--step", default="15s", type=step_arg)
    p.add_argument("--test-id", required=True, type=test_id_arg)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--lag-threshold", type=float, default=DEFAULT_LAG_THRESHOLD,
                   help="consumer lag threshold (default %g, chart keda.lag.threshold)" % DEFAULT_LAG_THRESHOLD)
    p.add_argument("--kubectl-events", action="store_true",
                   help="also store the raw KEDA ScaledObject events (kubectl get events, JSON)")
    args = p.parse_args(argv)
    if args.end <= args.start:
        p.error("--end must be after --start")
    return args


def main(argv=None):
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    out_dir = Path(args.out_dir)
    try:
        series = {name: flatten(query_range(args.vm_url, expr, args.start, args.end, args.step))
                  for name, expr in QUERIES.items()}
        out_dir.mkdir(parents=True, exist_ok=True)
        if args.kubectl_events:
            capture_kubectl_events(out_dir)
    except CaptureError as exc:
        print("ERROR: %s" % exc, file=sys.stderr)
        return 1
    for name, rows in series.items():
        write_csv(out_dir / ("%s.csv" % name), rows)
    summary = build_summary(args, args.start, args.end, datetime.now(timezone.utc), series, args.lag_threshold)
    (out_dir / "summary.md").write_text(summary, encoding="utf-8")
    print("Wrote %d CSV files and summary.md to %s" % (len(series), out_dir))
    return 0


if __name__ == "__main__":
    sys.exit(main())
