# mlops/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

The model lifecycle: data and model versioning, tracking, drift detection, retraining, promotion and the demo scenarios. All data is synthetic. Drift scores and run results are computed by code and written to `reports/` (gitignored).

## Planned layout

- `dvc`: DVC configuration against MinIO.
- `mlflow`: tracking and registry integration.
- `drift`: drift detection against a reference window.
- `monitoring`: model and data metrics exposed for dashboards.
- `promotion`: quality criteria and promotion decision.
- `pipeline`: retraining steps (prepare, check, train, evaluate, register).
- `flows`: Prefect flows.
- `runner`: flow runner and trigger.
- `demo`: scripts and data for the demo scenarios.

The platform side (MLflow and Prefect Helm chart) is owned by Engineer 1 in `infrastructure/`.

## Promotion path

[PROMOTION.md](PROMOTION.md) describes the path from training output to candidate and champion (tags, alias, validation points VP-1 to VP-7, failure rule). Conventions: [ADR-0016](../docs/decisions/0016-model-promotion-conventions.md).

## Status

Delivered: `dvc/` (DVC dataset versioning against MinIO, image `mlops/dvc/Dockerfile`, script `version_dataset.sh`; see [dvc/README.md](dvc/README.md)), `mlflow/` (tracking and registration from `models/training/train.py --mlflow`: experiment `chronosml-fraud`, model `chronosml-fraud`, no alias set; see [mlflow/README.md](mlflow/README.md)) and `drift/` (EvidentlyAI drift and data-quality monitor with thresholds and pushed metrics; see [drift/README.md](drift/README.md), ADR-0007 and ADR-0018). The other folders of the layout are added by later tasks, each updating this README.
