"""Logic of the Prefect flows that does not need Prefect (importable and testable on the host).

The flows themselves are mlops/flows/retrain_flow.py and mlops/flows/drift_flow.py. Here live the
pipeline configuration built from the flow parameters, the environment of the gate commands (cosign
mode and keys), the command runner, the exceptions that tell Prefect whether a failed step may be
retried, and the rule that decides whether a drift check triggers a retraining. All data is SYNTHETIC.
"""
import importlib.util
import os
import sys
import time
from pathlib import Path

from mlops.pipeline import blocked_metric as bm
from mlops.pipeline import pipeline as pl
from mlops.pipeline import steps as st

COSIGN_MODES = ("keyless", "key")
# Steps that talk to the model registry (infrastructure). Only these are retried by the flow, and only
# when the step reports a registry failure (StepResult.transient). A gate, a rule or a metric
# comparison that fails is a verdict, never retried.
INFRA_STEPS = ("evaluate", "register_candidate", "promote")
RETRIES = 2
RETRY_DELAY_SECONDS = 5
COMMAND_TIMEOUT_SECONDS = 3600
APPROVAL_FLAG = "--policy"


class FlowConfigError(ValueError):
    """A flow parameter is missing or invalid. The flow stops before any step runs (fail closed)."""


class StepFailed(Exception):
    """A pipeline step failed. Carries the StepResult the pipeline records in the lineage."""

    def __init__(self, result):
        super().__init__("%s: %s" % (result.name, result.reason))
        self.result = result


class TransientStepFailed(StepFailed):
    """A step failed because the registry failed: Prefect may retry the task."""


def resolve_root(root=None):
    """Repository root: the argument, else $CHRONOSML_ROOT, else two levels above mlops/flows."""
    return Path(root or os.environ.get("CHRONOSML_ROOT") or Path(__file__).resolve().parents[2])


def build_config(data_path, data_version=None, seed=42, params_path=None, output_dir=None,
                 approval_policy=None, config_path=pl.DEFAULT_CONFIG):
    """Return the pipeline configuration (mlops/pipeline/pipeline.yaml) with the flow parameters applied.

    Relative paths are relative to the repository root, like every path of pipeline.yaml.
    """
    if not data_path or not str(data_path).strip():
        raise FlowConfigError("data_path is required")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise FlowConfigError("seed must be an integer >= 0")
    config = pl.load_config(config_path)
    config["paths"]["dataset"] = str(data_path)
    config["seed"] = seed
    if data_version is not None and str(data_version).strip():
        config["dataset_version"] = str(data_version).strip()
    if params_path:
        config["paths"]["params"] = str(params_path)
    if output_dir:
        config["paths"]["work_dir"] = str(output_dir)
    if approval_policy:
        if not Path(approval_policy).is_file():
            raise FlowConfigError("approval_policy %s is not a file" % approval_policy)
        config["commands"]["approve"] = list(config["commands"]["approve"]) + [APPROVAL_FLAG, str(approval_policy)]
    return config


def gate_env(mode, key=None, public_key=None, base=None):
    """Environment of the gate commands (cosign-sign.sh, verify.sh, ...).

    keyless (default): the CI mode, it needs a GitHub OIDC token. key: the local and offline mode, it
    needs the private key, the public key and COSIGN_PASSWORD in the environment of the process (the
    password is never a flow parameter, so Prefect never stores it).
    """
    if mode not in COSIGN_MODES:
        raise FlowConfigError("cosign_mode must be one of %s, got %r" % (", ".join(COSIGN_MODES), mode))
    env = dict(os.environ if base is None else base)
    env["COSIGN_MODE"] = mode
    if mode == "key":
        for label, value in (("cosign_key", key), ("cosign_public_key", public_key)):
            if not value or not Path(value).is_file():
                raise FlowConfigError("cosign key mode needs %s to be an existing file (got %r)" % (label, value))
        if not env.get("COSIGN_PASSWORD"):
            raise FlowConfigError("cosign key mode needs COSIGN_PASSWORD in the environment of the process")
        env["COSIGN_KEY"] = str(key)
        env["COSIGN_PUBLIC_KEY"] = str(public_key)
    return env


def make_runner(env, log=None, timeout=COMMAND_TIMEOUT_SECONDS):
    """Return the command runner of the pipeline: argv list in, CommandResult out, no shell.

    `log(message)` receives one line per command (the argv without the output) and its exit code.
    """
    def runner(argv, cwd=None):
        result = st.run_command(argv, cwd=cwd, timeout=timeout, env=env)
        if log is not None:
            log("command %s exited with %s" % (" ".join(argv[:4]) + (" ..." if len(argv) > 4 else ""),
                                               result.returncode))
        return result

    return runner


def run_pipeline_step(run, name):
    """Execute one step of a PipelineRun. Returns the StepResult when it passed, else raises.

    The result is NOT recorded here: the flow records the final result once, after the retries.
    """
    result = run.execute(name)
    if result.ok:
        return result
    raise (TransientStepFailed if result.transient else StepFailed)(result)


def failure_result(name, error):
    """The StepResult to record for a task that ended in an exception."""
    if isinstance(error, StepFailed):
        return error.result
    return st.StepResult(name, st.FAILED, None, None, "%s: %s" % (type(error).__name__, error))


def lineage_path(root, work_dir, run_id):
    """Where the pipeline writes lineage.json for `run_id` (work_dir is relative to root unless absolute)."""
    return Path(root) / (work_dir or "reports/pipeline") / run_id / "lineage.json"


def should_retrain(summary):
    """Return (retrain, reason) for a summary.json of mlops/drift.

    Retrain only when drift is detected and there is no data-quality alert: a broken input is never a
    retraining candidate (mlops/drift/README.md). An unreadable summary never triggers a retraining.
    """
    if not isinstance(summary, dict):
        return False, "the drift summary is not a JSON object (no retraining)"
    drift, alerts = summary.get("drift_detected"), summary.get("data_quality_alerts")
    if not isinstance(drift, bool) or not isinstance(alerts, list):
        return False, "the drift summary lacks drift_detected or data_quality_alerts (no retraining)"
    if alerts:
        return False, "data-quality alert(s) in the current window: %s (no retraining)" % ", ".join(
            sorted({str(a.get("rule")) if isinstance(a, dict) else str(a) for a in alerts}))
    if not drift:
        return False, "no drift detected (no retraining)"
    return True, "drift detected and no data-quality alert"


def push_drift_metrics(summary, root, vm_url, post=None):
    """Push the drift gauges of `summary` to VictoriaMetrics for Grafana and the alert DriftDetected.

    Returns a readable note. A failed push is reported and never changes the retraining decision.
    `post(url, payload)` is injectable and returns the HTTP status.
    """
    if not vm_url:
        return "drift metrics not pushed: VM_URL is not set"
    spec = importlib.util.spec_from_file_location("chronosml_drift_policy",
                                                  Path(root) / "mlops" / "drift" / "policy.py")
    policy = importlib.util.module_from_spec(spec)
    url = vm_url.rstrip("/") + bm.IMPORT_PATH
    try:
        spec.loader.exec_module(policy)
        status = (post or bm._http_post)(url, policy.push_payload(summary, int(time.time() * 1000)))
    except Exception as exc:  # noqa: BLE001 - monitoring only
        return "drift metrics not pushed to %s: %s" % (url, exc)
    if not 200 <= int(status) < 300:
        return "drift metrics not pushed: %s answered HTTP %s" % (url, status)
    return "drift metrics pushed to %s" % url


def drift_argv(root, reference, current, out_dir, thresholds=None, data_version=None):
    """argv of the drift monitor (mlops/drift/drift.py) run with the interpreter of the flow."""
    if not reference or not current:
        raise FlowConfigError("reference_path and current_path are required")
    argv = [sys.executable, str(Path(root) / "mlops" / "drift" / "drift.py"),
            "--reference", str(reference), "--current", str(current), "--out", str(out_dir)]
    if thresholds:
        argv += ["--thresholds", str(thresholds)]
    if data_version:
        argv += ["--data-version", str(data_version)]
    return argv
