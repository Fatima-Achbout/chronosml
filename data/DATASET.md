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

## Profiles

`generate_dataset.py --profile` selects the profile. `normal` is the default and its output is byte-identical to the DVC pointer (its md5 equals `data/creditcard.csv.dvc`, checked by `tests/ml/test_t070_profiles.py`). All profiles are deterministic for the same arguments and all data is synthetic.

- `seasonal` (scenario 2, drift): a new **legitimate** profile built from the same random draw as `normal`, so the rows, the labels, the fraud rows and the fraud rate are the same. Only legit rows (Class 0) change: `Amount` is multiplied by 1.8, `Time` gets +10800 s (activity moves 3 hours later; the file is no longer sorted by `Time` and `Time` may exceed 172800), and `V2`, `V5`, `V7`, `V9` are shifted by +1.2, -1.0, +1.5 and -1.2. None of these four is a fraud feature of the `normal` profile. The test asserts a legit mean difference above 0.9 on each of them and an `Amount` mean ratio above 1.5, computed with numpy.
- `poisoned` (scenario 1, poisoning): the `normal` data plus label poisoning, with no injected cluster and no row added or removed. `--poison-rate` (default 0.05) gives the flip count `round(poison_rate * rows)`. The region is the rows with `V14 < -1.0` (V14 is the most separating fraud feature: it holds most fraud rows and about 16 percent of the legit rows). Up to half of the flips are fraud rows labelled legit; the rest are legit rows of the region labelled fraud. With few fraud rows (default rate 0.0017) most flips are therefore legit rows labelled fraud. If the region has too few legit rows for the requested rate, the generator exits with code 2. Features of every row are equal to `normal`; only the labels in the manifest differ.
- Sidecar `<out>.poison.json` (written only for `poisoned`): `poisoned_indices` (0-based data row indices, header excluded), the two directions `fraud_to_legit` and `legit_to_fraud`, `n_flipped`, `poison_rate`, `region`, `seed`. It exists only to evaluate poisoning detection. Training and the pipeline must never read it.

```bash
python data/generate_dataset.py --profile seasonal --out reports/data/seasonal.csv
python data/generate_dataset.py --profile poisoned --poison-rate 0.05 --out reports/data/poisoned.csv   # also writes reports/data/poisoned.csv.poison.json
```

The producer applies the `seasonal` transform on the fly with `PRODUCER_PROFILE=drift-injection` ([../application/producer/README.md](../application/producer/README.md), ADR-0017). Its output equals the `seasonal` CSV within 3e-6 per cell (the producer rounds an already rounded value once more).

Limits of the profiles: the shifts are large, constant and easy to detect, which is intended for a demo and says nothing about real seasonality. The poisoned region is a simple threshold on one feature, so a detector that looks at that feature will find it more easily than a real attack would allow. Neither profile gives a real-world performance claim.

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
