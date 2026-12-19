"""Rolling-origin backtest: baseline versus ARIMA (MAE and MAPE).

Input is a CSV (column `value`, optional `timestamp`; or a single unnamed numeric column) or a
VictoriaMetrics range. The report is written to reports/forecast-backtest/<timestamp>.json only
when the script is run. Results come from the data given; nothing is pre-computed.

    python application/forecaster/backtest.py --csv series.csv --step 30
    python application/forecaster/backtest.py --vm-url http://127.0.0.1:8428
"""
import argparse
import csv
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

from chronos_forecaster import models, series  # noqa: E402


def load_csv(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    if not rows:
        raise series.SeriesError("empty CSV")
    header = [c.strip().lower() for c in rows[0]]
    if "value" in header:
        col, body = header.index("value"), rows[1:]
    else:
        col, body = 0, rows[1:] if not _is_number(rows[0][0]) else rows
    out = []
    for row in body:
        if len(row) > col:
            try:
                out.append(float(row[col]))
            except ValueError:
                out.append(float("nan"))
    return series.clean_values(out)


def _is_number(text):
    try:
        float(text)
        return True
    except ValueError:
        return False


def _metrics(pairs):
    if not pairs:
        return {"n": 0, "mae": None, "mape": None}
    errs = [abs(p - a) for p, a in pairs]
    pct = [abs(p - a) / abs(a) for p, a in pairs if a != 0]
    return {"n": len(pairs), "mae": float(np.mean(errs)),
            "mape": float(np.mean(pct) * 100.0) if pct else None}


def backtest(values, step_seconds=series.DEFAULT_STEP_SECONDS, horizon_seconds=models.HORIZON_SECONDS,
             min_train=models.DEFAULT_MIN_POINTS, stride=5, arima=None, baseline=None):
    """Forecast from every `stride`-th origin and compare with the value `horizon` steps later."""
    arr = series.clean_values(values)
    h = models.horizon_steps(horizon_seconds, step_seconds)
    baseline = baseline or models.BaselineForecaster()
    arima = arima or models.ArimaForecaster()
    base_pairs, arima_pairs = [], []
    arima_errors = 0
    arima_unavailable = None
    origins = 0
    for end in range(min_train, arr.size - h + 1, max(1, stride)):
        actual = float(arr[end - 1 + h])
        train = arr[:end]
        origins += 1
        try:
            base_pairs.append((baseline.forecast(train, step_seconds, horizon_seconds), actual))
        except models.ForecastError:
            pass
        if arima_unavailable:
            continue
        try:
            arima_pairs.append((arima.forecast(train, step_seconds, horizon_seconds), actual))
        except ImportError as exc:
            arima_unavailable = "statsmodels unavailable: %s" % exc
        except models.ForecastError:
            arima_errors += 1
    return {
        "points": int(arr.size), "origins": origins, "horizon_steps": h,
        "step_seconds": step_seconds, "min_train": min_train, "stride": stride,
        "baseline": _metrics(base_pairs),
        "arima": dict(_metrics(arima_pairs), failures=arima_errors, unavailable=arima_unavailable),
    }


def write_report(report, out_dir, now=None):
    now = now or datetime.now(timezone.utc)
    path = Path(out_dir)
    path.mkdir(parents=True, exist_ok=True)
    target = path / (now.strftime("%Y%m%dT%H%M%SZ") + ".json")
    target.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return target


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--csv", help="CSV file with a `value` column")
    src.add_argument("--vm-url", help="VictoriaMetrics base URL")
    p.add_argument("--query", default=None, help="PromQL (default: %s)" % series.DEFAULT_QUERY)
    p.add_argument("--lookback", type=int, default=series.DEFAULT_LOOKBACK_SECONDS)
    p.add_argument("--step", type=int, default=series.DEFAULT_STEP_SECONDS)
    p.add_argument("--min-train", type=int, default=models.DEFAULT_MIN_POINTS)
    p.add_argument("--stride", type=int, default=5)
    p.add_argument("--order", default=",".join(map(str, models.DEFAULT_ARIMA_ORDER)))
    p.add_argument("--out-dir", default="reports/forecast-backtest")
    args = p.parse_args(argv)
    try:
        if args.csv:
            values, source = load_csv(args.csv), {"csv": args.csv}
        else:
            values, _ = series.fetch_series(args.vm_url, args.query, args.lookback, args.step)
            source = {"vm_url": args.vm_url, "query": args.query or series.DEFAULT_QUERY,
                      "lookback_seconds": args.lookback}
        order = tuple(int(x) for x in args.order.split(","))
        report = backtest(values, args.step, models.HORIZON_SECONDS, args.min_train, args.stride,
                          arima=models.ArimaForecaster(order))
    except (series.SeriesError, OSError, ValueError) as exc:
        print("backtest failed: %s" % exc, file=sys.stderr)
        return 1
    report["source"] = source
    report["arima_order"] = list(order)
    report["note"] = "Generated from the given data (synthetic demo traffic); not a performance claim."
    target = write_report(report, args.out_dir)
    print("report written to %s" % target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
