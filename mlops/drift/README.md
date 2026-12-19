# mlops/drift

Owner: Engineer 2. EvidentlyAI drift and data-quality monitor. All data is SYNTHETIC; scores are computed by code from real runs and never committed (write them to `reports/`, which is gitignored).

It is a monitor, not a gate: it exits 0 when the reports were produced, also when it reports drift or a data-quality alert, and 2 on error (unreadable input, invalid thresholds, Evidently failure, failed push).

## Three separate outcomes

| Outcome | Meaning | Action |
|---|---|---|
| Data-quality alert | The input is broken (missing or non-finite values, negative Amount, absent column, label share out of range, unparseable lines, too few rows). | Alert. Do NOT retrain. |
| Drift | Share of drifted columns >= 0.3 and no quality alert (`retraining_candidate` true in `summary.json`). | Retraining candidate. |
| Performance degradation | Model quality on labelled results. | Not decided here (T-072). |

## Files

| File | Role |
|---|---|
| `drift.py` | CLI. |
| `policy.py` | Pure decision logic (numpy and PyYAML): threshold validation, quality rules, dataset-drift decision, outcome, push payload. |
| `windows.py` | Loading of CSV, events JSONL and the optional Kafka adapter; window sampling (stdlib and numpy). |
| `evidently_runner.py` | The only module that imports Evidently and pandas. |
| `thresholds.yaml` | All thresholds, with comments. Rationale: [ADR-0007](../../docs/decisions/0007-fraud-and-drift-thresholds.md). |
| `Dockerfile`, `requirements.txt` | Image `python:3.12-slim-bookworm`, pinned packages, `USER 10001`. |

## Windows and tests

- Reference window: a seeded random sample of 1000 rows of the training dataset. `data_version` identifies it (default: md5 of the reference file, which is the DVC md5 for `data/creditcard.csv`; override with `--data-version`).
- Current window: the last 1000 rows or events.
- Per column: Evidently default test for the column type. Windows are limited to 1000 rows so numerical columns use the two-sample KS test; a column is drifted when p < 0.05.
- Dataset drift: share of drifted monitored columns >= 0.3. Monitored columns: Amount and V1..V14 (see ADR-0007 for why).

## Usage

```bash
docker build -t chronosml-drift:local mlops/drift
python data/generate_dataset.py --out reports/data/reference.csv
python data/generate_dataset.py --seed 7 --out reports/data/current.csv
python data/generate_dataset.py --seed 8 --profile seasonal --out reports/data/seasonal.csv
docker run --rm -v "$PWD/reports:/work" chronosml-drift:local \
  --reference data/reference.csv --current data/seasonal.csv --out drift-seasonal
```

On the host `reports/` is mounted at `/work`; relative paths are inside it. The container runs as uid 10001, so the output directory must be writable by it (`chmod 777 reports`).

| Option | Meaning |
|---|---|
| `--reference CSV` | Reference dataset (`Time,V1..V28,Amount,Class`). |
| `--current FILE` | CSV, or events JSONL (CONTRACT section 5 events; chosen by the extension `.jsonl`). |
| `--from-kafka BOOTSTRAP` `--topic T` | Read the last N events from Kafka instead (kafka-python, imported lazily). |
| `--out DIR` | Writes `report.html`, `report.json` (Evidently) and `summary.json`. |
| `--thresholds FILE` | Other thresholds (default: the file of the image). |
| `--data-version ID` | Identifier of the reference dataset. |
| `--push VM_URL` | Push the gauges to `POST VM_URL/api/v1/import/prometheus`. |

`summary.json` holds `drift_detected`, `share_drifted_columns`, `drifted_columns`, `data_quality_alerts` (rule, column, value, limit, message), `n_reference`, `n_current`, `thresholds`, `data_version`, `generated_at`, and also `outcome`, `retraining_candidate`, `columns_tested`, `columns_skipped`, `column_results`.

## Pushed metrics

`chronosml_drift_share_drifted_columns`, `chronosml_drift_detected`, `chronosml_data_quality_alerts`, `chronosml_drift_last_run_timestamp_seconds` (gauges, no labels). They are not in CONTRACT section 4 yet: [ADR-0018](../../docs/decisions/0018-ml-lifecycle-metrics.md).

## Tests

`python -m pytest tests/ml/test_t071_drift.py`: host tests for the policy, the loaders and the CLI with a fake Evidently runner and a fake HTTP client; live tests build the image, compare clean data with clean data (different seeds), clean with seasonal, and with a corrupted file, check the output files, and push into the pinned VictoriaMetrics image and read the gauges back.
