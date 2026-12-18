"""Baseline XGBoost training on the SYNTHETIC fraud dataset (runs inside the training image).

  python train.py --train train.csv --test test.csv --out /out/model --seed 42

Writes the artifact (model.json, model.json.sha256, metadata.json; models/artifact/ARTIFACT.md)
into --out and metrics.json into --metrics-out (default: metrics.json in the parent of --out).
The model is saved with Booster.save_model as JSON only. Metrics describe synthetic data.
"""
import argparse
import hashlib
import os
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
for _candidate in (HERE, HERE.parent / "artifact"):
    if str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

import chronosml_artifact as artifact  # noqa: E402
import metrics as mx  # noqa: E402

DEFAULT_PARAMS = HERE / "params.yaml"
TRAIN_ONLY_KEYS = ("n_estimators", "scale_pos_weight")


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_params(path):
    """Read the YAML parameter file; return a dict."""
    import yaml

    with open(path, "r", encoding="utf-8") as handle:
        params = yaml.safe_load(handle)
    if not isinstance(params, dict):
        raise ValueError("%s must contain a YAML mapping" % path)
    return params


def build_booster_params(params, y_train, seed):
    """Return (xgboost params dict, number of boosting rounds). Derives scale_pos_weight."""
    params = dict(params)
    rounds = int(params.pop("n_estimators", 100))
    if rounds < 1:
        raise ValueError("n_estimators must be >= 1")
    positives = int(y_train.sum())
    negatives = int(len(y_train)) - positives
    weight = params.pop("scale_pos_weight", "auto")
    if weight == "auto":
        if positives == 0 or negatives == 0:
            raise ValueError("training data needs both classes to derive scale_pos_weight")
        weight = negatives / positives
    params["scale_pos_weight"] = float(weight)
    params["seed"] = int(seed)
    return params, rounds


def utc_now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def train_model(x_train, y_train, params, rounds):
    """Train and return the model as JSON bytes (Booster.save_model)."""
    import xgboost as xgb

    booster = xgb.train(params, xgb.DMatrix(x_train, label=y_train), num_boost_round=rounds)
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "model.json")
        booster.save_model(path)
        with open(path, "rb") as handle:
            return handle.read()


def score_model(model_bytes, x):
    """Load model JSON bytes and return fraud scores (float64 array)."""
    import numpy as np
    import xgboost as xgb

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "model.json")
        with open(path, "wb") as handle:
            handle.write(model_bytes)
        booster = xgb.Booster()
        booster.load_model(path)
    return np.asarray(booster.predict(xgb.DMatrix(x)), dtype=np.float64)


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Train the baseline XGBoost model on SYNTHETIC data.")
    parser.add_argument("--train", required=True, help="train CSV produced by data/prepare.py")
    parser.add_argument("--test", required=True, help="test CSV produced by data/prepare.py")
    parser.add_argument("--out", required=True, help="artifact output directory")
    parser.add_argument("--metrics-out", default=None, help="metrics.json path (default: <parent of --out>/metrics.json)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--version", default="0", help="model version, digits only (0 = local unregistered build)")
    parser.add_argument("--data-version", default=None, help="default: sha256 of the train file")
    parser.add_argument("--params", default=str(DEFAULT_PARAMS))
    parser.add_argument("--train-date", default=None, help="ISO 8601 UTC timestamp (default: now)")
    parser.add_argument("--threshold", type=float, default=mx.DEFAULT_THRESHOLD)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        x_train, y_train = mx.load_csv(args.train)
        x_test, y_test = mx.load_csv(args.test)
        params, rounds = build_booster_params(load_params(args.params), y_train, args.seed)
        data_version = args.data_version or sha256_file(args.train)
        model_bytes = train_model(x_train, y_train, params, rounds)
        scores = score_model(model_bytes, x_test)
        result = mx.compute_metrics(y_test, scores, args.threshold)
        result["n_train"] = int(len(y_train))
        result["train_positives"] = int(y_train.sum())
        out = Path(args.out)
        artifact.write_artifact(out, model_bytes, {
            "version": args.version,
            "train_date": args.train_date or utc_now(),
            "metrics": result,
            "data_version": data_version,
        })
        problems = artifact.verify_artifact(out)
        if problems:
            raise ValueError("written artifact is invalid: " + "; ".join(problems))
        metrics_path = Path(args.metrics_out) if args.metrics_out else out.resolve().parent / "metrics.json"
        metrics_path.parent.mkdir(parents=True, exist_ok=True)
        metrics_path.write_bytes(mx.dumps(result).encode("utf-8"))
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    print("wrote artifact %s and metrics %s (SYNTHETIC data, not real-world performance)" % (out, metrics_path))
    return 0


if __name__ == "__main__":
    sys.exit(main())
