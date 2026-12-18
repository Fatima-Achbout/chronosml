# ADR 0017: Producer traffic profile and rate schedule variables

## Status

Proposed

## Decider

E2 (contract PR needed, approved by all three engineers)

## Contract reference

CONTRACT.md section 3 (environment variables), section 5 (event `source` values `dataset`, `drift-injection`, `poisoned-test`); project.txt section 5 scenarios 1 and 2, section 14 Sprint 4, section 17 Sprint 4 task 4

## Context

Scenario 2 needs a legitimate drift profile on the live stream and scenario 3 needs baseline and spike traffic on the Kafka path. The producer only has `PRODUCER_RATE_EPS` (constant rate) and always sets `source` `dataset`. CONTRACT section 5 already allows the source `drift-injection`, but section 3 has no variable to select it or to vary the rate. Scenario 1 (poisoned training data) needs no producer change: it is a dataset profile (`data/generate_dataset.py --profile poisoned`). All data is SYNTHETIC.

## Options considered

- Generate a second CSV (`seasonal`) and point `DATASET_PATH` at it: no producer change, but the event `source` stays `dataset` and the switch needs a new volume or file.
- Apply the seasonal transform on the fly in the producer, selected by an environment variable: one dataset file, `source` set correctly, the transform is a vendored copy kept identical to the generator by a test.
- A control endpoint on the producer to change profile at run time: more code and a new API surface that the contract does not define.

## Decision

Proposed (E2 proposal): add two optional environment variables to the producer, both with defaults that keep the current behaviour.

| Variable | Default | Meaning |
|---|---|---|
| `PRODUCER_PROFILE` | `normal` | `normal` (source `dataset`) or `drift-injection` (source `drift-injection`, seasonal transform applied to legit rows). Another value is a configuration error (exit code 2). |
| `PRODUCER_RATE_SCHEDULE` | unset | Path of a CSV `offset_seconds,rate` (step function, strictly increasing offsets, rates greater than 0). Unset keeps the constant `PRODUCER_RATE_EPS`. |

`PRODUCER_RATE_EPS` stays required and is the rate before the first schedule offset. The transform constants are in [data/DATASET.md](../../data/DATASET.md#profiles).

## Consequences

CONTRACT section 3 does not list these variables until the contract PR is merged, so they must not be added to `.env.example`, `docker-compose.yml` or the Helm values by this ADR; operators set them by hand for the scenario runs. The stubs in `infrastructure/stubs/` are unchanged and ignore them. The inference API and the drift detector see `source` `drift-injection` events, which are labelled and legitimate. The vendored transform must change together with `data/generate_dataset.py` (the test `tests/ml/test_t070_profiles.py` fails otherwise).

## How to change

E2 updates this ADR, then opens a CONTRACT section 3 pull request approved by all three engineers. After that E1 may add the variables to Compose and Helm values. The profile names, the schedule format or the transform constants are changed together in the producer, the generator and this ADR.
