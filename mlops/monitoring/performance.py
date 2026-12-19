"""Model performance monitor: precision and recall of labelled decisions per model version.

    python performance.py --metadata model/metadata.json [--push http://vm:8428] [--out summary.json]

Reads the labelled decisions (label IS NOT NULL) of a time window from PostgreSQL, groups them by
model_version, computes precision, recall and F1 with numpy, compares them with the champion baseline
of metadata.json using thresholds.yaml, and optionally pushes four gauges through the VictoriaMetrics
API for Prometheus text import (ADR-0018). Performance degradation is a signal separate from drift and data quality.
A monitor, not a gate: exit 0 when the run completed (also when it reports degradation), 2 on error.
Data is SYNTHETIC. Pure logic needs only numpy and PyYAML; psycopg and httpx are imported lazily.
"""
import argparse
import json
import math
import os
import sys
from datetime import datetime, timedelta, timezone

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_THRESHOLDS = os.path.join(HERE, "thresholds.yaml")
EXIT_OK = 0
EXIT_ERROR = 2

METRICS = {
    "precision": "chronosml_model_window_precision",
    "recall": "chronosml_model_window_recall",
    "labelled": "chronosml_model_window_labelled",
    "alert": "chronosml_model_performance_alert",
}

STATUS_OK = "ok"
STATUS_DEGRADED = "degraded"
STATUS_INSUFFICIENT = "insufficient_labels"

# The only SQL of the monitor. Values are bound parameters, never interpolated.
LABELLED_SQL = (
    "SELECT model_version, decision, label FROM decisions "
    "WHERE label IS NOT NULL AND created_at >= %s AND created_at < %s "
    "ORDER BY model_version"
)


class MonitorError(Exception):
    """A readable reason for exit code 2."""


class ThresholdError(MonitorError):
    """thresholds.yaml is missing a value or holds an invalid one."""


def _number(value, name, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ThresholdError("thresholds: %s must be a finite number" % name)
    if low is not None and value < low:
        raise ThresholdError("thresholds: %s must be >= %s" % (name, low))
    if high is not None and value > high:
        raise ThresholdError("thresholds: %s must be <= %s" % (name, high))
    return value


def _section(data, key):
    value = data.get(key) if isinstance(data, dict) else None
    if not isinstance(value, dict):
        raise ThresholdError("thresholds: missing section %s" % key)
    return value


def _field(section, key, where):
    if key not in section:
        raise ThresholdError("thresholds: missing %s.%s" % (where, key))
    return section[key]


def validate_thresholds(data):
    """Return `data` when valid; raise ThresholdError otherwise (no silent defaults)."""
    if not isinstance(data, dict):
        raise ThresholdError("thresholds: the file must hold a mapping")
    window, baseline, labels = _section(data, "window"), _section(data, "baseline"), _section(data, "labels")
    _number(_field(window, "hours", "window"), "window.hours", 1e-6)
    _number(_field(baseline, "max_recall_drop", "baseline"), "baseline.max_recall_drop", 0, 1)
    _number(_field(baseline, "max_precision_drop", "baseline"), "baseline.max_precision_drop", 0, 1)
    minimum = _number(_field(labels, "min_positives", "labels"), "labels.min_positives", 1)
    if int(minimum) != minimum:
        raise ThresholdError("thresholds: labels.min_positives must be an integer")
    return data


def load_thresholds(path):
    import yaml  # PyYAML: host and image

    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        raise ThresholdError("cannot read thresholds %s: %s" % (path, exc)) from exc
    return validate_thresholds(data)


def load_baseline(path):
    """Champion baseline {precision, recall, version} from the metrics of a metadata.json."""
    try:
        with open(path, encoding="utf-8") as handle:
            metadata = json.load(handle)
    except (OSError, ValueError) as exc:
        raise MonitorError("cannot read the champion metadata %s: %s" % (path, exc)) from exc
    metrics = metadata.get("metrics") if isinstance(metadata, dict) else None
    if not isinstance(metrics, dict):
        raise MonitorError("the champion metadata %s has no metrics object" % path)
    baseline = {"version": str(metadata.get("version", ""))}
    for key in ("precision", "recall"):
        value = metrics.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value <= 1:
            raise MonitorError("the champion metadata %s has no valid metrics.%s" % (path, key))
        baseline[key] = float(value)
    return baseline


def window_bounds(hours, end):
    """[start, end) of the monitored window; `end` must be timezone aware."""
    if end.tzinfo is None:
        raise MonitorError("the window end must be timezone aware")
    return end - timedelta(hours=float(hours)), end


def read_labelled(connection, start, end):
    """Return {model_version: (y_true, y_pred)} (numpy int arrays) from the labelled decisions.

    `connection` is any DB-API connection (psycopg). The predicted class is 1 for decision 'fraud'.
    """
    with connection.cursor() as cursor:
        cursor.execute(LABELLED_SQL, (start, end))
        rows = cursor.fetchall()
    grouped = {}
    for version, decision, label in rows:
        truth, predicted = grouped.setdefault(version, ([], []))
        truth.append(int(label))
        predicted.append(1 if decision == "fraud" else 0)
    return {version: (np.asarray(t, dtype=np.int64), np.asarray(p, dtype=np.int64))
            for version, (t, p) in grouped.items()}


def compute_metrics(y_true, y_pred):
    """Precision, recall, F1 of the positive class (0.0 when a denominator is 0, as scikit-learn does)."""
    y_true = np.asarray(y_true).astype(bool)
    y_pred = np.asarray(y_pred).astype(bool)
    tp = int(np.sum(y_true & y_pred))
    fp = int(np.sum(~y_true & y_pred))
    fn = int(np.sum(y_true & ~y_pred))
    tn = int(np.sum(~y_true & ~y_pred))
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * tp / (2 * tp + fp + fn) if tp + fp + fn else 0.0
    return {"precision": precision, "recall": recall, "f1": f1, "n_labelled": int(y_true.size),
            "positives": tp + fn, "tp": tp, "fp": fp, "fn": fn, "tn": tn}


def evaluate_version(version, values, baseline, thresholds):
    """Compare one model version with the champion baseline; return the result dict.

    Status `insufficient_labels` (fewer labelled positives than labels.min_positives): never an alert.
    Otherwise `degraded` when the absolute drop of recall or precision is above its limit.
    """
    result = dict(values)
    result["model_version"] = version
    result["recall_drop"] = baseline["recall"] - values["recall"]
    result["precision_drop"] = baseline["precision"] - values["precision"]
    limits = thresholds["baseline"]
    if values["positives"] < thresholds["labels"]["min_positives"]:
        result["status"], result["alert"], result["reasons"] = STATUS_INSUFFICIENT, False, []
        return result
    reasons = []
    if result["recall_drop"] > limits["max_recall_drop"] + 1e-12:
        reasons.append("recall dropped by %.4f (limit %s)" % (result["recall_drop"], limits["max_recall_drop"]))
    if result["precision_drop"] > limits["max_precision_drop"] + 1e-12:
        reasons.append("precision dropped by %.4f (limit %s)" % (
            result["precision_drop"], limits["max_precision_drop"]))
    result["status"] = STATUS_DEGRADED if reasons else STATUS_OK
    result["alert"] = bool(reasons)
    result["reasons"] = reasons
    return result


def evaluate(grouped, baseline, thresholds):
    """Results (sorted by model_version) for {model_version: (y_true, y_pred)}."""
    return [evaluate_version(version, compute_metrics(*grouped[version]), baseline, thresholds)
            for version in sorted(grouped)]


def _escape(value):
    return str(value).replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def prometheus_lines(results, timestamp_ms):
    """Prometheus text lines for POST /api/v1/import/prometheus (gauges with model_version, ADR-0018)."""
    lines = []
    for result in results:
        labels = '{model_version="%s"}' % _escape(result["model_version"])
        values = [
            (METRICS["precision"], float(result["precision"])),
            (METRICS["recall"], float(result["recall"])),
            (METRICS["labelled"], float(result["n_labelled"])),
            (METRICS["alert"], 1.0 if result["alert"] else 0.0),
        ]
        lines.extend("%s%s %s %d" % (name, labels, format(value, ".13g"), int(timestamp_ms))
                     for name, value in values)
    return lines


def push_payload(results, timestamp_ms):
    return "\n".join(prometheus_lines(results, timestamp_ms)) + "\n"


def push_metrics(results, base_url, timestamp_ms, post=None):
    """POST the gauges to VictoriaMetrics (`post(url, data)` returns the HTTP status; injectable)."""
    if not results:
        return
    url = base_url.rstrip("/") + "/api/v1/import/prometheus"
    payload = push_payload(results, timestamp_ms)
    if post is None:
        def post(target, data):
            import httpx
            response = httpx.post(target, content=data.encode("utf-8"), timeout=30.0,
                                  headers={"Content-Type": "text/plain"})
            return response.status_code
    try:
        status = post(url, payload)
    except Exception as exc:  # noqa: BLE001 - any transport error is reported as exit 2
        raise MonitorError("push to %s failed: %s" % (url, exc)) from exc
    if not 200 <= int(status) < 300:
        raise MonitorError("push to %s answered HTTP %s" % (url, status))


def build_summary(results, baseline, thresholds, start, end, generated_at):
    return {
        "window": {"start": start.isoformat(), "end": end.isoformat()},
        "baseline": baseline,
        "thresholds": thresholds,
        "versions": results,
        "alerts": sorted(r["model_version"] for r in results if r["alert"]),
        "generated_at": generated_at.isoformat(),
        "synthetic_data": True,
    }


def connect_from_env(environ=None):
    """psycopg connection from the CONTRACT variables POSTGRES_HOST/PORT/USER/PASSWORD (+ POSTGRES_DB)."""
    env = os.environ if environ is None else environ
    missing = [k for k in ("POSTGRES_HOST", "POSTGRES_USER", "POSTGRES_PASSWORD") if not env.get(k)]
    if missing:
        raise MonitorError("missing environment variables: %s" % ", ".join(missing))
    import psycopg

    try:
        return psycopg.connect(host=env["POSTGRES_HOST"], port=int(env.get("POSTGRES_PORT", "5432")),
                               dbname=env.get("POSTGRES_DB", "chronosml"), user=env["POSTGRES_USER"],
                               password=env["POSTGRES_PASSWORD"], connect_timeout=10)
    except psycopg.Error as exc:
        raise MonitorError("cannot connect to PostgreSQL: %s" % exc) from exc


def run(args, connection=None, now=None, post=None):
    """Execute one monitoring run; return the summary. `connection` and `now` are injectable."""
    thresholds = load_thresholds(args.thresholds)
    baseline = load_baseline(args.metadata)
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    end = datetime.fromisoformat(args.end) if args.end else moment
    hours = args.window_hours if args.window_hours is not None else thresholds["window"]["hours"]
    if not math.isfinite(hours) or hours <= 0:
        raise MonitorError("--window-hours must be a positive number")
    start, end = window_bounds(hours, end)
    owned = connection is None
    conn = connection if connection is not None else connect_from_env()
    try:
        grouped = read_labelled(conn, start, end)
    except MonitorError:
        raise
    except Exception as exc:  # noqa: BLE001 - any database error is reported as exit 2
        raise MonitorError("cannot read the labelled decisions: %s: %s" % (type(exc).__name__, exc)) from exc
    finally:
        if owned:
            conn.close()
    results = evaluate(grouped, baseline, thresholds)
    summary = build_summary(results, baseline, thresholds, start, end, moment)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, indent=2, sort_keys=True)
            handle.write("\n")
    if args.push:
        push_metrics(results, args.push, int(moment.timestamp() * 1000), post=post)
    return summary


def build_parser():
    parser = argparse.ArgumentParser(description="ChronosML model performance monitor (SYNTHETIC data).")
    parser.add_argument("--metadata", required=True, help="champion metadata.json (metrics.precision, metrics.recall)")
    parser.add_argument("--thresholds", default=DEFAULT_THRESHOLDS, help="thresholds YAML (default: thresholds.yaml)")
    parser.add_argument("--window-hours", type=float, help="window length (default: window.hours of the thresholds)")
    parser.add_argument("--end", help="window end, ISO 8601 with time zone (default: now)")
    parser.add_argument("--out", help="write the summary JSON to this file")
    parser.add_argument("--push", metavar="VM_URL", help="push gauges to VictoriaMetrics, e.g. http://victoriametrics:8428")
    return parser


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return EXIT_ERROR if exc.code else EXIT_OK
    try:
        summary = run(args)
    except (MonitorError, ValueError) as exc:
        print("performance: error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    for item in summary["versions"]:
        print("performance: model_version=%s status=%s labelled=%d positives=%d precision=%.4f recall=%.4f f1=%.4f"
              " (SYNTHETIC data)" % (item["model_version"], item["status"], item["n_labelled"], item["positives"],
                                     item["precision"], item["recall"], item["f1"]))
    if not summary["versions"]:
        print("performance: no labelled decisions in the window (SYNTHETIC data)")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
