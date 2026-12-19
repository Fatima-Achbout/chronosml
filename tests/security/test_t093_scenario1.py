"""T-093: scenario 1 demo, poisoned data is detected, promotion is blocked, the trusted model stays active, an alert
is emitted (security/scenarios/scenario1_poisoning.py, scenario1.ps1, check_expected.py,
expected/scenario1.expected.json; mlops/pipeline/blocked_metric.py; alert rule PromotionBlocked).

Host tests cover the pure logic, the pipeline hook that pushes chronosml_promotion_blocked_total{gate}, the
dry run, the expected-output check on synthetic bundles and the documents. Live tests run promtool, push the counter
into a pinned VictoriaMetrics container, and run the real script in local mode (runner image, SQLite MLflow served
by 'mlflow server', ephemeral Prefect, pinned VictoriaMetrics) with SYNTHETIC data. Gate results, hashes and metrics
are computed by the code under test; the test only recomputes relations between them. Output goes to tmp_path; the
test fails when anything inside the repository changes.
"""
import copy
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml

from mlops.pipeline import blocked_metric as bm
from mlops.pipeline import pipeline as pl
from mlops.pipeline import registry as reg
from mlops.pipeline import steps as st
from tests._lib import images, pwsh, tools
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

SCEN = REPO_ROOT / "security" / "scenarios"
SCRIPT = SCEN / "scenario1_poisoning.py"
CHECKER = SCEN / "check_expected.py"
WRAPPER = SCEN / "scenario1.ps1"
EXPECTED = SCEN / "expected" / "scenario1.expected.json"
RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "scenario-1-blocked-release.md"
DEMO_RUNBOOK = REPO_ROOT / "docs" / "runbooks" / "demo.md"
RUNNER = REPO_ROOT / "mlops" / "runner"
RULES_TEST = REPO_ROOT / "observability" / "alerts" / "tests" / "chronosml-rules.test.yml"
HEADINGS = ["Purpose", "Prerequisites", "Steps", "Verification", "Abort or rollback", "Evidence"]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


chk = _load("t093_check_expected", CHECKER)
s1 = _load("t093_scenario1", SCRIPT)


def _expected():
    return json.loads(EXPECTED.read_text(encoding="utf-8"))


# ---------------------------------------------------------------- synthetic bundles (host tests)

def _bundle(root, mode="local"):
    """Write a consistent evidence bundle of a blocked run (the files that scenario1_poisoning.py writes)."""
    root = Path(root)
    report = "cleanlab gate: BLOCKED (SYNTHETIC test fixture)\n"
    (root / "cleanlab").mkdir(parents=True, exist_ok=True)
    (root / "cleanlab" / "report.txt").write_bytes(report.encode("utf-8"))
    report_sha = hashlib.sha256(report.encode("utf-8")).hexdigest()
    steps = [{"name": "prepare_clean_data", "status": "passed", "exit_code": 0, "report_sha256": None, "reason": None},
             {"name": "validate_data", "status": "failed", "exit_code": 1, "report_sha256": report_sha,
              "reason": "cleanlab gate exited with 1"}]
    steps += [{"name": n, "status": "skipped", "exit_code": None, "report_sha256": None, "reason": "an earlier step failed"}
              for n in chk.STEP_ORDER[2:]]
    lineage = {"run_id": "run-blocked", "decision": "keep_champion", "status": "failed", "candidate_version": None,
               "champion_before": "1", "champion_after": "1", "steps": steps, "data_version": "md5-of-train-split",
               "params": {"dataset_sha256": "ab" * 32}, "reasons": ["validate_data: cleanlab gate exited with 1"],
               "synthetic_data": True}
    tags = {"chronosml.stage": "candidate"}
    versions = {"1": {"tags": tags}}
    sha = "cd" * 32
    verified = {"exit_code": 0, "result": "VERIFIED", "broken_links": [], "links_ok": 20}
    summary = {
        "synthetic_data": True, "mode": mode, "decision": "blocked", "blocking_gate": "cleanlab",
        "alias_before": "1", "alias_after": "1", "active_version_before": "1", "active_version_after": "1",
        "trigger": {"profile": "poisoned", "poison_rate": 0.05, "dataset_sha256": "ab" * 32},
        "alert": ({"checked": True, "firing": True} if mode == "stack"
                  else {"checked": False, "firing": None, "reason": "local mode has no vmalert"})}
    docs = {
        "scenario1.json": summary,
        "lineage.json": lineage,
        "bootstrap/lineage.json": dict(lineage, decision="promote", status="promoted", candidate_version="1"),
        "cleanlab/summary.json": {"decision": "block", "exit_code": 1, "data_md5": "md5-of-train-split"},
        "mlflow.json": {"before": {"champion": "1", "versions": versions}, "after": {"champion": "1", "versions": versions}},
        "deployment-status.json": {"alias": {"before": "1", "after": "1"},
                                   "inference_ready": ({"http_status": 200, "body": {"model_version": "1"}}
                                                       if mode == "stack" else None)},
        "active-model.json": {"precondition_version": "1", "before": {"version": "1", "sha256": sha},
                              "after": {"version": "1", "sha256": sha},
                              "provenance": {"before": verified, "after": verified}},
        "provenance/provenance.json": {"mlflow": {"candidate_version": "1"}, "model": {"sha256": sha}},
        "blocked-metric.json": {"result": [{"metric": {"__name__": "chronosml_promotion_blocked_total", "gate": "cleanlab"},
                                            "value": [1797674516, "1"]}]},
        "environment.json": {},
    }
    for name, doc in docs.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(doc), encoding="utf-8")
    for name in ("scenario1.md", "pipeline.log", "provenance/provenance.json.sig", "provenance/verify-before.txt",
                 "provenance/verify-after.txt"):
        (root / name).write_text("x\n", encoding="utf-8")
    return root


def _failed(root, expected=None):
    return {c["name"] for c in chk.check_bundle(root, expected or _expected()) if not c["ok"]}


def _edit(root, name, mutate):
    path = Path(root) / name
    doc = json.loads(path.read_text(encoding="utf-8"))
    mutate(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


# ---------------------------------------------------------------- expected file and checker

def test_expected_file_lists_qualitative_outcomes_only():
    exp = _expected()
    assert exp["schema"] == "chronosml-scenario1-expected/1" and exp["synthetic_data"] is True
    assert exp["registered_model"] == "chronosml-fraud" and exp["alias"] == "champion"
    assert exp["cleanlab"] == {"decision": "block", "exit_code": 1}
    assert exp["decision"]["value"] == "blocked" and exp["decision"]["gate"] == "cleanlab"
    assert exp["champion"]["unchanged"] is True and exp["active_model"]["version_equals_precondition"] is True
    assert exp["provenance"]["verified"] is True
    assert exp["blocked_metric"]["name"] == "chronosml_promotion_blocked_total"
    assert exp["trigger"] == {"profile": "poisoned", "poison_rate": 0.05}
    text = EXPECTED.read_text(encoding="utf-8")
    assert not re.search(r"[0-9a-f]{32}", text)  # no hash, no measured value is committed
    for name in exp["evidence_files"] + exp["evidence_files_stack"]:
        assert not name.startswith("/") and ".." not in name


@pytest.mark.parametrize("mode", ["local", "stack"])
def test_checker_accepts_a_consistent_bundle(tmp_path, mode):
    root = _bundle(tmp_path / "b", mode)
    checks = chk.check_bundle(root, _expected())
    assert checks and all(c["ok"] for c in checks), [c for c in checks if not c["ok"]]
    assert chk.main([str(root)]) == 0


def test_classify_decision():
    steps = lambda name: [{"name": name, "status": "failed"}]  # noqa: E731
    keep = {"decision": "keep_champion"}
    assert chk.classify_decision(dict(keep, steps=steps("validate_data"))) == ("blocked", "cleanlab")
    assert chk.classify_decision(dict(keep, steps=steps("scan_model"))) == ("blocked", "modelscan")
    assert chk.classify_decision(dict(keep, steps=steps("request_approval"))) == ("blocked", "approval")
    assert chk.classify_decision(dict(keep, steps=steps("train"))) == ("failed_without_gate", None)
    assert chk.classify_decision({"decision": "promote", "status": "promoted"}) == ("promoted", None)
    assert chk.classify_decision(keep) == ("unknown", None)
    assert chk.classify_decision(None) == ("unknown", None)
    assert set(chk.STEP_GATES) <= set(chk.STEP_ORDER) and set(chk.STEP_GATES.values()) == set(bm.GATES)


def test_checker_exits_1_when_the_champion_changed(tmp_path):
    root = _bundle(tmp_path / "c")
    _edit(root, "mlflow.json", lambda d: d["after"].__setitem__("champion", "2"))
    _edit(root, "lineage.json", lambda d: d.__setitem__("champion_after", "2"))
    assert "champion_unchanged" in _failed(root)
    assert chk.main([str(root)]) == 1
    proc = subprocess.run([sys.executable, str(CHECKER), str(root)], capture_output=True, text=True, timeout=60)
    assert proc.returncode == 1 and "FAILED champion_unchanged" in proc.stdout


def test_checker_rejects_each_violation(tmp_path):
    cases = {
        "cleanlab_blocked": ("cleanlab/summary.json", lambda d: d.update(decision="pass", exit_code=0)),
        "cleanlab_checked_the_run_data": ("cleanlab/summary.json", lambda d: d.update(data_md5="other")),
        "pipeline_failed_and_stopped": ("lineage.json", lambda d: d["steps"][4].update(status="passed")),
        "decision_blocked": ("lineage.json", lambda d: d["steps"][1].update(name="train")),
        "champion_unchanged": ("mlflow.json", lambda d: d["after"]["versions"].update({"2": {"tags": {}}})),
        "active_version_equals_precondition": ("active-model.json", lambda d: d["after"].update(version="2")),
        "deployment_alias_matches": ("deployment-status.json", lambda d: d["alias"].update(after="2")),
        "provenance_verified": ("active-model.json", lambda d: d["provenance"]["after"].update(exit_code=1, result="BROKEN")),
        "blocked_metric_pushed": ("blocked-metric.json", lambda d: d.update(result=[])),
        "poisoned_input": ("scenario1.json", lambda d: d["trigger"].update(profile="normal")),
        "synthetic_data_flag": ("scenario1.json", lambda d: d.update(synthetic_data=False)),
        "summary_consistent": ("scenario1.json", lambda d: d.update(decision="promoted")),
        "alert_firing": ("scenario1.json", lambda d: d.update(alert={"checked": True, "firing": True})),
    }
    for name, (file, mutate) in cases.items():
        root = _bundle(tmp_path / name)
        _edit(root, file, mutate)
        assert name in _failed(root), name
    # the metric of another gate does not count
    root = _bundle(tmp_path / "other-gate")
    _edit(root, "blocked-metric.json", lambda d: d["result"][0]["metric"].update(gate="modelscan"))
    assert "blocked_metric_pushed" in _failed(root)
    # a promoted candidate is not the expected outcome
    root = _bundle(tmp_path / "promoted")
    _edit(root, "lineage.json", lambda d: d.update(decision="promote", status="promoted"))
    assert "decision_blocked" in _failed(root)
    # stack mode: /ready must report the precondition version and the alert must fire
    root = _bundle(tmp_path / "stack", "stack")
    _edit(root, "deployment-status.json", lambda d: d["inference_ready"]["body"].update(model_version="2"))
    _edit(root, "scenario1.json", lambda d: d["alert"].update(firing=False))
    assert {"active_version_equals_precondition", "alert_firing"} <= _failed(root)
    # the provenance of another version or another model is not the provenance of the active model
    root = _bundle(tmp_path / "prov")
    _edit(root, "provenance/provenance.json", lambda d: d["model"].update(sha256="ee" * 32))
    assert "provenance_verified" in _failed(root)
    root = _bundle(tmp_path / "prov-sig")
    (root / "provenance" / "provenance.json.sig").unlink()
    assert {"provenance_verified", "evidence_files_present"} <= _failed(root)


def test_checker_binds_the_cleanlab_report_to_the_lineage(tmp_path):
    root = _bundle(tmp_path / "r")
    (root / "cleanlab" / "report.txt").write_text("edited after the run\n", encoding="utf-8")
    assert "cleanlab_blocked" in _failed(root)


def test_missing_or_unreadable_evidence_fails_closed(tmp_path):
    root = _bundle(tmp_path / "m")
    (root / "pipeline.log").unlink()
    (root / "cleanlab" / "summary.json").write_text("{not json", encoding="utf-8")
    failed = _failed(root)
    assert {"evidence_files_present", "cleanlab_blocked"} <= failed
    empty = tmp_path / "empty"
    empty.mkdir()
    assert chk.main([str(empty)]) == 1
    assert chk.main([str(tmp_path / "does-not-exist")]) == 1
    assert chk.main([str(root), "--expected", str(tmp_path / "missing.json")]) == 2


# ---------------------------------------------------------------- the blocked metric (pure logic)

class FakeResult:
    def __init__(self, ok=False, exit_code=1, transient=False):
        self.ok, self.exit_code, self.transient = ok, exit_code, transient


def test_gate_for_maps_verdicts_and_ignores_infrastructure_failures():
    assert bm.gate_for("validate_data", FakeResult()) == "cleanlab"
    assert bm.gate_for("scan_model", FakeResult()) == "modelscan"
    assert bm.gate_for("sign", FakeResult()) == "cosign-sign"
    assert bm.gate_for("verify", FakeResult()) == "verify"
    assert bm.gate_for("request_approval", FakeResult(exit_code=2)) == "approval"
    assert bm.gate_for("evaluate", FakeResult(exit_code=0)) == "evaluation"  # the criteria said no
    assert bm.gate_for("evaluate", FakeResult(exit_code=None)) is None  # a metrics or command error
    assert bm.gate_for("evaluate", FakeResult(exit_code=0, transient=True)) is None  # the registry failed
    assert bm.gate_for("validate_data", FakeResult(ok=True, exit_code=0)) is None
    for step in ("prepare_clean_data", "train", "register_candidate", "promote"):
        assert bm.gate_for(step, FakeResult()) is None
    assert set(st.GATE_NAMES) <= set(bm.STEP_GATES)
    assert [bm.STEP_GATES[k] for k in st.GATE_NAMES] == list(st.GATE_NAMES.values())


def test_payload_is_one_prometheus_line():
    assert bm.payload("cleanlab", 3, 1700000000123) == 'chronosml_promotion_blocked_total{gate="cleanlab"} 3 1700000000123\n'
    with pytest.raises(bm.MetricError):
        bm.payload('x"} 1\nevil{a="', 1, 1)


def _http(previous=None, get_error=None, post_status=204):
    posts = []

    def get(url):
        if get_error:
            raise get_error
        result = [] if previous is None else [{"metric": {"gate": "cleanlab"}, "value": [1, str(previous)]}]
        return 200, json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}})

    def post(url, data):
        posts.append((url, data))
        return post_status

    return get, post, posts


def test_push_blocked_increments_the_counter():
    get, post, posts = _http(previous=None)
    done = bm.push_blocked("http://vm:8428/", "cleanlab", 1000, http_get=get, http_post=post)
    assert done["value"] == 1.0 and done["pushed"] is True and done["note"] is None
    assert posts == [("http://vm:8428/api/v1/import/prometheus", 'chronosml_promotion_blocked_total{gate="cleanlab"} 1 1000\n')]
    get, post, posts = _http(previous=4)
    assert bm.push_blocked("http://vm:8428", "cleanlab", 2000, http_get=get, http_post=post)["value"] == 5.0
    assert posts[0][1].endswith("} 5 2000\n")


def test_push_blocked_restarts_at_one_when_the_previous_value_is_unreadable_and_fails_on_a_bad_push():
    get, post, posts = _http(get_error=OSError("connection refused"))
    done = bm.push_blocked("http://vm:8428", "modelscan", 1, http_get=get, http_post=post)
    assert done["value"] == 1.0 and "restarts at 1" in done["note"]
    get, post, _ = _http(previous=1, post_status=500)
    with pytest.raises(bm.MetricError, match="HTTP 500"):
        bm.push_blocked("http://vm:8428", "cleanlab", 1, http_get=get, http_post=post)

    def broken_post(url, data):
        raise OSError("down")

    with pytest.raises(bm.MetricError, match="down"):
        bm.push_blocked("http://vm:8428", "cleanlab", 1, http_get=get, http_post=broken_post)
    with pytest.raises(bm.MetricError):
        bm.push_blocked("http://vm:8428", "unknown-gate", 1, http_get=get, http_post=post)


def _pipeline(tmp_path, pusher, cleanlab_exit=1):
    config = copy.deepcopy(pl.load_config())
    config["paths"]["work_dir"] = str(tmp_path / "work")
    for key, name in (("validate_data", "cleanlab"), ("scan_model", "modelscan"), ("sign", "cosign-sign"),
                      ("verify", "verify")):
        config["reports"][key] = str(tmp_path / "reports" / name / "report.txt")

    def runner(argv, cwd=None):
        if argv[1].endswith("prepare.py"):
            out = Path(argv[argv.index("--out-dir") + 1])
            out.mkdir(parents=True, exist_ok=True)
            (out / "train.csv").write_text("a\n", encoding="utf-8")
            (out / "test.csv").write_text("a\n", encoding="utf-8")
            return st.CommandResult(0)
        if argv[1].endswith("run-gate.sh") and argv[2] == "cleanlab":
            report = Path(config["reports"]["validate_data"])
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text("cleanlab gate report", encoding="utf-8")
            return st.CommandResult(cleanlab_exit, "", "")
        if cleanlab_exit == 0:
            return st.CommandResult(1, "", "stop here")  # the next step fails (train), which is not a gate
        raise AssertionError("the pipeline ran %r after the blocked gate" % (argv,))

    registry = reg.InMemoryRegistry()
    run_ = pl.PipelineRun(REPO_ROOT, config, registry, runner=runner, run_id="run-t093", metric_pusher=pusher)
    for name in st.STEP_NAMES:
        run_.run_step(name)
    return run_, run_.finish(), registry


def test_pipeline_pushes_the_counter_when_cleanlab_blocks(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("VM_URL", "http://vm.test:8428")
    calls = []

    def pusher(vm_url, gate, stamp):
        calls.append((vm_url, gate, stamp))
        return {"value": 1.0, "pushed": True, "note": None}

    run_, record, registry = _pipeline(tmp_path, pusher)
    assert [c[:2] for c in calls] == [("http://vm.test:8428", "cleanlab")] and calls[0][2] > 1_700_000_000_000
    assert record.decision == "keep_champion" and record.status == "failed" and registry.alias == {}
    assert run_.blocked_metrics == [{"metric": bm.METRIC, "gate": "cleanlab", "pushed": True, "value": 1.0, "note": None}]
    assert 'blocked-metric {"gate": "cleanlab"' in capsys.readouterr().err


def test_a_failed_push_is_reported_and_never_changes_the_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("VM_URL", "http://vm.test:8428")

    def pusher(vm_url, gate, stamp):
        raise bm.MetricError("push to http://vm.test:8428 failed: refused")

    run_, record, _ = _pipeline(tmp_path, pusher)
    assert record.decision == "keep_champion" and record.status == "failed"
    assert any("not pushed" in r and "refused" in r for r in record.reasons)
    assert any("cleanlab gate exited with 1" in r for r in record.reasons)
    assert run_.blocked_metrics[0]["pushed"] is False


def test_nothing_is_pushed_without_vm_url_or_when_no_gate_blocked(tmp_path, monkeypatch):
    monkeypatch.delenv("VM_URL", raising=False)

    def pusher(*args):
        raise AssertionError("must not be called")

    run_, record, _ = _pipeline(tmp_path, pusher)
    assert run_.blocked_metrics[0]["pushed"] is False and "VM_URL" in run_.blocked_metrics[0]["note"]
    assert not any("not pushed" in r for r in record.reasons)  # an unset VM_URL is not an error
    monkeypatch.setenv("VM_URL", "http://vm.test:8428")
    run_, record, _ = _pipeline(tmp_path / "second", pusher, cleanlab_exit=0)  # the train step fails, not a gate
    assert run_.blocked_metrics == [] and record.decision == "keep_champion"


def test_the_metric_is_documented_in_adr_0018_and_the_pipeline_readme():
    from tests._lib import adr_metrics

    row = adr_metrics.metrics()["chronosml_promotion_blocked_total"]
    assert row["type"] == "counter" and row["labels"] == ["gate"] and "mlops/pipeline" in row["producer"]
    adr = (REPO_ROOT / "docs" / "decisions" / "0018-ml-lifecycle-metrics.md").read_text(encoding="utf-8")
    for gate in bm.GATES:
        assert "`%s`" % gate in adr, gate
    readme = (REPO_ROOT / "mlops" / "pipeline" / "README.md").read_text(encoding="utf-8")
    assert "chronosml_promotion_blocked_total" in readme and "blocked_metric.py" in readme and "VM_URL" in readme


# ---------------------------------------------------------------- script logic

def test_scenario_id_counter(tmp_path):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert s1.next_scenario_id(tmp_path, now) == "SC1-20261219-01"
    (tmp_path / "SC1-20261219-04").mkdir()
    (tmp_path / "SC1-20261218-09").mkdir()
    (tmp_path / "SC2-20261219-09").mkdir()
    assert s1.next_scenario_id(tmp_path, now) == "SC1-20261219-05"
    assert s1.SCENARIO_ID_RE.match("SC1-20261219-05") and not s1.SCENARIO_ID_RE.match("SC2-20261219-05")


def test_pinned_victoriametrics_image_is_read_from_tools():
    assert s1.pinned_image("victoriametrics") == PINNED_IMAGES["victoriametrics"]
    with pytest.raises(s1.DemoError):
        s1.pinned_image("no-such-image")


def test_parse_verify_output_and_vm_result():
    ok = subprocess.CompletedProcess([], 0, "ok   a: x\nok   b: y\nresult: VERIFIED\n", "")
    assert s1.parse_verify_output(ok) == {"exit_code": 0, "result": "VERIFIED", "broken_links": [], "links_ok": 2}
    bad = subprocess.CompletedProcess([], 1, "ok   a: x\nBROKEN LINK chain:model_sha256: differs\nresult: BROKEN (chain:model_sha256)\n", "")
    parsed = s1.parse_verify_output(bad)
    assert parsed["exit_code"] == 1 and parsed["result"] == "BROKEN" and parsed["broken_links"] == ["chain:model_sha256"]
    assert s1.parse_verify_output(subprocess.CompletedProcess([], 2, "BLOCKED (exit 2, fail closed): x", ""))["result"] is None
    answer = {"http_status": 200, "body": {"status": "success", "data": {"result": [{"metric": {}, "value": [1, "2"]}]}}}
    assert len(s1.vm_result(answer)) == 1
    assert s1.vm_result({"http_status": 500, "body": answer["body"]}) == []
    assert s1.vm_result({"http_status": 200, "body": None}) == []


class NoDocker:
    def run(self, *args, **kwargs):
        raise AssertionError("docker must not run in a dry run")


def test_dry_run_local_prints_the_commands_and_runs_nothing(capsys):
    assert s1.main(["--mode", "local", "--dry-run"], docker=NoDocker()) == 0
    out = capsys.readouterr().out
    for needle in ("docker build", "mlops/runner/Dockerfile", PINNED_IMAGES["victoriametrics"], "docker network create",
                   "VM_URL=", "mlflow server --backend-store-uri sqlite:////tmp/mlflow.db --serve-artifacts",
                   "cosign generate-key-pair", "data/generate_dataset.py", "--profile poisoned", "--poison-rate 0.05",
                   "mlops.flows.retrain_flow", "--cosign-mode key", "--approval-policy", "security/provenance/collect.py",
                   "security/provenance/verify.py", "<script resolver>", "/resolver/chronos_inference:ro",
                   "chronosml_promotion_blocked_total", "check_expected.py", "docker rm -f -v"):
        assert needle in out, needle
    assert "COSIGN_PASSWORD" in out and not re.search(r"COSIGN_PASSWORD=\S", out)  # the value is never printed
    assert out.index("--profile normal") < out.index("--profile poisoned") < out.index("collect.py") < out.index("verify.py")
    assert out.index("poisoned.csv --seed") > out.index("collect.py")  # the poisoned run comes after the provenance of v1
    assert out.rindex("mlops.flows.retrain_flow") > out.index("collect.py")
    assert ":latest" not in out


def test_dry_run_stack_uses_the_compose_services(capsys):
    assert s1.main(["--mode", "stack", "--dry-run", "--image", "r:1"], docker=NoDocker()) == 0
    out = capsys.readouterr().out
    for needle in ("docker compose --profile ui up -d --wait mlflow prefect victoriametrics", "docker network inspect chronosml",
                   "MLFLOW_TRACKING_URI=http://mlflow:5000", "PREFECT_API_URL=http://prefect:4200/api",
                   "VM_URL=http://victoriametrics:8428", "--network chronosml", "http://inference-api:8000/ready",
                   "PromotionBlocked"):
        assert needle in out, needle
    assert "docker build" not in out and "network create" not in out and PINNED_IMAGES["victoriametrics"] not in out
    assert not re.search(r"docker network rm", out)  # the Compose network is never removed


def test_bad_arguments_and_output_under_docs_are_refused(capsys):
    assert s1.main(["--output-dir", str(REPO_ROOT / "docs" / "evidence" / "runs"), "--dry-run"]) == 2
    assert "docs/" in capsys.readouterr().err
    assert s1.main(["--id", "bad", "--dry-run"]) == 2
    assert s1.main(["--rows", "10", "--dry-run"]) == 2
    assert s1.main(["--fraud-rate", "2", "--dry-run"]) == 2
    assert s1.main(["--poison-rate", "0.9", "--dry-run"]) == 2


def test_script_follows_the_conventions():
    import ast

    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"""["']decision["']\s*:\s*["'](blocked|promoted)""", text)  # the decision is derived
    assert "SYNTHETIC" in text and ":latest" not in text and "PINNED_IMAGES" in text
    for source in (text, CHECKER.read_text(encoding="utf-8")):
        imported = set()
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom):
                imported.add((node.module or "").split(".")[0])
        assert not imported & {"numpy", "pandas", "yaml", "httpx", "requests", "mlflow", "prefect", "pytest"}  # host: stdlib only
    assert "COSIGN_PASSWORD" in text and not re.search(r"COSIGN_PASSWORD\s*[=:]\s*[\"'][^\"']", text)
    assert "--cap-drop" in text and "no-new-privileges" in text and "mlflow server" in text and "--serve-artifacts" in text


# ---------------------------------------------------------------- PowerShell wrapper

def test_wrapper_parses_and_stays_ascii():
    assert pwsh.parse_ok(WRAPPER) == []
    WRAPPER.read_bytes().decode("ascii")  # Windows PowerShell 5.1 reads a BOM-less file as ANSI
    text = WRAPPER.read_text(encoding="ascii")
    for needle in ("-DryRun", "CHRONOSML_PYTHON", "security/scenarios/scenario1_poisoning.py", "ValidateSet('local', 'stack')"):
        assert needle in text, needle


def test_wrapper_dry_run_prints_the_commands(tmp_path):
    shell = pwsh.resolve_shell()
    env = dict(os.environ, CHRONOSML_PYTHON=sys.executable)
    proc = subprocess.run([shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(WRAPPER), "-Mode", "local",
                           "-DryRun", "-OutputDir", str(tmp_path / "out")], capture_output=True, text=True,
                          timeout=120, env=env, cwd=str(tmp_path))
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    for needle in ("security/scenarios/scenario1_poisoning.py", "--dry-run", "docker build", "--profile poisoned",
                   "security/provenance/verify.py"):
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
    for needle in (".\\security\\scenarios\\scenario1.ps1 -Mode local", ".\\security\\scenarios\\scenario1.ps1 -Mode stack",
                   "-DryRun", "python security/scenarios/scenario1_poisoning.py --mode local",
                   "python security/scenarios/check_expected.py", "security/scenarios/expected/scenario1.expected.json",
                   "reports/scenarios/SC1-YYYYMMDD-NN", "chronosml_promotion_blocked_total", "PromotionBlocked",
                   "docker compose --profile ui up -d --wait mlflow prefect victoriametrics", "SYNTHETIC",
                   "does not create", "| Verdict | NOT RUN |"):
        assert needle in text, needle
    assert not re.search(r"\|\s*Verdict\s*\|\s*PASS", text) and ":latest" not in text


def test_demo_runbook_lists_scenario_1_commands_and_keeps_its_headings():
    text = DEMO_RUNBOOK.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+?)\s*$", text, re.M)
    assert [h for h in headings if h in HEADINGS] == HEADINGS
    for needle in (".\\security\\scenarios\\scenario1.ps1 -Mode local -DryRun", ".\\security\\scenarios\\scenario1.ps1 -Mode local",
                   ".\\security\\scenarios\\scenario1.ps1 -Mode stack", "python security/scenarios/check_expected.py",
                   "(scenario-1-blocked-release.md)", "TODO(measure)"):
        assert needle in text, needle
    assert "No dedicated E1 runbook: follow the steps in the evidence template" not in text


def test_folder_readme_documents_the_script():
    readme = (SCEN / "README.md").read_text(encoding="utf-8")
    for needle in ("scenario1_poisoning.py", "scenario1.ps1", "check_expected.py", "scenario1.expected.json", "pipeline.log",
                   "cleanlab/summary.json", "deployment-status.json", "active-model.json", "provenance/", "blocked-metric.json",
                   "--mode local", "--mode stack", "SYNTHETIC", "TODO(measure)", "chronosml_promotion_blocked_total"):
        assert needle in readme, needle


def test_evidence_templates_are_untouched():
    folder = REPO_ROOT / "docs" / "evidence"
    template = (folder / "scenario-1-poisoned-data.md").read_text(encoding="utf-8")
    assert "Verdict" in template and "NOT RUN" in template and not re.search(r"Verdict[^\n]*PASS", template)


def test_promotion_blocked_rule_and_unit_tests_exist():
    rules = yaml.safe_load((REPO_ROOT / "observability" / "alerts" / "chronosml-rules.yml").read_text(encoding="utf-8"))
    names = [r["alert"] for g in rules["groups"] for r in g["rules"] if "alert" in r]
    assert "PromotionBlocked" in names
    cases = yaml.safe_load(RULES_TEST.read_text(encoding="utf-8"))["tests"]
    checks = [c for case in cases for c in case["alert_rule_test"] if c["alertname"] == "PromotionBlocked"]
    assert any(c["exp_alerts"] for c in checks) and any(not c["exp_alerts"] for c in checks)
    alerts_doc = (REPO_ROOT / "docs" / "observability" / "alerts.md").read_text(encoding="utf-8")
    assert "### PromotionBlocked" in alerts_doc and "`PromotionBlocked`" in alerts_doc


# ---------------------------------------------------------------- live

def _repo_state():
    """Files of the repository that git sees as untracked or ignored, plus tracked changes (caches excluded)."""
    res = run(["git", "-C", str(REPO_ROOT), "status", "--porcelain", "--ignored", "--untracked-files=all"], timeout=120)
    assert res.returncode == 0, res.stderr
    return sorted(line for line in res.stdout.splitlines() if "__pycache__" not in line and ".pytest_cache" not in line)


def _temp_work_folders():
    return {p.name for p in Path(tempfile.gettempdir()).glob("chronosml-sc1-*")}


@pytest.fixture(scope="module")
def runner_image():
    require_docker()
    return images.build_image(REPO_ROOT, "t093-runner", dockerfile=RUNNER / "Dockerfile")


@pytest.mark.live
def test_live_promtool_checks_and_unit_tests_pass():
    require_docker()
    checked = tools.docker_run("promtool", ["check", "rules", "/repo/observability/alerts/chronosml-rules.yml"],
                               entrypoint="promtool", timeout=300)
    assert checked.returncode == 0 and "13 rules found" in checked.stdout + checked.stderr, checked.stdout + checked.stderr
    tested = tools.docker_run("promtool", ["test", "rules", "/repo/observability/alerts/tests/chronosml-rules.test.yml"],
                              entrypoint="promtool", timeout=300)
    assert tested.returncode == 0 and "SUCCESS" in tested.stdout + tested.stderr, tested.stdout + tested.stderr
    assert "PromotionBlocked" in RULES_TEST.read_text(encoding="utf-8")


def _vm_values(base, gate):
    query = 'last_over_time(chronosml_promotion_blocked_total{gate="%s"}[1d])' % gate
    url = base + "/api/v1/query?" + urllib.parse.urlencode({"query": query})
    with urllib.request.urlopen(url, timeout=10) as response:
        result = json.loads(response.read().decode("utf-8"))["data"]["result"]
    return [float(item["value"][1]) for item in result]


@pytest.mark.live
def test_live_the_blocked_metric_reaches_a_victoriametrics_container():
    require_docker()
    port = images.free_port()
    with images.container(PINNED_IMAGES["victoriametrics"],
                          args=["-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"],
                          ports={8428: port}) as _:
        base = "http://127.0.0.1:%d" % port
        images.wait_http(base + "/health", timeout=120)
        now = lambda: int(time.time() * 1000)  # noqa: E731
        first = bm.push_blocked(base, "cleanlab", now())
        assert first["value"] == 1.0 and first["pushed"] is True
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and _vm_values(base, "cleanlab") != [1.0]:
            time.sleep(0.5)
        assert _vm_values(base, "cleanlab") == [1.0]
        time.sleep(1.1)  # distinct sample timestamps
        second = bm.push_blocked(base, "cleanlab", now())
        assert second["value"] == 2.0  # the counter reads the previous value and adds one
        other = bm.push_blocked(base, "modelscan", now())
        assert other["value"] == 1.0
        deadline = time.monotonic() + 30
        while time.monotonic() < deadline and _vm_values(base, "cleanlab") != [2.0]:
            time.sleep(0.5)
        assert _vm_values(base, "cleanlab") == [2.0] and _vm_values(base, "modelscan") == [1.0]
        with pytest.raises(bm.MetricError):
            bm.push_blocked("http://127.0.0.1:1", "cleanlab", now())  # nothing listens: the error is readable, not a crash


@pytest.mark.live
def test_live_local_run_blocks_the_poisoned_candidate_and_the_checker_decides(runner_image, tmp_path, capsys):
    before_repo = _repo_state()
    before_tmp = _temp_work_folders()
    out_root = tmp_path / "scenarios"
    code = s1.main(["--mode", "local", "--image", runner_image, "--output-dir", str(out_root)])
    printed = capsys.readouterr()
    dirs = [p for p in out_root.iterdir()]
    assert len(dirs) == 1 and re.fullmatch(r"SC1-[0-9]{8}-01", dirs[0].name), dirs
    bundle = dirs[0]
    assert code == 0, printed.out + printed.err

    expected = _expected()
    summary = json.loads((bundle / "scenario1.json").read_text(encoding="utf-8"))
    missing = [n for n in expected["evidence_files"] if not (bundle / n).is_file()]
    assert not missing, missing
    assert summary["id"] == bundle.name and summary["mode"] == "local" and summary["synthetic_data"] is True
    assert summary["victoriametrics_image"] == PINNED_IMAGES["victoriametrics"]
    assert summary["decision"] == "blocked" and summary["blocking_gate"] == "cleanlab"
    assert summary["check_passed"] is True and all(c["ok"] for c in summary["checks"])

    # check_expected.py: exit 0 on this evidence
    ok = subprocess.run([sys.executable, str(CHECKER), str(bundle)], capture_output=True, text=True, timeout=120)
    assert ok.returncode == 0, ok.stdout + ok.stderr

    # exit 1 on a copy in which the champion changed
    tampered = tmp_path / "tampered"
    shutil.copytree(bundle, tampered)
    _edit(tampered, "mlflow.json", lambda d: d["after"].__setitem__("champion", "99"))
    _edit(tampered, "lineage.json", lambda d: d.__setitem__("champion_after", "99"))
    bad = subprocess.run([sys.executable, str(CHECKER), str(tampered)], capture_output=True, text=True, timeout=120)
    assert bad.returncode == 1, bad.stdout + bad.stderr
    assert "FAILED champion_unchanged" in bad.stdout

    # the evidence, recomputed: cleanlab blocked the poisoned data, the pipeline stopped there
    gate = json.loads((bundle / "cleanlab" / "summary.json").read_text(encoding="utf-8"))
    assert gate["decision"] == "block" and gate["exit_code"] == 1
    assert (bundle / "cleanlab" / "report.txt").stat().st_size > 0
    lineage = json.loads((bundle / "lineage.json").read_text(encoding="utf-8"))
    steps = {s["name"]: s for s in lineage["steps"]}
    assert steps["prepare_clean_data"]["status"] == "passed" and steps["validate_data"]["status"] == "failed"
    assert all(steps[n]["status"] == "skipped" for n in chk.STEP_ORDER[2:])
    assert lineage["status"] == "failed" and lineage["decision"] == "keep_champion" and lineage["candidate_version"] is None
    assert lineage["champion_before"] == "1" and lineage["champion_after"] == "1"
    assert "validate_data: cleanlab gate exited with 1" in lineage["reasons"]
    log = (bundle / "pipeline.log").read_text(encoding="utf-8")
    assert "cleanlab gate exited with 1" in log and "blocked-metric" in log and "CHRONOSML_RESULT" in log

    # the champion v1 was trained on clean data, is still the active model, and its provenance verifies
    boot = json.loads((bundle / "bootstrap" / "lineage.json").read_text(encoding="utf-8"))
    assert boot["decision"] == "promote" and boot["candidate_version"] == "1"
    mlflow = json.loads((bundle / "mlflow.json").read_text(encoding="utf-8"))
    assert mlflow["before"]["champion"] == mlflow["after"]["champion"] == "1" and set(mlflow["after"]["versions"]) == {"1"}
    active = json.loads((bundle / "active-model.json").read_text(encoding="utf-8"))
    assert active["before"] == active["after"] and active["after"]["version"] == "1" and len(active["after"]["sha256"]) == 64
    for moment in ("before", "after"):
        assert active["provenance"][moment]["exit_code"] == 0 and active["provenance"][moment]["result"] == "VERIFIED"
        assert "result: VERIFIED" in (bundle / "provenance" / ("verify-%s.txt" % moment)).read_text(encoding="utf-8")
    provenance = json.loads((bundle / "provenance" / "provenance.json").read_text(encoding="utf-8"))
    assert provenance["model"]["sha256"] == active["after"]["sha256"] and provenance["mlflow"]["candidate_version"] == "1"
    assert provenance["gates"]["cleanlab"]["status"] == "passed"  # the champion passed the gate that blocked the poison
    deployment = json.loads((bundle / "deployment-status.json").read_text(encoding="utf-8"))
    assert deployment["alias"] == {"before": "1", "after": "1"} and deployment["inference_ready"] is None

    # the pushed metric, read back from the pinned VictoriaMetrics container
    metric = json.loads((bundle / "blocked-metric.json").read_text(encoding="utf-8"))
    series = {item["metric"]["gate"]: float(item["value"][1]) for item in metric["result"]}
    assert series == {"cleanlab": 1.0}
    assert summary["alert"]["checked"] is False and "promtool" in summary["alert"]["reason"]

    # no key in the bundle, nothing in the repository changed, the temporary folder and Docker resources are gone
    for path in bundle.rglob("*"):
        if path.is_file():
            assert b"PRIVATE KEY" not in path.read_bytes(), path
    assert _repo_state() == before_repo, "the run wrote inside the repository"
    assert _temp_work_folders() == before_tmp, "the temporary work folder was not removed"
    for kind in (["ps", "-a"], ["network", "ls"], ["volume", "ls"]):
        res = run(["docker"] + kind + ["--filter", "label=" + s1.LABEL, "-q"], timeout=60)
        assert res.returncode == 0 and res.stdout.strip() == "", (kind, res.stdout)
