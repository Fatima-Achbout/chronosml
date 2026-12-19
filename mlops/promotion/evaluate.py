"""Promotion evaluation: candidate versus champion on the same test set (VP-5; stdlib and PyYAML).

Pure and host testable. The pipeline re-scores BOTH models on the same held-out test split and
passes the metrics here; stored numbers must never be used. Fails closed: a missing metric, NaN,
unknown key or invalid criteria file gives passed=False with a reason (never an exception from
compare). Passing is necessary but not sufficient: promotion also needs the E3 approval (T-077).
Data is SYNTHETIC; no value here is a real-world result.
"""
import json
import math
from dataclasses import dataclass, field

METRICS = ("pr_auc", "recall", "precision")
EPSILON = 1e-12  # absorbs float error on exact boundaries such as 0.80 - 0.02

_TOP_KEYS = {"version", "threshold", "absolute", "relative"}
_ABSOLUTE_KEYS = {"min_pr_auc", "min_recall", "min_precision"}
_RELATIVE_KEYS = {"pr_auc_tolerance", "recall_tolerance"}


class CriteriaError(Exception):
    """criteria.yaml is missing a value, holds an invalid one or cannot be read."""


@dataclass
class EvaluationResult:
    passed: bool
    checks: list = field(default_factory=list)
    reasons: list = field(default_factory=list)

    def to_dict(self):
        return {"passed": self.passed, "checks": self.checks, "reasons": self.reasons}


def _number(value, name, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise CriteriaError("criteria: %s must be a finite number" % name)
    if value < low or value > high:
        raise CriteriaError("criteria: %s must be within [%s, %s]" % (name, low, high))
    return value


def _section(data, key, allowed):
    section = data.get(key)
    if not isinstance(section, dict):
        raise CriteriaError("criteria: missing section %s" % key)
    unknown = sorted(set(section) - allowed)
    if unknown:
        raise CriteriaError("criteria: unknown keys in %s: %s" % (key, ", ".join(map(str, unknown))))
    missing = sorted(allowed - set(section))
    if missing:
        raise CriteriaError("criteria: missing %s.%s" % (key, ", ".join(missing)))
    return section


def validate_criteria(data):
    """Return `data` when valid; raise CriteriaError otherwise (no silent defaults)."""
    if not isinstance(data, dict):
        raise CriteriaError("criteria: the file must hold a mapping")
    unknown = sorted(set(data) - _TOP_KEYS)
    if unknown:
        raise CriteriaError("criteria: unknown keys: %s" % ", ".join(map(str, unknown)))
    if "threshold" not in data:
        raise CriteriaError("criteria: missing threshold")
    _number(data["threshold"], "threshold", 0, 1)
    absolute = _section(data, "absolute", _ABSOLUTE_KEYS)
    for key, value in absolute.items():
        _number(value, "absolute." + key, 0, 1)
    relative = _section(data, "relative", _RELATIVE_KEYS)
    for key, value in relative.items():
        _number(value, "relative." + key, 0, 1)
    return data


def load_criteria(path):
    import yaml  # PyYAML

    try:
        with open(path, encoding="utf-8") as handle:
            data = yaml.safe_load(handle)
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise CriteriaError("cannot read criteria %s: %s" % (path, exc)) from exc
    return validate_criteria(data)


def _metric_problems(metrics, label):
    """Return the reasons why `metrics` is unusable (empty list when valid)."""
    if not isinstance(metrics, dict):
        return ["%s metrics must be a mapping" % label]
    problems = []
    for key in sorted(set(metrics) - set(METRICS), key=str):
        problems.append("%s metrics: unknown key %s" % (label, key))
    for key in METRICS:
        if key not in metrics:
            problems.append("%s metrics: missing %s" % (label, key))
            continue
        value = metrics[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            problems.append("%s metrics: %s is not a finite number" % (label, key))
        elif value < 0 or value > 1:
            problems.append("%s metrics: %s is outside [0, 1]" % (label, key))
    return problems


def _check(name, value, threshold):
    return {"name": name, "value": value, "threshold": threshold,
            "passed": value >= threshold - EPSILON}


def compare(candidate, champion, criteria):
    """Evaluate the candidate metrics (and the champion metrics, or None) against the criteria.

    candidate and champion: {"pr_auc", "recall", "precision"} computed by the pipeline on the same
    test split. champion None means no champion: absolute rules only.
    """
    try:
        validate_criteria(criteria)
    except CriteriaError as exc:
        return EvaluationResult(False, [], [str(exc)])
    problems = _metric_problems(candidate, "candidate")
    if champion is not None:
        problems += _metric_problems(champion, "champion")
    if problems:
        return EvaluationResult(False, [], problems)

    absolute, relative = criteria["absolute"], criteria["relative"]
    checks = [
        _check("absolute_pr_auc", candidate["pr_auc"], absolute["min_pr_auc"]),
        _check("absolute_recall", candidate["recall"], absolute["min_recall"]),
        _check("absolute_precision", candidate["precision"], absolute["min_precision"]),
    ]
    if champion is not None:
        checks.append(_check("relative_pr_auc", candidate["pr_auc"],
                             champion["pr_auc"] - relative["pr_auc_tolerance"]))
        checks.append(_check("relative_recall", candidate["recall"],
                             champion["recall"] - relative["recall_tolerance"]))
    reasons = ["%s: %s < %s" % (c["name"], c["value"], c["threshold"]) for c in checks if not c["passed"]]
    return EvaluationResult(not reasons, checks, reasons)


def score_metrics(y_true, y_score, threshold):
    """Return {"pr_auc", "recall", "precision"} of one model on a test split (average precision).

    Run it for the candidate and for the champion on the SAME y_true. numpy only.
    """
    import numpy as np

    y = np.asarray(y_true, dtype=float)
    s = np.asarray(y_score, dtype=float)
    if y.ndim != 1 or y.shape != s.shape or y.size == 0:
        raise ValueError("y_true and y_score must be non-empty 1-D arrays of equal length")
    if not np.all(np.isfinite(s)) or not np.all((y == 0) | (y == 1)):
        raise ValueError("scores must be finite and labels 0 or 1")
    positives = float(y.sum())
    if positives == 0:
        raise ValueError("the test split has no positive label")
    predicted = s >= threshold
    tp = float(np.sum(predicted & (y == 1)))
    recall = tp / positives
    precision = tp / float(predicted.sum()) if predicted.any() else 0.0
    order = np.argsort(-s, kind="stable")
    ys, ss = y[order], s[order]
    last = np.r_[np.where(np.diff(ss) != 0)[0], ys.size - 1]  # ties share one operating point
    tps = np.cumsum(ys)[last]
    precisions = tps / (last + 1.0)
    recalls = tps / positives
    pr_auc = float(np.sum(np.diff(np.r_[0.0, recalls]) * precisions))
    return {"pr_auc": pr_auc, "recall": recall, "precision": precision}


def build_report(result, candidate, champion, criteria, generated_at):
    return {
        "passed": result.passed,
        "checks": result.checks,
        "reasons": result.reasons,
        "candidate_metrics": candidate,
        "champion_metrics": champion,
        "criteria": criteria,
        "champion_present": champion is not None,
        "generated_at": generated_at,
        "synthetic_data": True,
        "note": "necessary but not sufficient: promotion also needs the E3 approval (T-077)",
    }


def write_report(path, result, candidate, champion, criteria, generated_at):
    """Write the JSON report; return the report dict."""
    report = build_report(result, candidate, champion, criteria, generated_at)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return report
