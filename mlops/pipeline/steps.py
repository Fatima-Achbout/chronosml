"""Pipeline steps. Each step takes a Context and returns a StepResult; it never raises for an
expected failure. Any failure stops the later steps and leaves the champion unchanged
(CONTRACT section 7). Commands are argv lists run through the injected runner (no shell).
All data is SYNTHETIC.
"""
import importlib.util
import json
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import registry as reg
from .lineage import md5_file, sha256_file

PASSED, FAILED, SKIPPED = "passed", "failed", "skipped"
STEP_NAMES = ("prepare_clean_data", "validate_data", "train", "evaluate", "register_candidate",
              "scan_model", "sign", "verify", "request_approval", "promote")
METRIC_KEYS = ("pr_auc", "recall", "precision")
# Gate command (run-gate.sh argument) of each gate step, named in the failure reason of the lineage.
GATE_NAMES = {"validate_data": "cleanlab", "scan_model": "modelscan", "sign": "cosign-sign", "verify": "verify"}


class StepError(Exception):
    """A step cannot run (bad or missing configuration). Reported as a failed step."""


@dataclass
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


def run_command(argv, cwd=None, timeout=None, env=None):
    """Default runner: run an argv list without a shell. `env` (a full environment) is optional."""
    check_argv(argv)
    try:
        done = subprocess.run(argv, cwd=cwd, shell=False, capture_output=True, text=True,
                              timeout=timeout, check=False, env=env)
    except OSError as exc:
        return CommandResult(127, "", "command not found or not executable: %s" % exc)
    except subprocess.TimeoutExpired:
        return CommandResult(124, "", "timeout after %s s" % timeout)
    return CommandResult(done.returncode, done.stdout or "", done.stderr or "")


def check_argv(argv):
    if (not isinstance(argv, (list, tuple)) or not argv
            or not all(isinstance(item, str) and item for item in argv)):
        raise StepError("a command must be a non-empty list of strings (argv), not a shell string")
    return list(argv)


def load_promotion_evaluate(root):
    path = Path(root) / "mlops" / "promotion" / "evaluate.py"
    spec = importlib.util.spec_from_file_location("chronosml_promotion_evaluate", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@dataclass
class Context:
    root: Path
    config: dict
    runner: object
    registry: object
    record: object
    values: dict
    work_dir: Path
    promotion: object = None
    criteria: dict = None
    candidate_metrics: dict = None
    champion_metrics: dict = None
    evaluation_passed: bool = False
    approval_exit: int = None
    gates: dict = field(default_factory=dict)  # gate name -> (passed|failed, report sha256)

    def argv(self, key):
        template = (self.config.get("commands") or {}).get(key)
        if template is None:
            raise StepError("command '%s' is not configured" % key)
        try:
            return [item.format(**self.values) for item in check_argv(template)]
        except (KeyError, IndexError) as exc:
            raise StepError("command '%s' uses an unknown placeholder: %s" % (key, exc)) from exc

    def run(self, key):
        argv = self.argv(key)
        try:
            return self.runner(argv, cwd=str(self.root))
        except Exception as exc:  # a missing program or runner error blocks the step
            return CommandResult(None, "", "%s: %s" % (type(exc).__name__, exc))

    def report_path(self, key):
        template = (self.config.get("reports") or {}).get(key)
        if not template:
            return None
        path = Path(template.format(**self.values))
        return path if path.is_absolute() else self.root / path

    def tag_gate(self, name, status, sha):
        """Remember a gate result and write its tags once the candidate version exists."""
        self.gates[name] = (status, sha)
        version = self.record.candidate_version
        if version is not None:
            self.registry.set_tags(version, _gate_tags(name, status, sha))


def _gate_tags(name, status, sha):
    tags = {reg.GATE_TAG % name: status}
    if sha:
        tags[reg.GATE_REPORT_TAG % name] = sha
    return tags


def _fail(name, reason, exit_code=None, sha=None, transient=False):
    return StepResult(name, FAILED, exit_code, sha, reason, transient)


@dataclass
class StepResult:
    name: str
    status: str
    exit_code: int = None
    report_sha256: str = None
    reason: str = None
    # True when the failure came from the registry (infrastructure), not from a gate or a rule.
    # Only such failures may be retried by the Prefect flow (mlops/flows/retrain_flow.py).
    transient: bool = False

    @property
    def ok(self):
        return self.status == PASSED


def _command_step(ctx, name, key, require_files=()):
    """Run one command; pass only on exit code 0 and when the expected files exist."""
    try:
        result = ctx.run(key)
    except StepError as exc:
        return _fail(name, str(exc))
    if result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        return _fail(name, "%s exited with %s%s" % (key, result.returncode, ": " + detail[-1] if detail else ""),
                     result.returncode)
    missing = [str(p) for p in require_files if not Path(p).is_file()]
    if missing:
        return _fail(name, "expected output missing: %s" % ", ".join(missing), result.returncode)
    return StepResult(name, PASSED, result.returncode)


def _gate_step(ctx, name, report_key):
    """Run a gate command. Pass needs exit code 0 AND a report file (fail closed)."""
    try:
        result = ctx.run(name)
        report = ctx.report_path(report_key)
    except StepError as exc:
        return _fail(name, str(exc))
    sha = sha256_file(report) if report is not None else None
    if result.returncode != 0:
        return _fail(name, "%s gate exited with %s" % (GATE_NAMES.get(name, name), result.returncode),
                     result.returncode, sha)
    if sha is None:
        return _fail(name, "gate exited 0 but its report is missing (fail closed)", result.returncode)
    return StepResult(name, PASSED, result.returncode, sha)



def prepare_clean_data(ctx):
    """Validate and split the dataset with data/prepare.py.

    The training split is the data the model learns from, so after a successful split the lineage
    identifies it: data_version = md5 and data_sha256 = sha256 of train.csv. These are the hashes the
    cleanlab gate reports for the same file (security/policy/approve.py compares them) and the value
    passed to train.py --data-version. The dataset itself stays in params (dataset_*).
    """
    result = _command_step(ctx, "prepare_clean_data", "prepare",
                           [ctx.values["train_csv"], ctx.values["test_csv"]])
    if result.ok:
        train_csv = ctx.values["train_csv"]
        ctx.record.data_version = md5_file(train_csv)
        ctx.record.data_sha256 = sha256_file(train_csv)
        ctx.values["data_version"] = ctx.record.data_version
    return result


def validate_data(ctx):
    """Run the data gate (cleanlab) on the training split; record exit code and report sha256."""
    result = _gate_step(ctx, "validate_data", "validate_data")
    ctx.gates["cleanlab"] = (PASSED if result.ok else FAILED, result.report_sha256)
    return result


def train(ctx):
    """Train the candidate with models/training/train.py (no MLflow registration here)."""
    model_dir = Path(ctx.values["model_dir"])
    return _command_step(ctx, "train", "train", [model_dir / "model.json", model_dir / "metadata.json"])


def _metrics_from(stdout, label):
    try:
        data = json.loads(stdout)
    except (TypeError, ValueError) as exc:
        raise StepError("%s metrics are not valid JSON: %s" % (label, exc)) from exc
    if not isinstance(data, dict):
        raise StepError("%s metrics must be a JSON object" % label)
    return {key: data.get(key) for key in METRIC_KEYS}


def _score(ctx, key, label):
    result = ctx.run(key)
    if result.returncode != 0:
        raise StepError("%s evaluation exited with %s" % (label, result.returncode))
    return _metrics_from(result.stdout, label)


def evaluate(ctx):
    """Score candidate and champion on the SAME test set, then apply mlops/promotion/evaluate.py."""
    name = "evaluate"
    try:
        ctx.record.champion_before = ctx.registry.champion_version()
        ctx.candidate_metrics = _score(ctx, "evaluate_candidate", "candidate")
        ctx.champion_metrics = None
        if ctx.record.champion_before is not None:
            ctx.registry.download_model(ctx.record.champion_before, ctx.values["champion_dir"])
            ctx.champion_metrics = _score(ctx, "evaluate_champion", "champion")
        outcome = ctx.promotion.compare(ctx.candidate_metrics, ctx.champion_metrics, ctx.criteria)
        report = Path(ctx.values["evaluation_report"])
        report.parent.mkdir(parents=True, exist_ok=True)
        ctx.promotion.write_report(report, outcome, ctx.candidate_metrics, ctx.champion_metrics,
                                   ctx.criteria, ctx.values["generated_at"])
    except (StepError, reg.RegistryError) as exc:
        ctx.evaluation_passed = False
        ctx.tag_gate("evaluation", FAILED, None)
        return _fail(name, str(exc), transient=isinstance(exc, reg.RegistryError))
    sha = sha256_file(report)
    ctx.evaluation_passed = outcome.passed
    ctx.tag_gate("evaluation", PASSED if outcome.passed else FAILED, sha)
    if not outcome.passed:
        return _fail(name, "; ".join(outcome.reasons) or "evaluation failed", 0, sha)
    return StepResult(name, PASSED, 0, sha)


def register_candidate(ctx):
    """Register the artifact as a candidate version (tag chronosml.stage=candidate, no alias)."""
    name = "register_candidate"
    try:
        # A retry after a partial failure reuses the version already created (no duplicate version).
        version = ctx.record.candidate_version
        if version is None:
            version = ctx.registry.register(ctx.values["model_dir"], {"run_id": ctx.record.run_id})
            ctx.record.candidate_version = str(version)
            ctx.values["candidate_version"] = str(version)
        for gate, (status, sha) in ctx.gates.items():
            ctx.registry.set_tags(str(version), _gate_tags(gate, status, sha))
    except reg.RegistryError as exc:
        return _fail(name, str(exc), transient=True)
    return StepResult(name, PASSED)


def scan_model(ctx):
    """Run the modelscan gate on the model artifact."""
    result = _gate_step(ctx, "scan_model", "scan_model")
    ctx.tag_gate("modelscan", PASSED if result.ok else FAILED, result.report_sha256)
    return result


def sign(ctx):
    """Sign the model artifact with the cosign-sign gate (--model)."""
    result = _gate_step(ctx, "sign", "sign")
    if not result.ok:
        ctx.tag_gate("signature", FAILED, result.report_sha256)
    return result


def verify(ctx):
    """Verify the signature with the verify gate (--model); the signature tag records the result."""
    result = _gate_step(ctx, "verify", "verify")
    ctx.tag_gate("signature", PASSED if result.ok else FAILED, result.report_sha256)
    return result


def request_approval(ctx):
    """Ask the E3 policy command for approval. Its exit code decides (0 approves).

    The policy reads lineage.json, so the record is written (with the steps so far) before the call.
    """
    try:
        ctx.record.write(ctx.values["lineage"])
    except (OSError, KeyError) as exc:
        return _fail("request_approval", "cannot write the lineage the approval reads: %s" % exc)
    result = _gate_approval(ctx)
    ctx.approval_exit = result.exit_code
    return result


def _gate_approval(ctx):
    name = "request_approval"
    try:
        run = ctx.run("approve")
        report = ctx.report_path("approve")
    except StepError as exc:
        return _fail(name, str(exc))
    sha = sha256_file(report) if report is not None else None
    if run.returncode != 0:
        return _fail(name, "approval exited with %s" % run.returncode, run.returncode, sha)
    return StepResult(name, PASSED, 0, sha)


def promote(ctx):
    """Move the alias champion to the candidate: only when evaluation passed AND approval exited 0."""
    name = "promote"
    version = ctx.record.candidate_version
    if not ctx.evaluation_passed or ctx.approval_exit != 0 or version is None:
        return _fail(name, "promotion refused: evaluation passed=%s, approval exit=%s, candidate=%s"
                     % (ctx.evaluation_passed, ctx.approval_exit, version))
    try:
        previous = ctx.registry.champion_version()
        if previous == version:  # a retry after the alias already moved: keep the recorded previous champion
            previous = ctx.record.champion_before
        ctx.record.champion_before = previous
        if previous is not None and previous != version:
            ctx.registry.set_tags(version, {reg.TAG_PREVIOUS: previous})
        ctx.registry.set_champion(version)
        if ctx.registry.champion_version() != version:
            return _fail(name, "alias champion does not point to version %s after the move" % version)
    except reg.RegistryError as exc:
        return _fail(name, str(exc), transient=True)
    return StepResult(name, PASSED)


STEP_FUNCTIONS = {
    "prepare_clean_data": prepare_clean_data, "validate_data": validate_data, "train": train,
    "evaluate": evaluate, "register_candidate": register_candidate, "scan_model": scan_model,
    "sign": sign, "verify": verify, "request_approval": request_approval, "promote": promote,
}
