"""T-080: rejected-candidate tests. Poisoned data, an unsafe artifact, a bad signature and a failing approval
all keep the trusted champion (project.txt section 17 Sprint 4 task 4, CONTRACT section 7 failure rule, NF-08).

Host tests (stdlib, pytest, PyYAML): the step hooks of mlops/pipeline and the inert pickle payload.
Live tests run in the MLOps runner image (mlops/runner) with the T-079 local setup: a sqlite MLflow store
under /tmp, cosign in key mode with keys generated at test time, and an 'mlflow server --serve-artifacts'
started in the container on the same store. The champion v1 is trained from clean data. Each rejected case
then runs the pipeline and the test checks that the lineage records the block, that the candidate (when it
was registered) is tagged as rejected, that the alias champion is still 1 in the registry and that the
resolver of the inference API (application/inference-api, loaded with tests/_lib/imports.py) still resolves
models:/chronosml-fraud@champion to version 1 and the sha256 of the v1 model.json.

All data is SYNTHETIC (data/generate_dataset.py). Every gate result is computed by the code under test; none
is committed. The malicious pickle is a hand-written opcode string that is only written to a file: it is never
unpickled by any code of this test. Output goes to pytest's tmp_path (mounted in the container) or to the
container, which is removed at the end.
"""
import hashlib
import importlib
import json
import pickletools
import re
import uuid
from pathlib import Path

import pytest
import yaml

from mlops.pipeline import pipeline as pl
from mlops.pipeline import registry as reg
from mlops.pipeline import steps as st
from tests._lib import images
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

RUNNER = REPO_ROOT / "mlops" / "runner"
API_DIR = REPO_ROOT / "application" / "inference-api"
RESULT_PREFIX = "CHRONOSML_RESULT "
DRIVER_PREFIX = "T080_RESULT "
FRAUD_RATE = 0.01  # the default 0.0017 leaves about seven fraud rows in a 4000 row test split
POISON_RATE = 0.05
MODEL_URI = "models:/chronosml-fraud@champion"
SERVER_PORT = 5000

# A protocol 0 pickle that would call posix.system if it were ever loaded. It is written to a file and scanned
# by ModelScan. It is never unpickled. (GLOBAL posix system, MARK, STRING, TUPLE, REDUCE, STOP.)
INERT_PICKLE = b"cposix\nsystem\n(S'echo chronosml-t080-inert-never-run'\ntR."

DRIVER = '''\
"""Runs the retraining pipeline once with one injected step hook (T-080). Prints one T080_RESULT line."""
import json
import os
import subprocess
import sys
from pathlib import Path

from mlops.flows import core
from mlops.pipeline import pipeline as pl
from mlops.pipeline import registry as reg
from mlops.pipeline import steps as st

mode = sys.argv[1]
root = core.resolve_root()
config = core.build_config("/data/clean.csv", data_version="t080-" + mode, seed=42, params_path="/data/params.yaml",
                           approval_policy="/keys/policy-key.yaml")
env = core.gate_env("key", "/keys/cosign.key", "/keys/cosign.pub")
runner = core.make_runner(env, log=lambda message: print(message, file=sys.stderr))
registry = reg.MlflowRegistry(os.environ["MLFLOW_TRACKING_URI"])
hooks = {}


def add_pickle(ctx):
    """An unsafe file next to model.json: the candidate artifact directory, after evaluation."""
    (Path(ctx.values["model_dir"]) / "payload.pkl").write_bytes(bytes.fromhex(os.environ["T080_PICKLE_HEX"]))


def tamper(ctx):
    """model.json changes after the signature was made."""
    path = Path(ctx.values["model_dir"]) / "model.json"
    path.write_bytes(path.read_bytes() + b"\\n")


if mode == "pickle":
    hooks["evaluate"] = add_pickle
elif mode == "tamper":
    hooks["sign"] = tamper
elif mode == "noreports":
    argv = config["commands"]["approve"]
    argv[argv.index("--reports-dir") + 1] = "/nonexistent-t080-reports"
else:
    raise SystemExit("unknown mode " + mode)

run = pl.PipelineRun(root, config, registry, runner=runner, hooks=hooks)
for name in st.STEP_NAMES:
    run.run_step(name)
record = run.finish()
out = {"lineage": record.to_dict(), "work": str(run.work)}
if mode == "tamper":  # the approval command is also asked directly about the tampered candidate
    done = subprocess.run(
        [sys.executable, "security/policy/approve.py", "--model", str(run.work / "model"),
         "--lineage", str(run.work / "lineage.json"), "--reports-dir", "reports",
         "--candidate-version", str(record.candidate_version), "--policy", "/keys/policy-key.yaml",
         "--out", "/tmp/approval-direct.json"], cwd=str(root), capture_output=True, text=True, env=env)
    out["approve_exit"] = done.returncode
    try:
        out["approve_reasons"] = json.loads(Path("/tmp/approval-direct.json").read_text(encoding="utf-8"))["reasons"]
    except (OSError, ValueError, KeyError):
        out["approve_reasons"] = None
    out["approve_output"] = (done.stdout + done.stderr)[-2000:]
print("T080_RESULT " + json.dumps(out))
'''

MLFLOW_SNAPSHOT = """
import json
from mlflow import MlflowClient
client = MlflowClient(tracking_uri='sqlite:////tmp/mlflow.db')
versions = {str(mv.version): dict(mv.tags) for mv in client.search_model_versions("name='chronosml-fraud'")}
try:
    champion = str(client.get_model_version_by_alias('chronosml-fraud', 'champion').version)
except Exception:
    champion = None
print('SNAPSHOT ' + json.dumps({'versions': versions, 'champion': champion}))
"""

KEY_ARGS = ["--cosign-mode", "key", "--cosign-key", "/keys/cosign.key", "--cosign-public-key", "/keys/cosign.pub"]
POLICY_ARGS = ["--approval-policy", "/keys/policy-key.yaml"]


# ================================================================== host


def _host_run(tmp_path, hooks):
    config = pl.load_config()
    config["paths"]["work_dir"] = str(tmp_path / "work")
    return pl.PipelineRun(REPO_ROOT, config, reg.InMemoryRegistry(), runner=lambda argv, cwd=None: st.CommandResult(0),
                          run_id="run-hooks", hooks=hooks)


def test_hook_runs_after_its_step_and_only_when_the_step_passed(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setitem(st.STEP_FUNCTIONS, "train", lambda ctx: calls.append("train") or st.StepResult("train", st.PASSED, 0))
    monkeypatch.setitem(st.STEP_FUNCTIONS, "evaluate", lambda ctx: calls.append("evaluate") or st.StepResult(
        "evaluate", st.FAILED, 1, None, "no"))
    run = _host_run(tmp_path, {"train": lambda ctx: calls.append("hook-train"),
                               "evaluate": lambda ctx: calls.append("hook-evaluate")})
    assert run.execute("train").ok
    assert not run.execute("evaluate").ok
    assert calls == ["train", "hook-train", "evaluate"]  # no hook after a failed step


def test_a_failing_hook_fails_the_step_closed(tmp_path, monkeypatch):
    monkeypatch.setitem(st.STEP_FUNCTIONS, "sign", lambda ctx: st.StepResult("sign", st.PASSED, 0))

    def broken(ctx):
        raise OSError("disk full")

    run = _host_run(tmp_path, {"sign": broken})
    result = run.execute("sign")
    assert result.status == st.FAILED and "OSError: disk full" in result.reason
    run.record_result("sign", result)
    assert run.failed and run.record.steps[-1]["status"] == st.FAILED


def test_unknown_hook_name_is_refused(tmp_path):
    with pytest.raises(pl.ConfigError, match="unknown step hook"):
        _host_run(tmp_path, {"not_a_step": lambda ctx: None})


def test_a_gate_failure_names_the_gate_in_the_reason(tmp_path):
    report = tmp_path / "report.txt"
    report.write_text("BLOCKED", encoding="utf-8")

    class Ctx:
        def run(self, key):
            return st.CommandResult(1, "", "")

        def report_path(self, key):
            return report

    result = st._gate_step(Ctx(), "validate_data", "validate_data")
    assert result.status == st.FAILED and result.exit_code == 1 and "cleanlab gate exited with 1" in result.reason
    assert set(st.GATE_NAMES) == {"validate_data", "scan_model", "sign", "verify"}


def test_inert_pickle_is_a_dangerous_but_never_loaded_payload():
    ops = [(op.name, arg) for op, arg, _ in pickletools.genops(INERT_PICKLE)]  # static disassembly, no execution
    assert ("GLOBAL", "posix system") in ops and ops[-1][0] == "STOP"
    this_file = Path(__file__).read_text(encoding="utf-8")
    assert not re.search(r"\bpickle\s*\.\s*loads?\b|\bimport pickle\b|\bjoblib\b", this_file)  # never unpickled here


def test_the_driver_script_is_valid_python():
    compile(DRIVER, "driver.py", "exec")


# ================================================================== live


def _summary(res):
    """The JSON summary a flow CLI prints on its last CHRONOSML_RESULT line."""
    output = (res.stdout or "") + (res.stderr or "")
    lines = [l for l in output.splitlines() if l.startswith(RESULT_PREFIX)]
    assert lines, "no result line (exit %s):\n%s" % (res.returncode, output[-3000:])
    return json.loads(lines[-1][len(RESULT_PREFIX):])


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _mount(path, target, mode):
    path.chmod(0o777)  # the image runs as uid 10001
    return (path, target, mode)


def _snapshot(handle):
    res = handle.exec(["python", "-c", MLFLOW_SNAPSHOT], timeout=300)
    lines = [l for l in (res.stdout or "").splitlines() if l.startswith("SNAPSHOT ")]
    assert res.returncode == 0 and lines, (res.stdout or "")[-2000:] + (res.stderr or "")[-2000:]
    return json.loads(lines[-1][len("SNAPSHOT "):])


def _load_resolver():
    """The resolver of the inference API (registry.py), loaded as a package with tests/_lib/imports.py."""
    load_module(API_DIR / "chronos_inference" / "__init__.py", "t080_chronos_inference")
    return importlib.import_module("t080_chronos_inference.registry")


def _steps(lineage):
    return {s["name"]: s for s in lineage["steps"]}


@pytest.fixture(scope="module")
def runner_image():
    require_docker()
    return images.build_image(REPO_ROOT, "t080-runner", dockerfile=RUNNER / "Dockerfile")


@pytest.fixture(scope="module")
def trusted(runner_image, tmp_path_factory):
    """Container with an MLflow server and the champion v1 trained from clean data and approved."""
    base = tmp_path_factory.mktemp("t080")
    data, reports, keys, scripts = base / "data", base / "reports", base / "keys", base / "scripts"
    for folder in (data, reports, keys, scripts):
        folder.mkdir()
    gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t080_generate")
    gen.generate(data / "clean.csv", rows=20000, seed=42, fraud_rate=FRAUD_RATE)
    gen.generate(data / "poisoned.csv", rows=20000, seed=43, fraud_rate=FRAUD_RATE, profile="poisoned",
                 poison_rate=POISON_RATE)
    (data / "params.yaml").write_text(
        "objective: binary:logistic\nmax_depth: 3\neta: 0.3\nn_estimators: 20\nscale_pos_weight: auto\n"
        "eval_metric: aucpr\ntree_method: hist\nnthread: 1\n", encoding="utf-8")
    # The committed policy accepts keyless signatures only. A copy that accepts key mode lets the test run
    # offline; the policy hash in approval.json shows which policy decided.
    policy = yaml.safe_load((REPO_ROOT / "security" / "policy" / "promotion.yaml").read_text(encoding="utf-8"))
    policy["signature"]["allowed_modes"] = ["key"]
    (keys / "policy-key.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    (scripts / "driver.py").write_text(DRIVER, encoding="utf-8", newline="\n")
    env = {"COSIGN_PASSWORD": uuid.uuid4().hex, "PREFECT_HOME": "/tmp/prefect",
           "MLFLOW_TRACKING_URI": "sqlite:////tmp/mlflow.db", "MLFLOW_ARTIFACT_ROOT": "/tmp/mlartifacts",
           "T080_PICKLE_HEX": INERT_PICKLE.hex()}
    mounts = [_mount(data, "/data", "ro"), _mount(reports, "/app/reports", "rw"), _mount(keys, "/keys", "rw"),
              _mount(scripts, "/scripts", "ro")]
    port = images.free_port()
    # T-087: VictoriaMetrics without any ALERTS series (no incident) answers the approval's incident check.
    vm_name, vm_port = "chronosml-test-vm-" + uuid.uuid4().hex[:10], images.free_port()
    env["VM_URL"] = "http://%s:8428" % vm_name
    with images.network() as net, \
            images.container(PINNED_IMAGES["victoriametrics"], network=net, name=vm_name, ports={8428: vm_port}), \
            images.container(runner_image, args=["sleep", "3000"], env=env, mounts=mounts, network=net,
                             ports={SERVER_PORT: port}) as handle:
        images.wait_http("http://127.0.0.1:%d/health" % vm_port, timeout=120)
        gen_keys = handle.exec(["sh", "-c", "cd /keys && cosign generate-key-pair"], timeout=120)
        assert gen_keys.returncode == 0 and (keys / "cosign.key").is_file(), gen_keys.stdout + gen_keys.stderr
        server = run(["docker", "exec", "-d", handle.name, "sh", "-c",
                      "mlflow server --backend-store-uri sqlite:////tmp/mlflow.db --serve-artifacts "
                      "--artifacts-destination /tmp/mlartifacts --host 0.0.0.0 --port %d --workers 1 "
                      "> /tmp/mlflow-server.log 2>&1" % SERVER_PORT], timeout=60)
        assert server.returncode == 0, server.stderr
        try:
            images.wait_http("http://127.0.0.1:%d/health" % port, timeout=180)
        except BaseException:
            print(handle.exec(["tail", "-30", "/tmp/mlflow-server.log"]).stdout)
            raise

        # --- champion v1: the retraining flow on clean data passes every gate and the approval
        res = handle.exec(["python", "-m", "mlops.flows.retrain_flow", "--data-path", "/data/clean.csv",
                           "--params-path", "/data/params.yaml", *KEY_ARGS, *POLICY_ARGS,
                           "--data-version", "t080-clean"], timeout=900)
        first = _summary(res)
        lineage = first["lineage"]
        assert res.returncode == 0 and first["state"] == "Completed", res.stdout[-3000:]
        assert lineage["decision"] == "promote" and lineage["candidate_version"] == "1", lineage["reasons"]
        v1_model = reports / "pipeline" / lineage["run_id"] / "model" / "model.json"
        assert v1_model.is_file()
        snapshot = _snapshot(handle)
        assert snapshot["champion"] == "1" and set(snapshot["versions"]) == {"1"}
        yield {"handle": handle, "data": data, "reports": reports, "port": port,
               "v1_sha256": _sha256(v1_model), "v1_tags": snapshot["versions"]["1"],
               "resolver": _load_resolver()}


def _drive(trusted, mode):
    res = trusted["handle"].exec(["python", "/scripts/driver.py", mode], timeout=1500)
    lines = [l for l in (res.stdout or "").splitlines() if l.startswith(DRIVER_PREFIX)]
    assert lines, "no driver result (exit %s):\n%s\n%s" % (res.returncode, res.stdout[-3000:], res.stderr[-3000:])
    out = json.loads(lines[-1][len(DRIVER_PREFIX):])
    assert res.returncode == 0, res.stderr[-3000:]
    return out


def _assert_trusted_champion_kept(trusted, lineage, expected_versions):
    """The registry alias, the lineage and the inference API resolver all still say: champion = v1."""
    assert lineage["status"] == "failed" and lineage["decision"] == "keep_champion"
    assert lineage["champion_before"] == "1" and lineage["champion_after"] == "1"
    snapshot = _snapshot(trusted["handle"])
    assert snapshot["champion"] == "1"
    assert set(snapshot["versions"]) == set(expected_versions), snapshot["versions"].keys()
    assert snapshot["versions"]["1"] == trusted["v1_tags"], "the tags of the champion did not change"
    # The resolver of the inference API, pointed at the MLflow server of the container.
    resolver = trusted["resolver"]
    client = resolver.RegistryClient("http://127.0.0.1:%d" % trusted["port"])
    try:
        found = client.resolve(resolver.parse_model_uri(MODEL_URI))
        assert found.version == "1"
        backend = resolver.load_from_registry(
            client, resolver.parse_model_uri(MODEL_URI), loader=lambda data: object(),
            predictor=lambda model, rows: [0.0 for _ in rows])
    finally:
        client.close()
    assert backend.version == "1" and backend.sha256 == trusted["v1_sha256"]
    return snapshot


@pytest.mark.live
def test_live_poisoned_data_is_blocked_by_cleanlab_and_champion_stays(trusted):
    """VP-2 (and VP-1, the schema check that runs first in the same gate): 5 percent flipped labels."""
    res = trusted["handle"].exec(["python", "-m", "mlops.flows.retrain_flow", "--data-path", "/data/poisoned.csv",
                                  "--params-path", "/data/params.yaml", *KEY_ARGS, *POLICY_ARGS,
                                  "--data-version", "t080-poisoned"], timeout=900)
    summary = _summary(res)
    assert res.returncode == 0 and summary["state"] == "Completed", res.stdout[-3000:]
    lineage = summary["lineage"]
    steps = _steps(lineage)
    assert steps["prepare_clean_data"]["status"] == "passed"
    assert steps["validate_data"]["status"] == "failed" and steps["validate_data"]["exit_code"] == 1
    assert steps["validate_data"]["report_sha256"] == _sha256(trusted["reports"] / "cleanlab" / "report.txt")
    for later in st.STEP_NAMES[st.STEP_NAMES.index("validate_data") + 1:]:
        assert steps[later]["status"] == "skipped", later
    assert any("cleanlab" in reason for reason in lineage["reasons"]), lineage["reasons"]
    gate = json.loads((trusted["reports"] / "cleanlab" / "summary.json").read_text(encoding="utf-8"))
    assert gate["decision"] == "block" and gate["exit_code"] == 1, gate  # computed by the gate, not committed
    work = trusted["reports"] / "pipeline" / lineage["run_id"]
    assert json.loads((work / "lineage.json").read_text(encoding="utf-8")) == lineage
    assert not (work / "model").exists(), "nothing was trained from the poisoned data"
    assert lineage["synthetic_data"] is True
    # Not registered (the gate runs before training), or registered with chronosml.gate.cleanlab=failed.
    snapshot = _assert_trusted_champion_kept(trusted, lineage, ["1"])
    assert lineage["candidate_version"] is None and "2" not in snapshot["versions"]


@pytest.mark.live
def test_live_unsafe_pickle_in_the_artifact_is_blocked_by_modelscan(trusted):
    """VP-4: an injected step hook adds an inert malicious pickle to the candidate artifact directory."""
    before = set(_snapshot(trusted["handle"])["versions"])
    out = _drive(trusted, "pickle")
    lineage = out["lineage"]
    steps = _steps(lineage)
    assert all(steps[n]["status"] == "passed" for n in ("prepare_clean_data", "validate_data", "train", "evaluate",
                                                       "register_candidate")), steps
    assert steps["scan_model"]["status"] == "failed" and steps["scan_model"]["exit_code"] == 1
    assert "modelscan" in steps["scan_model"]["reason"]
    for later in ("sign", "verify", "request_approval", "promote"):
        assert steps[later]["status"] == "skipped", later
    assert (Path(trusted["reports"]) / "pipeline" / lineage["run_id"] / "model" / "payload.pkl").read_bytes() == INERT_PICKLE
    scan = json.loads((trusted["reports"] / "modelscan" / "summary.json").read_text(encoding="utf-8"))
    assert scan["result"] == "BLOCKED" and scan["exit_code"] == 1, scan
    version = lineage["candidate_version"]
    assert version is not None and version not in before and version != "1"
    snapshot = _assert_trusted_champion_kept(trusted, lineage, before | {version})
    tags = snapshot["versions"][version]
    assert tags["chronosml.gate.modelscan"] == "failed" and tags["chronosml.stage"] == "rejected", tags
    assert not any(step["name"] in ("sign", "verify") and step["status"] == "passed" for step in lineage["steps"])


@pytest.mark.live
def test_live_model_modified_after_signing_fails_verify_and_approval_is_denied(trusted):
    """VP-6: model.json changes after the signature; verify fails, the approval command denies."""
    before = set(_snapshot(trusted["handle"])["versions"])
    out = _drive(trusted, "tamper")
    lineage = out["lineage"]
    steps = _steps(lineage)
    assert steps["scan_model"]["status"] == "passed" and steps["sign"]["status"] == "passed"
    assert steps["verify"]["status"] == "failed" and steps["verify"]["exit_code"] == 1
    assert "verify" in steps["verify"]["reason"]
    for later in ("request_approval", "promote"):
        assert steps[later]["status"] == "skipped", later  # the pipeline stops at verify
    # The approval command is also asked directly about the tampered candidate: it denies (exit 1).
    assert out["approve_exit"] == 1, out["approve_output"]
    assert any("verify" in reason or "sha256" in reason or "signature" in reason for reason in out["approve_reasons"]), \
        out["approve_reasons"]
    work = Path(out["work"])
    tampered = trusted["reports"] / "pipeline" / lineage["run_id"] / "model"
    assert work.name == lineage["run_id"] and (tampered / "model.json").read_bytes().endswith(b"\n")
    sidecar = (tampered / "model.json.sha256").read_text(encoding="utf-8").split()[0]
    assert sidecar != _sha256(tampered / "model.json"), "model.json no longer matches the signed digest"
    version = lineage["candidate_version"]
    assert version is not None and version not in before
    snapshot = _assert_trusted_champion_kept(trusted, lineage, before | {version})
    tags = snapshot["versions"][version]
    assert tags["chronosml.gate.signature"] == "failed" and tags["chronosml.stage"] == "rejected", tags


@pytest.mark.live
def test_live_approval_exit_2_for_missing_reports_denies_promotion(trusted):
    """Approval policy: an input that cannot be read (exit 2) is a denial, never an approval."""
    before = set(_snapshot(trusted["handle"])["versions"])
    out = _drive(trusted, "noreports")
    lineage = out["lineage"]
    steps = _steps(lineage)
    for passed in ("validate_data", "evaluate", "register_candidate", "scan_model", "sign", "verify"):
        assert steps[passed]["status"] == "passed", passed
    assert steps["request_approval"]["status"] == "failed" and steps["request_approval"]["exit_code"] == 2
    assert steps["promote"]["status"] == "skipped"
    assert any("request_approval" in reason and "exited with 2" in reason for reason in lineage["reasons"])
    version = lineage["candidate_version"]
    assert version is not None and version not in before
    snapshot = _assert_trusted_champion_kept(trusted, lineage, before | {version})
    tags = snapshot["versions"][version]
    assert tags["chronosml.stage"] == "rejected" and tags["chronosml.gate.signature"] == "passed", tags
    assert snapshot["champion"] == "1"  # no alias move for the rejected candidate
