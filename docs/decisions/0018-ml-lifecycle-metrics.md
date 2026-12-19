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

Proposed (E2 proposal): the drift monitor pushes four gauges without labels at the end of each run when `--push` is given.

| Metric | Type | Labels | Producer | Unit |
|---|---|---|---|---|
| `chronosml_drift_share_drifted_columns` | gauge | none | mlops/drift (drift.py --push) | ratio 0 to 1 |
| `chronosml_drift_detected` | gauge | none | mlops/drift (drift.py --push) | 1 when the share is at least `drift.dataset_share`, else 0 |
| `chronosml_data_quality_alerts` | gauge | none | mlops/drift (drift.py --push) | count of data-quality alerts of the run |
| `chronosml_drift_last_run_timestamp_seconds` | gauge | none | mlops/drift (drift.py --push) | Unix seconds |

Semantics: `chronosml_data_quality_alerts` above 0 means the input is broken and must not trigger retraining even when `chronosml_drift_detected` is 1. Performance degradation is a separate signal (T-072) and is not part of this table. A monitor that has not run recently shows an old `chronosml_drift_last_run_timestamp_seconds`; alerting on staleness is an E1 decision.

## Consequences

The names are not in CONTRACT section 4 until the contract PR is merged, so the dashboards, alert rules and scrape configuration of `observability/` do not use them yet. Series have no labels, so there is one series per name and the last run wins. The values describe synthetic data only and make no claim about real fraud.

## How to change

E2 updates this ADR and `mlops/drift/policy.py` together (a test compares the names), then opens a CONTRACT section 4 pull request approved by all three engineers. After the merge E1 may add panels and alert rules, and may decide on labels (for example `data_version`) and on the push target for Kubernetes.
