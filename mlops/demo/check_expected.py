"""Compare the evidence bundle of a scenario 2 run with mlops/demo/expected/scenario2.expected.json.

    python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN
    python mlops/demo/check_expected.py <bundle> --expected <other expected file>

Exit codes: 0 every check passed, 1 at least one check failed (each failure is printed), 2 usage error.
A missing or unreadable evidence file is a failed check (fail closed).

The checks do not trust the summary file of the bundle (scenario2.json). They read the primary evidence:
the drift summary, the lineage of the retraining run, the MLflow snapshots (alias before and after), the
promotion evaluation and the approval record. They derive the decision from them and then require the
summary to agree. A bundle in which the alias moved without a promotion decision, or in which a candidate
was promoted without passed criteria and approval, therefore fails.

Standard library only. The data of the scenario is SYNTHETIC; this file checks structure and rules, not values.
"""
import argparse
import json
import sys
from pathlib import Path

DEMO_DIR = Path(__file__).resolve().parent
DEFAULT_EXPECTED = DEMO_DIR / "expected" / "scenario2.expected.json"

# Names of the evidence files (relative to the bundle folder). scenario2.py writes them.
SUMMARY = "scenario2.json"
DRIFT_SUMMARY = "drift/summary.json"
DRIFT_FLOW = "drift/flow_run.json"
PREFECT = "prefect.json"
MLFLOW = "mlflow.json"
LINEAGE = "lineage.json"
EVALUATION = "evaluation.json"
APPROVAL = "approval.json"
MODEL_EVAL = "model-evaluation/report.json"
ROLLOUT = "rollout-command.txt"
COMPOSE_ROLLOUT = "docker compose up -d --force-recreate inference-api"

PROMOTED, REJECTED, BLOCKED, NO_RETRAIN, UNKNOWN = (
    "promoted", "rejected_by_criteria", "blocked_by_gate", "no_retraining", "unknown")


def classify_decision(lineage, evaluation):
    """The scenario decision derived from the lineage of the retraining run and its evaluation report.

    promoted: the pipeline decided promote and ended promoted.
    rejected_by_criteria: it kept the champion and the evaluate step failed on the criteria report
        (the evaluation report says passed false).
    blocked_by_gate: it kept the champion for any other reason (a data, model, signature or approval
        gate, a registry error).
    no_retraining: there is no lineage (the drift check did not trigger a retraining).
    """
    if not isinstance(lineage, dict):
        return NO_RETRAIN
    if lineage.get("decision") == "promote" and lineage.get("status") == "promoted":
        return PROMOTED
    if lineage.get("decision") == "keep_champion":
        steps = {s.get("name"): s for s in lineage.get("steps") or [] if isinstance(s, dict)}
        evaluate = steps.get("evaluate") or {}
        if (evaluate.get("status") == "failed" and isinstance(evaluation, dict)
                and evaluation.get("passed") is False):
            return REJECTED
        return BLOCKED
    return UNKNOWN


def load_json(path):
    """(document, None) or (None, reason)."""
    try:
        with open(path, encoding="utf-8") as handle:
            return json.load(handle), None
    except FileNotFoundError:
        return None, "file missing"
    except (OSError, ValueError) as exc:
        return None, "unreadable: %s" % exc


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

    drift = bundle.doc(DRIFT_SUMMARY)
    lineage = bundle.doc(LINEAGE)
    evaluation = bundle.doc(EVALUATION)
    approval = bundle.doc(APPROVAL)
    mlflow = bundle.doc(MLFLOW)
    summary = bundle.doc(SUMMARY)
    prefect = bundle.doc(PREFECT)
    decision = classify_decision(lineage, evaluation)

    required = list(expected.get("evidence_files", []))
    if decision == PROMOTED:
        required += expected.get("evidence_files_when_promoted", [])
    missing = [name for name in required if not (root / name).is_file()]
    add("evidence_files_present", not missing, ("missing: %s" % ", ".join(missing)) if missing else "all present")
    # synthetic data flag
    add("synthetic_data_flag", expected.get("synthetic_data") is True and isinstance(summary, dict)
        and summary.get("synthetic_data") is True and isinstance(lineage, dict) and lineage.get("synthetic_data") is True,
        "scenario2.json and lineage.json must both say synthetic_data true")

    # drift detected, no data-quality alert
    spec = expected.get("drift", {})
    if isinstance(drift, dict):
        add("drift_detected", drift.get("drift_detected") is spec.get("drift_detected", True),
            "drift_detected=%r" % (drift.get("drift_detected"),))
        alerts = drift.get("data_quality_alerts")
        add("no_data_quality_alert", isinstance(alerts, list) and len(alerts) == spec.get("data_quality_alerts", 0),
            "data_quality_alerts=%r" % (alerts if not isinstance(alerts, list) else len(alerts),))
    else:
        add("drift_detected", False, "%s: %s" % (DRIFT_SUMMARY, bundle.error(DRIFT_SUMMARY)))
        add("no_data_quality_alert", False, "%s: %s" % (DRIFT_SUMMARY, bundle.error(DRIFT_SUMMARY)))

    # candidate: trained and evaluated; registered unless the criteria rejected it before registration
    candidate = lineage.get("candidate_version") if isinstance(lineage, dict) else None
    after_versions = ((mlflow or {}).get("after") or {}).get("versions") if isinstance(mlflow, dict) else None
    steps = {s.get("name"): s for s in (lineage.get("steps") or []) if isinstance(s, dict)} if isinstance(lineage, dict) else {}
    spec_c = expected.get("candidate", {})
    trained = (steps.get("train", {}).get("status") == "passed" and bool(steps.get("evaluate", {}).get("report_sha256"))
               and isinstance(evaluation, dict) and isinstance(evaluation.get("candidate_metrics"), dict))
    add("candidate_trained_and_evaluated", trained or not spec_c.get("trained_and_evaluated", True),
        "train step %r, evaluate step report sha256 %s" % (
            steps.get("train", {}).get("status"), "present" if steps.get("evaluate", {}).get("report_sha256") else "missing"))
    registered = candidate is not None and isinstance(after_versions, dict) and str(candidate) in after_versions
    needs_registration = decision != REJECTED or not spec_c.get("registered_unless_rejected_by_criteria", True)
    add("candidate_registered", registered or not needs_registration,
        "decision=%s, candidate_version=%r, registered versions after the run: %s" % (
            decision, candidate, sorted(after_versions) if isinstance(after_versions, dict) else "unreadable"))

    # decision in the allowed set, with reasons
    allowed = expected.get("decision", {}).get("allowed", [PROMOTED, REJECTED])
    add("decision_allowed", decision in allowed, "decision=%s, allowed=%s" % (decision, ", ".join(allowed)))
    reasons = lineage.get("reasons") if isinstance(lineage, dict) else None
    reasons_ok = isinstance(reasons, list) and bool(reasons) and all(isinstance(r, str) and r for r in reasons)
    add("decision_has_reasons", reasons_ok or not expected.get("decision", {}).get("reasons_required", True),
        "reasons=%r" % (reasons,))

    # the champion alias: only a promotion moves it
    before = ((mlflow or {}).get("before") or {}).get("champion") if isinstance(mlflow, dict) else None
    after = ((mlflow or {}).get("after") or {}).get("champion") if isinstance(mlflow, dict) else None
    readable = isinstance(mlflow, dict) and isinstance(lineage, dict)
    add("alias_matches_lineage", readable and before == lineage.get("champion_before")
        and after == lineage.get("champion_after"),
        "mlflow before/after=%r/%r, lineage before/after=%r/%r" % (
            before, after, (lineage or {}).get("champion_before"), (lineage or {}).get("champion_after")))
    if expected.get("champion", {}).get("changes_only_when_promoted", True):
        changed = before != after
        ok = readable and changed == (decision == PROMOTED) and (decision != PROMOTED or after == str(candidate))
        add("champion_changes_only_when_promoted", ok,
            "alias %r -> %r, decision=%s, candidate=%r" % (before, after, decision, candidate))
    if expected.get("champion", {}).get("promotion_requires_passed_criteria_and_approval", True):
        if decision == PROMOTED:
            ok = (isinstance(evaluation, dict) and evaluation.get("passed") is True
                  and isinstance(approval, dict) and approval.get("approved") is True)
            detail = "evaluation passed=%r, approval approved=%r" % (
                (evaluation or {}).get("passed"), (approval or {}).get("approved"))
        else:
            ok, detail = True, "not promoted, nothing to require"
        add("promotion_requires_criteria_and_approval", ok, detail)

    # candidate and champion scored on the same test set
    comp = expected.get("comparison", {})
    metrics = comp.get("metrics", ["pr_auc", "recall", "precision"])
    cand_m = (evaluation or {}).get("candidate_metrics") if isinstance(evaluation, dict) else None
    champ_m = (evaluation or {}).get("champion_metrics") if isinstance(evaluation, dict) else None
    both = (isinstance(cand_m, dict) and isinstance(champ_m, dict)
            and all(isinstance(cand_m.get(m), (int, float)) and isinstance(champ_m.get(m), (int, float)) for m in metrics))
    add("metric_comparison", both, "candidate and champion metrics (%s) in %s" % (", ".join(metrics), EVALUATION))
    model_eval = bundle.doc(MODEL_EVAL)
    same_set = (isinstance(model_eval, dict) and isinstance(model_eval.get("champion"), dict)
                and isinstance(model_eval.get("candidate"), dict)
                and bool(((model_eval.get("test_set") or {}).get("sha256"))))
    add("model_evaluation_report", same_set or not comp.get("same_test_set", True),
        "champion and candidate scored on one test set (sha256 recorded) in %s" % MODEL_EVAL)

    # Prefect runs
    want = expected.get("prefect", {}).get("flow_runs_state_type", "COMPLETED")
    flow_runs = prefect.get("flow_runs") if isinstance(prefect, dict) else None
    ids = {str(r.get("id")): r for r in flow_runs or [] if isinstance(r, dict)}
    retrain_id = lineage.get("run_id") if isinstance(lineage, dict) else None
    drift_flow = bundle.doc(DRIFT_FLOW)
    drift_id = drift_flow.get("flow_run_id") if isinstance(drift_flow, dict) else None
    needed = [i for i in (drift_id, retrain_id) if i]
    prefect_ok = (len(needed) == 2 and all(i in ids and ids[i].get("state_type") == want for i in needed))
    add("prefect_runs", prefect_ok, "drift run %r and retraining run %r listed with state type %s" % (
        drift_id, retrain_id, want))

    # the rollout command
    text = ""
    try:
        text = (root / ROLLOUT).read_text(encoding="utf-8")
    except OSError:
        pass
    add("rollout_command", COMPOSE_ROLLOUT in text and "kubectl argo rollouts" in text,
        "%s names the Compose and the Kubernetes procedure" % ROLLOUT)

    # the summary agrees with the primary evidence
    if isinstance(summary, dict):
        problems = []
        if summary.get("decision") != decision:
            problems.append("decision %r, derived %r" % (summary.get("decision"), decision))
        if isinstance(drift, dict) and summary.get("drift_detected") != drift.get("drift_detected"):
            problems.append("drift_detected differs from %s" % DRIFT_SUMMARY)
        if summary.get("candidate_version") != candidate:
            problems.append("candidate_version %r, lineage %r" % (summary.get("candidate_version"), candidate))
        if summary.get("alias_before") != before or summary.get("alias_after") != after:
            problems.append("alias %r -> %r, mlflow %r -> %r" % (
                summary.get("alias_before"), summary.get("alias_after"), before, after))
        add("summary_consistent", not problems, "; ".join(problems) or "scenario2.json agrees with the primary evidence")
    else:
        add("summary_consistent", False, "%s: %s" % (SUMMARY, bundle.error(SUMMARY)))
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("bundle", help="evidence folder reports/scenarios/SC2-YYYYMMDD-NN")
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
