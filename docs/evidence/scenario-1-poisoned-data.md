# Scenario 1: block a model built from poisoned data

- Test ID: TODO(fill from real run, format SC1-YYYYMMDD-nn)
- Start (UTC, ISO 8601): TODO(fill from real run)
- End (UTC, ISO 8601): TODO(fill from real run)
- Executed by: TODO(fill from real run)

## Precondition

A healthy approved model is deployed and serving.

## Trigger

Deliberately corrupted training data enters the pipeline.

## Expected result

The data check exceeds the configured threshold, the pipeline fails, the new artifact is not deployed, an alert is emitted, and the previous approved model keeps serving.

## Evidence list

| Item | Owner | File in runs/<test-id>/ | Present |
|---|---|---|---|
| pipeline log | E3 | logs/pipeline.log | NOT RUN |
| check result | E3 | logs/check-result.txt | NOT RUN |
| deployment status | E1 | logs/deployment-status.txt | NOT RUN |
| active model version | E2 | logs/active-model-version.txt | NOT RUN |
| alert emitted | E1 | screenshots/alert.png | NOT RUN |

## Reproduction commands

```bash
# TODO(fill from real run): exact commands, in order, from a clean checkout
```

## Observed result

TODO(measure)

## Verdict

NOT RUN
