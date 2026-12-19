# mlops/monitoring

Owner: Engineer 2. Model performance monitoring from labelled decisions. All data is SYNTHETIC; values are computed by code from real runs and never committed (write them to `reports/`, which is gitignored). Nothing here says anything about real-world fraud detection.

Performance degradation is a signal separate from drift and data quality ([mlops/drift](../drift/README.md)): drift says the inputs moved, a data-quality alert says the input is broken, and this monitor says the model is wrong more often on decisions whose true label is known.

## What it does

`performance.py` runs once (a batch job, like the drift monitor):

1. Reads the decisions of a time window with a parameterised query: `label IS NOT NULL AND created_at >= start AND created_at < end` on the `decisions` table (CONTRACT section 6), grouped by `model_version`. The predicted class is 1 for `decision = 'fraud'`.
2. Computes per model version: precision, recall, F1, `n_labelled` and `positives` (labelled positives). Zero denominators give 0.0, as scikit-learn does with `zero_division=0`; the test compares the values with scikit-learn on the same arrays.
3. Compares precision and recall with the champion baseline (`metrics.precision`, `metrics.recall` of the champion `metadata.json`) using `thresholds.yaml`.
4. Optionally pushes four gauges to VictoriaMetrics (`POST /api/v1/import/prometheus`).

| Status | Condition | Alert gauge |
|---|---|---|
| `insufficient_labels` | fewer than `labels.min_positives` (30) labelled positives | 0, never an alert |
| `degraded` | absolute drop of recall or precision above 0.10 (strict) | 1 |
| `ok` | otherwise | 0 |

Every number in `thresholds.yaml` is an initial assumption, not a measurement.

## Usage

```bash
export POSTGRES_HOST=127.0.0.1 POSTGRES_PORT=5432 POSTGRES_USER=chronos POSTGRES_PASSWORD=<dev value from .env>
python mlops/monitoring/performance.py --metadata <champion metadata.json> --out reports/performance.json \
  --push http://127.0.0.1:8428
```

| Option | Meaning |
|---|---|
| `--metadata FILE` | Champion `metadata.json` (required). |
| `--thresholds FILE` | Other thresholds (default: `thresholds.yaml`). |
| `--window-hours N` | Window length (default `window.hours`, 24). |
| `--end ISO` | Window end with time zone (default: now). |
| `--out FILE` | Summary JSON (`versions`, `alerts`, `window`, `baseline`, `thresholds`). |
| `--push VM_URL` | Push the gauges. |

The connection uses the CONTRACT variables `POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, plus `POSTGRES_DB` (default `chronosml`). Exit code 0 when the run completed (also when it reports degradation), 2 on error (unreadable metadata or thresholds, database or push failure). Host requirements: Python 3.12, numpy, PyYAML, psycopg and httpx (the last two are imported lazily).

## Pushed metrics

`chronosml_model_window_precision`, `chronosml_model_window_recall`, `chronosml_model_window_labelled` and `chronosml_model_performance_alert` (gauges, label `model_version`). They are defined in the table of [ADR-0018](../../docs/decisions/0018-ml-lifecycle-metrics.md) and are not in CONTRACT section 4 yet. The sample timestamp is the run time. The dashboard `chronosml-ml-lifecycle` shows them and the alert `ModelPerformanceDegraded` uses `chronosml_model_performance_alert` ([alerts](../../docs/observability/alerts.md)).

## Tests

`python -m pytest tests/ml/test_t072_monitoring.py`: host tests with a fake database and HTTP client; live tests start the pinned PostgreSQL image with `application/db/init.sql`, seed labelled, unlabelled and out-of-window decisions, compare the computed metrics with scikit-learn, push into the pinned VictoriaMetrics image and read the gauges back, and run `promtool` on the alert rules and their unit tests.
