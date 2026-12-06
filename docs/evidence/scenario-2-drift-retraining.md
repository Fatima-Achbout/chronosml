# Scenario 2: drift detection and retraining with no downtime

- Test ID: TODO(fill from real run, format SC2-YYYYMMDD-nn)
- Start (UTC, ISO 8601): TODO(fill from real run)
- End (UTC, ISO 8601): TODO(fill from real run)
- Executed by: TODO(fill from real run)

## Precondition

The initial model processes a simulated stream.

## Trigger

A new legitimate profile (for example seasonal shopping) is injected into the stream.

## Expected result

EvidentlyAI detects drift. Prefect runs data, checks, training and evaluation. A new model that meets the criteria is registered, signed and rolled out progressively without planned interruption.

## Evidence list

| Item | Owner | File in runs/<test-id>/ | Present |
|---|---|---|---|
| drift report | E2 | logs/drift-report.html | NOT RUN |
| Prefect run | E2 | screenshots/prefect-run.png | NOT RUN |
| metric comparison | E2 | csv/metric-comparison.csv | NOT RUN |
| MLflow version | E2 | screenshots/mlflow-version.png | NOT RUN |
| deployment history | E1 | logs/deployment-history.txt | NOT RUN |
| artifact signature verification | E3 | logs/cosign-verify.txt | NOT RUN |

## Reproduction commands

```bash
# TODO(fill from real run): exact commands, in order, from a clean checkout
```

## Observed result

TODO(measure)

## Verdict

NOT RUN
