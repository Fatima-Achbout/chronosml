"""Cleanlab training-data gate (CONTRACT section 9 job 5, VP-1 and VP-2). SYNTHETIC data only.

    python security/cleanlab_check.py --data data/creditcard.csv

Steps:
1. Schema validation of the CSV against data/schema.json (VP-1). Any error blocks (exit 1).
2. Out-of-fold class probabilities with scikit-learn cross_val_predict: StratifiedKFold (k from the
   config, shuffled with the configured seed) over a StandardScaler + LogisticRegression pipeline.
   Above `max_rows` rows a seeded stratified subsample is checked (speed, documented in
   security/cleanlab/README.md); the report says so. Row indices always refer to the CSV
   (0-based data rows, the base of the poison manifest of data/generate_dataset.py).
3. cleanlab.filter.find_label_issues on those probabilities (VP-2).
4. Metrics: issue fraction overall and per given-label class, with counts.
5. Decision against security/cleanlab/thresholds.yaml: block when the overall fraction or the
   fraction of a class is above its limit.

Exit codes: 0 pass, 1 block (threshold exceeded or schema errors), 2 error (missing file, cleanlab
not installed, bad configuration or schema). Gates fail closed: only an explicit pass exits 0.

Outputs in --report-dir: summary.json and report.txt. The text printed on stdout equals report.txt, so
infrastructure/ci/run-gate.sh (which tees stdout into reports/cleanlab/report.txt) writes the same
bytes. cleanlab, scikit-learn and numpy are imported lazily; the decision logic is host testable
with an injected issue finder (`find_issues`).
"""
import argparse
import csv
import hashlib
import json
import math
import os
import re
import sys
from datetime import datetime, timezone

EXIT_PASS = 0
EXIT_BLOCK = 1
EXIT_ERROR = 2

DEFAULT_DATA = "data/creditcard.csv"
DEFAULT_SCHEMA = "data/schema.json"
DEFAULT_CONFIG = "security/cleanlab/thresholds.yaml"
DEFAULT_REPORT_DIR = "reports/cleanlab"
DEFAULT_LABEL = "Class"
DATA_ENV = "CLEANLAB_DATA"

FILTER_BY = ("prune_by_noise_rate", "prune_by_class", "both", "confident_learning", "predicted_neq_given")
CONFIG_KEYS = {"version", "max_rows", "n_splits", "seed", "filter_by", "max_issue_fraction",
               "per_class_max_issue_fraction", "top_suspicious"}
REQUIRED_KEYS = CONFIG_KEYS - {"top_suspicious"}
DEFAULT_TOP = 20
MAX_SCHEMA_ERRORS_KEPT = 50
SYNTHETIC_NOTE = "SYNTHETIC data only: no real-world performance or security claim."
_INT = re.compile(r"^[+-]?[0-9]+$")


class GateError(Exception):
    """A readable reason for exit code 2."""


class ConfigError(GateError):
    """Bad thresholds file."""


# ----------------------------------------------------------------------------- configuration
def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _fraction(value, name):
    if not _is_number(value) or not math.isfinite(value) or not 0.0 <= value <= 1.0:
        raise ConfigError("%s must be a number between 0 and 1 (got %r)" % (name, value))
    return float(value)


def _integer(value, name, minimum):
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ConfigError("%s must be an integer >= %d (got %r)" % (name, minimum, value))
    return value


def validate_config(raw):
    """Return the validated configuration dict; raise ConfigError with a readable reason."""
    if not isinstance(raw, dict):
        raise ConfigError("the thresholds file must hold a mapping")
    missing = sorted(REQUIRED_KEYS - set(raw))
    if missing:
        raise ConfigError("missing keys: %s" % ", ".join(missing))
    unknown = sorted(str(k) for k in set(raw) - CONFIG_KEYS)
    if unknown:
        raise ConfigError("unknown keys: %s" % ", ".join(unknown))
    if raw["version"] != 1 or isinstance(raw["version"], bool):
        raise ConfigError("version must be 1 (got %r)" % (raw["version"],))
    if raw["filter_by"] not in FILTER_BY:
        raise ConfigError("filter_by must be one of %s (got %r)" % (", ".join(FILTER_BY), raw["filter_by"]))
    per_class = raw["per_class_max_issue_fraction"]
    if not isinstance(per_class, dict) or not per_class:
        raise ConfigError("per_class_max_issue_fraction must map each class label to a limit")
    limits = {}
    for key, value in per_class.items():
        label = str(key)
        if not _INT.match(label):
            raise ConfigError("per_class_max_issue_fraction key %r is not an integer class label" % (key,))
        limits[str(int(label))] = _fraction(value, "per_class_max_issue_fraction[%s]" % label)
    return {
        "version": 1,
        "max_rows": _integer(raw["max_rows"], "max_rows", 100),
        "n_splits": _integer(raw["n_splits"], "n_splits", 2),
        "seed": _integer(raw["seed"], "seed", 0),
        "filter_by": raw["filter_by"],
        "max_issue_fraction": _fraction(raw["max_issue_fraction"], "max_issue_fraction"),
        "per_class_max_issue_fraction": limits,
        "top_suspicious": _integer(raw.get("top_suspicious", DEFAULT_TOP), "top_suspicious", 0),
    }


def load_config(path):
    try:
        import yaml
    except ImportError as exc:
        raise GateError("PyYAML is not installed (%s)" % exc) from exc
    try:
        with open(path, "r", encoding="utf-8") as handle:
            raw = yaml.safe_load(handle)
    except OSError as exc:
        raise ConfigError("cannot read the thresholds file %s: %s" % (path, exc)) from exc
    except yaml.YAMLError as exc:
        raise ConfigError("the thresholds file %s is not valid YAML: %s" % (path, exc)) from exc
    try:
        return validate_config(raw)
    except ConfigError as exc:
        raise ConfigError("%s: %s" % (path, exc)) from exc


# ----------------------------------------------------------------------------- schema
def load_schema(path):
    """Return the list of column definitions of data/schema.json."""
    try:
        with open(path, "r", encoding="utf-8") as handle:
            schema = json.load(handle)
    except OSError as exc:
        raise GateError("cannot read the schema %s: %s" % (path, exc)) from exc
    except ValueError as exc:
        raise GateError("the schema %s is not valid JSON: %s" % (path, exc)) from exc
    columns = schema.get("columns") if isinstance(schema, dict) else None
    if not isinstance(columns, list) or not columns:
        raise GateError("the schema %s has no columns" % path)
    seen = set()
    for column in columns:
        if (not isinstance(column, dict) or not isinstance(column.get("name"), str)
                or column.get("type") not in ("float", "int")
                or not isinstance(column.get("constraints", {}), dict)):
            raise GateError("the schema %s has an invalid column definition: %r" % (path, column))
        if column["name"] in seen:
            raise GateError("the schema %s repeats the column %s" % (path, column["name"]))
        seen.add(column["name"])
    return columns


def _check_value(column, text):
    """Return (value, error message or None) for one field."""
    if text.strip() == "":
        return None, "empty value"
    constraints = column.get("constraints", {})
    if column["type"] == "int":
        if not _INT.match(text.strip()):
            return None, "not an integer: %r" % text[:40]
        value = int(text)
    else:
        try:
            value = float(text)
        except ValueError:
            return None, "not a number: %r" % text[:40]
        if not math.isfinite(value):
            return None, "not finite: %r" % text[:40]
    if "min" in constraints and value < constraints["min"]:
        return None, "%s is below the minimum %s" % (value, constraints["min"])
    if "max" in constraints and value > constraints["max"]:
        return None, "%s is above the maximum %s" % (value, constraints["max"])
    if "enum" in constraints and value not in constraints["enum"]:
        return None, "%s is not one of %s" % (value, constraints["enum"])
    return value, None


def read_table(path, columns, label_column):
    """Validate the CSV against the schema and load it.

    Returns (errors, error_count, features, labels, row_count): `errors` keeps the first
    MAX_SCHEMA_ERRORS_KEPT messages, `error_count` counts all of them. features and labels are numpy
    arrays (None when there is any error).
    """
    names = [c["name"] for c in columns]
    if label_column not in names:
        raise GateError("the label column %r is not in the schema" % label_column)
    if columns[names.index(label_column)]["type"] != "int":
        raise GateError("the label column %r must be of type int in the schema" % label_column)
    label_at = names.index(label_column)
    errors, count = [], [0]

    def fail(message):
        count[0] += 1
        if len(errors) < MAX_SCHEMA_ERRORS_KEPT:
            errors.append(message)

    rows = []
    n_rows = 0
    try:
        with open(path, "r", encoding="utf-8", newline="") as handle:
            reader = csv.reader(handle)
            header = next(reader, None)
            if header is None:
                fail("the file is empty")
            elif header != names:
                missing = [n for n in names if n not in header]
                extra = [n for n in header if n not in names]
                fail("header differs from the schema (missing: %s; unexpected: %s; order or repeated columns "
                     "may also differ)" % (missing or "none", extra or "none"))
            else:
                for index, record in enumerate(reader):
                    n_rows += 1
                    if len(record) != len(names):
                        fail("row %d: %d fields, expected %d" % (index, len(record), len(names)))
                        continue
                    values, bad = [], False
                    for column, text in zip(columns, record):
                        value, problem = _check_value(column, text)
                        if problem:
                            fail("row %d, column %s: %s" % (index, column["name"], problem))
                            bad = True
                        values.append(value)
                    if not bad and not count[0]:
                        rows.append(values)
                if n_rows == 0:
                    fail("the file has no data rows")
    except UnicodeDecodeError as exc:
        fail("the file is not valid UTF-8: %s" % exc)
    except csv.Error as exc:
        fail("the file is not valid CSV: %s" % exc)
    except OSError as exc:
        raise GateError("cannot read the data file %s: %s" % (path, exc)) from exc
    if count[0]:
        return errors, count[0], None, None, n_rows
    import numpy as np
    table = np.array(rows, dtype=float)
    labels = table[:, label_at].astype(np.int64)
    features = np.delete(table, label_at, axis=1)
    return errors, 0, features, labels, n_rows


# ----------------------------------------------------------------------------- hashes
def file_hashes(path):
    """Return (md5, sha256) hex digests of the file bytes (md5 is the DVC convention)."""
    md5 = hashlib.md5(usedforsecurity=False)  # identifier compatible with DVC, not a security check
    sha = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                md5.update(block)
                sha.update(block)
    except OSError as exc:
        raise GateError("cannot read the data file %s: %s" % (path, exc)) from exc
    return md5.hexdigest(), sha.hexdigest()


# ----------------------------------------------------------------------------- sampling and finder
def stratified_subsample(labels, max_rows, n_splits, seed):
    """Return the sorted CSV row indices to check: all rows, or a seeded stratified subsample."""
    import numpy as np
    total = len(labels)
    if total <= max_rows:
        return np.arange(total)
    rng = np.random.Generator(np.random.PCG64(seed))
    picked = []
    for cls in np.unique(labels):
        members = np.flatnonzero(labels == cls)
        take = int(round(len(members) * max_rows / total))
        take = min(len(members), max(take, n_splits))
        picked.append(members[rng.permutation(len(members))[:take]])
    return np.sort(np.concatenate(picked))


def cleanlab_issue_finder(features, labels, params):
    """Default finder: out-of-fold probabilities, then cleanlab. Returns issue positions, most suspicious first."""
    try:
        from cleanlab.filter import find_label_issues
    except ImportError as exc:
        raise GateError("cleanlab is not installed: %s" % exc) from exc
    try:
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import StratifiedKFold, cross_val_predict
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler
    except ImportError as exc:
        raise GateError("scikit-learn is not installed: %s" % exc) from exc
    model = make_pipeline(StandardScaler(), LogisticRegression(max_iter=1000))
    folds = StratifiedKFold(n_splits=params["n_splits"], shuffle=True, random_state=params["seed"])
    probabilities = cross_val_predict(model, features, labels, cv=folds, method="predict_proba")
    ranked = find_label_issues(labels=labels, pred_probs=probabilities, filter_by=params["filter_by"],
                               return_indices_ranked_by="self_confidence", n_jobs=1)
    return [int(i) for i in ranked]


# ----------------------------------------------------------------------------- metrics and decision
def compute_metrics(checked_labels, issue_positions, rows_total):
    """Counts and fractions overall and per given-label class (positions index checked_labels)."""
    rows_checked = len(checked_labels)
    classes = sorted({int(v) for v in checked_labels})
    issue_set = set(issue_positions)
    per_class = {}
    for cls in classes:
        members = [i for i, v in enumerate(checked_labels) if int(v) == cls]
        issues = sum(1 for i in members if i in issue_set)
        per_class[str(cls)] = {"rows": len(members), "issues": issues,
                               "issue_fraction": issues / len(members) if members else 0.0}
    return {
        "rows_total": rows_total,
        "rows_checked": rows_checked,
        "sampled": rows_checked < rows_total,
        "issues": len(issue_set),
        "issue_fraction": len(issue_set) / rows_checked if rows_checked else 0.0,
        "per_class": per_class,
    }


def decide(metrics, config):
    """Return (blocked, reasons). Missing per-class limit for a present class raises GateError (fail closed)."""
    reasons = []
    limit = config["max_issue_fraction"]
    if metrics["issue_fraction"] > limit:
        reasons.append("overall issue_fraction %.6f > max_issue_fraction %.6f" % (metrics["issue_fraction"], limit))
    limits = config["per_class_max_issue_fraction"]
    for cls, values in metrics["per_class"].items():
        if cls not in limits:
            raise GateError("no per-class limit for class %s in per_class_max_issue_fraction" % cls)
        if values["issue_fraction"] > limits[cls]:
            reasons.append("class %s issue_fraction %.6f > limit %.6f" % (cls, values["issue_fraction"], limits[cls]))
    return bool(reasons), reasons


def analyse(data_path, columns, label_column, config, find_issues=None):
    """Run steps 1 to 4 on one file and return a dict (no thresholds applied, no files written).

    Keys: data_md5, data_sha256, schema_errors, schema_error_count, rows_total, metrics (None when the
    schema fails), issue_indices (CSV row indices, most suspicious first).
    """
    md5, sha256 = file_hashes(data_path)
    errors, error_count, features, labels, rows_total = read_table(data_path, columns, label_column)
    result = {"data_md5": md5, "data_sha256": sha256, "schema_errors": errors,
              "schema_error_count": error_count, "rows_total": rows_total, "metrics": None, "issue_indices": []}
    if error_count:
        return result
    import numpy as np
    keep = stratified_subsample(labels, config["max_rows"], config["n_splits"], config["seed"])
    checked_labels = labels[keep]
    classes, counts = np.unique(checked_labels, return_counts=True)
    if len(classes) < 2:
        raise GateError("the data holds a single class (%s); label issues cannot be estimated" % classes.tolist())
    small = [int(c) for c, n in zip(classes, counts) if n < config["n_splits"]]
    if small:
        raise GateError("class %s has fewer rows than n_splits=%d" % (small, config["n_splits"]))
    finder = find_issues or cleanlab_issue_finder
    try:
        positions = finder(features[keep], checked_labels, config)
    except GateError:
        raise
    except Exception as exc:  # noqa: BLE001 - any finder failure blocks with exit 2
        raise GateError("the issue finder failed: %s: %s" % (type(exc).__name__, exc)) from exc
    try:
        positions = [int(p) for p in positions]
    except (TypeError, ValueError) as exc:
        raise GateError("the issue finder returned invalid positions") from exc
    if len(set(positions)) != len(positions) or any(p < 0 or p >= len(checked_labels) for p in positions):
        raise GateError("the issue finder returned duplicate or out-of-range positions")
    result["metrics"] = compute_metrics(checked_labels, positions, rows_total)
    result["issue_indices"] = [int(keep[p]) for p in positions]
    return result


# ----------------------------------------------------------------------------- reports
def _version_of(module):
    try:
        return __import__(module).__version__
    except Exception:  # noqa: BLE001 - informational only
        return None


def build_summary(decision, exit_code, reasons, args, config, analysis, moment):
    summary = {
        "gate": "cleanlab",
        "synthetic": True,
        "note": SYNTHETIC_NOTE,
        "decision": decision,
        "exit_code": exit_code,
        "reasons": reasons,
        "created_at": moment.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data_path": args.data,
        "data_md5": analysis.get("data_md5") if analysis else None,
        "data_sha256": analysis.get("data_sha256") if analysis else None,
        "label_column": args.label_column,
        "row_index_base": 0,
        "thresholds": config,
        "method": {
            "model": "StandardScaler + LogisticRegression(max_iter=1000)",
            "cross_validation": "StratifiedKFold(shuffle=True)",
            "cleanlab_version": _version_of("cleanlab"),
        },
        "schema_errors": analysis.get("schema_errors", []) if analysis else [],
        "schema_error_count": analysis.get("schema_error_count", 0) if analysis else 0,
        "metrics": analysis.get("metrics") if analysis else None,
        "issue_indices": analysis.get("issue_indices", []) if analysis else [],
    }
    top = config["top_suspicious"] if config else 0
    summary["top_suspicious_indices"] = summary["issue_indices"][:top]
    return summary


def render_report(summary):
    """The readable report.txt (also printed on stdout)."""
    config, metrics = summary["thresholds"], summary["metrics"]
    lines = [
        "ChronosML cleanlab gate. " + SYNTHETIC_NOTE,
        "decision: %s (exit code %d)" % (summary["decision"].upper(), summary["exit_code"]),
    ]
    for reason in summary["reasons"]:
        lines.append("reason: " + reason)
    lines.append("data: %s" % summary["data_path"])
    if summary["data_md5"]:
        lines.append("data md5 (DVC): %s" % summary["data_md5"])
        lines.append("data sha256: %s" % summary["data_sha256"])
    if config:
        lines.append("thresholds: max_issue_fraction=%s per_class=%s" % (
            config["max_issue_fraction"],
            ", ".join("%s:%s" % kv for kv in sorted(config["per_class_max_issue_fraction"].items()))))
        lines.append("parameters: n_splits=%d seed=%d max_rows=%d filter_by=%s" % (
            config["n_splits"], config["seed"], config["max_rows"], config["filter_by"]))
    if summary["schema_error_count"]:
        lines.append("schema errors: %d (showing %d)" % (summary["schema_error_count"], len(summary["schema_errors"])))
        lines.extend("  " + e for e in summary["schema_errors"][:10])
    if metrics:
        lines.append("rows: total=%d checked=%d%s" % (
            metrics["rows_total"], metrics["rows_checked"], " (stratified subsample)" if metrics["sampled"] else ""))
        lines.append("label issues: %d, issue_fraction=%.6f" % (metrics["issues"], metrics["issue_fraction"]))
        for cls, values in sorted(metrics["per_class"].items()):
            lines.append("  class %s: rows=%d issues=%d issue_fraction=%.6f" % (
                cls, values["rows"], values["issues"], values["issue_fraction"]))
        top = summary["top_suspicious_indices"]
        lines.append("top suspicious row indices (0-based data rows, most suspicious first): %s" % (
            ", ".join(str(i) for i in top) if top else "none"))
    return "\n".join(lines) + "\n"


def write_outputs(report_dir, summary, text):
    os.makedirs(report_dir, exist_ok=True)
    with open(os.path.join(report_dir, "summary.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(summary, handle, indent=2, sort_keys=True)
        handle.write("\n")
    with open(os.path.join(report_dir, "report.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# ----------------------------------------------------------------------------- CLI
def build_parser(env=None):
    env = os.environ if env is None else env
    parser = argparse.ArgumentParser(description="ChronosML cleanlab data gate (SYNTHETIC data).")
    parser.add_argument("--data", default=env.get(DATA_ENV) or DEFAULT_DATA,
                        help="training CSV (default: $%s, else %s)" % (DATA_ENV, DEFAULT_DATA))
    parser.add_argument("--schema", default=DEFAULT_SCHEMA, help="schema JSON (default: %(default)s)")
    parser.add_argument("--label-column", default=DEFAULT_LABEL, help="label column (default: %(default)s)")
    parser.add_argument("--config", default=DEFAULT_CONFIG, help="thresholds YAML (default: %(default)s)")
    parser.add_argument("--report-dir", default=DEFAULT_REPORT_DIR,
                        help="output directory for summary.json and report.txt (default: %(default)s)")
    return parser


def main(argv=None, env=None, find_issues=None, now=None):
    args = build_parser(env).parse_args(argv)
    moment = (now or (lambda: datetime.now(timezone.utc)))()
    config, analysis = None, None
    try:
        config = load_config(args.config)
        columns = load_schema(args.schema)
        if not os.path.isfile(args.data):
            raise GateError("the data file %s does not exist" % args.data)
        analysis = analyse(args.data, columns, args.label_column, config, find_issues)
        if analysis["schema_error_count"]:
            decision, code = "block", EXIT_BLOCK
            reasons = ["schema validation failed with %d error(s)" % analysis["schema_error_count"]]
        else:
            blocked, reasons = decide(analysis["metrics"], config)
            decision, code = ("block", EXIT_BLOCK) if blocked else ("pass", EXIT_PASS)
    except GateError as exc:
        decision, code, reasons = "error", EXIT_ERROR, [str(exc)]
    summary = build_summary(decision, code, reasons, args, config, analysis, moment)
    text = render_report(summary)
    try:
        write_outputs(args.report_dir, summary, text)
    except OSError as exc:
        text += "error: cannot write the reports to %s: %s\n" % (args.report_dir, exc)
        code = EXIT_ERROR
    sys.stdout.write(text)
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main())
