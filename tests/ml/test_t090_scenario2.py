"""T-090: scenario 2 demo script, drift detection, retraining, evaluation and gated promotion
(mlops/demo/scenario2.py, scenario2.ps1, check_expected.py, expected/scenario2.expected.json).

Host tests cover the pure logic, the dry run, the expected-output check on synthetic bundles and the documents.
The live test runs the real script in local mode (runner image, SQLite MLflow, ephemeral Prefect, pinned
VictoriaMetrics) with SYNTHETIC data and checks the evidence it wrote. Metrics and drift results are computed by
the code under test; the test only recomputes relations between them. Output goes to tmp_path; the test fails
when anything inside the repository changes.
"""
import copy
import csv
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import pytest

from tests._lib import images, pwsh
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

DEMO = REPO_ROOT / "mlops" / "demo"
SCRIPT = DEMO / "scenario2.py"
CHECKER = DEMO / "check_expected.py"
WRAPPER = DEMO / "scenario2.ps1"
EXPECTED = DEMO / "expected" / "scenario2.expected.json"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "scenario-2-progressive-model-rollout.md"
DEMO_RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "demo.md"
RUNNER = REPO_ROOT / "mlops" / "runner"
HEADINGS = ["Purpose", "Prerequisites", "Steps", "Verification", "Abort or rollback", "Evidence"]
COMPOSE_ROLLOUT = "docker compose up -d --force-recreate inference-api"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


chk = _load("t090_check_expected", CHECKER)
s2 = _load("t090_scenario2", SCRIPT)


def _expected():
    return json.loads(EXPECTED.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- synthetic bundles (host tests)

def _bundle(root, decision="promoted"):
    """Write a consistent evidence bundle; `decision` is promoted or rejected."""
    promoted = decision == "promoted"
    root = Path(root)
    steps = [{"name": "train", "status": "passed", "exit_code": 0, "report_sha256": None, "reason": None},
             {"name": "evaluate", "status": "passed" if promoted else "failed", "exit_code": 0,
              "report_sha256": "ab" * 32, "reason": None if promoted else "relative_recall: 0.8 < 0.9"}]
    lineage = {"run_id": "run-retrain", "decision": "promote" if promoted else "keep_champion",
               "status": "promoted" if promoted else "failed", "candidate_version": "2" if promoted else None,
               "champion_before": "1", "champion_after": "2" if promoted else "1", "steps": steps,
               "reasons": ["all steps passed"] if promoted else ["evaluate: relative_recall: 0.8 < 0.9"],
               "synthetic_data": True}
    evaluation = {"passed": promoted, "candidate_metrics": {"pr_auc": 0.9, "recall": 0.9, "precision": 0.8},
                  "champion_metrics": {"pr_auc": 0.88, "recall": 0.85, "precision": 0.8}, "checks": [],
                  "criteria": {"threshold": 0.5}}
    versions = {"1": {"tags": {}}}
    if promoted:
        versions["2"] = {"tags": {}}
    mlflow = {"before": {"champion": "1", "versions": {"1": {"tags": {}}}},
              "after": {"champion": "2" if promoted else "1", "versions": versions}}
    summary = {"synthetic_data": True, "decision": decision if promoted else "rejected_by_criteria",
               "drift_detected": True, "candidate_version": lineage["candidate_version"],
               "alias_before": "1", "alias_after": mlflow["after"]["champion"]}
    docs = {
        "scenario2.json": summary, "lineage.json": lineage, "evaluation.json": evaluation, "mlflow.json": mlflow,
        "drift/summary.json": {"drift_detected": True, "data_quality_alerts": []},
        "drift/flow_run.json": {"flow_run_id": "run-drift"},
        "drift/report.json": {},
        "prefect.json": {"flow_runs": [{"id": "run-drift", "state_type": "COMPLETED"},
                                       {"id": "run-retrain", "state_type": "COMPLETED"}]},
        "model-evaluation/report.json": {"champion": {"version": "1"}, "candidate": {"version": "dev"},
                                         "test_set": {"sha256": "cd" * 32}},
    }
    if promoted:
        docs["approval.json"] = {"approved": True}
    for name, doc in docs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")
    for name in ("scenario2.md", "drift/report.html", "metric-comparison.csv", "model-evaluation/report.md"):
        (root / name).write_text("x\n", encoding="utf-8")
    (root / "rollout-command.txt").write_text(
        s2.rollout_text(summary["decision"], "1", mlflow["after"]["champion"], lineage["candidate_version"]), encoding="utf-8")
    return root


def _failed(root):
    return {c["name"] for c in chk.check_bundle(root, _expected()) if not c["ok"]}


def _edit(root, name, mutate):
    path = Path(root) / name
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


# ---------------------------------------------------------------- expected file and checker

def test_expected_file_lists_qualitative_outcomes_only():
    exp = _expected()
    assert exp["schema"] == "chronosml-scenario2-expected/1" and exp["synthetic_data"] is True
    assert exp["drift"] == {"drift_detected": True, "data_quality_alerts": 0}
    assert exp["decision"]["allowed"] == ["promoted", "rejected_by_criteria"] and exp["decision"]["reasons_required"] is True
    assert exp["champion"]["changes_only_when_promoted"] is True
    assert exp["registered_model"] == "chronosml-fraud" and exp["alias"] == "champion"
    # no measured value is committed: no floating point number anywhere in the file
    assert not re.search(r"[0-9]\.[0-9]", EXPECTED.read_text(encoding="utf-8"))
    for name in exp["evidence_files"] + exp["evidence_files_when_promoted"]:
        assert not name.startswith("/") and ".." not in name


@pytest.mark.parametrize("decision", ["promoted", "rejected"])
def test_checker_accepts_a_consistent_bundle(tmp_path, decision):
    root = _bundle(tmp_path / "b", decision)
    checks = chk.check_bundle(root, _expected())
    assert checks and all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    assert chk.main([str(root)]) == 0


def test_classify_decision():
    lineage = {"decision": "promote", "status": "promoted"}
    assert chk.classify_decision(lineage, {}) == "promoted"
    keep = {"decision": "keep_champion", "steps": [{"name": "evaluate", "status": "failed"}]}
    assert chk.classify_decision(keep, {"passed": False}) == "rejected_by_criteria"
    assert chk.classify_decision(keep, {"passed": True}) == "blocked_by_gate"  # a registry error is not a criteria verdict
    assert chk.classify_decision(keep, None) == "blocked_by_gate"
    gate = {"decision": "keep_champion", "steps": [{"name": "evaluate", "status": "passed"},
                                                     {"name": "sign", "status": "failed"}]}
    assert chk.classify_decision(gate, {"passed": True}) == "blocked_by_gate"
    assert chk.classify_decision(None, None) == "no_retraining"
    assert chk.classify_decision({"decision": "?"}, None) == "unknown"


def test_alias_change_without_promotion_decision_fails(tmp_path):
    rejected = _bundle(tmp_path / "r", "rejected")
    _edit(rejected, "mlflow.json", lambda d: d["after"].__setitem__("champion", "9"))
    _edit(rejected, "lineage.json", lambda d: d.__setitem__("champion_after", "9"))
    assert "champion_changes_only_when_promoted" in _failed(rejected)
    assert chk.main([str(rejected)]) == 1
    promoted = _bundle(tmp_path / "p", "promoted")
    _edit(promoted, "lineage.json", lambda d: d.update(decision="keep_champion", status="failed"))
    failed = _failed(promoted)
    assert "champion_changes_only_when_promoted" in failed and "decision_allowed" in failed
    assert chk.main([str(promoted)]) == 1


def test_promotion_needs_passed_criteria_and_approval(tmp_path):
    root = _bundle(tmp_path / "a", "promoted")
    _edit(root, "approval.json", lambda d: d.update(approved=False))
    assert _failed(root) == {"promotion_requires_criteria_and_approval"}
    root = _bundle(tmp_path / "b", "promoted")
    _edit(root, "evaluation.json", lambda d: d.update(passed=False))
    assert "promotion_requires_criteria_and_approval" in _failed(root)
    root = _bundle(tmp_path / "c", "promoted")
    (root / "approval.json").unlink()
    assert {"evidence_files_present", "promotion_requires_criteria_and_approval"} <= _failed(root)


def test_checker_rejects_each_violation(tmp_path):
    cases = {
        "drift_detected": ("drift/summary.json", lambda d: d.update(drift_detected=False)),
        "no_data_quality_alert": ("drift/summary.json", lambda d: d.update(data_quality_alerts=[{"rule": "x"}])),
        "decision_has_reasons": ("lineage.json", lambda d: d.update(reasons=[])),
        "synthetic_data_flag": ("scenario2.json", lambda d: d.update(synthetic_data=False)),
        "prefect_runs": ("prefect.json", lambda d: d["flow_runs"][1].update(state_type="FAILED")),
        "metric_comparison": ("evaluation.json", lambda d: d.update(champion_metrics=None)),
        "summary_consistent": ("scenario2.json", lambda d: d.update(decision="promoted")),
        "candidate_trained_and_evaluated": ("lineage.json", lambda d: d["steps"][0].update(status="failed")),
        "model_evaluation_report": ("model-evaluation/report.json", lambda d: d.pop("candidate")),
        "alias_matches_lineage": ("lineage.json", lambda d: d.update(champion_before="7")),
    }
    for name, (file, mutate) in cases.items():
        root = _bundle(tmp_path / name, "rejected")
        _edit(root, file, mutate)
        assert name in _failed(root), name
    # a promoted candidate that is not a registered version
    root = _bundle(tmp_path / "unregistered", "promoted")
    _edit(root, "mlflow.json", lambda d: d["after"]["versions"].pop("2"))
    assert "candidate_registered" in _failed(root)
    # a blocked candidate is not an expected outcome of the demo
    root = _bundle(tmp_path / "blocked", "rejected")
    _edit(root, "evaluation.json", lambda d: d.update(passed=True))
    assert "decision_allowed" in _failed(root)


def test_missing_or_unreadable_evidence_fails_closed(tmp_path):
    root = _bundle(tmp_path / "m", "promoted")
    (root / "rollout-command.txt").write_text("nothing\n", encoding="utf-8")
    (root / "drift" / "summary.json").write_text("{not json", encoding="utf-8")
    failed = _failed(root)
    assert {"rollout_command", "drift_detected", "no_data_quality_alert"} <= failed
    empty = tmp_path / "empty"
    empty.mkdir()
    assert chk.main([str(empty)]) == 1
    assert chk.main([str(tmp_path / "does-not-exist")]) == 1
    assert chk.main([str(root), "--expected", str(tmp_path / "missing.json")]) == 2


def test_checker_cli_prints_failures_and_exits_non_zero(tmp_path):
    root = _bundle(tmp_path / "cli", "rejected")
    _edit(root, "drift/summary.json", lambda d: d.update(drift_detected=False))
    proc = subprocess.run([sys.executable, str(CHECKER), str(root)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1 and "FAILED drift_detected" in proc.stdout
    good = _bundle(tmp_path / "cli-ok", "promoted")
    proc = subprocess.run([sys.executable, str(CHECKER), str(good)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0 and "all" in proc.stdout


# ---------------------------------------------------------------- script logic

def test_scenario_id_counter(tmp_path):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert s2.next_scenario_id(tmp_path, now) == "SC2-20261219-01"
    (tmp_path / "SC2-20261219-04").mkdir()
    (tmp_path / "SC2-20261218-09").mkdir()
    (tmp_path / "SC3-20261219-09").mkdir()
    assert s2.next_scenario_id(tmp_path, now) == "SC2-20261219-05"
    assert s2.SCENARIO_ID_RE.match("SC2-20261219-05") and not s2.SCENARIO_ID_RE.match("SC3-20261219-05")


def test_metric_rows_and_csv():
    evaluation = {"candidate_metrics": {"pr_auc": 0.5, "recall": 0.75, "precision": 0.25},
                  "champion_metrics": {"pr_auc": 0.25, "recall": 1.0, "precision": 0.25}}
    rows = {r["metric"]: r for r in s2.metric_rows(evaluation)}
    assert rows["pr_auc"]["delta"] == 0.25 and rows["recall"]["delta"] == -0.25 and rows["precision"]["delta"] == 0.0
    parsed = list(csv.DictReader(s2.metric_csv(s2.metric_rows(evaluation)).splitlines()))
    assert [r["metric"] for r in parsed] == ["pr_auc", "recall", "precision"]
    assert [float(r["delta"]) for r in parsed] == [0.25, -0.25, 0.0]
    empty = s2.metric_rows(None)
    assert all(r["delta"] is None for r in empty) and "pr_auc,,," in s2.metric_csv(empty)


def test_rollout_text_names_both_procedures():
    promoted = s2.rollout_text("promoted", "1", "2", "2")
    assert COMPOSE_ROLLOUT in promoted and "kubectl argo rollouts get rollout inference-api -n chronosml-app" in promoted
    assert "moved from version 1 to version 2" in promoted
    kept = s2.rollout_text("rejected_by_criteria", "1", "1", None)
    assert "No rollout is needed" in kept and COMPOSE_ROLLOUT in kept
    assert chk.COMPOSE_ROLLOUT == COMPOSE_ROLLOUT


def test_pinned_victoriametrics_image_is_read_from_tools():
    assert s2.pinned_image("victoriametrics") == PINNED_IMAGES["victoriametrics"]
    with pytest.raises(s2.DemoError):
        s2.pinned_image("no-such-image")


class NoDocker:
    def run(self, *args, **kwargs):
        raise AssertionError("docker must not run in a dry run")


def test_dry_run_local_prints_the_commands_and_runs_nothing(capsys):
    assert s2.main(["--mode", "local", "--dry-run"], docker=NoDocker()) == 0
    out = capsys.readouterr().out
    for needle in ("docker build", "mlops/runner/Dockerfile", PINNED_IMAGES["victoriametrics"], "docker network create",
                   "VM_URL=", "cosign generate-key-pair", "data/generate_dataset.py", "--profile seasonal",
                   "mlops.flows.retrain_flow", "mlops.flows.drift_flow", "--cosign-mode key", "--approval-policy",
                   "models/evaluation/report.py", "check_expected.py", COMPOSE_ROLLOUT,
                   "kubectl argo rollouts get rollout inference-api -n chronosml-app", "docker rm -f -v"):
        assert needle in out, needle
    assert "COSIGN_PASSWORD" in out and not re.search(r"COSIGN_PASSWORD=\S", out)  # the value is never printed
    assert out.index("mlops.flows.retrain_flow") < out.index("mlops.flows.drift_flow") < out.index("report.py")
    assert ":latest" not in out


def test_dry_run_stack_uses_the_compose_services(capsys):
    assert s2.main(["--mode", "stack", "--dry-run", "--image", "r:1"], docker=NoDocker()) == 0
    out = capsys.readouterr().out
    for needle in ("docker compose --profile ui up -d --wait mlflow prefect victoriametrics", "docker network inspect chronosml",
                   "MLFLOW_TRACKING_URI=http://mlflow:5000", "PREFECT_API_URL=http://prefect:4200/api",
                   "VM_URL=http://victoriametrics:8428", "--network chronosml"):
        assert needle in out, needle
    assert "docker build" not in out and "network create" not in out and PINNED_IMAGES["victoriametrics"] not in out
    assert not re.search(r"docker network rm", out)  # the Compose network is never removed


def test_bad_arguments_and_output_under_docs_are_refused(capsys):
    assert s2.main(["--output-dir", str(REPO_ROOT / "docs" / "evidence" / "runs"), "--dry-run"]) == 2
    assert "docs/" in capsys.readouterr().err
    assert s2.main(["--id", "bad", "--dry-run"]) == 2
    assert s2.main(["--rows", "10", "--dry-run"]) == 2
    assert s2.main(["--fraud-rate", "2", "--dry-run"]) == 2


def test_script_follows_the_conventions():
    import ast

    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"""["']decision["']\s*:\s*["'](promoted|rejected)""", text)  # decisions are derived
    assert "SYNTHETIC" in text and ":latest" not in text and "PINNED_IMAGES" in text
    imported = set()
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add((node.module or "").split(".")[0])
    assert not imported & {"numpy", "pandas", "yaml", "httpx", "requests", "mlflow", "prefect", "pytest"}  # host: stdlib only
    assert "COSIGN_PASSWORD" in text and not re.search(r"COSIGN_PASSWORD\s*[=:]\s*[\"'][^\"']", text)
    assert "--cap-drop" in text and "no-new-privileges" in text


def test_scenario3_expected_file_is_untouched_by_name():
    assert (DEMO / "expected" / "scenario3.expected.json").is_file() and (DEMO / "scenario3_forecast.py").is_file()


# ---------------------------------------------------------------- PowerShell wrapper

def test_wrapper_parses_and_stays_ascii():
    assert pwsh.parse_ok(WRAPPER) == []
    WRAPPER.read_bytes().decode("ascii")  # Windows PowerShell 5.1 reads a BOM-less file as ANSI
    text = WRAPPER.read_text(encoding="ascii")
    for needle in ("-DryRun", "CHRONOSML_PYTHON", "mlops/demo/scenario2.py", "ValidateSet('local', 'stack')"):
        assert needle in text, needle


def test_wrapper_dry_run_prints_the_commands(tmp_path):
    shell = pwsh.resolve_shell()
    env = dict(os.environ, CHRONOSML_PYTHON=sys.executable)
    proc = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WRAPPER), "-Mode", "local",
                           "-DryRun", "-OutputDir", str(tmp_path / "out")], capture_output=True, text=True,
                          timeout=120, env=env, cwd=str(tmp_path))
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    for needle in ("mlops/demo/scenario2.py", "--dry-run", "docker build", "mlops.flows.drift_flow", COMPOSE_ROLLOUT):
        assert needle in out, needle
    assert not (tmp_path / "out").exists()
    bad = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WRAPPER), "-Mode", "other"],
                         capture_output=True, text=True, timeout=120, env=env)
    assert bad.returncode != 0


# ---------------------------------------------------------------- documents

def test_runbook_has_the_exact_commands_and_keeps_its_headings():
    text = RUNBOOK.read_text(encoding="utf-8")
    headings = re.findall(r"^#{2,3} (.+?)\s*$", text, re.M)
    assert [h for h in headings if h in HEADINGS] == HEADINGS
    for extra in ("Precondition", "Trigger", "Expected"):
        assert any(h.startswith(extra) for h in headings), extra
    for needle in (".\\mlops\\demo\\scenario2.ps1 -Mode local", ".\\mlops\\demo\\scenario2.ps1 -Mode stack", "-DryRun",
                   "python mlops/demo/scenario2.py --mode local", "python mlops/demo/check_expected.py",
                   "docker compose --profile ui up -d --wait mlflow prefect victoriametrics", COMPOSE_ROLLOUT,
                   "mlops/demo/expected/scenario2.expected.json", "reports/scenarios/SC2-YYYYMMDD-NN", "promoted",
                   "rejected_by_criteria", "kubectl argo rollouts get rollout inference-api -n chronosml-app",
                   "SYNTHETIC", "E2 deliverable", "| Verdict | NOT RUN |"):
        assert needle in text, needle
    assert not re.search(r"\|\s*Verdict\s*\|\s*PASS", text) and ":latest" not in text


def test_demo_runbook_lists_scenario_2_commands_and_keeps_its_headings():
    text = DEMO_RUNBOOK.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+?)\s*$", text, re.M)
    assert [h for h in headings if h in HEADINGS] == HEADINGS
    for needle in (".\\mlops\\demo\\scenario2.ps1 -Mode local -DryRun", ".\\mlops\\demo\\scenario2.ps1 -Mode stack",
                   "python mlops/demo/check_expected.py", COMPOSE_ROLLOUT, "(scenario-2-progressive-model-rollout.md)",
                   "TODO(measure)"):
        assert needle in text, needle
    assert "No dedicated E1 runbook: follow the steps in the evidence template, using [upgrade-rollback.md]" not in text


def test_folder_readmes_document_the_script():
    demo = (DEMO / "README.md").read_text(encoding="utf-8")
    for needle in ("scenario2.py", "scenario2.ps1", "check_expected.py", "scenario2.expected.json", "lineage.json",
                   "prefect.json", "mlflow.json", "metric-comparison.csv", "model-evaluation", "rollout-command.txt",
                   "--mode local", "--mode stack", "rejected_by_criteria", "SYNTHETIC", "TODO(measure)"):
        assert needle in demo, needle
    top = (REPO_ROOT / "mlops" / "README.md").read_text(encoding="utf-8")
    assert "mlops/demo/scenario2.py" in top and "check_expected.py" in top


def test_evidence_templates_are_untouched():
    folder = REPO_ROOT / "docs" / "evidence"
    template = (folder / "scenario-2-drift-retraining.md").read_text(encoding="utf-8")
    assert "Verdict" in template and "NOT RUN" in template and not re.search(r"Verdict[^\n]*PASS", template)


# ---------------------------------------------------------------- live

def _repo_state():
    """Files of the repository that git sees as untracked or ignored, plus tracked changes (caches excluded)."""
    res = run(["git", "-C", str(REPO_ROOT), "status", "--porcelain", "--ignored", "--untracked-files=all"], timeout=120)
    assert res.returncode == 0, res.stderr
    return sorted(line for line in res.stdout.splitlines() if "__pycache__" not in line and ".pytest_cache" not in line)


def _temp_work_folders():
    return {p.name for p in Path(tempfile.gettempdir()).glob("chronosml-sc2-*")}


@pytest.fixture(scope="module")
def runner_image():
    require_docker()
    return images.build_image(REPO_ROOT, "t090-runner", dockerfile=RUNNER / "Dockerfile")


@pytest.mark.live
def test_live_local_run_writes_evidence_and_the_checker_decides(runner_image, tmp_path, capsys):
    before_repo = _repo_state()
    before_tmp = _temp_work_folders()
    out_root = tmp_path / "scenarios"
    code = s2.main(["--mode", "local", "--image", runner_image, "--output-dir", str(out_root)])
    printed = capsys.readouterr()
    dirs = [p for p in out_root.iterdir()]
    assert len(dirs) == 1 and re.fullmatch(r"SC2-[0-9]{8}-01", dirs[0].name), dirs
    bundle = dirs[0]
    assert code == 0, printed.out + printed.err

    # the evidence files exist
    expected = _expected()
    summary = json.loads((bundle / "scenario2.json").read_text(encoding="utf-8"))
    decision = summary["decision"]
    assert decision in expected["decision"]["allowed"], decision
    required = expected["evidence_files"] + (expected["evidence_files_when_promoted"] if decision == "promoted" else [])
    missing = [n for n in required if not (bundle / n).is_file()]
    assert not missing, missing
    assert (bundle / "bootstrap" / "lineage.json").is_file()
    assert summary["id"] == bundle.name and summary["mode"] == "local" and summary["synthetic_data"] is True
    assert summary["victoriametrics_image"] == PINNED_IMAGES["victoriametrics"]
    assert summary["check_passed"] is True and all(c["ok"] for c in summary["checks"])

    # check_expected.py: exit 0 on this evidence
    ok = subprocess.run([sys.executable, str(CHECKER), str(bundle)], capture_output=True, text=True, timeout=120)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # exit 1 on a copy in which the alias changed without a promotion decision
    tampered = tmp_path / "tampered"
    shutil.copytree(bundle, tampered)
    if decision == "promoted":
        _edit(tampered, "lineage.json", lambda d: d.update(decision="keep_champion", status="failed"))
    else:
        _edit(tampered, "mlflow.json", lambda d: d["after"].__setitem__("champion", "99"))
        _edit(tampered, "lineage.json", lambda d: d.__setitem__("champion_after", "99"))
    bad = subprocess.run([sys.executable, str(CHECKER), str(tampered)], capture_output=True, text=True, timeout=120)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "FAILED champion_changes_only_when_promoted" in bad.stdout

    # drift: detected on the seasonal window, no data-quality alert
    drift = json.loads((bundle / "drift" / "summary.json").read_text(encoding="utf-8"))
    assert drift["drift_detected"] is True and drift["data_quality_alerts"] == []
    assert 0 < drift["share_drifted_columns"] <= 1 and drift["n_reference"] > 0 and drift["n_current"] > 0
    assert (bundle / "drift" / "report.html").stat().st_size > 1000

    # lineage, mlflow and Prefect agree with each other
    lineage = json.loads((bundle / "lineage.json").read_text(encoding="utf-8"))
    mlflow = json.loads((bundle / "mlflow.json").read_text(encoding="utf-8"))
    prefect = json.loads((bundle / "prefect.json").read_text(encoding="utf-8"))
    boot = json.loads((bundle / "bootstrap" / "lineage.json").read_text(encoding="utf-8"))
    assert boot["decision"] == "promote" and boot["champion_after"] == lineage["champion_before"] == mlflow["before"]["champion"]
    assert mlflow["after"]["champion"] == lineage["champion_after"] == summary["alias_after"]
    assert (mlflow["before"]["champion"] != mlflow["after"]["champion"]) == (decision == "promoted")
    flow_runs = {r["id"]: r for r in prefect["flow_runs"]}
    flow_record = json.loads((bundle / "drift" / "flow_run.json").read_text(encoding="utf-8"))
    assert {flow_record["flow_run_id"], lineage["run_id"], boot["run_id"]} <= set(flow_runs)
    assert all(r["state_type"] == "COMPLETED" for r in flow_runs.values())
    assert {r["name"] for r in flow_runs.values()} == {"chronosml-retrain", "chronosml-drift-check"}
    assert {t["flow_run_id"] for t in prefect["task_runs"]} >= {lineage["run_id"]}
    if decision == "promoted":
        assert lineage["candidate_version"] in mlflow["after"]["versions"]
        tags = mlflow["after"]["versions"][lineage["candidate_version"]]["tags"]
        assert tags.get("chronosml.stage") != "rejected" and tags.get("chronosml.gate.evaluation") == "passed"
    else:
        assert mlflow["after"]["champion"] == mlflow["before"]["champion"]

    # the metric comparison is the evaluation of the same test set and is consistent with the evaluation report
    evaluation = json.loads((bundle / "evaluation.json").read_text(encoding="utf-8"))
    with open(bundle / "metric-comparison.csv", encoding="utf-8", newline="") as handle:
        table = {r["metric"]: r for r in csv.DictReader(handle)}
    for metric in ("pr_auc", "recall", "precision"):
        assert float(table[metric]["candidate"]) == evaluation["candidate_metrics"][metric]
        assert float(table[metric]["champion"]) == evaluation["champion_metrics"][metric]
        assert float(table[metric]["delta"]) == pytest.approx(
            evaluation["candidate_metrics"][metric] - evaluation["champion_metrics"][metric], abs=1e-12)
    report = json.loads((bundle / "model-evaluation" / "report.json").read_text(encoding="utf-8"))
    assert report["dataset"] == "synthetic" and report["test_set"]["sha256"]
    for side, key in (("candidate", "candidate_metrics"), ("champion", "champion_metrics")):
        metrics = report[side]["metrics"]
        assert metrics["threshold"] == evaluation["criteria"]["threshold"]
        assert metrics["recall"] == pytest.approx(evaluation[key]["recall"], abs=1e-9)
        assert metrics["precision"] == pytest.approx(evaluation[key]["precision"], abs=1e-9)
        assert metrics["pr_auc"] == pytest.approx(evaluation[key]["pr_auc"], abs=1e-6)
    rollout = (bundle / "rollout-command.txt").read_text(encoding="utf-8")
    assert COMPOSE_ROLLOUT in rollout and "kubectl argo rollouts" in rollout

    # no secret in the bundle, nothing in the repository changed, the temporary folder and Docker resources are gone
    for path in bundle.rglob("*"):
        if path.is_file():
            assert b"PRIVATE KEY" not in path.read_bytes(), path
    assert _repo_state() == before_repo, "the run wrote inside the repository"
    assert _temp_work_folders() == before_tmp, "the temporary work folder was not removed"
    for kind in (["ps", "-a"], ["network", "ls"], ["volume", "ls"]):
        res = run(["docker"] + kind + ["--filter", "label=" + s2.LABEL, "-q"], timeout=60)
        assert res.returncode == 0 and res.stdout.strip() == "", (kind, res.stdout)
