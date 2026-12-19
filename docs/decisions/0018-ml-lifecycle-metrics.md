# ADR 0018: ML lifecycle metrics pushed by the drift monitor

## Status

Proposed

## Decider

E2 with E1 (contract PR needed, approved by all three engineers)

## Contract reference

CONTRACT.md section 4 (metrics); project.txt section 14 Sprint 4 (expose metrics agreed with Engineer 1 for dashboards)

## Context

The drift monitor (`mlops/drift/drift.py`, T-071) is a batch job, not a scraped service, so its results reach VictoriaMetrics by push. CONTRACT section 4 does not list any drift or data-quality metric. All values come from runs on SYNTHETIC data and are computed by code.

## Options considered

- Expose the values from a long-running exporter that VictoriaMetrics scrapes: needs a new service, a port and a scrape job that the contract does not define.
- Write only `summary.json`: nothing for dashboards and alerts.
- Push gauges at the end of each run with `--push VM_URL` through the VictoriaMetrics import API (`POST /api/v1/import/prometheus`, Prometheus text format): no new service, the sample timestamp is the run time.

## Decision

Proposed (E2 proposal): the drift monitor pushes four gauges without labels at the end of each run when `--push` is given, and the performance monitor pushes four gauges labelled by `model_version`.

| Metric | Type | Labels | Producer | Unit |
|---|---|---|---|---|
| `chronosml_drift_share_drifted_columns` | gauge | none | mlops/drift (drift.py --push) | ratio 0 to 1 |
| `chronosml_drift_detected` | gauge | none | mlops/drift (drift.py --push) | 1 when the share is at least `drift.dataset_share`, else 0 |
| `chronosml_data_quality_alerts` | gauge | none | mlops/drift (drift.py --push) | count of data-quality alerts of the run |
| `chronosml_drift_last_run_timestamp_seconds` | gauge | none | mlops/drift (drift.py --push) | Unix seconds |
| `chronosml_model_window_precision` | gauge | `model_version` | mlops/monitoring (performance.py --push) | ratio 0 to 1, precision of the labelled decisions of the window |
| `chronosml_model_window_recall` | gauge | `model_version` | mlops/monitoring (performance.py --push) | ratio 0 to 1, recall of the labelled decisions of the window |
| `chronosml_model_window_labelled` | gauge | `model_version` | mlops/monitoring (performance.py --push) | count of labelled decisions in the window |
| `chronosml_model_performance_alert` | gauge | `model_version` | mlops/monitoring (performance.py --push) | 1 when recall or precision dropped below the champion baseline by more than the limit, else 0 |
| `chronosml_promotion_blocked_total` | counter | `gate` | mlops/pipeline (pipeline.py, blocked_metric.py) | count of candidates blocked by the gate since the series started; `gate` is `cleanlab`, `modelscan`, `cosign-sign`, `verify`, `approval` or `evaluation` |

Semantics: `chronosml_data_quality_alerts` above 0 means the input is broken and must not trigger retraining even when `chronosml_drift_detected` is 1. A monitor that has not run recently shows an old `chronosml_drift_last_run_timestamp_seconds`; the `DriftMonitorStale` alert rule uses it.

Performance degradation (T-072) is a separate signal from drift and data quality. `mlops/monitoring/performance.py` reads the labelled decisions (`label IS NOT NULL`) of a time window from the `decisions` table, groups them by `model_version`, and computes precision, recall, F1, the number of labelled decisions and the number of labelled positives. It compares precision and recall with the champion baseline of `metadata.json` using `mlops/monitoring/thresholds.yaml`: the alert is 1 when the absolute drop of recall or precision is above 0.10 and the version has at least `labels.min_positives` (30) labelled positives. Below that the status is `insufficient_labels` and the alert gauge stays 0. The four gauges are pushed once per run, one series per `model_version`, with the run time as sample timestamp. All numbers are initial assumptions and describe SYNTHETIC data only.

Promotion blocked counter (T-093, scenario 1). The retraining pipeline (`mlops/pipeline/pipeline.py`) pushes `chronosml_promotion_blocked_total{gate}` when a gate blocks a candidate, so a poisoned or unsafe candidate is visible to the alert rule `PromotionBlocked`. The `gate` label takes one of six values: `cleanlab`, `modelscan`, `cosign-sign`, `verify` (the `run-gate.sh` gates), `approval` (`security/policy/approve.py`) and `evaluation` (the promotion criteria said no). A registry failure or a command error is infrastructure, not a verdict, and pushes nothing. The pipeline reads the last value of the series from `VM_URL` (instant query), pushes value + 1 with the block time as timestamp, and restarts the series at 1 when the previous value cannot be read (a counter reset). The push runs only when the environment variable `VM_URL` is set (the same variable as the incident freeze of ADR-0019). A failed push is recorded in the reasons of the lineage and never changes the decision: the candidate stays blocked and the champion stays active. The rule `PromotionBlocked` compares the last value with the value one hour earlier (0 when the series did not exist) and so fires for one hour after each block.

## Consequences
The names are not in CONTRACT section 4 until the contract PR is merged. Until then the dashboard `chronosml-ml-lifecycle` and the alert rules of `observability/` may use exactly the CONTRACT metrics plus the metrics of this table, and nothing else (`tests/_lib/adr_metrics.py` parses the table; the static tests of T-028 and T-029 enforce the rule). The drift gauges have no labels, so there is one series per name and the last run wins. The performance gauges have one series per `model_version`. Pushed samples are single points, so rules and panels read them with `last_over_time` over a long range instead of a plain instant selector. The values describe synthetic data only and make no claim about real fraud.

## How to change

E2 updates this ADR, `mlops/drift/policy.py` and `mlops/monitoring/performance.py` together (tests compare the names), then opens a CONTRACT section 4 pull request approved by all three engineers. After the merge E1 may add more labels (for example `data_version`) and decide on the push target for Kubernetes.
