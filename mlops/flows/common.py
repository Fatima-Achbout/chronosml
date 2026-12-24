"""Pure helpers of the Prefect flows (no Prefect import, host testable). Data is SYNTHETIC.

The flows (retrain_flow.py, drift_flow.py) call these; the decisions live here so that they can be
tested without Prefect: the retrain trigger rule, the cosign environment and the pipeline config.
"""
import csv
import os
from pathlib import Path

from mlops.pipeline import pipeline as pl
from mlops.pipeline import steps as st
from mlops.pipeline.lineage import md5_file

ROOT = Path(os.environ.get("CHRONOSML_ROOT") or Path(__file__).resolve().parents[2])
DEFAULT_DATA_PATH = "data/creditcard.csv"
DEFAULT_PARAMS_PATH = "models/training/params.v2.yaml"
DEFAULT_WORK_DIR = "reports/pipeline"
DEFAULT_DRIFT_DIR = "reports/drift"
COSIGN_MODES = ("keyless", "key")

# Steps that talk to the model registry (infrastructure). Only these are retried by the flow, and only
# when the step reports a registry failure (StepResult.transient). Gates (validate_data, scan_model,
# sign, verify, request_approval), data preparation and training are never retried: a gate that
# said no must not be run again until it says yes.
INFRA_STEPS = ("evaluate", "register_candidate", "promote")
RETRIES = 2
RETRY_DELAY_SECONDS = 2


def resolve(path, root=ROOT):
    """Absolute path of `path` (relative paths are relative to the repository or image root)."""
    path = Path(path)
    return path if path.is_absolute() else Path(root) / path


def build_config(root=ROOT, data_path=DEFAULT_DATA_PATH, data_version=None, seed=42,
                 params_path=DEFAULT_PARAMS_PATH, work_dir=None, approval_policy=None):
    """The pipeline config (mlops/pipeline/pipeline.yaml) with the flow parameters applied."""
    config = pl.load_config(Path(root) / "mlops" / "pipeline" / "pipeline.yaml")
    config["paths"]["dataset"] = str(data_path)
    config["paths"]["params"] = str(params_path)
    config["paths"]["work_dir"] = str(work_dir or DEFAULT_WORK_DIR)
    config["seed"] = int(seed)
    if data_version:
        config["dataset_version"] = str(data_version)
    elif str(data_path) != DEFAULT_DATA_PATH:
        # The DVC file describes data/creditcard.csv only: any other file is identified by its md5.
        config["dataset_version"] = md5_file(resolve(data_path, root))
    if approval_policy:
        config["commands"]["approve"] = list(config["commands"]["approve"]) + ["--policy", str(approval_policy)]
    return config


def build_env(base_env=None, tracking_uri=None, cosign_mode="keyless", cosign_key=None, cosign_public_key=None):
    """Environment of the commands the pipeline runs. Raises ValueError for an unusable cosign setup.

    Keys are paths to files. The key password is never a parameter: COSIGN_PASSWORD is read from the
    environment of the process by cosign-sign.sh, which blocks (exit 2) when it is missing.
    """
    if cosign_mode not in COSIGN_MODES:
        raise ValueError("cosign_mode must be one of %s, got %r" % (", ".join(COSIGN_MODES), cosign_mode))
    if cosign_mode == "key" and not (cosign_key and cosign_public_key):
        raise ValueError("cosign_mode=key needs cosign_key (private key file) and cosign_public_key")
    env = dict(os.environ if base_env is None else base_env)
    env["COSIGN_MODE"] = cosign_mode
    if cosign_mode == "key":
        env["COSIGN_KEY"] = str(cosign_key)
        env["COSIGN_PUBLIC_KEY"] = str(cosign_public_key)
    if tracking_uri:
        env["MLFLOW_TRACKING_URI"] = str(tracking_uri)
    return env


def make_runner(env):
    """Command runner for the pipeline: argv list, no shell, the given environment."""
    def runner(argv, cwd=None):
        return st.run_command(argv, cwd=cwd, env=env)
    return runner


def should_retrain(summary):
    """(bool, reason): retrain only when drift is detected AND there is no data-quality alert.

    A data-quality alert means the input is broken, so retraining on it would learn from broken data.
    Anything unexpected in the summary means no retraining (fail closed).
    """
    if not isinstance(summary, dict):
        return False, "the drift summary is not a JSON object"
    drift = summary.get("drift_detected")
    alerts = summary.get("data_quality_alerts")
    if not isinstance(drift, bool) or not isinstance(alerts, list):
        return False, "the drift summary lacks a boolean drift_detected or a data_quality_alerts list"
    if alerts:
        rules = sorted({str(a.get("rule", "?")) if isinstance(a, dict) else "?" for a in alerts})
        return False, "data-quality alert (%s): the input is not trusted, no retraining" % ", ".join(rules)
    if not drift:
        return False, "no drift detected"
    return True, "drift detected and no data-quality alert"


def combine_csv(reference, current, out):
    """Write reference rows then current rows (same header required) to `out`; return the row count."""
    rows = 0
    with open(out, "w", encoding="utf-8", newline="") as target:
        writer = csv.writer(target, lineterminator="\n")
        header = None
        for source in (reference, current):
            with open(source, encoding="utf-8", newline="") as handle:
                reader = csv.reader(handle)
                first = next(reader, None)
                if first is None:
                    raise ValueError("%s is empty" % source)
                if header is None:
                    header = first
                    writer.writerow(header)
                elif first != header:
                    raise ValueError("%s has another header than the reference" % source)
                for row in reader:
                    writer.writerow(row)
                    rows += 1
    return rows
