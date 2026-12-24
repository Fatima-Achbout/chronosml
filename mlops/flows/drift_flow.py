"""Prefect flow 'chronosml-drift-check': run the drift monitor, retrain only when it is warranted.

    python -m mlops.flows.drift_flow --reference-path /data/clean.csv --current-path /data/current.csv \
        --retrain-data-path /data/clean_and_current.csv --tracking-uri sqlite:////tmp/mlflow.db

The flow runs mlops/drift/drift.py (EvidentlyAI) on the reference dataset and the current window, then
calls the flow 'chronosml-retrain' as a subflow if, and only if, drift_detected is true and the current
window has no data-quality alert (core.should_retrain). A data-quality alert never triggers a
retraining, even when drift is also detected. The promotion rules stay those of the retraining flow:
the candidate is compared with the champion on the same test set and needs the gates and the approval.
When VM_URL is set, the drift gauges are pushed to VictoriaMetrics (dashboard ML lifecycle, alert DriftDetected).
All data is SYNTHETIC.
"""
import argparse
import json
import os
import sys
import uuid
from pathlib import Path
from typing import Optional

from prefect import flow, get_run_logger, task
from prefect.cache_policies import NONE as NO_CACHE
from prefect.runtime import flow_run

from mlops.flows import core
from mlops.flows.retrain_flow import RESULT_PREFIX, retrain_flow
from mlops.pipeline import steps as st

FLOW_NAME = "chronosml-drift-check"
DRIFT_TIMEOUT_SECONDS = 1800


@task(name="drift-check", cache_policy=NO_CACHE, retries=0)
def run_drift_check(root: str, argv: list, out_dir: str) -> dict:
    """Run the drift monitor and return its summary.json. Exit code 2 (bad input) fails the task."""
    logger = get_run_logger()
    result = st.run_command(argv, cwd=root, timeout=DRIFT_TIMEOUT_SECONDS)
    logger.info("drift monitor exited with %s: %s", result.returncode, (result.stdout or "").strip()[-300:])
    if result.returncode != 0:
        tail = (result.stderr or "").strip().splitlines()
        raise RuntimeError("drift monitor exited with %s%s" % (result.returncode, ": " + tail[-1] if tail else ""))
    try:
        with open(Path(out_dir) / "summary.json", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, ValueError) as exc:
        raise RuntimeError("drift monitor wrote no readable summary.json: %s" % exc) from exc


@flow(name=FLOW_NAME)
def drift_check_flow(reference_path: str, current_path: str, retrain_data_path: str,
                     thresholds_path: Optional[str] = None, data_version: Optional[str] = None,
                     output_dir: Optional[str] = None, seed: int = 42,
                     tracking_uri: Optional[str] = None, cosign_mode: str = "keyless",
                     cosign_key: Optional[str] = None, cosign_public_key: Optional[str] = None,
                     params_path: Optional[str] = None, approval_policy: Optional[str] = None,
                     artifact_root: Optional[str] = None, root: Optional[str] = None) -> dict:
    """Compare `current_path` (CSV or events JSONL) with `reference_path` and retrain on drift.

    retrain_data_path: the data the retraining learns from (for example the reference plus the new
    legitimate profile). thresholds_path: drift thresholds (default mlops/drift/thresholds.yaml).
    output_dir: where the drift reports go (default reports/drift/<flow run id>). The other parameters
    are those of the retraining flow.
    """
    logger = get_run_logger()
    root_path = core.resolve_root(root)
    run_id = str(flow_run.id or uuid.uuid4())
    out_dir = root_path / (output_dir or "reports/drift/%s" % run_id)  # an absolute output_dir stays as is
    argv = core.drift_argv(root_path, reference_path, current_path, out_dir, thresholds_path, data_version)
    summary = run_drift_check(str(root_path), argv, str(out_dir))
    logger.info(core.push_drift_metrics(summary, root_path, os.environ.get("VM_URL")))
    retrain, reason = core.should_retrain(summary)
    logger.info("drift_detected=%s, data_quality_alerts=%d, retrain=%s: %s", summary.get("drift_detected"),
                len(summary.get("data_quality_alerts") or []), retrain, reason)
    lineage = None
    if retrain:
        lineage = retrain_flow(
            data_path=retrain_data_path, seed=seed, tracking_uri=tracking_uri, cosign_mode=cosign_mode,
            cosign_key=cosign_key, cosign_public_key=cosign_public_key, params_path=params_path,
            approval_policy=approval_policy, artifact_root=artifact_root, root=str(root_path))
    result = {"flow_run_id": run_id, "drift_dir": str(out_dir), "drift": summary,
              "retrain_triggered": retrain, "reason": reason, "retrain_lineage": lineage}
    with open(out_dir / "flow_run.json", "w", encoding="utf-8", newline="\n") as handle:
        json.dump({"flow_run_id": run_id, "retrain_triggered": retrain, "reason": reason,
                   "retrain_run_id": lineage["run_id"] if lineage else None,
                   "decision": lineage["decision"] if lineage else None, "synthetic_data": True},
                  handle, indent=2, sort_keys=True)
        handle.write("\n")
    return result


def build_parser():
    parser = argparse.ArgumentParser(description="Run the ChronosML drift-check flow (SYNTHETIC data).")
    parser.add_argument("--reference-path", required=True, help="reference CSV (the training dataset)")
    parser.add_argument("--current-path", required=True, help="current window: CSV or events JSONL")
    parser.add_argument("--retrain-data-path", required=True, help="CSV the retraining learns from")
    parser.add_argument("--thresholds-path", help="drift thresholds YAML (default mlops/drift/thresholds.yaml)")
    parser.add_argument("--data-version", help="identifier of the reference dataset (default: its md5)")
    parser.add_argument("--output-dir", help="drift report directory (default reports/drift/<flow run id>)")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--tracking-uri", help="MLflow tracking URI (default: env MLFLOW_TRACKING_URI)")
    parser.add_argument("--cosign-mode", default="keyless", choices=core.COSIGN_MODES)
    parser.add_argument("--cosign-key", help="cosign private key file (key mode; the password is COSIGN_PASSWORD)")
    parser.add_argument("--cosign-public-key", help="cosign public key file (key mode)")
    parser.add_argument("--params-path", help="XGBoost parameters YAML (default models/training/params.v2.yaml)")
    parser.add_argument("--approval-policy", help="policy file for security/policy/approve.py")
    parser.add_argument("--artifact-root", help="MLflow artifact root of a new experiment (default env MLFLOW_ARTIFACT_ROOT)")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    state = drift_check_flow(
        reference_path=args.reference_path, current_path=args.current_path,
        retrain_data_path=args.retrain_data_path, thresholds_path=args.thresholds_path,
        data_version=args.data_version, output_dir=args.output_dir, seed=args.seed,
        tracking_uri=args.tracking_uri, cosign_mode=args.cosign_mode, cosign_key=args.cosign_key,
        cosign_public_key=args.cosign_public_key, params_path=args.params_path,
        approval_policy=args.approval_policy, artifact_root=args.artifact_root, return_state=True)
    summary = {"flow": FLOW_NAME, "flow_run_id": str(state.state_details.flow_run_id),
               "state": state.name, "state_type": state.type.value}
    if state.is_completed():
        result = state.result()
        summary.update(drift_detected=result["drift"]["drift_detected"], reason=result["reason"],
                       retrain_triggered=result["retrain_triggered"], drift_dir=result["drift_dir"],
                       retrain_lineage=result["retrain_lineage"])
    else:
        summary["error"] = str(state.result(raise_on_failure=False))
    print(RESULT_PREFIX + json.dumps(summary, sort_keys=True))
    return 0 if state.is_completed() else 1


if __name__ == "__main__":
    sys.exit(main())
