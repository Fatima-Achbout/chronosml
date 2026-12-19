# ADR 0007: Fraud and drift thresholds

## Status

Proposed

## Decider

E2

## Contract reference

CONTRACT.md section 11 #7; section 2

## Context

project.txt section 9 lists ML thresholds as open. The contract fixes the decision rule: fraud if fraud_score >= threshold.

## Options considered

- Fixed default 0.5 for the fraud threshold.
- A tuned value chosen by E2 after the first model.

## Decision

Proposed default: fraud threshold 0.5 through env FRAUD_THRESHOLD. The decider is E2.

Proposed drift thresholds (T-071, `mlops/drift/thresholds.yaml`, loaded by `mlops/drift/policy.py`):

| Item | Value |
|---|---|
| Reference window | seeded random sample of 1000 rows of the training dataset, identified by `data_version` (md5 of the file, the DVC md5 for the default dataset) |
| Current window | the last 1000 events (or rows); fewer than 200 is a data-quality alert |
| Per-column test | Evidently default for the column type (two-sample KS for numerical columns with at most 1000 rows); drifted when p < 0.05 |
| Dataset drift | share of drifted monitored columns >= 0.3 |
| Monitored columns | Amount and V1..V14 (15 columns); Time and Class are not drift-tested |
| Data-quality rules | any missing or non-finite value of a feature column, Amount below 0, a required column absent, fraud label share outside [0, 0.05], labels other than 0 and 1, unparseable event lines |

Rationale and checks: the windows are capped at 1000 rows because above that Evidently switches to distance tests and p < 0.05 no longer describes the decision. Time is excluded because it is an ordered offset, so the last N rows never look like a random sample of the reference. The seasonal profile (`data/DATASET.md`) moves Amount, V2, V5, V7 and V9, so with all 30 columns the share would be about 0.2, below 0.3. Restricting the monitored set to 15 columns keeps the specified share of 0.3 and makes that profile reach it. This is a demo tuning for synthetic data, not a general rule. The values were checked by real runs, clean against clean (different seeds) and clean against seasonal, in `tests/ml/test_t071_drift.py`; the scores of those runs are generated and not committed. A data-quality alert never makes a window a retraining candidate. Performance degradation is measured separately (T-072).

## Consequences

The threshold stays configurable by environment variable and is returned in each /predict response.

## How to change

E2 changes FRAUD_THRESHOLD or the drift values in `mlops/drift/thresholds.yaml` (or passes `drift.py --thresholds <file>`) and updates this ADR. A change of the default in CONTRACT needs a PR approved by all three engineers.
