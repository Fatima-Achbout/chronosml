# mlops/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

The model lifecycle: data and model versioning, tracking, drift detection, retraining, promotion and the demo scenarios. All data is SYNTHETIC. Drift scores and run results are computed by code and written to `reports/` (gitignored). No value in this README is a measurement; each run produces its own numbers, and the documents of the evidence pack keep `TODO(measure)` placeholders until an operator fills them from a real run.

## Planned layout

- `dvc`: DVC configuration against MinIO.
- `mlflow`: tracking and registry integration.
- `drift`: drift detection against a reference window.
- `monitoring`: model and data metrics exposed for dashboards.
- `promotion`: quality criteria and promotion decision.
- `pipeline`: retraining steps (prepare, check, train, evaluate, register).
- `flows`: Prefect flows (`chronosml-retrain`, `chronosml-drift-check`) and their deployments (`prefect.yaml`).
- `runner`: the MLOps runner image that runs the flows.
- `demo`: scripts and expected outputs for the demo scenarios: scenario 2 (`scenario2.py`, drift, retraining and gated promotion, [demo/README.md](demo/README.md)) and scenario 3 (forecast lead time).

The platform side (MLflow and Prefect Helm chart) is owned by Engineer 1 in `infrastructure/`.

## Promotion path

[PROMOTION.md](PROMOTION.md) describes the path from training output to candidate and champion (tags, alias, validation points VP-1 to VP-7, failure rule). Conventions: [ADR-0016](../docs/decisions/0016-model-promotion-conventions.md).

Initial champion rule: when the registry has no champion (no version holds the alias `champion`), a candidate that reaches the absolute criteria of [promotion/criteria.yaml](promotion/criteria.yaml) and receives the approval of `security/policy/approve.py` becomes the champion. There is no champion to compare with, so the relative criteria do not apply. From the second version on, a candidate must also stay within the tolerances of the champion on the same test set.

## Prefect flows

Two flows, both run by the runner image, both with one Prefect task per pipeline step:

| Flow | File | What it does |
|---|---|---|
| `chronosml-retrain` | `flows/retrain_flow.py` | The ten steps of [pipeline](pipeline/README.md): prepare, data gate, train, evaluate against the champion, register, modelscan, sign, verify, approval, promote. Returns the lineage (the content of `lineage.json`). |
| `chronosml-drift-check` | `flows/drift_flow.py` | Runs `mlops/drift` (EvidentlyAI) on a reference dataset and a current window, then calls `chronosml-retrain` as a subflow only when `drift_detected` is true and the window has no data-quality alert. |

Rules of the flows ([flows/README.md](flows/README.md) has the details):

- Only the steps that talk to the model registry (`evaluate`, `register_candidate`, `promote`) are retried, and only when the registry failed. A gate (data check, modelscan, signing, verification, approval) or an evaluation that fails is a verdict and is never retried.
- The first failed step stops the later ones (recorded as `skipped`), the alias `champion` does not move, and a registered candidate is tagged `chronosml.stage=rejected`. The failed task run is visible in Prefect; the flow run itself ends `Completed` with `decision: keep_champion` in the lineage, because the pipeline ran to a decision. A bad parameter (for example a missing key file) fails the flow run.
- The Prefect flow run id is the `run_id` of the lineage, so a Prefect run and its `lineage.json` can be matched.
- Parameters: data path (`data_path`) and a dataset label for the lineage (`data_version`, for example a DVC revision or md5), `seed`, MLflow `tracking_uri`, `cosign_mode` (`keyless` or `key`) with `cosign_key` and `cosign_public_key`, and optional `params_path` (XGBoost parameters), `output_dir` and `approval_policy`. The key password is read from the environment variable `COSIGN_PASSWORD` and is never a parameter, so Prefect never stores it.
- `keyless` is the CI mode (it needs a GitHub OIDC token). `key` is for local and offline runs. The committed policy `security/policy/promotion.yaml` accepts keyless signatures only, so a key-mode candidate is denied unless `approval_policy` points to a policy file that also allows `key` (the `policy_sha256` of `approval.json` shows which policy decided).

## Runner image

`mlops/runner/Dockerfile` builds from the repository root (the allow-list is in `mlops/runner/Dockerfile.dockerignore`, so no root `.dockerignore` is needed):

```bash
docker build -f mlops/runner/Dockerfile -t chronosml-runner:local .
```

It holds Prefect 3.6.25 (the version of the Compose `prefect` image), the full MLflow client, XGBoost, scikit-learn, Evidently, cleanlab, modelscan, the cosign binary and bash, with the code of `data/`, `models/`, `mlops/`, `security/` and `infrastructure/ci/run-gate.sh` under `/app`. It runs as user 10001; only `/app/reports` and `/app/mlruns` are writable. Pins are in `mlops/runner/requirements.txt`; numpy is the version of `mlops/drift` because Evidently 0.4.40 needs numpy below 2.1.

## Running locally (ephemeral Prefect, sqlite MLflow)

The image needs no server: a flow run started with `python -m` uses a temporary Prefect server whose files live in `PREFECT_HOME=/tmp/prefect` inside the container. MLflow uses a sqlite file in `/tmp`. Both disappear with the container, so run the flows in one container when they must share the registry (the second flow compares with the champion of the first).

```bash
# 1. a long-lived container (mount a folder with the CSV files and a folder for the output)
docker run -d --name chronosml-runner \
  -e PREFECT_HOME=/tmp/prefect \
  -e MLFLOW_TRACKING_URI=sqlite:////tmp/mlflow.db -e MLFLOW_ARTIFACT_ROOT=/tmp/mlartifacts \
  -e COSIGN_PASSWORD=<password of the demo key> \
  -v "$PWD/demo-data:/data:ro" -v "$PWD/demo-out:/app/reports" -v "$PWD/demo-keys:/keys" \
  chronosml-runner:local sleep infinity

# 2. generate SYNTHETIC data (any host with numpy), or use your own CSV with the columns of data/schema.json
python data/generate_dataset.py --rows 20000 --seed 42 --fraud-rate 0.01 --out demo-data/clean.csv

# 3. a demo key pair (key mode); never commit it
docker exec -w /keys chronosml-runner cosign generate-key-pair

# 4. retrain: the first version becomes champion when the gates and the approval pass
docker exec chronosml-runner python -m mlops.flows.retrain_flow --data-path /data/clean.csv \
  --cosign-mode key --cosign-key /keys/cosign.key --cosign-public-key /keys/cosign.pub \
  --approval-policy /keys/policy-key.yaml

# 5. drift check on a current window; retrains on /data/clean_and_seasonal.csv when drift is detected
docker exec chronosml-runner python -m mlops.flows.drift_flow --reference-path /data/clean.csv \
  --current-path /data/current.csv --retrain-data-path /data/clean_and_seasonal.csv \
  --cosign-mode key --cosign-key /keys/cosign.key --cosign-public-key /keys/cosign.pub \
  --approval-policy /keys/policy-key.yaml

docker rm -f chronosml-runner
```

`/keys/policy-key.yaml` is a copy of `security/policy/promotion.yaml` with `signature.allowed_modes: [key]`; create it before step 4. Relative paths are relative to `/app`. Each command prints one line `CHRONOSML_RESULT {...}` with the flow run id, the state and the lineage (or the drift decision). `tests/ml/test_t079_prefect_flow.py` is a complete, runnable example of this sequence (data generation, keys, policy copy, both flows, checks).

The sqlite store creates `/app/mlruns` even when the artifacts go to `MLFLOW_ARTIFACT_ROOT`; the image provides that folder for user 10001. With an MLflow server (`MLFLOW_TRACKING_URI=http://mlflow:5000`) nothing is written locally.

## Registering the deployments on the Compose Prefect server (profile ui)

The Compose `prefect` service belongs to the profile `ui`, listens on 127.0.0.1:4200 and joins the network `chronosml` (CONTRACT section 1). `flows/prefect.yaml` declares one deployment per flow in a process work pool. The schedule of the drift check exists and is paused (`active: false`); the retraining has no schedule.

```bash
docker compose --profile ui up -d --wait prefect
docker run --rm --network chronosml -e PREFECT_API_URL=http://prefect:4200/api chronosml-runner:local \
  sh -c "prefect work-pool create chronosml-process --type process && cd /app/mlops/flows && prefect --no-prompt deploy --all"
# a worker that runs the flows in the runner image (keep it running while flows are scheduled)
docker run -d --name chronosml-worker --network chronosml -e PREFECT_API_URL=http://prefect:4200/api \
  -e MLFLOW_TRACKING_URI=<tracking uri> chronosml-runner:local prefect worker start --pool chronosml-process
```

Activate the drift schedule in the Prefect UI (deployment `chronosml-drift-check`) once a current window is available. The default parameters of the deployments point to `/app/data/creditcard.csv` (pull it with `mlops/dvc` first) and to a window file; set the real values in the run parameters.

## Scenario 2 demo script

`mlops/demo/scenario2.py` (wrapper `mlops/demo/scenario2.ps1`) runs the scenario 2 cycle end to end in the runner image: bootstrap champion when the registry has none, SYNTHETIC reference and seasonal data, the drift flow, the retraining flow (candidate versus champion on the same test set, gates, approval), promotion only when criteria and approval pass, the model evaluation report, and an evidence bundle `reports/scenarios/SC2-YYYYMMDD-NN/`. `mlops/demo/check_expected.py` compares the bundle with `mlops/demo/expected/scenario2.expected.json` (exit 0 or 1).

```bash
python mlops/demo/scenario2.py --mode local --dry-run   # print the commands
python mlops/demo/scenario2.py --mode local             # SQLite MLflow, ephemeral Prefect, pinned VictoriaMetrics
python mlops/demo/scenario2.py --mode stack             # Compose MLflow, Prefect, VictoriaMetrics (profile ui)
```

Details, bundle layout and decisions: [demo/README.md](demo/README.md). Runbooks: [scenario 2](../docs/runbooks/scenario-2-progressive-model-rollout.md) and [demo](../docs/runbooks/demo.md).

## Evidence produced by a run

For each run the operator keeps (all generated, none committed):

- the Prefect flow run id (printed in `CHRONOSML_RESULT`, listed in the Prefect UI) and the state of the flow and task runs;
- `reports/pipeline/<run id>/lineage.json`: `data_version` (md5 of the training split), `data_sha256`, gate statuses and report hashes per step, `decision`, `reasons`, `champion_before`, `candidate_version`, `champion_after`; the same file is stored as an artifact of the MLflow run;
- `reports/pipeline/<run id>/evaluation.json` (candidate and champion metrics on the same test split) and `approval.json` (checks and reasons of the policy);
- the gate reports `reports/cleanlab/`, `reports/modelscan/`, `reports/cosign-sign/` and `reports/verify/` (overwritten by the next run, so copy them after each run);
- `reports/drift/<flow run id>/`: `summary.json`, `report.html`, `report.json` and `flow_run.json` (whether the retraining was triggered and its run id).

Fill [docs/evidence/scenario-2-drift-retraining.md](../docs/evidence/scenario-2-drift-retraining.md) from these files after a real run.

## Status

Delivered: `dvc/` (DVC dataset versioning against MinIO, image `mlops/dvc/Dockerfile`, script `version_dataset.sh`; see [dvc/README.md](dvc/README.md)), `mlflow/` (tracking and registration from `models/training/train.py --mlflow`: experiment `chronosml-fraud`, model `chronosml-fraud`, no alias set; see [mlflow/README.md](mlflow/README.md)), `drift/` (EvidentlyAI drift and data-quality monitor with thresholds and pushed metrics; see [drift/README.md](drift/README.md), ADR-0007 and ADR-0018), `promotion/` (criteria and evaluation), `pipeline/` (steps, registry, lineage; see [pipeline/README.md](pipeline/README.md)), `flows/` and `runner/` (the Prefect flows and the runner image, described above), `demo/` (scenario 2 and scenario 3 demo scripts with expected outputs). The `monitoring` folder of the layout is described in its own README.

## Tests

`python -m pytest tests/ml/test_t079_prefect_flow.py` builds the runner image and runs both flows in it (Docker required; ephemeral Prefect and sqlite MLflow inside the container, all output under pytest's temporary directory).
