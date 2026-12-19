# mlops/flows

Owner: Engineer 2. Prefect flows of the retraining cycle (project.txt section 14 Sprint 4 tasks 3 and 5, [ADR-0003](../../docs/decisions/0003-ml-orchestration-prefect-vs-argo-workflows.md)). All data is SYNTHETIC; the flows compute every metric, drift score and gate result from the run and commit none of them. How to run them: [../README.md](../README.md).

| File | Content |
|---|---|
| `retrain_flow.py` | Flow `chronosml-retrain`: one Prefect task per step of `mlops/pipeline`, lineage returned |
| `drift_flow.py` | Flow `chronosml-drift-check`: `mlops/drift`, then the retraining flow when it is warranted |
| `core.py` | Logic without Prefect (pipeline configuration from the parameters, cosign environment, command runner, retry exceptions, the retrain decision); testable on the host |
| `prefect.yaml` | Deployments of both flows in the process work pool `chronosml-process`; the drift schedule is paused |

## chronosml-retrain

Parameters: `data_path`, `data_version` (label recorded in the lineage until the split exists, for example a DVC revision), `seed`, `tracking_uri` (default: `MLFLOW_TRACKING_URI`), `cosign_mode` (`keyless` or `key`), `cosign_key`, `cosign_public_key`, `params_path`, `output_dir`, `approval_policy`, `artifact_root`, `root`.

The `request_approval` task reads env `VM_URL` (VictoriaMetrics) for the incident freeze of [ADR-0019](../../docs/decisions/0019-promotion-freeze-during-incident.md): set it in the worker environment, otherwise every candidate is denied with `incident check unavailable`. The retraining flow always promotes a new candidate (`rollback` false), so it is frozen while an incident alert fires or `CHRONOSML_PROMOTION_FREEZE=true`.

Task per step, in order: `prepare_clean_data`, `validate_data`, `train`, `evaluate`, `register_candidate`, `scan_model`, `sign`, `verify`, `request_approval`, `promote`.

| Step kind | Retries | Why |
|---|---|---|
| `evaluate`, `register_candidate`, `promote` | 2 retries, 5 s apart, only when the step reports a registry failure (`StepResult.transient`) | the registry is infrastructure; the steps are safe to repeat (a retry reuses the version already created) |
| `prepare_clean_data`, `validate_data`, `train`, `scan_model`, `sign`, `verify`, `request_approval` | none | a data gate, a model gate, a signature check or the approval that fails is a verdict, not a transient error |
| `evaluate` failing the criteria | none | the metrics are a verdict; only a registry error is retried |

After the retries, the flow records the final result of each step in the lineage and stops at the first failure. The returned value is the lineage dictionary, equal to `reports/pipeline/<run id>/lineage.json`; the Prefect flow run id is the `run_id`.

The flow ends `Completed` even when a gate blocks the candidate: the pipeline ran to its decision (`keep_champion`) and the failed task run shows where it stopped. A parameter error (no tracking URI, a missing key, a bad seed) raises before any step and fails the flow run. The pipeline contract (CONTRACT section 7) is about the alias, not about the Prefect state: whatever the state, the alias `champion` moves only after evaluation and approval.

## chronosml-drift-check

Parameters: `reference_path`, `current_path` (CSV or events JSONL), `retrain_data_path`, `thresholds_path`, `data_version`, `output_dir` (default `reports/drift/<flow run id>`), and the parameters of the retraining flow.

The flow runs `mlops/drift/drift.py` (exit code 2 fails the task), reads `summary.json` and calls `core.should_retrain`:

| `drift_detected` | data-quality alerts | Retraining |
|---|---|---|
| true | none | yes (subflow `chronosml-retrain` on `retrain_data_path`) |
| true | one or more | no (a broken input is not a retraining candidate) |
| false | any | no |
| unreadable summary | | no |

`flow_run.json` in the drift output folder records whether the retraining was triggered and its run id.

## Deployments

`prefect.yaml` is used from this folder inside the runner image (`prefect --no-prompt deploy --all`, see [../README.md](../README.md)). Entrypoints are relative to this folder; the pull step sets the working directory to `/app/mlops/flows`. The work pool is created with `prefect work-pool create chronosml-process --type process`.

## Tests

`python -m pytest tests/ml/test_t079_prefect_flow.py`: host tests for `core.py`, the Dockerfile pins and `prefect.yaml`; live tests that register the deployments on a local Prefect server and run both flows in the runner image.
