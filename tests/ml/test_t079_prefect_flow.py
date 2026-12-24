"""T-079: Prefect retraining and drift-check flows with the MLOps runner image (mlops/flows, mlops/runner).

Host tests (stdlib, pytest, PyYAML): the logic of mlops/flows/core.py, the Dockerfile and its pins, the
Prefect deployments file. Live tests build the runner image and run the flows in it with an ephemeral
Prefect (PREFECT_HOME in /tmp), a sqlite MLflow under /tmp and cosign in key mode with keys generated
at test time. All data is SYNTHETIC and generated here with data/generate_dataset.py; every metric,
drift score and gate result is computed by the code under test, none is committed. All output goes to
pytest's tmp_path (mounted in the container) or to the container, which is removed at the end.
"""
import ast
import hashlib
import json
import re
import sys
import time
import uuid
from pathlib import Path

import pytest
import yaml

from mlops.flows import core
from mlops.pipeline import steps as st
from tests._lib import dockerfile_policy, images
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

FLOWS = REPO_ROOT / "mlops" / "flows"
RUNNER = REPO_ROOT / "mlops" / "runner"
RESULT_PREFIX = "CHRONOSML_RESULT "
FRAUD_RATE = 0.01  # the default 0.0017 leaves about seven fraud rows in a 4000 row test split
GATE_STEPS = ("validate_data", "scan_model", "sign", "verify")


def _pins(path):
    """{lower-case name: version} of a requirements file (only 'name==version' lines)."""
    pins = {}
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            assert re.fullmatch(r"[A-Za-z0-9_.\-]+==[0-9][0-9A-Za-z.]*", line), line
            name, version = line.split("==")
            pins[name.lower()] = version
    return pins


def _instructions(dockerfile):
    return dockerfile_policy._instructions(Path(dockerfile).read_text(encoding="utf-8"))


# ================================================================== host: core logic


class FakeRun:
    def __init__(self, result):
        self.result = result

    def execute(self, name):
        return self.result


def test_only_registry_steps_are_retried_and_gates_never():
    assert set(core.INFRA_STEPS) == {"evaluate", "register_candidate", "promote"}
    assert set(core.INFRA_STEPS) <= set(st.STEP_NAMES)
    for gate in GATE_STEPS + ("request_approval", "train", "prepare_clean_data"):
        assert gate not in core.INFRA_STEPS
    assert core.RETRIES >= 1 and core.RETRY_DELAY_SECONDS >= 1


def test_run_pipeline_step_raises_the_right_exception():
    ok = st.StepResult("train", st.PASSED, 0)
    assert core.run_pipeline_step(FakeRun(ok), "train") is ok
    gate = st.StepResult("sign", st.FAILED, 1, None, "gate exited with 1")
    with pytest.raises(core.StepFailed) as info:
        core.run_pipeline_step(FakeRun(gate), "sign")
    assert not isinstance(info.value, core.TransientStepFailed) and info.value.result is gate
    registry = st.StepResult("promote", st.FAILED, None, None, "MLflow alias move failed", transient=True)
    with pytest.raises(core.TransientStepFailed) as info:
        core.run_pipeline_step(FakeRun(registry), "promote")
    assert info.value.result is registry
    assert core.failure_result("sign", info.value.__class__(gate)) is gate
    other = core.failure_result("train", OSError("disk full"))
    assert other.status == st.FAILED and other.name == "train" and "OSError: disk full" in other.reason


@pytest.mark.parametrize("summary, expected", [
    ({"drift_detected": True, "data_quality_alerts": []}, True),
    ({"drift_detected": False, "data_quality_alerts": []}, False),
    ({"drift_detected": True, "data_quality_alerts": [{"rule": "missing_values", "column": "V3"}]}, False),
    ({"drift_detected": False, "data_quality_alerts": [{"rule": "negative_amount"}]}, False),
    ({"drift_detected": "true", "data_quality_alerts": []}, False),
    ({"drift_detected": True}, False),
    ({"data_quality_alerts": []}, False),
    ({"drift_detected": True, "data_quality_alerts": None}, False),
    (None, False),
    ([], False),
])
def test_should_retrain_needs_drift_and_no_quality_alert(summary, expected):
    retrain, reason = core.should_retrain(summary)
    assert retrain is expected and reason
    if summary and summary.get("data_quality_alerts"):
        assert "data-quality" in reason


def test_build_config_applies_the_flow_parameters(tmp_path):
    policy = tmp_path / "policy.yaml"
    policy.write_text("version: 1\n", encoding="utf-8")
    config = core.build_config("/data/clean.csv", "dvc-rev-1", 7, "/data/params.yaml", "/out", policy)
    assert config["paths"]["dataset"] == "/data/clean.csv" and config["seed"] == 7
    assert config["dataset_version"] == "dvc-rev-1"
    assert config["paths"]["params"] == "/data/params.yaml" and config["paths"]["work_dir"] == "/out"
    assert config["commands"]["approve"][-2:] == ["--policy", str(policy)]
    plain = core.build_config("data/x.csv")
    assert "dataset_version" not in plain and "--policy" not in plain["commands"]["approve"]
    assert plain["paths"]["work_dir"] == "reports/pipeline"  # gitignored default of pipeline.yaml
    for kwargs in ({"data_path": ""}, {"data_path": "x.csv", "seed": -1}, {"data_path": "x.csv", "seed": True},
                   {"data_path": "x.csv", "approval_policy": tmp_path / "missing.yaml"}):
        with pytest.raises(core.FlowConfigError):
            core.build_config(**kwargs)


def test_gate_env_modes(tmp_path):
    base = {"PATH": "/bin"}
    assert core.gate_env("keyless", base=base) == {"PATH": "/bin", "COSIGN_MODE": "keyless"}
    with pytest.raises(core.FlowConfigError):
        core.gate_env("both", base=base)
    private, public = tmp_path / "cosign.key", tmp_path / "cosign.pub"
    private.write_text("x", encoding="utf-8")
    public.write_text("y", encoding="utf-8")
    with pytest.raises(core.FlowConfigError):  # key mode without keys
        core.gate_env("key", base={"COSIGN_PASSWORD": "pw"})
    with pytest.raises(core.FlowConfigError):  # a key file that does not exist
        core.gate_env("key", tmp_path / "none.key", public, base={"COSIGN_PASSWORD": "pw"})
    with pytest.raises(core.FlowConfigError, match="COSIGN_PASSWORD"):  # the password is never a parameter
        core.gate_env("key", private, public, base=base)
    env = core.gate_env("key", private, public, base={"COSIGN_PASSWORD": "pw"})
    assert env["COSIGN_MODE"] == "key" and env["COSIGN_KEY"] == str(private)
    assert env["COSIGN_PUBLIC_KEY"] == str(public)


def test_runner_passes_the_environment_and_logs_without_a_shell():
    lines = []
    runner = core.make_runner({"CHRONOSML_T079": "visible"}, log=lines.append)
    result = runner([sys.executable, "-c", "import os; print(os.environ['CHRONOSML_T079'])"])
    assert result.returncode == 0 and result.stdout.strip() == "visible"
    assert lines and "exited with 0" in lines[0]
    failed = runner([sys.executable, "-c", "raise SystemExit(3)"], cwd=str(REPO_ROOT))
    assert failed.returncode == 3 and "exited with 3" in lines[-1]


def test_drift_argv_and_lineage_path():
    argv = core.drift_argv("/app", "/d/ref.csv", "/d/cur.csv", "/out", "/t.yaml", "v1")
    assert argv[1] == str(Path("/app") / "mlops" / "drift" / "drift.py")
    assert argv[2:] == ["--reference", "/d/ref.csv", "--current", "/d/cur.csv", "--out", "/out",
                        "--thresholds", "/t.yaml", "--data-version", "v1"]
    assert "--thresholds" not in core.drift_argv("/app", "a", "b", "c")
    with pytest.raises(core.FlowConfigError):
        core.drift_argv("/app", "", "b", "c")
    assert core.lineage_path("/app", None, "r1") == Path("/app/reports/pipeline/r1/lineage.json")
    assert core.lineage_path("/app", "/out", "r1") == Path("/out/r1/lineage.json")


def test_drift_metrics_are_pushed_and_a_failed_push_is_only_reported():
    root = Path(core.__file__).resolve().parents[2]
    summary = {"share_drifted_columns": 0.5, "drift_detected": True, "data_quality_alerts": []}
    calls = []
    note = core.push_drift_metrics(summary, root, "http://vm:8428/", lambda url, data: calls.append((url, data)) or 204)
    assert note == "drift metrics pushed to http://vm:8428/api/v1/import/prometheus"
    assert calls[0][0] == "http://vm:8428/api/v1/import/prometheus"
    assert "chronosml_drift_detected 1 " in calls[0][1] and "chronosml_data_quality_alerts 0 " in calls[0][1]

    def refuse(url, data):
        raise OSError("connection refused")
    assert "connection refused" in core.push_drift_metrics(summary, root, "http://vm:8428", refuse)
    assert "HTTP 500" in core.push_drift_metrics(summary, root, "http://vm:8428", lambda url, data: 500)
    assert "VM_URL is not set" in core.push_drift_metrics(summary, root, None)


# ================================================================== host: files


def _tree(path):
    return ast.parse(Path(path).read_text(encoding="utf-8"))


def _flow_names(path):
    """{function name: flow name} of the functions decorated with @flow(name=...)."""
    tree = _tree(path)
    constants = {t.id: ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                 for t in n.targets if isinstance(t, ast.Name) and isinstance(n.value, ast.Constant)}
    found = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            for deco in node.decorator_list:
                if isinstance(deco, ast.Call) and getattr(deco.func, "id", None) == "flow":
                    value = {k.arg: k.value for k in deco.keywords}["name"]
                    found[node.name] = constants[value.id] if isinstance(value, ast.Name) else ast.literal_eval(value)
    return found


def test_flow_modules_define_the_two_flows():
    assert _flow_names(FLOWS / "retrain_flow.py") == {"retrain_flow": "chronosml-retrain"}
    assert _flow_names(FLOWS / "drift_flow.py") == {"drift_check_flow": "chronosml-drift-check"}
    retrain = (FLOWS / "retrain_flow.py").read_text(encoding="utf-8")
    drift = (FLOWS / "drift_flow.py").read_text(encoding="utf-8")
    assert "STEP_TASKS" in retrain and "retry_condition_fn" in retrain
    assert "should_retrain" in drift and "retrain_flow(" in drift and "drift.py" in (FLOWS / "core.py").read_text(encoding="utf-8")


def test_core_does_not_import_prefect():
    for node in ast.walk(_tree(FLOWS / "core.py")):
        if isinstance(node, ast.Import):
            assert all(not a.name.startswith("prefect") for a in node.names)
        if isinstance(node, ast.ImportFrom):
            assert not (node.module or "").startswith("prefect")


def test_flow_parameters_cover_the_specification():
    for path, name in ((FLOWS / "retrain_flow.py", "retrain_flow"), (FLOWS / "drift_flow.py", "drift_check_flow")):
        func = next(n for n in ast.walk(_tree(path)) if isinstance(n, ast.FunctionDef) and n.name == name)
        params = {a.arg for a in func.args.args}
        assert {"seed", "tracking_uri", "cosign_mode", "cosign_key", "cosign_public_key"} <= params, name
    retrain = next(n for n in ast.walk(_tree(FLOWS / "retrain_flow.py")) if isinstance(n, ast.FunctionDef)
                   and n.name == "retrain_flow")
    assert {"data_path", "data_version"} <= {a.arg for a in retrain.args.args}
    assert not any("password" in a.arg.lower() for a in retrain.args.args)  # never a stored parameter


def test_prefect_yaml_declares_both_deployments():
    config = yaml.safe_load((FLOWS / "prefect.yaml").read_text(encoding="utf-8"))
    deployments = {d["name"]: d for d in config["deployments"]}
    assert set(deployments) == {"chronosml-retrain", "chronosml-drift-check"}
    expected = {"chronosml-retrain": "retrain_flow.py:retrain_flow", "chronosml-drift-check": "drift_flow.py:drift_check_flow"}
    for name, deployment in deployments.items():
        assert deployment["entrypoint"] == expected[name]
        module, function = deployment["entrypoint"].split(":")
        assert (FLOWS / module).is_file() and function in _flow_names(FLOWS / module)
        assert deployment["work_pool"]["name"] == "chronosml-process"
        assert deployment["parameters"]["cosign_mode"] == "keyless"
    schedules = deployments["chronosml-drift-check"]["schedules"]
    assert schedules and all(s.get("active") is False and s.get("cron") for s in schedules)  # paused
    assert not deployments["chronosml-retrain"]["schedules"]
    assert config["prefect-version"] == _pins(RUNNER / "requirements.txt")["prefect"]
    assert any("prefect.deployments.steps.set_working_directory" in step for step in config["pull"])


def test_runner_requirements_follow_the_pins_of_the_components():
    runner = _pins(RUNNER / "requirements.txt")
    compose = (REPO_ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert runner["prefect"] == re.search(r"prefecthq/prefect:(\d+\.\d+\.\d+)", compose).group(1) == "3.6.25"
    training = _pins(REPO_ROOT / "models" / "training" / "requirements.txt")
    assert "mlflow-skinny" not in runner and "mlflow" in runner  # the full package
    assert runner["mlflow"] == training["mlflow-skinny"]
    for name in ("xgboost", "scikit-learn", "pyyaml"):
        assert runner[name] == training[name], name
    drift = _pins(REPO_ROOT / "mlops" / "drift" / "requirements.txt")
    for name in ("evidently", "numpy", "pandas", "scipy", "httpx"):  # numpy: Evidently needs numpy < 2.1
        assert runner[name] == drift[name], name
    assert runner["cleanlab"] == _pins(REPO_ROOT / "security" / "cleanlab" / "requirements.txt")["cleanlab"]
    assert runner["modelscan"] == _pins(REPO_ROOT / "security" / "modelscan" / "requirements.txt")["modelscan"]


def test_runner_dockerfile_follows_the_specification():
    dockerfile = RUNNER / "Dockerfile"
    assert dockerfile_policy.check(dockerfile) == []
    items = _instructions(dockerfile)
    froms = [args for _, kw, args in items if kw == "FROM"]
    assert froms == ["python:3.12-slim-bookworm"]
    copies = [args.split() for _, kw, args in items if kw == "COPY"]
    cosign = [c for c in copies if c[0].startswith("--from=")]
    assert [c[0] for c in cosign] == ["--from=" + PINNED_IMAGES["cosign"]] and cosign[0][1] == "/ko-app/cosign"
    sources = {c[0] for c in copies if not c[0].startswith("--from=")}
    assert sources == {"mlops/runner/requirements.txt", "data/", "models/", "mlops/", "security/",
                       "infrastructure/ci/run-gate.sh"}
    assert [args for _, kw, args in items if kw == "USER"][-1] == "10001"
    text = dockerfile.read_text(encoding="utf-8")
    assert ":latest" not in text and "mlflow-skinny" not in text and "ADD " not in text
    # Dockerfile.dockerignore (BuildKit) and .dockerignore (policy) hold the same allow-list.
    rules = []
    for name in ("Dockerfile.dockerignore", ".dockerignore"):
        lines = [l.strip() for l in (RUNNER / name).read_text(encoding="utf-8").splitlines()]
        rules.append([l for l in lines if l and not l.startswith("#")])
    assert rules[0] == rules[1] and rules[0][0] == "*"
    assert {"!data/", "!models/", "!mlops/", "!security/", "!infrastructure/ci/run-gate.sh"} <= set(rules[0])
    assert not (REPO_ROOT / ".dockerignore").exists()  # no root .dockerignore is needed


def test_documentation_describes_the_flows():
    text = (REPO_ROOT / "mlops" / "README.md").read_text(encoding="utf-8")
    for needle in ("docker build -f mlops/runner/Dockerfile -t chronosml-runner:local .", "PREFECT_HOME=/tmp/prefect",
                   "sqlite:////tmp/mlflow.db", "chronosml-retrain", "chronosml-drift-check", "prefect.yaml",
                   "lineage.json", "flow run id", "profile ui", "no champion", "SYNTHETIC"):
        assert needle in text, needle
    assert "TODO(measure)" in text or "measure" in text.lower()


# ================================================================== live


def _summary(res):
    """The JSON summary a flow CLI prints on its last CHRONOSML_RESULT line."""
    output = (res.stdout or "") + (res.stderr or "")
    lines = [l for l in output.splitlines() if l.startswith(RESULT_PREFIX)]
    assert lines, "no result line (exit %s):\n%s" % (res.returncode, output[-3000:])
    return json.loads(lines[-1][len(RESULT_PREFIX):])


def _sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _md5(path):
    return hashlib.md5(Path(path).read_bytes(), usedforsecurity=False).hexdigest()  # DVC convention


def _mount(path, target, mode):
    path.chmod(0o777)  # the image runs as uid 10001
    return (path, target, mode)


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

PREFECT_SNAPSHOT = """
import asyncio, json
from prefect import get_client

async def main():
    async with get_client() as client:
        flows = {str(f.id): f.name for f in await client.read_flows()}
        runs = await client.read_flow_runs()
        tasks = await client.read_task_runs()
        print('SNAPSHOT ' + json.dumps({
            'flow_runs': [[str(r.id), flows.get(str(r.flow_id)), r.state.type.value, r.state.name] for r in runs],
            'task_runs': [[t.name, str(t.flow_run_id), t.state.type.value, t.run_count] for t in tasks]}))

asyncio.run(main())
"""


def _snapshot(handle, script):
    res = handle.exec(["python", "-c", script], timeout=300)
    lines = [l for l in (res.stdout or "").splitlines() if l.startswith("SNAPSHOT ")]
    assert res.returncode == 0 and lines, (res.stdout or "")[-2000:] + (res.stderr or "")[-2000:]
    return json.loads(lines[-1][len("SNAPSHOT "):])


@pytest.fixture(scope="module")
def runner_image():
    require_docker()
    return images.build_image(REPO_ROOT, "t079-runner", dockerfile=RUNNER / "Dockerfile")


@pytest.mark.live
def test_live_image_content_and_user(runner_image):
    script = (
        "set -e; id -u; cosign version 2>&1 | grep -i gitversion; bash --version | head -1; "
        "ls /app | tr '\\n' ' '; echo; find /app/infrastructure -type f | tr '\\n' ' '; echo; "
        "ls /app/data | tr '\\n' ' '; echo; "
        "python -c \"import prefect, mlflow, xgboost, sklearn, numpy, evidently, cleanlab; "
        "print(prefect.__version__, mlflow.__version__, xgboost.__version__, sklearn.__version__, numpy.__version__)\"; "
        "python -c \"import mlflow.server, flask; print('full mlflow')\"; modelscan --version"
    )
    res = run(["docker", "run", "--rm", "--label", images.TEST_LABEL, runner_image, "sh", "-c", script], timeout=300)
    assert res.returncode == 0, res.stdout + res.stderr
    lines = res.stdout.splitlines()
    assert lines[0] == "10001"
    pins = _pins(RUNNER / "requirements.txt")
    assert lines[3].split() == sorted(["data", "infrastructure", "mlops", "models", "mlruns", "reports", "security"])
    assert lines[4].split() == ["/app/infrastructure/ci/run-gate.sh"]  # only the gate runner of infrastructure/
    assert not any(name.endswith(".csv") for name in lines[5].split()), "the dataset must not be baked into the image"
    assert lines[6].split() == [pins["prefect"], pins["mlflow"], pins["xgboost"], pins["scikit-learn"], pins["numpy"]]
    assert lines[7].strip() == "full mlflow"  # the server package (Flask) is there: not mlflow-skinny alone
    assert pins["modelscan"] in lines[8]


@pytest.mark.live
def test_live_deployments_register_on_a_prefect_server(runner_image):
    """prefect.yaml registers both deployments on a (local) Prefect server; the drift schedule is paused."""
    api = "http://127.0.0.1:4200/api"
    with images.container(runner_image, args=["sleep", "900"],
                          env={"PREFECT_API_URL": api, "PREFECT_UI_ENABLED": "false"}) as handle:
        started = run(["docker", "exec", "-d", "-e", "PREFECT_HOME=/tmp/prefect-server", handle.name, "sh", "-c",
                       "prefect server start --host 127.0.0.1 --port 4200 > /tmp/server.log 2>&1"], timeout=60)
        assert started.returncode == 0, started.stderr
        health = ("import urllib.request; urllib.request.urlopen('%s/health', timeout=3)" % api)
        deadline, ready = time.monotonic() + 180, False
        while time.monotonic() < deadline and not ready:
            ready = handle.exec(["python", "-c", health], timeout=60).returncode == 0
            time.sleep(2)
        assert ready, handle.exec(["tail", "-20", "/tmp/server.log"]).stdout
        pool = handle.exec(["prefect", "work-pool", "create", "chronosml-process", "--type", "process"], timeout=120)
        assert pool.returncode == 0, pool.stdout + pool.stderr
        deploy = handle.exec(["sh", "-c", "cd /app/mlops/flows && prefect --no-prompt deploy --all"], timeout=300)
        assert deploy.returncode == 0, deploy.stdout[-3000:] + deploy.stderr[-3000:]
        check = (
            "import asyncio, json\nfrom prefect import get_client\n"
            "from prefect.flows import load_flow_from_entrypoint\n"
            "async def main():\n"
            "    async with get_client() as c:\n"
            "        pool = await c.read_work_pool('chronosml-process')\n"
            "        deps = [[d.name, d.work_pool_name, d.entrypoint, [s.active for s in d.schedules]]\n"
            "                for d in await c.read_deployments()]\n"
            "        print('SNAPSHOT ' + json.dumps({'pool_type': pool.type, 'deployments': sorted(deps)}))\n"
            "asyncio.run(main())\n"
            "import os; os.chdir('/app/mlops/flows')\n"
            "print('SNAPSHOT_FLOWS ' + json.dumps([load_flow_from_entrypoint(e).name for e in "
            "('retrain_flow.py:retrain_flow', 'drift_flow.py:drift_check_flow')]))\n")
        res = handle.exec(["python", "-c", check], timeout=300)
        assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-2000:]
        data = json.loads(next(l for l in res.stdout.splitlines() if l.startswith("SNAPSHOT "))[len("SNAPSHOT "):])
        flows = json.loads(next(l for l in res.stdout.splitlines() if l.startswith("SNAPSHOT_FLOWS "))[len("SNAPSHOT_FLOWS "):])
        assert data["pool_type"] == "process"
        assert data["deployments"] == [
            ["chronosml-drift-check", "chronosml-process", "drift_flow.py:drift_check_flow", [False]],
            ["chronosml-retrain", "chronosml-process", "retrain_flow.py:retrain_flow", []]]
        assert flows == ["chronosml-retrain", "chronosml-drift-check"]


@pytest.fixture(scope="module")
def scenario(runner_image, tmp_path_factory):
    """One container for the whole scenario: the sqlite MLflow and the ephemeral Prefect live in /tmp."""
    base = tmp_path_factory.mktemp("t079")
    data, reports, keys = base / "data", base / "reports", base / "keys"
    for folder in (data, reports, keys):
        folder.mkdir()
    gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t079_generate")
    gen.generate(data / "clean.csv", rows=20000, seed=42, fraud_rate=FRAUD_RATE)
    gen.generate(data / "seasonal.csv", rows=4000, seed=44, fraud_rate=FRAUD_RATE, profile="seasonal")
    gen.generate(data / "current_seasonal.csv", rows=3000, seed=45, fraud_rate=FRAUD_RATE, profile="seasonal")
    gen.generate(data / "current_normal.csv", rows=3000, seed=43, fraud_rate=FRAUD_RATE)
    seasonal_body = (data / "seasonal.csv").read_bytes().split(b"\n", 1)[1]
    (data / "clean_and_seasonal.csv").write_bytes((data / "clean.csv").read_bytes() + seasonal_body)
    # A current window with drift AND a broken input: gaps in V3 and negative amounts.
    lines = (data / "current_seasonal.csv").read_text(encoding="utf-8").splitlines()
    header = lines[0].split(",")
    rows = [l.split(",") for l in lines[1:]]
    for row in rows[-60:]:
        row[header.index("V3")] = ""
        row[header.index("Amount")] = "-25.0"
    (data / "current_broken.csv").write_text("\n".join([lines[0]] + [",".join(r) for r in rows]) + "\n", encoding="utf-8")
    # Few trees: a small model is enough for the synthetic data and keeps the run short.
    (data / "params.yaml").write_text(
        "objective: binary:logistic\nmax_depth: 3\neta: 0.3\nn_estimators: 20\nscale_pos_weight: auto\n"
        "eval_metric: aucpr\ntree_method: hist\nnthread: 1\n", encoding="utf-8")
    # The committed policy accepts keyless signatures only. A copy that also accepts key mode lets the
    # demo run offline; the policy hash in approval.json shows which policy decided.
    policy = yaml.safe_load((REPO_ROOT / "security" / "policy" / "promotion.yaml").read_text(encoding="utf-8"))
    policy["signature"]["allowed_modes"] = ["key"]
    (keys / "policy-key.yaml").write_text(yaml.safe_dump(policy), encoding="utf-8")
    env = {"COSIGN_PASSWORD": uuid.uuid4().hex, "PREFECT_HOME": "/tmp/prefect",
           "MLFLOW_TRACKING_URI": "sqlite:////tmp/mlflow.db", "MLFLOW_ARTIFACT_ROOT": "/tmp/mlartifacts"}
    mounts = [_mount(data, "/data", "ro"), _mount(reports, "/app/reports", "rw"), _mount(keys, "/keys", "rw")]
    # T-087: the approval step queries VictoriaMetrics (VM_URL) for firing incident alerts. This one has no
    # ALERTS series, so no incident is firing and the promotion decisions are unchanged.
    vm_name, vm_port = "chronosml-test-vm-" + uuid.uuid4().hex[:10], images.free_port()
    env["VM_URL"] = "http://%s:8428" % vm_name
    with images.network() as net, \
            images.container(PINNED_IMAGES["victoriametrics"], network=net, name=vm_name, ports={8428: vm_port}), \
            images.container(runner_image, args=["sleep", "3000"], env=env, mounts=mounts, network=net) as handle:
        images.wait_http("http://127.0.0.1:%d/health" % vm_port, timeout=120)
        gen_keys = handle.exec(["sh", "-c", "cd /keys && cosign generate-key-pair"], timeout=120)
        assert gen_keys.returncode == 0 and (keys / "cosign.key").is_file(), gen_keys.stdout + gen_keys.stderr
        yield {"handle": handle, "data": data, "reports": reports, "keys": keys, "base": base}


KEY_ARGS = ["--cosign-mode", "key", "--cosign-key", "/keys/cosign.key", "--cosign-public-key", "/keys/cosign.pub"]
POLICY_ARGS = ["--approval-policy", "/keys/policy-key.yaml"]


def _retrain(env, data_file, extra=()):
    res = env["handle"].exec(["python", "-m", "mlops.flows.retrain_flow", "--data-path", "/data/" + data_file,
                              "--params-path", "/data/params.yaml", *extra], timeout=900)
    return res, _summary(res)


def _drift(env, current, extra=()):
    res = env["handle"].exec(
        ["python", "-m", "mlops.flows.drift_flow", "--reference-path", "/data/clean.csv",
         "--current-path", "/data/" + current, "--retrain-data-path", "/data/clean_and_seasonal.csv",
         "--params-path", "/data/params.yaml", *KEY_ARGS, *POLICY_ARGS, *extra], timeout=900)
    return res, _summary(res)


def _lineage_file(env, lineage):
    path = env["reports"] / "pipeline" / lineage["run_id"] / "lineage.json"
    assert path.is_file(), path
    on_disk = json.loads(path.read_text(encoding="utf-8"))
    assert on_disk == lineage  # the flow returns what lineage.json holds
    return path.parent, on_disk


def _check_lineage_basics(env, lineage):
    work, on_disk = _lineage_file(env, lineage)
    train = work / "data" / "train.csv"
    assert on_disk["data_version"] == _md5(train) and on_disk["data_sha256"] == _sha256(train)
    assert on_disk["synthetic_data"] is True and on_disk["decision"] in ("promote", "keep_champion")
    assert on_disk["reasons"], "the decision must come with its reasons"
    assert [s["name"] for s in on_disk["steps"]] == list(st.STEP_NAMES)
    assert on_disk["params"]["n_estimators"] == 20 and on_disk["params"]["seed"] == 42
    assert (work / "evaluation.json").is_file()
    return work, on_disk


def _alias_matches_decision(lineage, snapshot):
    if lineage["decision"] == "promote":
        assert lineage["status"] == "promoted" and lineage["candidate_version"] is not None
        assert snapshot["champion"] == lineage["candidate_version"] == lineage["champion_after"]
    else:
        assert lineage["status"] == "failed"
        assert snapshot["champion"] == lineage["champion_before"] == lineage["champion_after"]


@pytest.mark.live
def test_live_retrain_then_drift_then_gated_retrain(scenario):
    handle = scenario["handle"]

    # --- 1. retrain on clean data: no champion yet, v1 passes the gates and the approval -> champion = 1
    res, first = _retrain(scenario, "clean.csv", [*KEY_ARGS, *POLICY_ARGS, "--data-version", "t079-clean"])
    assert res.returncode == 0 and first["state"] == "Completed", res.stdout[-3000:]
    lineage1 = first["lineage"]
    work1, lineage1 = _check_lineage_basics(scenario, lineage1)
    assert lineage1["run_id"] == first["flow_run_id"], "the lineage run id is the Prefect flow run id"
    assert lineage1["decision"] == "promote" and lineage1["status"] == "promoted", lineage1["reasons"]
    assert lineage1["champion_before"] is None and lineage1["candidate_version"] == "1"
    assert lineage1["champion_after"] == "1"
    assert lineage1["params"]["dataset_version"] == "t079-clean" and lineage1["data_version"] != "t079-clean"
    steps1 = {s["name"]: s for s in lineage1["steps"]}
    assert all(s["status"] == "passed" for s in steps1.values()), steps1
    for step, gate in (("validate_data", "cleanlab"), ("scan_model", "modelscan"), ("sign", "cosign-sign"),
                       ("verify", "verify")):  # the recorded hash is the hash of the report written by the gate
        assert steps1[step]["exit_code"] == 0
        assert steps1[step]["report_sha256"] == _sha256(scenario["reports"] / gate / "report.txt"), gate
    approval = json.loads((work1 / "approval.json").read_text(encoding="utf-8"))
    assert approval["approved"] is True and approval["candidate_version"] == "1"
    evaluation = json.loads((work1 / "evaluation.json").read_text(encoding="utf-8"))
    assert evaluation["passed"] is True and evaluation["champion_present"] is False  # absolute criteria only
    assert evaluation["champion_metrics"] is None and evaluation["candidate_metrics"]
    snapshot1 = _snapshot(handle, MLFLOW_SNAPSHOT)
    assert snapshot1["champion"] == "1"
    tags = snapshot1["versions"]["1"]
    for gate in ("cleanlab", "modelscan", "signature", "evaluation"):
        assert tags["chronosml.gate." + gate] == "passed", tags

    # --- 2. gated promotion: key mode never satisfies the committed policy -> approval denied, alias unchanged
    res, gated = _retrain(scenario, "clean.csv", KEY_ARGS)
    assert res.returncode == 0 and gated["state"] == "Completed", res.stdout[-3000:]
    _, lineage_gated = _check_lineage_basics(scenario, gated["lineage"])
    steps3 = {s["name"]: s for s in lineage_gated["steps"]}
    assert lineage_gated["decision"] == "keep_champion" and lineage_gated["status"] == "failed"
    assert steps3["sign"]["status"] == steps3["verify"]["status"] == "passed"
    assert steps3["request_approval"]["status"] == "failed" and steps3["request_approval"]["exit_code"] == 1
    assert steps3["promote"]["status"] == "skipped"
    assert any("request_approval" in r for r in lineage_gated["reasons"])
    snapshot_gated = _snapshot(handle, MLFLOW_SNAPSHOT)
    assert snapshot_gated["champion"] == "1" == lineage_gated["champion_after"] == lineage_gated["champion_before"]
    assert lineage_gated["candidate_version"] == "2"
    assert snapshot_gated["versions"][lineage_gated["candidate_version"]]["chronosml.stage"] == "rejected"
    approval3 = json.loads((scenario["reports"] / "pipeline" / lineage_gated["run_id"] / "approval.json").read_text(encoding="utf-8"))
    assert approval3["approved"] is False and any("mode" in r for r in approval3["reasons"])

    # --- 3. drift check with a seasonal current window -> drift -> retrain on clean + seasonal data
    res, second = _drift(scenario, "current_seasonal.csv")
    assert res.returncode == 0 and second["state"] == "Completed", res.stdout[-3000:]
    assert second["drift_detected"] is True and second["retrain_triggered"] is True, second["reason"]
    drift_dir = scenario["reports"] / "drift" / second["flow_run_id"]
    summary = json.loads((drift_dir / "summary.json").read_text(encoding="utf-8"))
    assert summary["drift_detected"] is True and summary["data_quality_alerts"] == []
    assert (drift_dir / "report.html").is_file() and (drift_dir / "report.json").is_file()
    flow_record = json.loads((drift_dir / "flow_run.json").read_text(encoding="utf-8"))
    lineage2 = second["retrain_lineage"]
    assert flow_record["retrain_triggered"] is True and flow_record["retrain_run_id"] == lineage2["run_id"]
    work2, lineage2 = _check_lineage_basics(scenario, lineage2)
    assert lineage2["champion_before"] == "1"
    assert lineage2["data_version"] != lineage1["data_version"], "v2 learns from different data"
    assert lineage2["data_path"].endswith("clean_and_seasonal.csv")
    # v2 was scored against the champion on the same test set: both metric sets are in the report
    evaluation2 = json.loads((work2 / "evaluation.json").read_text(encoding="utf-8"))
    assert evaluation2["champion_present"] is True, evaluation2
    assert evaluation2["candidate_metrics"] and evaluation2["champion_metrics"], evaluation2
    assert {c["name"] for c in evaluation2["checks"]} >= {"relative_pr_auc", "relative_recall"}
    steps2 = {s["name"]: s for s in lineage2["steps"]}
    assert steps2["evaluate"]["status"] in ("passed", "failed") and steps2["evaluate"]["report_sha256"] == _sha256(work2 / "evaluation.json")
    snapshot2 = _snapshot(handle, MLFLOW_SNAPSHOT)
    _alias_matches_decision(lineage2, snapshot2)
    if lineage2["decision"] == "promote":
        assert lineage2["candidate_version"] == "3" and all(s["status"] == "passed" for s in steps2.values())
        assert snapshot2["versions"]["1"].get("chronosml.stage") != "rejected"
    else:  # a candidate that is not better than the champion never moves the alias
        assert steps2["promote"]["status"] == "skipped" and lineage2["reasons"]

    # --- 4. no drift, or drift with a data-quality alert: the retraining flow is not triggered
    res, calm = _drift(scenario, "current_normal.csv")
    assert res.returncode == 0 and calm["state"] == "Completed"
    assert calm["drift_detected"] is False and calm["retrain_triggered"] is False
    assert calm["retrain_lineage"] is None and "no drift" in calm["reason"]
    res, broken = _drift(scenario, "current_broken.csv")
    assert res.returncode == 0 and broken["state"] == "Completed"
    broken_summary = json.loads((scenario["reports"] / "drift" / broken["flow_run_id"] / "summary.json").read_text(encoding="utf-8"))
    assert broken_summary["data_quality_alerts"], "the broken window must raise data-quality alerts"
    assert broken["retrain_triggered"] is False and broken["retrain_lineage"] is None
    assert "data-quality" in broken["reason"]
    assert _snapshot(handle, MLFLOW_SNAPSHOT)["champion"] == snapshot2["champion"]

    # --- 5. registry down: only the registry steps are retried, the training and the gates run once
    res, down = _retrain(scenario, "clean.csv", [*KEY_ARGS, *POLICY_ARGS, "--tracking-uri", "sqlite:////nonexistent/t079/mlflow.db"])
    assert res.returncode == 0 and down["state"] == "Completed", res.stdout[-3000:]
    steps4 = {s["name"]: s for s in down["lineage"]["steps"]}
    assert down["lineage"]["decision"] == "keep_champion" and steps4["evaluate"]["status"] == "failed"
    assert steps4["register_candidate"]["status"] == steps4["sign"]["status"] == "skipped"

    # --- 6. Prefect: every flow run Completed, the failed steps show as failed tasks, gates were not retried
    prefect = _snapshot(handle, PREFECT_SNAPSHOT)
    runs = {r[0]: r for r in prefect["flow_runs"]}
    assert prefect["flow_runs"] and all(r[2] == "COMPLETED" and r[3] == "Completed" for r in prefect["flow_runs"]), prefect["flow_runs"]
    retrain_ids = {first["flow_run_id"], lineage2["run_id"], lineage_gated["run_id"], down["lineage"]["run_id"]}
    drift_ids = {second["flow_run_id"], calm["flow_run_id"], broken["flow_run_id"]}
    assert {i for i in runs if runs[i][1] == "chronosml-retrain"} == retrain_ids
    assert {i for i in runs if runs[i][1] == "chronosml-drift-check"} == drift_ids
    tasks = prefect["task_runs"]

    def task(flow_run_id, step):
        found = [t for t in tasks if t[1] == flow_run_id and t[0].startswith(step + "-")]
        assert len(found) == 1, (step, found)
        return found[0]

    approval_task = task(lineage_gated["run_id"], "request_approval")
    assert approval_task[2] == "FAILED" and approval_task[3] == 1  # a gate verdict is never retried
    assert task(lineage_gated["run_id"], "sign")[2] == "COMPLETED"
    evaluate_task = task(down["lineage"]["run_id"], "evaluate")
    assert evaluate_task[2] == "FAILED" and evaluate_task[3] == 1 + core.RETRIES  # the registry step was retried
    assert task(down["lineage"]["run_id"], "validate_data")[3] == 1 and task(down["lineage"]["run_id"], "train")[3] == 1
    assert all(task(first["flow_run_id"], step)[2] == "COMPLETED" for step in st.STEP_NAMES)
    assert not any(t[0].startswith("promote-") and t[1] == lineage_gated["run_id"] for t in tasks)  # skipped, never started
