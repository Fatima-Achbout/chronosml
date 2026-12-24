"""Prefect flow 'chronosml-retrain': the retraining pipeline of mlops/pipeline, one task per step.

    python -m mlops.flows.retrain_flow --data-path /data/clean.csv --tracking-uri sqlite:////tmp/mlflow.db

Each step of the pipeline (prepare, data gate, train, evaluate, register, modelscan, sign, verify,
approval, promote) runs as a Prefect task. Only the steps that talk to the model registry are retried
(core.INFRA_STEPS), and only on a registry failure: a gate or a rule that fails is a verdict and is
never retried. The first failed step stops the later ones (recorded as skipped), the alias champion
stays where it is (CONTRACT section 7) and the flow still ends Completed with decision keep_champion;
the failed task run shows the block in Prefect. The flow returns the lineage (the content of
lineage.json). With no champion yet, a candidate that reaches the absolute criteria of
mlops/promotion/criteria.yaml and the approval of security/policy/approve.py becomes the first
champion. All data is SYNTHETIC.
"""
import argparse
import json
import os
import sys
import uuid
from typing import Optional

from prefect import flow, get_run_logger, task
from prefect.cache_policies import NONE as NO_CACHE
from prefect.runtime import flow_run

from mlops.flows import core
from mlops.pipeline import pipeline as pl
from mlops.pipeline import registry as reg
from mlops.pipeline import steps as st

FLOW_NAME = "chronosml-retrain"
RESULT_PREFIX = "CHRONOSML_RESULT "


def _retry_transient(task_obj, task_run, state):
    """retry_condition_fn: retry only a failure reported as transient (registry down)."""
    try:
        error = state.result(raise_on_failure=False)
    except Exception:  # noqa: BLE001 - unreadable state: do not retry
        return False
    return isinstance(error, core.TransientStepFailed)


def _step_task(name):
    infra = name in core.INFRA_STEPS
    options = {"name": name, "cache_policy": NO_CACHE}
    if infra:
        options.update(retries=core.RETRIES, retry_delay_seconds=core.RETRY_DELAY_SECONDS,
                       retry_condition_fn=_retry_transient)
    return task(**options)(core.run_pipeline_step)


STEP_TASKS = {name: _step_task(name) for name in st.STEP_NAMES}


def _outcome(name, state):
    """The StepResult to record for the final state of a step task."""
    if state.is_completed():
        return state.result()
    return core.failure_result(name, state.result(raise_on_failure=False))


@flow(name=FLOW_NAME)
def retrain_flow(data_path: str, data_version: Optional[str] = None, seed: int = 42,
                 tracking_uri: Optional[str] = None, cosign_mode: str = "keyless",
                 cosign_key: Optional[str] = None, cosign_public_key: Optional[str] = None,
                 params_path: Optional[str] = None, output_dir: Optional[str] = None,
                 approval_policy: Optional[str] = None, artifact_root: Optional[str] = None,
                 root: Optional[str] = None) -> dict:
    """Retrain on `data_path` (a CSV with the columns of data/schema.json) and return the lineage.

    data_version: label of the dataset (a DVC revision or md5) recorded in the lineage until the split
    exists; the lineage then identifies the training split by its hash. tracking_uri: MLflow tracking
    and registry (default: env MLFLOW_TRACKING_URI). cosign_mode: keyless (CI) or key (local; needs
    cosign_key, cosign_public_key and COSIGN_PASSWORD in the environment). approval_policy: policy file
    for security/policy/approve.py (default: security/policy/promotion.yaml, which accepts keyless
    signatures only). output_dir: work directory of the run (default reports/pipeline).
    """
    logger = get_run_logger()
    uri = tracking_uri or os.environ.get("MLFLOW_TRACKING_URI", "")
    if not uri:
        raise core.FlowConfigError("tracking_uri is required (or the environment variable MLFLOW_TRACKING_URI)")
    root_path = core.resolve_root(root)
    config = core.build_config(data_path, data_version, seed, params_path, output_dir, approval_policy)
    env = core.gate_env(cosign_mode, cosign_key, cosign_public_key)
    run_id = str(flow_run.id or uuid.uuid4())
    registry = reg.MlflowRegistry(uri, artifact_location=artifact_root)
    run = pl.PipelineRun(root_path, config, registry, runner=core.make_runner(env, log=logger.info),
                         run_id=run_id)
    logger.info("pipeline run %s on %s (SYNTHETIC data), champion before: %s",
                run_id, data_path, run.record.champion_before)
    for name in st.STEP_NAMES:
        if run.failed:
            run.skip(name)
            continue
        state = STEP_TASKS[name](run, name, return_state=True)
        run.record_result(name, _outcome(name, state))
    record = run.finish()
    logger.info("decision %s, candidate %s, champion after %s: %s", record.decision, record.candidate_version,
                record.champion_after, "; ".join(record.reasons))
    return record.to_dict()


def build_parser():
    parser = argparse.ArgumentParser(description="Run the ChronosML retraining flow (SYNTHETIC data).")
    parser.add_argument("--data-path", required=True, help="training CSV (relative paths: from the repository root)")
    parser.add_argument("--data-version", help="dataset label recorded in the lineage (DVC revision or md5)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--tracking-uri", help="MLflow tracking URI (default: env MLFLOW_TRACKING_URI)")
    parser.add_argument("--cosign-mode", default="keyless", choices=core.COSIGN_MODES)
    parser.add_argument("--cosign-key", help="cosign private key file (key mode; the password is COSIGN_PASSWORD)")
    parser.add_argument("--cosign-public-key", help="cosign public key file (key mode)")
    parser.add_argument("--params-path", help="XGBoost parameters YAML (default models/training/params.v2.yaml)")
    parser.add_argument("--output-dir", help="work directory of the run (default reports/pipeline)")
    parser.add_argument("--approval-policy", help="policy file for security/policy/approve.py")
    parser.add_argument("--artifact-root", help="MLflow artifact root of a new experiment (default env MLFLOW_ARTIFACT_ROOT)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    state = retrain_flow(
        data_path=args.data_path, data_version=args.data_version, seed=args.seed,
        tracking_uri=args.tracking_uri, cosign_mode=args.cosign_mode, cosign_key=args.cosign_key,
        cosign_public_key=args.cosign_public_key, params_path=args.params_path,
        output_dir=args.output_dir, approval_policy=args.approval_policy,
        artifact_root=args.artifact_root, return_state=True)
    summary = {"flow": FLOW_NAME, "flow_run_id": str(state.state_details.flow_run_id),
               "state": state.name, "state_type": state.type.value}
    if state.is_completed():
        lineage = state.result()
        summary["lineage"] = lineage
        summary["lineage_path"] = str(core.lineage_path(
            core.resolve_root(), args.output_dir or "reports/pipeline", lineage["run_id"]))
    else:
        summary["error"] = str(state.result(raise_on_failure=False))
    print(RESULT_PREFIX + json.dumps(summary, sort_keys=True))
    return 0 if state.is_completed() else 1


if __name__ == "__main__":
    sys.exit(main())
