# mlops/mlflow/

Owner: Engineer 2. The MLflow server runtime (image, Compose service, Helm chart) is owned by Engineer 1: `infrastructure/images/mlflow`, `docker-compose.yml` (profile `ui`) and `infrastructure/helm/chronosml-mlops`.

All tracked data is SYNTHETIC. Metrics describe the synthetic demo dataset and are never real-world performance. Values are computed by code from real runs; none is committed.

## What is tracked

`models/training/train.py --mlflow` (code: `models/training/tracking.py`) creates one run per training in experiment `chronosml-fraud`:

| Item | Content |
|---|---|
| Params | every XGBoost parameter (`objective`, `max_depth`, `eta`, `eval_metric`, `tree_method`, `nthread`, `scale_pos_weight`), `n_estimators`, `seed`, `n_train`, `data_version`, `git_sha` (env `GIT_SHA`, `unknown` if unset) |
| Metrics | the numeric entries of `metrics.json`: `precision`, `recall`, `f1`, `pr_auc`, `roc_auc`, `threshold`, `n_test`, `positives`, `n_train`, `train_positives` and `confusion_matrix_tn/fp/fn/tp` (nested keys joined with `_`; `roc_auc`/`pr_auc` are absent when undefined) |
| Artifacts | `model/model.json`, `model/model.json.sha256`, `model/metadata.json` (format: `models/artifact/ARTIFACT.md`) |
| Registry | a new version of model `chronosml-fraud`, source `runs:/<run_id>/model` |

The registry version is created before the upload and written into `metadata.json` (`version`); `model.json` and its sha256 are identical to a build without `--mlflow`. Registration never sets an alias: the alias `champion` is set only by the gated promotion step (T-079).

## Tag conventions

| Tag | Where | Value |
|---|---|---|
| `dataset` | run, model version | `synthetic` |
| `data_version` | run, model version | DVC md5 or sha256 of the train file (same value as `metadata.json`) |
| `mlflow.source.git.commit` | run | `GIT_SHA`, when set |

## Tracking URI per environment

| Environment | `MLFLOW_TRACKING_URI` |
|---|---|
| Compose, from a container on the `chronosml` network | `http://mlflow:5000` (value of `.env.example`) |
| Compose, from the host | `http://127.0.0.1:5000` (port bound to loopback) |
| Kind (namespace `chronosml-mlops`) | `http://mlflow.chronosml-mlops.svc.cluster.local:5000` (Service `mlflow` of `infrastructure/helm/chronosml-mlops`; check with `kubectl -n chronosml-mlops get svc mlflow`) |

The server runs with `--artifacts-destination=s3://mlflow` and the client uses the proxied artifact store (`mlflow-artifacts:/`). A training client therefore needs only the tracking URI: no MinIO endpoint or credentials.

## Run a tracked training (Compose)

From the repository root, with the dev placeholders of `.env.example` copied to `.env`:

```bash
docker compose --profile ui up -d --wait postgres minio minio-init mlflow
python data/generate_dataset.py --rows 20000 --out reports/mlflow/creditcard.csv
python data/prepare.py --input reports/mlflow/creditcard.csv --out-dir reports/mlflow
docker build -f models/training/Dockerfile -t chronosml-trainer:local models
docker run --rm --network chronosml -v "$PWD/reports/mlflow:/work" \
  -e MLFLOW_TRACKING_URI=http://mlflow:5000 -e GIT_SHA="$(git rev-parse HEAD)" \
  chronosml-trainer:local --train /work/train.csv --test /work/test.csv --out /work/model --mlflow
```

On Linux the container user (uid 10001) must be able to write to `reports/mlflow`. The run prints the run id and the registered version.

## Browse

Start the stack with the Compose profile `ui` (command above, or `docker compose --profile ui up -d`) and open http://127.0.0.1:5000. Experiments: `chronosml-fraud`. Models: `chronosml-fraud` (versions, no alias until a promotion).

## Test

`tests/ml/test_t064_mlflow.py` starts a minimal stack (postgres, minio, minio-init, mlflow) with `tests/e2e/compose.mlflow.yml` (no host ports, network `chronosml-t064`, unique project name), trains on 20000 generated rows with `--mlflow` and checks params, metrics, version 1, artifacts, sha256 and the absence of an alias through the REST API.
