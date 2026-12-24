# models/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Model code and metadata for the XGBoost fraud classifier. Automated training and evaluation use synthetic data; the parameters were compared on the public Kaggle dataset ([data/KAGGLE.md](../data/KAGGLE.md)). No metric is a claim about real-world performance. Metrics are computed by code from real runs and written to `reports/` (gitignored), never committed by hand.

## Contents

- `artifact/`: model artifact library (stdlib only, vendorable), `chronosml_artifact.py` with `write_artifact`, `verify_artifact`, `export_name` and a `verify` CLI. Format, hash, version semantics, signatures and loading rules: [artifact/ARTIFACT.md](artifact/ARTIFACT.md).
- `training/`: baseline training image and code.
  - `Dockerfile` (python:3.12-slim-bookworm, USER 10001, build context `models/`), `requirements.txt` (pinned xgboost 2.1.x, numpy, scikit-learn, PyYAML), `.dockerignore` and `Dockerfile.dockerignore` (the latter applies to the `models/` context).
  - `train.py`: trains on a prepared train CSV, evaluates on the test CSV, writes the artifact (`model.json` via `Booster.save_model`, no pickle) and `metrics.json`.
  - `evaluate.py`: `metrics` recomputes metrics for a model and CSV; `predict` prints JSON scores for CSV rows or event JSON files.
  - `metrics.py`: pure numpy / scikit-learn metric functions (precision, recall, F1 at threshold 0.5, PR-AUC, ROC-AUC, confusion matrix).
  - `params.v2.yaml`: parameters of the retraining pipeline (regularised, chosen on the Kaggle data). `params.tuned.yaml` and `params.v3.yaml`: alternative candidates, compared in [data/KAGGLE.md](../data/KAGGLE.md).
  - `params.yaml`: default parameters (`max_depth`, `eta`, `n_estimators`, `scale_pos_weight: auto` = negatives / positives, `eval_metric: aucpr`, `tree_method: hist`, `nthread: 1`). `params.fixture.yaml`: tiny parameters for the test fixture.

- `evaluation/`: model evaluation report on the agreed test set (the held-out split of `data/prepare.py`, seed 42, of the DVC-versioned dataset).
  - `report.py` (`models/evaluation/report.py`): `python report.py --model <champion dir> [--candidate <candidate dir>] --test test.csv [--threshold 0.5] [--id ID] [--data-version V] [--out-root reports/model-eval]` writes `reports/model-eval/<ID>/report.json` and `report.md`: confusion matrix, precision, recall, F1, PR-AUC, ROC-AUC, Brier score, precision at fixed recall, threshold sweep 0.1 to 0.9, class balance, accuracy next to the majority-class baseline, model version, sha256 and `data_version`, and the champion/candidate comparison when two models are given. The header states that the data is synthetic and that no real-world claim is made. It exits 1 with a reason on missing or invalid input.
  - `REPORT_TEMPLATE.md`: documents the sections and JSON keys (no measurements).
  - Run in the training image (it provides numpy, scikit-learn and xgboost; `report.py` is copied to `/app/report.py`):

    ```powershell
    docker run --rm -v "${PWD}/reports/baseline:/work" --entrypoint python chronosml-trainer:local /app/report.py --model /work/model --test /work/test.csv --id baseline --out-root /work/model-eval
    ```

Committed smoke-test model: [tests/fixtures/model/](../tests/fixtures/model/) (regeneration in [tests/fixtures/README.md](../tests/fixtures/README.md)). Its metrics are meaningless.

## train.py options

| Option | Default |
|---|---|
| `--train`, `--test` | required, CSVs from `data/prepare.py` |
| `--out` | required, artifact directory (only the three artifact files) |
| `--metrics-out` | `metrics.json` in the parent directory of `--out` |
| `--seed` | 42 |
| `--version` | `0` (local unregistered build) |
| `--data-version` | sha256 of the train file |
| `--train-date` | now (UTC); fix it for reproducible bytes |
| `--params` | `params.yaml` |
| `--threshold` | 0.5 |

With the same data, parameters, seed and image, `model.json` is byte-identical.

## Baseline on the full default synthetic dataset

All data is SYNTHETIC. From the repository root (PowerShell, Docker running; `reports/` is gitignored):

```powershell
python data/generate_dataset.py --out reports/baseline/creditcard.csv
python data/prepare.py --input reports/baseline/creditcard.csv --out-dir reports/baseline
docker build -f models/training/Dockerfile -t chronosml-trainer:local models
docker run --rm -v "${PWD}/reports/baseline:/work" chronosml-trainer:local --train /work/train.csv --test /work/test.csv --out /work/model --seed 42
```

On Linux the container user (uid 10001) must be able to write to `reports/baseline` (for example `chmod 777 reports/baseline`). The run writes `reports/baseline/model/` (artifact) and `reports/baseline/metrics.json`.

### Baseline metrics

TODO(measure): run the command above and copy the values of `reports/baseline/metrics.json` here with the date, hardware and dataset hash. No numbers are committed. Any value is for synthetic data and is not real-world performance.

## Status

Artifact library, baseline training, MLflow tracking and the registry export are present.

## Export a registered version

`export/export_model.py` takes a tracking URI and a version or alias, downloads the `model/` artifacts, verifies them with `chronosml_artifact.verify_artifact` and writes `chronosml-fraud-v<version>.json`, its sha256 and `metadata.json` into `--out` (for the Compose models volume or release assets). See `python models/export/export_model.py --help`. Data is synthetic.
