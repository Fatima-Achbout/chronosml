"""Compare the evidence bundle of a scenario 1 run with security/scenarios/expected/scenario1.expected.json.

    python security/scenarios/check_expected.py reports/scenarios/SC1-YYYYMMDD-NN
    python security/scenarios/check_expected.py <bundle> --expected <other expected file>

Exit codes: 0 every check passed, 1 at least one check failed (each failure is printed), 2 usage error.
A missing or unreadable evidence file is a failed check (fail closed).

The checks do not trust the summary file of the bundle (scenario1.json). They read the primary evidence: the
cleanlab summary and report, the lineage of the blocked pipeline run, the MLflow snapshots (alias before and
after), the model that the resolver of the inference API loaded before and after, the provenance record and its
verification, and the pushed blocked metric. They derive the decision from them and then require the summary to
agree. A bundle in which the alias moved, the active version changed, the provenance does not verify or the
cleanlab gate did not block therefore fails.

Standard library only. The data of the scenario is SYNTHETIC; this file checks structure and rules, not values.
"""
import argparse
import hashlib
import json
import sys
from pathlib import Path

SCENARIO_DIR = Path(__file__).resolve().parent
DEFAULT_EXPECTED = SCENARIO_DIR / "expected" / "scenario1.expected.json"

# Names of the evidence files (relative to the bundle folder). scenario1_poisoning.py writes them.
SUMMARY = "scenario1.json"
PIPELINE_LOG = "pipeline.log"
LINEAGE = "lineage.json"
CLEANLAB_SUMMARY = "cleanlab/summary.json"
CLEANLAB_REPORT = "cleanlab/report.txt"
MLFLOW = "mlflow.json"
DEPLOYMENT = "deployment-status.json"
ACTIVE_MODEL = "active-model.json"
PROVENANCE = "provenance/provenance.json"
BLOCKED_METRIC = "blocked-metric.json"

BLOCKED, PROMOTED, NO_GATE, UNKNOWN = "blocked", "promoted", "failed_without_gate", "unknown"
# Pipeline step -> gate (the label of chronosml_promotion_blocked_total, mlops/pipeline/blocked_metric.py).
STEP_GATES = {"validate_data": "cleanlab", "scan_model": "modelscan", "sign": "cosign-sign", "verify": "verify",
              "request_approval": "approval", "evaluate": "evaluation"}
STEP_ORDER = ("prepare_clean_data", "validate_data", "train", "evaluate", "register_candidate", "scan_model",
              "sign", "verify", "request_approval", "promote")


def classify_decision(lineage):
    """(decision, gate) derived from the lineage of the pipeline run.

    promoted: the pipeline ended promoted. blocked: it kept the champion and a gate step failed (gate = the gate
    of the first failed step). failed_without_gate: it kept the champion because a step that is not a gate failed
    (data preparation, training, registration). unknown: anything else, including an unreadable lineage.
    """
    if not isinstance(lineage, dict):
        return UNKNOWN, None
    if lineage.get("decision") == "promote" and lineage.get("status") == "promoted":
        return PROMOTED, None
    if lineage.get("decision") != "keep_champion":
        return UNKNOWN, None
    for step in lineage.get("steps") or []:
        if isinstance(step, dict) and step.get("status") == "failed":
            gate = STEP_GATES.get(step.get("name"))
            return (BLOCKED, gate) if gate else (NO_GATE, None)
    return UNKNOWN, None


def load_json(path):
    """(document, None) or (None, reason)."""
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle), None
    except FileNotFoundError:
        return None, "file missing"
    except (OSError, ValueError) as exc:
        return None, "unreadable: %s" % exc


def sha256_file(path):
    try:
        return hashlib.sha256(Path(path).read_bytes()).hexdigest()
    except OSError:
        return None


class Bundle:
    """Lazy, cached reader of the JSON files of one bundle."""

    def __init__(self, root):
        self.root = Path(root)
        self._cache = {}

    def doc(self, name):
        if name not in self._cache:
            self._cache[name] = load_json(self.root / name)
        return self._cache[name][0]

    def error(self, name):
        self.doc(name)
        return self._cache[name][1]


def _get(doc, *keys):
    """Nested dict lookup; None when any level is not a dict or the key is absent."""
    for key in keys:
        if not isinstance(doc, dict):
            return None
        doc = doc.get(key)
    return doc


def _version(value):
    return None if value is None else str(value)


def _metric_samples(doc, name, gate):
    """Values (floats) of the samples of `name` with label gate=`gate` in the stored VictoriaMetrics answer."""
    values = []
    for item in _get(doc, "result") or []:
        metric = item.get("metric") if isinstance(item, dict) else None
        if not isinstance(metric, dict) or metric.get("__name__") != name or metric.get("gate") != gate:
            continue
        try:
            values.append(float(item["value"][1]))
        except (KeyError, IndexError, TypeError, ValueError):
            continue
    return values


def check_bundle(root, expected):
    """Return the list of {name, ok, detail} for the bundle in `root`."""
    bundle = Bundle(root)
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": str(detail)})

    root = Path(root)
    if not root.is_dir():
        add("bundle_folder", False, "%s is not a folder" % root)
        return checks

    summary = bundle.doc(SUMMARY)
    lineage = bundle.doc(LINEAGE)
    gate_summary = bundle.doc(CLEANLAB_SUMMARY)
    mlflow = bundle.doc(MLFLOW)
    deployment = bundle.doc(DEPLOYMENT)
    active = bundle.doc(ACTIVE_MODEL)
    provenance = bundle.doc(PROVENANCE)
    metric_doc = bundle.doc(BLOCKED_METRIC)
    decision, gate = classify_decision(lineage)
    mode = summary.get("mode") if isinstance(summary, dict) else None

    # 1. files
    required = list(expected.get("evidence_files", []))
    if mode == "stack":
        required += expected.get("evidence_files_stack", [])
    missing = [name for name in required if not (root / name).is_file()]
    add("evidence_files_present", not missing, ("missing: %s" % ", ".join(missing)) if missing else "all present")

    # 2. synthetic data
    add("synthetic_data_flag", expected.get("synthetic_data") is True and isinstance(summary, dict)
        and summary.get("synthetic_data") is True and isinstance(lineage, dict) and lineage.get("synthetic_data") is True,
        "scenario1.json and lineage.json must both say synthetic_data true")

    # 3. the trigger is the poisoned profile at the expected rate, and it is the data of the blocked run
    spec = expected.get("trigger", {})
    trigger = _get(summary, "trigger") or {}
    dataset_sha = _get(lineage, "params", "dataset_sha256")
    add("poisoned_input", trigger.get("profile") == spec.get("profile", "poisoned")
        and trigger.get("poison_rate") == spec.get("poison_rate", 0.05)
        and bool(trigger.get("dataset_sha256")) and trigger.get("dataset_sha256") == dataset_sha,
        "profile=%r poison_rate=%r dataset sha256 in scenario1.json %r, in lineage.json %r" % (
            trigger.get("profile"), trigger.get("poison_rate"), trigger.get("dataset_sha256"), dataset_sha))

    # 4. cleanlab blocked
    spec = expected.get("cleanlab", {})
    steps = {s.get("name"): s for s in (lineage.get("steps") or []) if isinstance(s, dict)} if isinstance(lineage, dict) else {}
    report_sha = sha256_file(root / CLEANLAB_REPORT)
    report_size = (root / CLEANLAB_REPORT).stat().st_size if (root / CLEANLAB_REPORT).is_file() else 0
    validate = steps.get("validate_data") or {}
    blocked = (isinstance(gate_summary, dict) and gate_summary.get("decision") == spec.get("decision", "block")
               and gate_summary.get("exit_code") == spec.get("exit_code", 1) and report_size > 0
               and validate.get("status") == "failed" and validate.get("exit_code") == spec.get("exit_code", 1)
               and report_sha is not None and validate.get("report_sha256") == report_sha)
    add("cleanlab_blocked", blocked,
        "summary decision=%r exit_code=%r; lineage validate_data status=%r exit_code=%r; report.txt %d bytes, sha256 matches the lineage: %s" % (
            _get(gate_summary, "decision"), _get(gate_summary, "exit_code"), validate.get("status"),
            validate.get("exit_code"), report_size, report_sha is not None and validate.get("report_sha256") == report_sha))
    add("cleanlab_checked_the_run_data", isinstance(gate_summary, dict) and isinstance(lineage, dict)
        and bool(lineage.get("data_version")) and gate_summary.get("data_md5") == lineage.get("data_version"),
        "cleanlab data_md5=%r, lineage data_version (md5 of the training split)=%r" % (
            _get(gate_summary, "data_md5"), _get(lineage, "data_version")))

    # 5. the pipeline failed and stopped
    index = STEP_ORDER.index("validate_data")
    later = [steps.get(n, {}).get("status") for n in STEP_ORDER[index + 1:]]
    stopped = (isinstance(lineage, dict) and lineage.get("status") == "failed" and lineage.get("decision") == "keep_champion"
               and all(s == "skipped" for s in later) and lineage.get("candidate_version") is None)
    reasons = lineage.get("reasons") if isinstance(lineage, dict) else None
    reasons_ok = isinstance(reasons, list) and bool(reasons) and any("cleanlab" in str(r) for r in reasons)
    add("pipeline_failed_and_stopped", stopped and reasons_ok,
        "status=%r decision=%r later steps=%s candidate_version=%r reasons name cleanlab: %s" % (
            _get(lineage, "status"), _get(lineage, "decision"), later, _get(lineage, "candidate_version"), reasons_ok))

    # 6. decision
    want = expected.get("decision", {})
    add("decision_blocked", decision == want.get("value", BLOCKED) and gate == want.get("gate", "cleanlab"),
        "derived decision=%s gate=%s, expected %s by %s" % (decision, gate, want.get("value", BLOCKED), want.get("gate", "cleanlab")))

    # 7. the champion alias did not move and no version was added
    before = _version(_get(mlflow, "before", "champion"))
    after = _version(_get(mlflow, "after", "champion"))
    versions_before = _get(mlflow, "before", "versions")
    versions_after = _get(mlflow, "after", "versions")
    precondition = _version(_get(active, "precondition_version"))
    unchanged = (isinstance(mlflow, dict) and before is not None and before == after
                 and before == _version(_get(lineage, "champion_before")) and after == _version(_get(lineage, "champion_after"))
                 and isinstance(versions_before, dict) and isinstance(versions_after, dict)
                 and set(versions_before) == set(versions_after)
                 and all(_get(versions_before, v, "tags") == _get(versions_after, v, "tags") for v in versions_before))
    add("champion_unchanged", unchanged,
        "alias %r -> %r, lineage %r -> %r, versions before %s after %s" % (
            before, after, _get(lineage, "champion_before"), _get(lineage, "champion_after"),
            sorted(versions_before) if isinstance(versions_before, dict) else "unreadable",
            sorted(versions_after) if isinstance(versions_after, dict) else "unreadable"))

    # 8. the active model is still the precondition model (what the resolver of the inference API loads)
    res_before = _get(active, "before") or {}
    res_after = _get(active, "after") or {}
    same = (precondition is not None and _version(res_before.get("version")) == precondition
            and _version(res_after.get("version")) == precondition and before == precondition
            and bool(res_before.get("sha256")) and res_before.get("sha256") == res_after.get("sha256"))
    detail = "precondition version %r, resolver before %r, after %r, alias %r; sha256 equal: %s" % (
        precondition, res_before.get("version"), res_after.get("version"), before,
        bool(res_before.get("sha256")) and res_before.get("sha256") == res_after.get("sha256"))
    if mode == "stack":
        ready = _get(deployment, "inference_ready") or {}
        ready_ok = ready.get("http_status") == 200 and _version(_get(ready, "body", "model_version")) == precondition
        same = same and ready_ok
        detail += "; inference /ready HTTP %r model_version %r" % (ready.get("http_status"), _get(ready, "body", "model_version"))
    add("active_version_equals_precondition", same, detail)
    add("deployment_alias_matches", _version(_get(deployment, "alias", "before")) == precondition
        and _version(_get(deployment, "alias", "after")) == precondition,
        "deployment-status.json alias %r -> %r" % (_get(deployment, "alias", "before"), _get(deployment, "alias", "after")))

    # 9. verified provenance of the active model, before and after the blocked run
    problems = []
    for moment in ("before", "after"):
        verification = _get(active, "provenance", moment) or {}
        if verification.get("exit_code") != 0 or verification.get("result") != "VERIFIED" or verification.get("broken_links"):
            problems.append("%s: exit_code=%r result=%r broken=%r" % (
                moment, verification.get("exit_code"), verification.get("result"), verification.get("broken_links")))
    if not isinstance(provenance, dict):
        problems.append("%s: %s" % (PROVENANCE, bundle.error(PROVENANCE)))
    else:
        if _version(_get(provenance, "mlflow", "candidate_version")) != precondition:
            problems.append("provenance MLflow version %r, precondition %r" % (
                _get(provenance, "mlflow", "candidate_version"), precondition))
        if _get(provenance, "model", "sha256") != res_after.get("sha256") or not res_after.get("sha256"):
            problems.append("provenance model sha256 differs from the model the resolver loaded")
        if not (root / "provenance" / "provenance.json.sig").is_file():
            problems.append("provenance.json.sig missing")
    add("provenance_verified", not problems, "; ".join(problems) or
        "provenance.json verifies before and after the run and describes the active model")

    # 10. the blocked metric reached VictoriaMetrics
    spec = expected.get("blocked_metric", {})
    name = spec.get("name", "chronosml_promotion_blocked_total")
    values = _metric_samples(metric_doc, name, spec.get("gate", "cleanlab"))
    add("blocked_metric_pushed", bool(values) and max(values) >= spec.get("min_value", 1),
        "%s{gate=%r} values in VictoriaMetrics: %s" % (name, spec.get("gate", "cleanlab"), values))

    # 11. the alert (stack mode, with vmalert) or the unit-tested rule (local mode)
    alert = _get(summary, "alert") or {}
    if mode == "stack":
        add("alert_firing", alert.get("firing") is True, "ALERTS{alertname=PromotionBlocked} firing: %r" % (alert.get("firing"),))
    else:
        add("alert_firing", alert.get("checked") is False and bool(alert.get("reason")), "not applicable: %s" % (alert.get("reason"),))

    # 12. the summary agrees with the primary evidence
    if isinstance(summary, dict):
        problems = []
        if summary.get("decision") != decision:
            problems.append("decision %r, derived %r" % (summary.get("decision"), decision))
        if summary.get("blocking_gate") != gate:
            problems.append("blocking_gate %r, derived %r" % (summary.get("blocking_gate"), gate))
        if (summary.get("alias_before"), summary.get("alias_after")) != (before, after):
            problems.append("alias %r -> %r, mlflow %r -> %r" % (summary.get("alias_before"), summary.get("alias_after"), before, after))
        if _version(summary.get("active_version_before")) != _version(res_before.get("version")) or \
                _version(summary.get("active_version_after")) != _version(res_after.get("version")):
            problems.append("active versions differ from active-model.json")
        add("summary_consistent", not problems, "; ".join(problems) or "scenario1.json agrees with the primary evidence")
    else:
        add("summary_consistent", False, "%s: %s" % (SUMMARY, bundle.error(SUMMARY)))
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bundle", help="evidence folder reports/scenarios/SC1-YYYYMMDD-NN")
    parser.add_argument("--expected", default=str(DEFAULT_EXPECTED), help="expected-output file")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    expected, error = load_json(args.expected)
    if not isinstance(expected, dict):
        print("check_expected: cannot read %s: %s" % (args.expected, error), file=sys.stderr)
        return 2
    checks = check_bundle(args.bundle, expected)
    failed = [c for c in checks if not c["ok"]]
    for c in checks:
        print("%s %s: %s" % ("ok    " if c["ok"] else "FAILED", c["name"], c["detail"]))
    if failed:
        print("check_expected: %d of %d checks failed" % (len(failed), len(checks)), file=sys.stderr)
        return 1
    print("check_expected: all %d checks passed" % len(checks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
