"""T-074: retraining pipeline steps, registry abstraction and lineage (mlops/pipeline).

Host test: stdlib, pytest and PyYAML only. Heavy work (training, gates, approval) is replaced by a
fake runner that receives argv lists; the registry is InMemoryRegistry. No data is real: the
metrics below are fixtures, not measurements.
"""
import copy
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from mlops.pipeline import lineage as lin
from mlops.pipeline import pipeline as pl
from mlops.pipeline import registry as reg
from mlops.pipeline import steps as st
from tests._lib.paths import REPO_ROOT

CANDIDATE_OK = {"pr_auc": 0.9, "recall": 0.85, "precision": 0.8}
CANDIDATE_BAD = {"pr_auc": 0.3, "recall": 0.2, "precision": 0.2}
CHAMPION = {"pr_auc": 0.85, "recall": 0.8, "precision": 0.8}

GATE_REPORT = {"cleanlab": "validate_data", "modelscan": "scan_model", "cosign-sign": "sign", "verify": "verify"}
ORDER = list(st.STEP_NAMES)
# failure case -> (fake runner kind that fails, step that must be recorded as failed)
FAILURES = {
    "data gate exit 1": ("cleanlab", "validate_data", 1),
    "training error": ("train", "train", 1),
    "modelscan 1": ("modelscan", "scan_model", 1),
    "signing 1": ("cosign-sign", "sign", 1),
    "verify 1": ("verify", "verify", 1),
    "approval 1": ("approve", "request_approval", 1),
    "approval 2": ("approve", "request_approval", 2),
}


class FakeRunner:
    """Records argv lists and fakes the side effects of each command. No subprocess is started."""

    def __init__(self, config, candidate=CANDIDATE_OK, exits=None, raises=None, no_report=()):
        self.config = config
        self.candidate = candidate
        self.exits = dict(exits or {})
        self.raises = dict(raises or {})
        self.no_report = set(no_report)
        self.calls = []
        self.kinds = []

    @staticmethod
    def classify(argv):
        if argv[1].endswith("prepare.py"):
            return "prepare"
        if argv[1].endswith("train.py"):
            return "train"
        if argv[1].endswith("approve.py"):
            return "approve"
        if argv[1].endswith("evaluate.py"):
            model = argv[argv.index("--model") + 1]
            return "evaluate_champion" if Path(model).name == "champion" else "evaluate_candidate"
        if argv[1].endswith("run-gate.sh"):
            return argv[2]
        raise AssertionError("unexpected command %r" % (argv,))

    def __call__(self, argv, cwd=None):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        kind = self.classify(argv)
        self.calls.append(list(argv))
        self.kinds.append(kind)
        if kind in self.raises:
            raise self.raises[kind]
        code = self.exits.get(kind, 0)
        if code != 0:
            return st.CommandResult(code, "", "%s failed" % kind)
        stdout = ""
        arg = lambda flag: Path(argv[argv.index(flag) + 1])  # noqa: E731
        if kind == "prepare":
            out = arg("--out-dir")
            out.mkdir(parents=True, exist_ok=True)
            (out / "train.csv").write_text("a\n", encoding="utf-8")
            (out / "test.csv").write_text("a\n", encoding="utf-8")
        elif kind == "train":
            out = arg("--out")
            out.mkdir(parents=True, exist_ok=True)
            (out / "model.json").write_text("{}", encoding="utf-8")
            (out / "metadata.json").write_text("{}", encoding="utf-8")
        elif kind == "evaluate_candidate":
            stdout = json.dumps(dict(self.candidate, dataset="SYNTHETIC"))
        elif kind == "evaluate_champion":
            stdout = json.dumps(CHAMPION)
        elif kind == "approve":
            arg("--out").write_text("{\"approved\": true}", encoding="utf-8")
        elif kind in GATE_REPORT and kind not in self.no_report:
            report = Path(self.config["reports"][GATE_REPORT[kind]])
            report.parent.mkdir(parents=True, exist_ok=True)
            report.write_text("report of %s" % kind, encoding="utf-8")
        return st.CommandResult(0, stdout, "")


@pytest.fixture
def config(tmp_path):
    cfg = copy.deepcopy(pl.load_config())
    cfg["paths"]["work_dir"] = str(tmp_path / "work")
    for key, name in (("validate_data", "cleanlab"), ("scan_model", "modelscan"),
                      ("sign", "cosign-sign"), ("verify", "verify")):
        cfg["reports"][key] = str(tmp_path / "reports" / name / "report.txt")
    cfg["reports"]["approve"] = "{approval_record}"
    return cfg


@pytest.fixture
def registry(tmp_path):
    champion_dir = tmp_path / "champion-src"
    champion_dir.mkdir()
    (champion_dir / "model.json").write_text("{}", encoding="utf-8")
    registry = reg.InMemoryRegistry()
    registry.add_version(champion_dir, {reg.TAG_STAGE: "candidate"}, champion=True)
    return registry


def run(config, registry, **runner_kwargs):
    runner = FakeRunner(config, **runner_kwargs)
    record = pl.run_pipeline(REPO_ROOT, config, registry, runner=runner, run_id="run-1", git_sha="abc123")
    lineage_path = Path(config["paths"]["work_dir"]) / "run-1" / "lineage.json"
    return runner, record, json.loads(lineage_path.read_text(encoding="utf-8"))


def step_status(data):
    return {s["name"]: s for s in data["steps"]}


def test_happy_path_promotes(config, registry):
    runner, record, data = run(config, registry)
    assert record.status == "promoted" and data["status"] == "promoted"
    assert all(s["status"] == "passed" for s in data["steps"])
    assert [s["name"] for s in data["steps"]] == ORDER
    assert registry.alias[reg.ALIAS] == "2"
    assert registry.alias_moves == [("1", "2")]
    tags = registry.versions["2"]["tags"]
    assert tags[reg.TAG_STAGE] == "candidate"
    assert tags[reg.TAG_PREVIOUS] == "1"
    for gate in ("cleanlab", "modelscan", "evaluation", "signature"):
        assert tags[reg.GATE_TAG % gate] == "passed"
        assert len(tags[reg.GATE_REPORT_TAG % gate]) == 64
    assert data["champion_before"] == "1" and data["champion_after"] == "2"
    assert data["candidate_version"] == "2" and data["decision"] == "promote"
    assert data["git_sha"] == "abc123" and data["synthetic_data"] is True
    assert len(registry.lineage_logged) == 1
    assert runner.kinds == ["prepare", "cleanlab", "train", "evaluate_candidate", "evaluate_champion",
                            "modelscan", "cosign-sign", "verify", "approve"]


def test_happy_path_without_champion(config, tmp_path):
    registry = reg.InMemoryRegistry()
    runner, record, data = run(config, registry)
    assert data["status"] == "promoted" and registry.alias[reg.ALIAS] == "1"
    assert data["champion_before"] is None and data["champion_after"] == "1"
    assert "evaluate_champion" not in runner.kinds
    assert reg.TAG_PREVIOUS not in registry.versions["1"]["tags"]


def test_lineage_json_keys(config, registry):
    _, _, data = run(config, registry)
    assert tuple(sorted(data)) == tuple(sorted(lin.LINEAGE_KEYS))
    assert data["run_id"] == "run-1"
    assert data["started_at"].endswith("Z") and data["finished_at"].endswith("Z")
    assert data["data_path"] == config["paths"]["dataset"]
    assert len(data["data_version"]) == 32  # DVC md5 of data/creditcard.csv.dvc
    assert data["params"]["seed"] == 42
    for step in data["steps"]:
        assert set(step) == set(lin.STEP_KEYS)
    by_name = step_status(data)
    for gate_step in ("validate_data", "scan_model", "sign", "verify", "evaluate"):
        assert by_name[gate_step]["exit_code"] == 0
        assert len(by_name[gate_step]["report_sha256"]) == 64
    assert by_name["request_approval"]["exit_code"] == 0


@pytest.mark.parametrize("case", sorted(FAILURES))
def test_failure_keeps_champion_and_skips_later_steps(config, registry, case):
    kind, failed_step, code = FAILURES[case]
    runner, record, data = run(config, registry, exits={kind: code})
    assert registry.alias[reg.ALIAS] == "1" and registry.alias_moves == []
    assert data["status"] == "failed" and data["decision"] == "keep_champion"
    assert data["champion_before"] == "1" and data["champion_after"] == "1"
    by_name = step_status(data)
    index = ORDER.index(failed_step)
    for name in ORDER[:index]:
        assert by_name[name]["status"] == "passed"
    assert by_name[failed_step]["status"] == "failed"
    assert by_name[failed_step]["exit_code"] == code
    for name in ORDER[index + 1:]:
        assert by_name[name]["status"] == "skipped"
    assert any(failed_step in reason for reason in data["reasons"])
    assert kind in runner.kinds and runner.kinds[-1] == kind  # nothing ran after the failure
    if failed_step in ("scan_model", "sign", "verify", "request_approval"):
        assert data["candidate_version"] == "2"
        assert registry.versions["2"]["tags"][reg.TAG_STAGE] == "rejected"
    if failed_step == "verify":
        assert registry.versions["2"]["tags"][reg.GATE_TAG % "signature"] == "failed"
    if failed_step == "scan_model":
        assert registry.versions["2"]["tags"][reg.GATE_TAG % "modelscan"] == "failed"


def test_evaluation_failure(config, registry):
    runner, _, data = run(config, registry, candidate=CANDIDATE_BAD)
    by_name = step_status(data)
    assert by_name["evaluate"]["status"] == "failed" and by_name["evaluate"]["report_sha256"]
    assert by_name["register_candidate"]["status"] == "skipped"
    assert registry.alias[reg.ALIAS] == "1" and registry.alias_moves == []
    assert data["candidate_version"] is None and data["status"] == "failed"
    assert "approve" not in runner.kinds and "modelscan" not in runner.kinds
    assert any("absolute_pr_auc" in reason for reason in data["reasons"])


def test_evaluation_command_failure(config, registry):
    _, _, data = run(config, registry, exits={"evaluate_candidate": 1})
    assert step_status(data)["evaluate"]["status"] == "failed"
    assert registry.alias[reg.ALIAS] == "1"


def test_approval_command_missing(config, registry):
    # the program cannot be started
    _, _, data = run(config, registry, raises={"approve": FileNotFoundError("approve.py")})
    by_name = step_status(data)
    assert by_name["request_approval"]["status"] == "failed" and by_name["promote"]["status"] == "skipped"
    assert registry.alias[reg.ALIAS] == "1" and registry.alias_moves == []
    # the command is not configured at all
    del config["commands"]["approve"]
    runner, _, data = run(config, registry)
    by_name = step_status(data)
    assert by_name["request_approval"]["status"] == "failed"
    assert "not configured" in by_name["request_approval"]["reason"]
    assert "approve" not in runner.kinds
    assert registry.alias[reg.ALIAS] == "1" and data["status"] == "failed"


def test_gate_without_report_fails_closed(config, registry):
    _, _, data = run(config, registry, no_report={"cleanlab"})
    by_name = step_status(data)
    assert by_name["validate_data"]["status"] == "failed"
    assert by_name["validate_data"]["exit_code"] == 0
    assert registry.alias_moves == []


def test_unexpected_exception_fails_closed(config, registry):
    registry.fail["set_champion"] = reg.RegistryError("registry down")
    _, _, data = run(config, registry)
    assert step_status(data)["promote"]["status"] == "failed"
    assert registry.alias[reg.ALIAS] == "1" and data["status"] == "failed"


def test_promote_refuses_without_evaluation_or_approval(registry):
    record = SimpleNamespace(candidate_version="2", champion_before=None)
    for passed, approval in ((False, 0), (True, 1), (True, None)):
        ctx = SimpleNamespace(record=record, registry=registry, evaluation_passed=passed, approval_exit=approval)
        assert st.promote(ctx).status == st.FAILED
    assert registry.alias_moves == [] and registry.alias[reg.ALIAS] == "1"


def test_commands_are_argv_lists(config):
    commands = config["commands"]
    assert set(commands) >= {"prepare", "validate_data", "train", "evaluate_candidate", "evaluate_champion",
                             "scan_model", "sign", "verify", "approve"}
    for argv in commands.values():
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
    assert commands["validate_data"][:5] == ["bash", "infrastructure/ci/run-gate.sh", "cleanlab", "--data", "{train_csv}"]
    assert commands["verify"][:5] == ["bash", "infrastructure/ci/run-gate.sh", "verify", "--model", "{model_dir}"]
    assert commands["sign"][2:5] == ["cosign-sign", "--model", "{model_dir}"]
    assert commands["scan_model"][2] == "modelscan"
    assert commands["approve"][:2] == ["python", "security/policy/approve.py"]
    assert commands["train"][1] == "models/training/train.py"
    assert commands["prepare"][1] == "data/prepare.py"
    assert commands["prepare"][-2:] == ["--split-mode", "time"]  # never evaluate on the past


def test_shell_strings_are_rejected(tmp_path):
    with pytest.raises(st.StepError):
        st.run_command("echo hello")
    with pytest.raises(st.StepError):
        st.check_argv([])
    bad = tmp_path / "bad.yaml"
    bad.write_text("paths: {dataset: a, dvc_file: b, params: c, criteria: d, work_dir: e}\n"
                   "commands: {train: 'python train.py'}\n", encoding="utf-8")
    with pytest.raises(pl.ConfigError):
        pl.load_config(bad)


def test_every_runner_call_is_an_argv_list(config, registry):
    runner, _, _ = run(config, registry)
    assert runner.calls and all(isinstance(c, list) for c in runner.calls)
    assert all("{" not in item for call in runner.calls for item in call)  # placeholders all filled


def test_mlflow_registry_uses_client_lazily():
    class Version:
        version = 7

    class Client:
        def __init__(self):
            self.calls = []

        def __getattr__(self, name):
            def call(*args, **kwargs):
                self.calls.append((name, args, kwargs))
                if name == "create_model_version":
                    return Version()
                if name == "get_model_version_by_alias":
                    return Version()
                if name == "create_run":
                    return SimpleNamespace(info=SimpleNamespace(run_id="r1"))
                if name == "get_experiment_by_name":
                    return SimpleNamespace(experiment_id="e1")
            return call

    client = Client()
    registry = reg.MlflowRegistry("http://mlflow.invalid", client=client)
    assert client.calls == []  # nothing is contacted at construction
    assert registry.register("some/dir", {}) == "7"
    registry.set_tags("7", {"chronosml.gate.modelscan": "passed"})
    registry.set_champion("7")
    assert registry.champion_version() == "7"
    registry.log_lineage("lineage.json")
    names = [c[0] for c in client.calls]
    assert "set_registered_model_alias" in names and "set_model_version_tag" in names
    alias_call = [c for c in client.calls if c[0] == "set_registered_model_alias"][0]
    assert alias_call[1] == (reg.MODEL_NAME, "champion", "7")
    with pytest.raises(reg.RegistryError):
        reg.MlflowRegistry("")
