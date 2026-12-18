#!/usr/bin/env python3
"""Semgrep gate policy (CONTRACT section 9 job 2, ADR-0013). Standard library only.

Reads the JSON report of 'semgrep scan --json' and the exception file, prints a
readable summary and returns:

  0  no blocking finding and every exception entry is valid
  1  at least one blocking finding, invalid or expired exception entry, or scan error
  2  an input is missing or unreadable (fail closed)

Rules (security/semgrep/TRIAGE.md):
  - ERROR results block unless a valid, unexpired entry of exceptions.json covers
    them (same tool 'semgrep', same rule id, same path).
  - WARNING and INFO results are listed only.
  - An invalid or expired 'semgrep' entry blocks, even when it matches nothing.
  - Entries of other tools in the same file are not judged here.
"""
import argparse
import datetime
import json
import sys
from pathlib import Path

TOOL = "semgrep"
REQUIRED_FIELDS = ("tool", "rule_id", "path", "justification", "owner", "expires")
EXIT_OK, EXIT_BLOCK, EXIT_INPUT = 0, 1, 2


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _norm_path(path):
    path = _text(path).replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def rule_matches(check_id, rule_id):
    """Semgrep prefixes check_id with the directory of the rule file."""
    return bool(rule_id) and (check_id == rule_id or check_id.endswith("." + rule_id))


def validate_exceptions(data, today):
    """Return (valid_entries, problems). Only entries with tool == 'semgrep' are judged."""
    problems = []
    valid = []
    if not isinstance(data, dict) or not isinstance(data.get("exceptions"), list):
        return [], ["exceptions file must be an object with an 'exceptions' list"]
    for index, entry in enumerate(data["exceptions"]):
        label = "exceptions[%d]" % index
        if not isinstance(entry, dict):
            problems.append("%s: entry must be an object" % label)
            continue
        tool = _text(entry.get("tool"))
        if not tool:
            problems.append("%s: missing 'tool'" % label)
            continue
        if tool != TOOL:
            continue
        label = "%s (%s)" % (label, _text(entry.get("rule_id")) or "no rule_id")
        missing = [f for f in REQUIRED_FIELDS if not _text(entry.get(f))]
        if missing:
            problems.append("%s: missing or empty field(s): %s" % (label, ", ".join(missing)))
            continue
        extra = sorted(set(entry) - set(REQUIRED_FIELDS))
        if extra:
            problems.append("%s: unknown field(s): %s" % (label, ", ".join(extra)))
            continue
        try:
            expires = datetime.date.fromisoformat(_text(entry["expires"]))
        except ValueError:
            problems.append("%s: 'expires' must be YYYY-MM-DD, got %r" % (label, entry["expires"]))
            continue
        if len(_text(entry["expires"])) != 10:
            problems.append("%s: 'expires' must be YYYY-MM-DD, got %r" % (label, entry["expires"]))
            continue
        if expires < today:
            problems.append("%s: expired on %s (today is %s)" % (label, expires.isoformat(), today.isoformat()))
            continue
        valid.append({
            "rule_id": _text(entry["rule_id"]),
            "path": _norm_path(entry["path"]),
            "expires": expires.isoformat(),
            "owner": _text(entry["owner"]),
            "justification": _text(entry["justification"]),
        })
    return valid, problems


def _covering(result, valid_entries):
    path = _norm_path(result.get("path"))
    for entry in valid_entries:
        if entry["path"] == path and rule_matches(result.get("check_id", ""), entry["rule_id"]):
            return entry
    return None


def _describe(result):
    start = result.get("start") or {}
    extra = result.get("extra") or {}
    message = " ".join(str(extra.get("message", "")).split())
    return "%s:%s %s: %s" % (_norm_path(result.get("path")), start.get("line", "?"), result.get("check_id", "?"), message)


def evaluate(report, exceptions, today):
    """Return (exit_code, lines). `report` and `exceptions` are the parsed JSON documents."""
    lines = []
    problems = []
    results = report.get("results") if isinstance(report, dict) else None
    if not isinstance(results, list):
        return EXIT_INPUT, ["BLOCKED: semgrep report has no 'results' list"]

    valid, entry_problems = validate_exceptions(exceptions, today)
    blocking, excepted, warnings, infos = [], [], [], []
    for result in results:
        severity = str((result.get("extra") or {}).get("severity", "")).upper()
        if severity == "ERROR":
            entry = _covering(result, valid)
            if entry:
                excepted.append((result, entry))
            else:
                blocking.append(result)
        elif severity == "WARNING":
            warnings.append(result)
        elif severity == "INFO":
            infos.append(result)
        else:
            # Unknown severity: fail closed.
            blocking.append(result)

    scan_errors = report.get("errors") or []

    lines.append("Semgrep gate summary (synthetic demo repository; ChronosML rules only)")
    for title, items in (("BLOCKING (ERROR)", blocking), ("WARNING (listed only)", warnings), ("INFO (listed only)", infos)):
        if items:
            lines.append("")
            lines.append("%s:" % title)
            lines.extend("  - " + _describe(r) for r in items)
    if excepted:
        lines.append("")
        lines.append("ERROR covered by a valid exception:")
        for result, entry in excepted:
            lines.append("  - %s [owner %s, expires %s]" % (_describe(result), entry["owner"], entry["expires"]))
    if entry_problems:
        lines.append("")
        lines.append("INVALID OR EXPIRED EXCEPTIONS (block):")
        lines.extend("  - " + p for p in entry_problems)
        problems.extend(entry_problems)
    if scan_errors:
        lines.append("")
        lines.append("SEMGREP ERRORS (block):")
        for err in scan_errors:
            lines.append("  - %s" % " ".join(str((err or {}).get("message", err) if isinstance(err, dict) else err).split()))
        problems.extend(["semgrep error"] * len(scan_errors))

    lines.append("")
    lines.append(
        "counts: blocking findings: %d, excepted: %d, warnings: %d, info: %d, invalid exceptions: %d, scan errors: %d"
        % (len(blocking), len(excepted), len(warnings), len(infos), len(entry_problems), len(scan_errors))
    )
    if blocking or problems:
        lines.append("RESULT: BLOCKED (see security/semgrep/TRIAGE.md)")
        return EXIT_BLOCK, lines
    lines.append("RESULT: PASS (0 blocking findings)")
    return EXIT_OK, lines


def _load(path, what):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("BLOCKED: cannot read %s %s: %s" % (what, path, exc))
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description="Semgrep gate policy")
    parser.add_argument("--report", required=True, help="JSON written by 'semgrep scan --json'")
    parser.add_argument("--exceptions", default="security/exceptions.json")
    parser.add_argument("--today", help="override today's date (YYYY-MM-DD), for tests")
    args = parser.parse_args(argv)

    try:
        today = datetime.date.fromisoformat(args.today) if args.today else datetime.datetime.now(datetime.timezone.utc).date()
    except ValueError:
        print("BLOCKED: --today must be YYYY-MM-DD")
        return EXIT_INPUT
    report = _load(args.report, "semgrep report")
    exceptions = _load(args.exceptions, "exceptions file")
    if report is None or exceptions is None:
        return EXIT_INPUT
    code, lines = evaluate(report, exceptions, today)
    print("\n".join(lines))
    return code


if __name__ == "__main__":
    sys.exit(main())
