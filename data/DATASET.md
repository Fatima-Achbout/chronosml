# Datasheet: ChronosML synthetic credit-card dataset

## Origin

This dataset is **synthetic**. The public credit-card fraud dataset needs a login and is not available here, so `generate_dataset.py` produces a deterministic stand-in with the same columns. It contains no real transactions, no real cardholders and no personal data. It is not the public dataset.

## Columns

Exactly `Time,V1..V28,Amount,Class`, with a header (see `schema.json`).

| Column | Meaning |
|---|---|
| `Time` | Seconds since the start of a two-day window (0 to 172800), non-decreasing. |
| `V1`..`V28` | Stand-ins for the anonymised PCA components of the public dataset. They have no real semantics. |
| `Amount` | Transaction amount, lognormal with different parameters per class. |
| `Class` | Label: 0 = legitimate, 1 = fraud. |

How the features are built (profile `normal`):

- Legit rows: independent standard normal values mixed with a fixed explicit banded matrix (each feature adds 0.35 of its direct neighbours and 0.15 of the neighbours two positions away), which gives correlated Gaussian features. Sampling uses `standard_normal` and elementwise operations only (no SVD or eigen decomposition), so the output does not depend on the numpy build.
- Fraud rows: on the subset V1, V3, V4, V10, V12, V14, V17 the mean is shifted and the spread widened (shifts -1.5, -1.8, +1.6, -1.7, -2.0, -2.2, -1.5; spread factors 1.3 to 1.6). The other features are unchanged, so the task is learnable but not trivial.
- Amount: lognormal(3.4, 1.1) for legit rows and lognormal(4.2, 1.5) for fraud rows.
- The number of fraud rows is `round(rows * fraud_rate)`; their positions are random.

## Class imbalance

The default fraud rate is 0.0017 (170 fraud rows in 100000). This is a design choice that mirrors the strong imbalance described for the public dataset. A classifier that always answers "legit" reaches 99.83 percent accuracy and detects no fraud, so accuracy alone is not enough. Report precision, recall, F1 and PR-AUC, and use a stratified split.

## Known limits

- Gaussian structure only: real transaction data has heavier tails, categorical behaviour and temporal patterns that this generator does not model.
- No real fraud behaviour: fraud rows differ from legit rows by simple mean and variance shifts on seven features.
- Results (metrics, thresholds, drift scores) computed on this data do not transfer to real data and must not be presented as real-world performance.

## Regenerate

```bash
python data/generate_dataset.py --rows 100000 --seed 42 --fraud-rate 0.0017 --profile normal --out data/creditcard.csv
python data/prepare.py --input data/creditcard.csv --out-dir reports/data --seed 42 --test-fraction 0.2
python data/prepare.py --input data/creditcard.csv --stats
```

The same arguments give a byte-identical file on any OS (LF newlines, 6 decimals).

## Versioning with DVC

The default dataset is tracked by `data/creditcard.csv.dvc`, which stores the DVC md5 and size. The md5 is the `data_version` of models trained on it. Files live in the MinIO bucket `data` (remote `minio`); `dvc pull` restores `data/creditcard.csv`, or regenerate it with the command above (same bytes, so the same md5). See [../mlops/dvc/README.md](../mlops/dvc/README.md).

| Pointer field | Value |
|---|---|
| dvc_md5 | 8196233015150ac54305f7a70d1e4a54 |
| dvc_size | 29132499 |

## Statistics for the default arguments

Computed by running the scripts with the defaults (100000 rows, seed 42, fraud rate 0.0017, test fraction 0.2). `tests/ml/test_t047_dataset.py` recomputes them and compares.

| Statistic | Value |
|---|---|
| rows | 100000 |
| positives | 170 |
| negatives | 99830 |
| fraud_rate | 0.0017 |
| train_rows | 80000 |
| train_positives | 136 |
| test_rows | 20000 |
| test_positives | 34 |
| sha256_dataset | 34528be0714d84490ae42749328f189814d9c33e0a1518f3af784dede6de73bc |
| sha256_train | e963e799cae660fd52b5a82d1752e25b0989fcdd1b5b5fb11b910d0e251ffec7 |
| sha256_test | 2687d42e7d83f0ab7c2de3d0b55c6099ffdf66d2f5dab620b3fb84aeb0243a54 |
