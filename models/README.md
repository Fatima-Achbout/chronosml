# models/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Model code and metadata for the XGBoost fraud classifier. Training and evaluation use synthetic data only, so reported metrics describe the demo data and not real-world performance. Metrics are computed by code from real runs and written to `reports/` (gitignored), never committed by hand.

## Planned layout

- Artifact library: save, load and describe model artifacts (format per CONTRACT).
- Training entry point (reproducible).
- Evaluation (precision, recall, F1, PR-AUC).
- Export for inference loading.

## Status

The folder is empty apart from this file. Each later task fills its part and updates this README.
