#!/usr/bin/env python3
"""ModelScan gate policy (T-076, CONTRACT section 7 and section 9 job 6, VP-4). Python standard library only.

Called by security/ci/modelscan.sh after it ran 'modelscan -p <dir> -r json -o <file>' for every model
directory. For each directory this module combines two independent checks:

1. Format allow-list: verify_artifact() of the vendored copy of models/artifact/chronosml_artifact.py
   (only model.json, model.json.sha256, metadata.json and the signature files; no forbidden extension;
   sha256 and metadata must verify).
2. The modelscan JSON report: any CRITICAL, HIGH or MEDIUM issue blocks (LOW is listed only), any
   modelscan error blocks, and an exit code that contradicts the report blocks. The outcome 'no
   supported files' (modelscan exit code 3) is accepted only when check 1 passed and model.json parses
   as an XGBoost JSON model.

Exit codes: 0 every directory passed, 1 at least one directory is blocked, 2 the gate cannot decide
(modelscan wrote no usable report, unexpected modelscan exit code): fail closed.
Outputs under --report-dir: result.txt (the human readable report, ends with 'RESULT: PASSED' or
'RESULT: BLOCKED (<reason>)') and summary.json (result, reason, model_sha256, per-directory details).
The model files are only parsed as bytes and JSON; nothing is ever unpickled or executed.
"""
import argparse
import hashlib
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import chronosml_artifact as artifact  # noqa: E402  (vendored byte-identical copy)

BLOCKING_SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM")
LISTED_ONLY_SEVERITIES = ("LOW",)
SEVERITIES = BLOCKING_SEVERITIES + LISTED_ONLY_SEVERITIES

# Exit codes of modelscan 0.8.1, verified by running it (see security/modelscan/README.md).
MS_CLEAN, MS_ISSUES, MS_ERRORS, MS_NO_FILES, MS_USAGE = 0, 1, 2, 3, 4
MS_MEANING = {
    MS_CLEAN: "no issues found",
    MS_ISSUES: "issues found",
    MS_ERRORS: "scan errors",
    MS_NO_FILES: "no supported files",
    MS_USAGE: "usage error",
}

EXIT_PASSED, EXIT_BLOCKED, EXIT_CANNOT_RUN = 0, 1, 2


class ToolError(Exception):
    """The gate cannot decide (missing or unusable modelscan output): exit code 2."""


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def model_sha256(directory):
    """sha256 of <directory>/model.json computed from the bytes, or None when unreadable."""
    path = os.path.join(directory, artifact.MODEL_FILE)
    try:
        return sha256_file(path) if os.path.isfile(path) else None
    except OSError:
        return None


def xgboost_json_ok(directory):
    """True when model.json exists and parses as a JSON object with the XGBoost 'learner' key."""
    path = os.path.join(directory, artifact.MODEL_FILE)
    try:
        with open(path, "rb") as handle:
            doc = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(doc, dict) and isinstance(doc.get("learner"), dict)


def load_scan(path):
    """Read and validate the JSON written by 'modelscan -r json -o <path>'."""
    try:
        with open(path, "rb") as handle:
            data = json.loads(handle.read().decode("utf-8"))
    except (OSError, ValueError) as exc:
        raise ToolError("modelscan wrote no readable JSON report (%s)" % (exc,))
    if not isinstance(data, dict) or not isinstance(data.get("summary"), dict):
        raise ToolError("modelscan JSON report has no 'summary' object")
    issues, errors = data.get("issues"), data.get("errors")
    if not isinstance(issues, list) or not isinstance(errors, list):
        raise ToolError("modelscan JSON report has no 'issues' and 'errors' lists")
    if not all(isinstance(item, dict) for item in issues + errors):
        raise ToolError("modelscan JSON report has malformed issues or errors")
    return data


def _scanned(summary):
    scanned = summary.get("scanned")
    if not isinstance(scanned, dict):
        return 0, []
    files = scanned.get("scanned_files")
    files = [str(f) for f in files] if isinstance(files, list) else []
    total = scanned.get("total_scanned")
    return (total if isinstance(total, int) and not isinstance(total, bool) else len(files)), files


def _severity(issue):
    return str(issue.get("severity", "")).upper()


def _unsafe_global(issue):
    module, operator = issue.get("module"), issue.get("operator")
    if module and operator:
        return "%s.%s" % (module, operator)
    return str(issue.get("description", "unknown"))


def evaluate(directory, scan_rc, scan, format_problems, xgboost_ok):
    """Decide one model directory. Returns a dict with 'result' (PASSED or BLOCKED) and 'reasons'.

    Raises ToolError for a modelscan exit code the gate does not know (fail closed).
    """
    if scan_rc not in (MS_CLEAN, MS_ISSUES, MS_ERRORS, MS_NO_FILES):
        raise ToolError("modelscan exit code %s (%s) is not a scan result" % (scan_rc, MS_MEANING.get(scan_rc, "unknown")))
    issues, errors = scan["issues"], scan["errors"]
    total_scanned, scanned_files = _scanned(scan["summary"])
    reasons = []

    if format_problems:
        reasons.append("format allow-list: %d problem(s), first: %s" % (len(format_problems), format_problems[0]))

    # Anything that is not explicitly LOW blocks, so an unknown severity fails closed.
    blocking = [i for i in issues if _severity(i) not in LISTED_ONLY_SEVERITIES]
    if blocking:
        names = sorted({_unsafe_global(i) for i in blocking})
        reasons.append("modelscan found %d CRITICAL/HIGH/MEDIUM issue(s): %s" % (len(blocking), ", ".join(names)))
    if errors:
        reasons.append("modelscan reported %d error(s), first: %s" % (
            len(errors), str(errors[0].get("description", errors[0].get("category", "unknown"))).strip()))
    if scan_rc == MS_ERRORS and not errors:
        reasons.append("modelscan exit code 2 (scan errors) without an error entry in the report")

    no_supported_files = False
    if scan_rc == MS_CLEAN and (issues or total_scanned == 0):
        reasons.append("modelscan exit code 0 contradicts its report (%d issue(s), %d scanned file(s))" % (len(issues), total_scanned))
    elif scan_rc == MS_ISSUES and not issues:
        reasons.append("modelscan exit code 1 (issues found) but the report lists no issue")
    elif scan_rc == MS_NO_FILES:
        if issues or total_scanned:
            reasons.append("modelscan exit code 3 contradicts its report (%d issue(s), %d scanned file(s))" % (len(issues), total_scanned))
        elif not errors:
            # 'No supported files': the artifact has no pickle-like file. Acceptable only for a valid
            # XGBoost JSON artifact, never as a way to skip the scan of an unknown format.
            no_supported_files = True
            if not format_problems and not xgboost_ok:
                reasons.append("modelscan found no supported files and model.json is not an XGBoost JSON model")

    return {
        "directory": directory,
        "result": "BLOCKED" if reasons else "PASSED",
        "reasons": reasons,
        "format_problems": list(format_problems),
        "model_sha256": model_sha256(directory),
        "modelscan_exit_code": scan_rc,
        "modelscan_exit_meaning": MS_MEANING[scan_rc],
        "modelscan_version": scan["summary"].get("modelscan_version"),
        "no_supported_files": no_supported_files and not reasons,
        "scanned_files": scanned_files,
        "issue_counts": {sev: sum(1 for i in issues if _severity(i) == sev) for sev in SEVERITIES},
        "issues": [
            {"severity": _severity(i), "unsafe_global": _unsafe_global(i), "source": i.get("source"),
             "description": i.get("description")}
            for i in issues
        ],
        "errors": [{"category": e.get("category"), "source": e.get("source"), "description": e.get("description")}
                   for e in errors],
    }


def check_directory(directory, scan_rc, scan_json):
    """Run both checks on one directory; returns the evaluate() dict (or an ERROR dict for a ToolError)."""
    format_problems = artifact.verify_artifact(directory)
    try:
        scan = load_scan(scan_json)
        return evaluate(directory, scan_rc, scan, format_problems, xgboost_json_ok(directory))
    except ToolError as exc:
        return {
            "directory": directory, "result": "ERROR", "reasons": [str(exc)], "format_problems": list(format_problems),
            "model_sha256": model_sha256(directory), "modelscan_exit_code": scan_rc, "issues": [], "errors": [],
            "scanned_files": [], "issue_counts": {}, "no_supported_files": False,
        }


def _flat(text):
    return " ".join(str(text).split())


def render_directory(item):
    lines = ["== model directory: %s" % item["directory"]]
    problems = item["format_problems"]
    lines.append("format allow-list (chronosml_artifact.verify_artifact): %s" % (
        "PASSED" if not problems else "BLOCKED, %d problem(s)" % len(problems)))
    lines += ["  - %s" % p for p in problems]
    lines.append("model.json sha256 (computed): %s" % (item["model_sha256"] or "n/a"))
    meaning = MS_MEANING.get(item["modelscan_exit_code"], "unknown")
    lines.append("modelscan exit code: %s (%s)" % (item["modelscan_exit_code"], meaning))
    if item["result"] == "ERROR":
        lines.append("modelscan report unusable: %s" % item["reasons"][0])
    else:
        lines.append("modelscan version: %s" % (item["modelscan_version"] or "unknown"))
        lines.append("modelscan scanned files (%d): %s" % (len(item["scanned_files"]), ", ".join(item["scanned_files"]) or "none"))
        if item["no_supported_files"]:
            lines.append("modelscan: no supported files; accepted because the format allow-list passed and model.json is XGBoost JSON")
        counts = item["issue_counts"]
        lines.append("modelscan issues: %d (%s)" % (len(item["issues"]), ", ".join("%s %d" % (s, counts[s]) for s in SEVERITIES)))
        for issue in item["issues"]:
            lines.append("  - %s unsafe global %s in %s: %s" % (
                issue["severity"], issue["unsafe_global"], issue["source"], _flat(issue["description"])))
        lines.append("modelscan errors: %d" % len(item["errors"]))
        for error in item["errors"]:
            lines.append("  - %s in %s: %s" % (error["category"], error["source"], _flat(error["description"])))
    lines.append("directory result: %s%s" % (item["result"], "" if not item["reasons"] else " (" + "; ".join(item["reasons"]) + ")"))
    return lines


def overall(items):
    """Return (exit_code, result, reason) for the list of directory results."""
    if any(i["result"] == "ERROR" for i in items):
        code, result = EXIT_CANNOT_RUN, "BLOCKED"
    elif any(i["result"] == "BLOCKED" for i in items):
        code, result = EXIT_BLOCKED, "BLOCKED"
    else:
        return EXIT_PASSED, "PASSED", None
    parts = []
    for item in items:
        if item["reasons"]:
            prefix = "" if len(items) == 1 else "%s: " % item["directory"]
            parts.append(prefix + _flat("; ".join(item["reasons"])))
    return code, result, " | ".join(parts)


def run(entries, report_dir):
    """entries: list of (directory, modelscan exit code, modelscan JSON path). Returns the exit code."""
    items = [check_directory(d, rc, js) for d, rc, js in entries]
    code, result, reason = overall(items)
    lines = ["ModelScan gate (T-076): format allow-list + modelscan, fail closed (see security/modelscan/README.md)",
             "Policy: CRITICAL/HIGH/MEDIUM issue, any modelscan error, any format violation or a tampered sha256 blocks; "
             "LOW is listed only; 'no supported files' passes only for a valid XGBoost JSON artifact."]
    for item in items:
        lines += render_directory(item)
    lines.append("RESULT: PASSED" if result == "PASSED" else "RESULT: BLOCKED (%s)" % reason)
    text = "\n".join(lines) + "\n"

    os.makedirs(report_dir, exist_ok=True)
    versions = sorted({i.get("modelscan_version") for i in items if i.get("modelscan_version")})
    summary = {
        "gate": "modelscan",
        "result": result,
        "reason": reason,
        "exit_code": code,
        "modelscan_version": versions[0] if len(versions) == 1 else None,
        # One directory: its model.json sha256, comparable by security/policy/approve.py. Several: use models[].
        "model_sha256": items[0]["model_sha256"] if len(items) == 1 else None,
        "models": [
            {"directory": i["directory"], "result": "BLOCKED" if i["result"] == "ERROR" else i["result"],
             "reasons": i["reasons"], "model_sha256": i["model_sha256"],
             "modelscan_exit_code": i["modelscan_exit_code"], "no_supported_files": i["no_supported_files"],
             "issue_counts": i["issue_counts"], "format_problems": i["format_problems"]}
            for i in items
        ],
    }
    with open(os.path.join(report_dir, "result.txt"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    with open(os.path.join(report_dir, "summary.json"), "w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(summary, indent=2, sort_keys=True) + "\n")
    sys.stdout.write(text)
    sys.stdout.flush()
    return code


def build_parser():
    parser = argparse.ArgumentParser(description="ModelScan gate policy (called by security/ci/modelscan.sh)")
    parser.add_argument("--report-dir", default="reports/modelscan")
    parser.add_argument("--entry", nargs=3, action="append", required=True, metavar=("DIR", "RC", "JSON"),
                        help="model directory, modelscan exit code, modelscan JSON report (repeatable)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    entries = []
    for directory, rc, js in args.entry:
        try:
            entries.append((directory, int(rc), js))
        except ValueError:
            sys.stdout.write("BLOCKED: modelscan exit code %r is not a number\nRESULT: BLOCKED (invalid modelscan exit code)\n" % rc)
            return EXIT_CANNOT_RUN
    return run(entries, args.report_dir)


if __name__ == "__main__":
    sys.exit(main())
