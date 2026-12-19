"""Pure decision logic of the drift monitor (numpy and PyYAML only; host testable).

Three outcomes stay separate (project.txt section 14, Sprint 4 task 2):
- data-quality alert: the input is broken, alert and do NOT retrain;
- drift: the data moved, the monitored window is a retraining candidate;
- performance degradation: measured on labelled results, not decided here (T-072).
Data is SYNTHETIC.
"""
import math

import numpy as np

METRICS = {
    "share": "chronosml_drift_share_drifted_columns",
    "detected": "chronosml_drift_detected",
    "alerts": "chronosml_data_quality_alerts",
    "last_run": "chronosml_drift_last_run_timestamp_seconds",
}

MAX_WINDOW_ROWS = 1000  # above it Evidently switches to distance tests that p < 0.05 does not describe

OUTCOME_QUALITY = "data_quality_alert"
OUTCOME_DRIFT = "drift"
OUTCOME_NONE = "no_drift"


class ThresholdError(Exception):
    """thresholds.yaml is missing a value or holds an invalid one."""


def _require(mapping, key, where):
    if not isinstance(mapping, dict) or key not in mapping:
        raise ThresholdError("thresholds: missing %s.%s" % (where, key) if where else "thresholds: missing " + key)
    return mapping[key]


def _number(value, name, low=None, high=None):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ThresholdError("thresholds: %s must be a finite number" % name)
    if low is not None and value < low:
        raise ThresholdError("thresholds: %s must be >= %s" % (name, low))
    if high is not None and value > high:
        raise ThresholdError("thresholds: %s must be <= %s" % (name, high))
    return value


def _names(value, name):
    if not isinstance(value, list) or not value or not all(isinstance(c, str) for c in value):
        raise ThresholdError("thresholds: %s must be a non-empty list of names" % name)
    return value


def validate_thresholds(data):
    """Return `data` when valid; raise ThresholdError otherwise (no silent defaults)."""
    if not isinstance(data, dict):
        raise ThresholdError("thresholds: the file must hold a mapping")
    windows = _require(data, "windows", "")
    drift = _require(data, "drift", "")
    quality = _require(data, "quality", "")
    for key in ("reference_rows", "current_rows"):
        value = _number(_require(windows, key, "windows"), "windows." + key, 1, MAX_WINDOW_ROWS)
        if int(value) != value:
            raise ThresholdError("thresholds: windows.%s must be an integer" % key)
    _number(_require(windows, "sample_seed", "windows"), "windows.sample_seed")
    _number(_require(windows, "min_current_rows", "windows"), "windows.min_current_rows", 1)
    _number(_require(drift, "p_value_threshold", "drift"), "drift.p_value_threshold", 1e-12, 1)
    _number(_require(drift, "dataset_share", "drift"), "drift.dataset_share", 1e-12, 1)
    columns = _names(_require(drift, "columns", "drift"), "drift.columns")
    required = _names(_require(quality, "required_columns", "quality"), "quality.required_columns")
    for key in ("label_column", "amount_column"):
        if not isinstance(_require(quality, key, "quality"), str):
            raise ThresholdError("thresholds: quality.%s must be a name" % key)
    for column in columns:
        if column not in required:
            raise ThresholdError("thresholds: drift column %s is not in quality.required_columns" % column)
    for key in ("max_missing_share", "max_non_finite_share", "max_malformed_share"):
        _number(_require(quality, key, "quality"), "quality." + key, 0, 1)
    _number(_require(quality, "min_amount", "quality"), "quality.min_amount")
    low = _number(_require(quality, "label_share_min", "quality"), "quality.label_share_min", 0, 1)
    high = _number(_require(quality, "label_share_max", "quality"), "quality.label_share_max", 0, 1)
    if low > high:
        raise ThresholdError("thresholds: quality.label_share_min must be <= label_share_max")
    return data


def load_thresholds(path):
    import yaml  # PyYAML: host and image

    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError) as exc:
        raise ThresholdError("cannot read thresholds %s: %s" % (path, exc)) from exc
    return validate_thresholds(data)


def _alert(rule, column, value, limit, message):
    return {"rule": rule, "column": column, "value": value, "limit": limit, "message": message}


def check_quality(table, thresholds):
    """Return the data-quality alerts (list of dicts) of a current window (windows.Table).

    Rules: insufficient_rows, malformed_records, schema_mismatch, missing_values,
    non_finite_values, negative_amount, invalid_labels, label_share_out_of_range.
    """
    q = thresholds["quality"]
    alerts = []
    n = table.n_rows
    minimum = thresholds["windows"]["min_current_rows"]
    if n < minimum:
        alerts.append(_alert("insufficient_rows", None, n, minimum,
                             "only %d rows in the current window (minimum %d)" % (n, minimum)))
    if table.n_lines and table.n_malformed / table.n_lines > q["max_malformed_share"]:
        alerts.append(_alert("malformed_records", None, table.n_malformed, q["max_malformed_share"],
                             "%d of %d records cannot be parsed" % (table.n_malformed, table.n_lines)))
    label = q["label_column"]
    for name in q["required_columns"]:
        if name not in table.columns:
            alerts.append(_alert("schema_mismatch", name, None, None, "column %s is missing" % name))
    if n == 0:
        return alerts
    for name in q["required_columns"]:
        values = table.columns.get(name)
        if values is None or name == label:
            continue
        missing = int(np.isnan(values).sum())
        infinite = int(np.isinf(values).sum())
        if missing / n > q["max_missing_share"]:
            alerts.append(_alert("missing_values", name, missing / n, q["max_missing_share"],
                                 "%d of %d values are missing or unparseable" % (missing, n)))
        if infinite / n > q["max_non_finite_share"]:
            alerts.append(_alert("non_finite_values", name, infinite / n, q["max_non_finite_share"],
                                 "%d of %d values are infinite" % (infinite, n)))
    amount = table.columns.get(q["amount_column"])
    if amount is not None:
        finite = amount[np.isfinite(amount)]
        negative = int((finite < q["min_amount"]).sum())
        if negative:
            alerts.append(_alert("negative_amount", q["amount_column"], negative, q["min_amount"],
                                 "%d amounts are below %s" % (negative, q["min_amount"])))
    labels = table.columns.get(label)
    if labels is not None:
        finite = labels[np.isfinite(labels)]
        invalid = int(((finite != 0) & (finite != 1)).sum())
        if invalid:
            alerts.append(_alert("invalid_labels", label, invalid, None,
                                 "%d labels are neither 0 nor 1" % invalid))
        valid = finite[(finite == 0) | (finite == 1)]
        if valid.size:
            share = float(valid.mean())
            if share < q["label_share_min"] or share > q["label_share_max"]:
                alerts.append(_alert("label_share_out_of_range", label, share,
                                     [q["label_share_min"], q["label_share_max"]],
                                     "fraud label share %.4f is outside [%s, %s]" % (
                                         share, q["label_share_min"], q["label_share_max"])))
    return alerts


def decide_drift(column_results, thresholds):
    """column_results: {column: bool or {"drift_detected": bool, ...}} for the tested columns.

    Returns {drift_detected, share_drifted_columns, drifted_columns, columns_tested}.
    Dataset drift when the share of drifted columns >= drift.dataset_share.
    """
    order = {name: i for i, name in enumerate(thresholds["drift"]["columns"])}

    def key(column):
        return (order.get(column, len(order)), column)

    drifted = []
    for name, result in column_results.items():
        flag = result.get("drift_detected") if isinstance(result, dict) else result
        if flag:
            drifted.append(name)
    drifted.sort(key=key)
    tested = sorted(column_results, key=key)
    share = len(drifted) / len(tested) if tested else 0.0
    return {
        "drift_detected": bool(tested) and share >= thresholds["drift"]["dataset_share"] - 1e-12,
        "share_drifted_columns": share,
        "drifted_columns": drifted,
        "columns_tested": tested,
    }


def classify(drift_detected, alerts):
    """(outcome, retraining_candidate). A data-quality alert always blocks the retraining candidate."""
    if alerts:
        return OUTCOME_QUALITY, False
    if drift_detected:
        return OUTCOME_DRIFT, True
    return OUTCOME_NONE, False


def build_summary(decision, alerts, n_reference, n_current, thresholds, data_version, generated_at):
    outcome, candidate = classify(decision["drift_detected"], alerts)
    return {
        "drift_detected": decision["drift_detected"],
        "share_drifted_columns": decision["share_drifted_columns"],
        "drifted_columns": decision["drifted_columns"],
        "data_quality_alerts": alerts,
        "n_reference": n_reference,
        "n_current": n_current,
        "thresholds": thresholds,
        "data_version": data_version,
        "generated_at": generated_at,
        "outcome": outcome,
        "retraining_candidate": candidate,
        "columns_tested": decision["columns_tested"],
        "synthetic_data": True,
    }


def prometheus_lines(summary, timestamp_ms):
    """Prometheus text lines for POST /api/v1/import/prometheus (gauges, ADR-0018)."""
    values = [
        (METRICS["share"], float(summary["share_drifted_columns"])),
        (METRICS["detected"], 1.0 if summary["drift_detected"] else 0.0),
        (METRICS["alerts"], float(len(summary["data_quality_alerts"]))),
        (METRICS["last_run"], timestamp_ms / 1000.0),
    ]
    return ["%s %s %d" % (name, format(value, ".13g"), int(timestamp_ms)) for name, value in values]


def push_payload(summary, timestamp_ms):
    return "\n".join(prometheus_lines(summary, timestamp_ms)) + "\n"
