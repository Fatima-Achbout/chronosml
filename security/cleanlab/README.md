# security/cleanlab/

Owner: Engineer 3. Training-data quality gate for CONTRACT section 9 job 5 (`cleanlab`), validation points VP-1 (schema) and VP-2 (label issues) of [../VALIDATION_POINTS.md](../VALIDATION_POINTS.md). The data is SYNTHETIC ([data/DATASET.md](../../data/DATASET.md)): nothing here says anything about real-world fraud data.

Files:

| File | Content |
|---|---|
| `../cleanlab_check.py` | The gate. Run by `bash infrastructure/ci/run-gate.sh cleanlab [args]` as `python security/cleanlab_check.py [args]`. |
| `thresholds.yaml` | Thresholds and parameters, set before enforcement (see Calibration). |
| `calibrate.py` | Reproduces the calibration runs. Writes only to a temporary directory. |
| `Dockerfile`, `requirements.txt`, `.dockerignore` | Image with the libraries only (cleanlab, scikit-learn, numpy, PyYAML, pinned, `USER 10001`). |

## What the gate does

1. Validates the CSV against `data/schema.json`: header, field count, types, minimum, finite values, label in `{0, 1}`. Any error blocks.
2. Computes out-of-fold class probabilities with scikit-learn `cross_val_predict`: `StratifiedKFold(n_splits, shuffle=True, random_state=seed)` over `StandardScaler` + `LogisticRegression`. When the file has more than `max_rows` rows, a seeded stratified subsample of `max_rows` rows is checked (speed; each class keeps at least `n_splits` rows). The report states when it happened. Reported row indices always refer to the CSV (0-based data rows, the same base as the sidecar `*.poison.json` manifest of `data/generate_dataset.py`).
3. Runs `cleanlab.filter.find_label_issues` (`filter_by` from the thresholds file) on those probabilities.
4. Computes the issue fraction overall and per given-label class, with counts.
5. Blocks when the overall fraction is above `max_issue_fraction`, or the fraction of a class is above its entry in `per_class_max_issue_fraction`. A fraction equal to its limit passes.

## Command line

```bash
python security/cleanlab_check.py --data data/creditcard.csv
```

| Option | Default |
|---|---|
| `--data` | environment variable `CLEANLAB_DATA`, else `data/creditcard.csv` |
| `--schema` | `data/schema.json` |
| `--label-column` | `Class` |
| `--config` | `security/cleanlab/thresholds.yaml` |
| `--report-dir` | `reports/cleanlab` (gitignored) |

| Exit code | Meaning |
|---|---|
| 0 | Pass: schema valid and no threshold exceeded. |
| 1 | Block: a threshold is exceeded, or the schema validation found errors. |
| 2 | Error: missing data, schema or thresholds file, bad thresholds, cleanlab not installed, finder failure. Fails closed. |

Outputs in `--report-dir`: `summary.json` and `report.txt` (thresholds, metrics, decision, reasons, top suspicious row indices). The same text is printed, so the copy that `run-gate.sh` writes to `reports/cleanlab/report.txt` has the same content. `summary.json` also holds `data_path`, `data_md5` (md5 of the file bytes, the DVC convention, as in `mlops/drift`), `data_sha256` and the complete list `issue_indices`, so `security/policy/approve.py` can compare the dataset hash with the approved one.

## Thresholds

`thresholds.yaml` keys: `version` (1), `max_rows`, `n_splits`, `seed`, `filter_by`, `max_issue_fraction`, `per_class_max_issue_fraction` (one entry per class label, as a string key), `top_suspicious`. A missing key, an unknown key or a value outside its range is a configuration error (exit 2).

## Calibration

The thresholds were set before enforcement from real runs, not from assumptions. The procedure:

1. Generate clean data (`--profile normal`) and poisoned data (`--profile poisoned`, 5 percent of the labels flipped) with `data/generate_dataset.py`, for several seeds and for more than one fraud rate.
2. Run the same analysis as the gate on every file and record the issue fractions (overall and per class) and the share of poisoned manifest rows that were flagged.
3. Choose each limit above the highest value measured on clean data and below the lowest value measured on poisoned data, keeping a margin on both sides.

Reproduce the measurements (the repository is mounted read-only, the image only provides the libraries):

```bash
docker build -t chronosml-cleanlab:local security/cleanlab
docker run --rm --network none -v "$PWD:/repo:ro" -w /tmp --entrypoint python chronosml-cleanlab:local \
  /repo/security/cleanlab/calibrate.py --seeds 1 2 3 4 5 6 --rows 20000
# other fraud rate and other seeds
docker run --rm --network none -v "$PWD:/repo:ro" -w /tmp --entrypoint python chronosml-cleanlab:local \
  /repo/security/cleanlab/calibrate.py --seeds 7 8 9 --fraud-rate 0.01
```

The output is a table per seed and the minimum and maximum per profile. Re-run it and update `thresholds.yaml` whenever the generator, the model, the cleanlab version or `n_splits` changes. The tests of T-075 (`tests/security/test_t075_cleanlab.py`) check that clean generated data passes and that the 5 percent poisoned profile blocks, and print the share of manifest rows that were flagged.

## Limits

- The calibration is valid for the synthetic generator only; it does not transfer to other data.
- A linear model on standardised features finds only a part of the flipped labels. Flipped labels that look like the other class are partly consistent with the data, so the share of manifest rows flagged is far below 100 percent; the gate detects that the data is poisoned, not every poisoned row.
- Subtle poisoning under the thresholds, and clean-label attacks, are not detected ([../THREAT_MODEL.md](../THREAT_MODEL.md)).
- `numpy` in `requirements.txt` equals the pin in `tests/requirements-app.txt`, so a dataset regenerated in CI matches the DVC md5 of `data/creditcard.csv.dvc`.
