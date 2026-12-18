# data/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Datasets and data versioning for the fraud model. All data is synthetic: it is produced by a generator and contains no real transactions or personal data. Any metric computed on it says nothing about real-world fraud detection.

## Contents

| File | Role |
|---|---|
| `generate_dataset.py` | Deterministic synthetic generator (stdlib + numpy). Options `--rows` (100000), `--seed` (42), `--fraud-rate` (0.0017), `--profile` (`normal`), `--out`. |
| `schema.json` | Ordered columns `Time,V1..V28,Amount,Class`, types and constraints. |
| `prepare.py` | `validate(path)` returns readable errors; stratified train/test split (`--seed`, `--test-fraction` 0.2); `--stats` prints JSON (counts and sha256). |
| `DATASET.md` | Datasheet: origin, features, imbalance, limits, statistics table. |

## Usage

```bash
python data/generate_dataset.py --out data/creditcard.csv
python data/prepare.py --input data/creditcard.csv --out-dir reports/data
python data/prepare.py --input data/creditcard.csv --stats
```

`prepare.py` exits non-zero and prints the errors when the input is invalid. New profiles are added to the `PROFILES` registry in `generate_dataset.py` without changing `normal`.

Generated `data/*.csv` files are gitignored; write the split files to `reports/` (gitignored), not inside tracked folders. The small tracked sample used by tests is `tests/fixtures/data/creditcard_sample.csv`.

## Status

The generator, schema, preparation script and datasheet are delivered. DVC pointer files for the versioned dataset come in a later task.
