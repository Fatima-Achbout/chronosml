# data/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Datasets and data versioning for the fraud model. All data is synthetic: it is produced by a generator and contains no real transactions or personal data. Any metric computed on it says nothing about real-world fraud detection.

## Planned layout

- Synthetic dataset generator (`generate_dataset.py`).
- Dataset schema and feature documentation.
- DVC pointer files for the versioned dataset (the data itself lives in MinIO).

Generated `data/*.csv` files are gitignored. The small tracked sample used by tests is `tests/fixtures/data/creditcard_sample.csv`.

## Status

The folder is empty apart from this file. Each later task fills its part and updates this README.
