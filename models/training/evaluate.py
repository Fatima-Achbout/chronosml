"""Evaluate and score with a saved model (runs inside the training image).

  python evaluate.py metrics --model <model.json|artifact dir> --data test.csv [--threshold 0.5]
  python evaluate.py predict --model <model.json|artifact dir> --csv rows.csv
  python evaluate.py predict --model <model.json|artifact dir> --events a.json b.json

Both print JSON on stdout. Metrics describe SYNTHETIC data only.
"""
import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import metrics as mx  # noqa: E402


def model_bytes(path):
    path = Path(path)
    if path.is_dir():
        path = path / "model.json"
    return path.read_bytes()


def event_row(event):
    """Feature vector (MODEL_FEATURES order) of a transaction event or predict request JSON."""
    features = event.get("features")
    if not isinstance(features, dict) or "amount" not in event:
        raise ValueError("event needs 'features' and 'amount'")
    values = dict(features, Amount=event["amount"])
    missing = [name for name in mx.FEATURES if name not in values]
    if missing:
        raise ValueError("event is missing features: %s" % ", ".join(missing))
    return [float(values[name]) for name in mx.FEATURES]


def cmd_metrics(args):
    import train

    x, y = mx.load_csv(args.data)
    scores = train.score_model(model_bytes(args.model), x)
    print(mx.dumps(mx.compute_metrics(y, scores, args.threshold)), end="")


def cmd_predict(args):
    import numpy as np
    import train

    if args.csv:
        x, _ = mx.load_csv(args.csv)
        names = ["row-%d" % i for i in range(len(x))]
    else:
        rows, names = [], []
        for path in args.events:
            with open(path, "r", encoding="utf-8") as handle:
                rows.append(event_row(json.load(handle)))
            names.append(str(path))
        x = np.asarray(rows, dtype=np.float64)
    scores = train.score_model(model_bytes(args.model), x)
    out = [{"id": n, "fraud_score": float(s), "is_fraud": bool(s >= args.threshold)} for n, s in zip(names, scores)]
    print(json.dumps({"dataset": mx.DATASET, "threshold": args.threshold, "predictions": out}, sort_keys=True, indent=2))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p_metrics = sub.add_parser("metrics", help="recompute metrics of a model on a CSV")
    p_metrics.add_argument("--model", required=True)
    p_metrics.add_argument("--data", required=True)
    p_metrics.add_argument("--threshold", type=float, default=mx.DEFAULT_THRESHOLD)
    p_metrics.set_defaults(func=cmd_metrics)
    p_pred = sub.add_parser("predict", help="print JSON scores for CSV rows or event JSON files")
    p_pred.add_argument("--model", required=True)
    group = p_pred.add_mutually_exclusive_group(required=True)
    group.add_argument("--csv")
    group.add_argument("--events", nargs="+")
    p_pred.add_argument("--threshold", type=float, default=mx.DEFAULT_THRESHOLD)
    p_pred.set_defaults(func=cmd_predict)
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    try:
        args.func(args)
    except (OSError, ValueError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
