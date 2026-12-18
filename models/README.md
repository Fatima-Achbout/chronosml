# models/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Model code and metadata for the XGBoost fraud classifier. Training and evaluation use synthetic data only, so reported metrics describe the demo data and not real-world performance. Metrics are computed by code from real runs and written to `reports/` (gitignored), never committed by hand.

## Contents

- `artifact/`: model artifact library (stdlib only, vendorable), `chronosml_artifact.py` with `write_artifact`, `verify_artifact`, `export_name` and a `verify` CLI. Format, hash, version semantics, signatures and loading rules: [artifact/ARTIFACT.md](artifact/ARTIFACT.md).

## Planned layout

- Training entry point (reproducible).
- Evaluation (precision, recall, F1, PR-AUC).
- Export for inference loading.

## Status

Only the artifact library is present. Each later task fills its part and updates this README.
