# data/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Datasets and data versioning for the fraud model. The versioned dataset is synthetic: it is produced by a generator and contains no real transactions or personal data. Any metric computed on it says nothing about real-world fraud detection. The model parameters were chosen on the public Kaggle dataset, which stays outside Git: see [KAGGLE.md](KAGGLE.md).

## Contents

| File | Role |
|---|---|
| `generate_dataset.py` | Deterministic synthetic generator (stdlib + numpy). Options `--rows` (100000), `--seed` (42), `--fraud-rate` (0.0017), `--profile` (`normal`, `seasonal`, `poisoned`), `--poison-rate` (0.05, `poisoned` only; writes the sidecar `<out>.poison.json`, never read by training), `--out`. |
| `schema.json` | Ordered columns `Time,V1..V28,Amount,Class`, types and constraints. |
| `prepare.py` | `validate(path)` returns readable errors; train/test split (`--seed`, `--test-fraction` 0.2, optional `--val-fraction`), stratified by default or chronological with `--split-mode time` (used by the pipeline); `--deduplicate`; accepts the quoted CSV of Kaggle; `--stats` prints JSON (counts and sha256). |
| `KAGGLE.md` | Public dataset: origin, use, measured comparison of the parameter files. |
| `DATASET.md` | Datasheet: origin, features, imbalance, limits, statistics table. |
| `creditcard.csv.dvc` | DVC pointer to the default generated dataset (md5, size). The CSV itself is not in Git; it lives in the MinIO bucket `data`. |
| `.gitignore` | Written by DVC: ignores `/creditcard.csv`. |

## Usage

```bash
python data/generate_dataset.py --out data/creditcard.csv
python data/prepare.py --input data/creditcard.csv --out-dir reports/data
python data/prepare.py --input data/creditcard.csv --stats
```

`prepare.py` exits non-zero and prints the errors when the input is invalid. New profiles are added to the `PROFILES` registry in `generate_dataset.py` without changing `normal`. The `seasonal` (drift) and `poisoned` (label poisoning) profiles are documented in [DATASET.md](DATASET.md#profiles).

Generated `data/*.csv` files are gitignored; write the split files to `reports/` (gitignored), not inside tracked folders. The small tracked sample used by tests is `tests/fixtures/data/creditcard_sample.csv`.

## Status

The generator, schema, preparation script and datasheet are delivered. The default dataset is versioned with DVC against MinIO (`s3://data`, remote `minio` in `.dvc/config`, no credentials in the file). Restore it after cloning with `dvc pull`; publish it with `mlops/dvc/version_dataset.sh`. Commands and the flow of `data_version` (the DVC md5) into `metadata.json` and MLflow tags are in [mlops/dvc/README.md](../mlops/dvc/README.md).
