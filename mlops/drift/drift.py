"""Drift and data-quality monitor CLI (EvidentlyAI). A monitor, not a gate.

    python drift.py --reference train.csv --current events.jsonl --out /out [--push http://vm:8428]

Writes report.html and report.json (Evidently) and summary.json. Exit 0 when the reports were
produced (also when drift or a data-quality alert is reported), 2 on error. Data is SYNTHETIC.
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import policy  # noqa: E402
import windows  # noqa: E402

DEFAULT_THRESHOLDS = os.path.join(HERE, "thresholds.yaml")
EXIT_OK = 0
EXIT_ERROR = 2


class RunError(Exception):
    """A readable reason for exit code 2."""


def file_md5(path):
    digest = hashlib.md5(usedforsecurity=False)  # the DVC md5 convention, an identifier not a security check
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def push_metrics(summary, base_url, timestamp_ms, post=None):
    """POST the gauges to VictoriaMetrics /api/v1/import/prometheus (`post(url, data)` is injectable)."""
    url = base_url.rstrip("/") + "/api/v1/import/prometheus"
    payload = policy.push_payload(summary, timestamp_ms)
    if post is None:
        def post(target, data):
            import httpx
            response = httpx.post(target, content=data.encode("utf-8"), timeout=30.0,
                                  headers={"Content-Type": "text/plain"})
            return response.status_code
    try:
        status = post(url, payload)
    except Exception as exc:  # noqa: BLE001 - any transport error is reported as exit 2
        raise RunError("push to %s failed: %s" % (url, exc)) from exc
    if not (200 <= int(status) < 300):
        raise RunError("push to %s answered HTTP %s" % (url, status))


def run(args, runner=None, now=None, post=None, kafka_reader=None):
    """Execute one monitoring run; return the summary. `runner` replaces evidently_runner (tests)."""
    try:
        thresholds = policy.load_thresholds(args.thresholds)
    except policy.ThresholdError as exc:
        raise RunError(str(exc)) from exc
    try:
        reference = windows.read_table(args.reference)
        if args.from_kafka:
            reader = kafka_reader or windows.read_kafka_events
            current = reader(args.from_kafka, args.topic, thresholds["windows"]["current_rows"])
        elif args.current:
            current = windows.read_table(args.current)
        else:
            raise RunError("give --current or --from-kafka")
    except windows.InputError as exc:
        raise RunError(str(exc)) from exc
    wanted_rows = thresholds["windows"]
    reference_window = windows.sample(reference, int(wanted_rows["reference_rows"]), int(wanted_rows["sample_seed"]))
    current_window = windows.tail(current, int(wanted_rows["current_rows"]))
    required = thresholds["quality"]["required_columns"]
    absent = [c for c in required if c not in reference.columns]
    if absent:
        raise RunError("the reference lacks required columns: %s" % ", ".join(absent))
    if reference_window.n_rows < 2:
        raise RunError("the reference has fewer than 2 rows")

    alerts = policy.check_quality(current_window, thresholds)
    if runner is None:
        import evidently_runner as runner
    tested, skipped = runner.usable_columns(reference_window, current_window, thresholds["drift"]["columns"])
    if not tested:
        raise RunError("no monitored column has enough finite values in both windows")
    os.makedirs(args.out, exist_ok=True)
    try:
        results = runner.run_report(reference_window, current_window, tested,
                                    thresholds["drift"]["p_value_threshold"], args.out)
    except RunError:
        raise
    except Exception as exc:  # noqa: BLE001 - Evidently failure: no report, exit 2
        raise RunError("Evidently failed: %s: %s" % (type(exc).__name__, exc)) from exc
    decision = policy.decide_drift(results, thresholds)
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    data_version = args.data_version or file_md5(args.reference)
    summary = policy.build_summary(
        decision, alerts, reference_window.n_rows, current_window.n_rows, thresholds, data_version,
        moment.strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % (moment.microsecond // 1000))
    summary["columns_skipped"] = skipped
    summary["column_results"] = results
    with open(os.path.join(args.out, "summary.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    if args.push:
        push_metrics(summary, args.push, int(moment.timestamp() * 1000), post=post)
    return summary


def build_parser():
    parser = argparse.ArgumentParser(description="ChronosML drift and data-quality monitor (SYNTHETIC data).")
    parser.add_argument("--reference", required=True, help="reference CSV (training dataset, Time,V1..V28,Amount,Class)")
    parser.add_argument("--current", help="current CSV or events JSONL (the last N rows are used)")
    parser.add_argument("--from-kafka", metavar="BOOTSTRAP", help="read the last N events of --topic from Kafka")
    parser.add_argument("--topic", default="transactions", help="Kafka topic (default: transactions)")
    parser.add_argument("--out", required=True, help="output directory (report.html, report.json, summary.json)")
    parser.add_argument("--thresholds", default=DEFAULT_THRESHOLDS, help="thresholds YAML (default: thresholds.yaml)")
    parser.add_argument("--data-version", help="identifier of the reference dataset (default: md5 of the file)")
    parser.add_argument("--push", metavar="VM_URL", help="push gauges to VictoriaMetrics, e.g. http://victoriametrics:8428")
    return parser


def main(argv=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return EXIT_ERROR if exc.code else EXIT_OK
    try:
        summary = run(args)
    except RunError as exc:
        print("drift: error: %s" % exc, file=sys.stderr)
        return EXIT_ERROR
    print("drift: outcome=%s drift_detected=%s share=%.3f quality_alerts=%d (SYNTHETIC data)" % (
        summary["outcome"], str(summary["drift_detected"]).lower(), summary["share_drifted_columns"],
        len(summary["data_quality_alerts"])))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
