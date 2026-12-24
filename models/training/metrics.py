"""Classification metrics for the fraud dataset (numpy and scikit-learn only).

Host testable: no xgboost import here. The numbers describe the demo
data and never real-world performance.
"""
import json
import os
import re

import numpy as np

FEATURES = ["Time"] + ["V%d" % i for i in range(1, 29)] + ["Amount"]
COLUMNS = FEATURES + ["Class"]
DATASET_ENV = "CHRONOSML_DATASET_NAME"  # recorded in metadata.json, metrics.json and the MLflow tags


def dataset_name(env=None):
    """Name of the dataset the metrics describe: 'synthetic' unless CHRONOSML_DATASET_NAME says otherwise."""
    name = (os.environ if env is None else env).get(DATASET_ENV, "").strip() or "synthetic"
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", name):
        raise ValueError("%s must be a short lowercase name, got %r" % (DATASET_ENV, name))
    return name


DATASET = dataset_name()
DEFAULT_THRESHOLD = 0.5


def load_csv(path):
    """Read a prepared CSV (data/prepare.py output). Return (X float64 [n, 30], y int [n])."""
    with open(path, "r", encoding="utf-8", newline="") as handle:
        header = handle.readline().rstrip("\r\n").split(",")
        if header != COLUMNS:
            raise ValueError("%s: unexpected header, expected %s" % (path, ",".join(COLUMNS)))
        data = np.loadtxt(handle, delimiter=",", dtype=np.float64, ndmin=2)
    if data.shape[0] == 0 or data.shape[1] != len(COLUMNS):
        raise ValueError("%s: no data rows or wrong column count" % path)
    labels = data[:, -1]
    if not np.isin(labels, (0.0, 1.0)).all():
        raise ValueError("%s: Class must be 0 or 1" % path)
    return data[:, :-1], labels.astype(np.int64)


def confusion_matrix(y_true, y_pred):
    """Return {'tn','fp','fn','tp'} as plain ints."""
    y_true = np.asarray(y_true).astype(bool)
    y_pred = np.asarray(y_pred).astype(bool)
    return {
        "tn": int(np.sum(~y_true & ~y_pred)),
        "fp": int(np.sum(~y_true & y_pred)),
        "fn": int(np.sum(y_true & ~y_pred)),
        "tp": int(np.sum(y_true & y_pred)),
    }


def precision_recall_f1(cm):
    """Precision, recall and F1 from a confusion matrix; 0.0 when a denominator is 0."""
    tp, fp, fn = cm["tp"], cm["fp"], cm["fn"]
    precision = tp / (tp + fp) if (tp + fp) else 0.0
    recall = tp / (tp + fn) if (tp + fn) else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


def compute_metrics(y_true, scores, threshold=DEFAULT_THRESHOLD):
    """Metrics of fraud scores against labels. roc_auc and pr_auc are None without both classes."""
    from sklearn.metrics import average_precision_score, roc_auc_score

    y_true = np.asarray(y_true).astype(np.int64)
    scores = np.asarray(scores, dtype=np.float64)
    if y_true.shape != scores.shape or y_true.ndim != 1:
        raise ValueError("y_true and scores must be 1-D arrays of equal length")
    cm = confusion_matrix(y_true, scores >= threshold)
    precision, recall, f1 = precision_recall_f1(cm)
    positives = int(y_true.sum())
    both = 0 < positives < len(y_true)
    return {
        "dataset": DATASET,
        "threshold": float(threshold),
        "n_test": int(len(y_true)),
        "positives": positives,
        "precision": float(precision),
        "recall": float(recall),
        "f1": float(f1),
        "pr_auc": float(average_precision_score(y_true, scores)) if positives else None,
        "roc_auc": float(roc_auc_score(y_true, scores)) if both else None,
        "confusion_matrix": cm,
    }


def dumps(metrics):
    """Stable JSON text (sorted keys, LF)."""
    return json.dumps(metrics, sort_keys=True, indent=2) + "\n"
