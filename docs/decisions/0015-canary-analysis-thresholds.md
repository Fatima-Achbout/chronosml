# ADR 0015: Kubernetes canary analysis thresholds

## Status

Proposed

## Decider

E1 + E2

## Contract reference

CONTRACT.md section 2; section 9 job 9; project.txt section 11

## Context

project.txt section 11 requires progressive canary rollouts aiming at zero downtime. CONTRACT section 9 deploys through Argo Rollouts canary. The contract sets a p99 objective below 20 ms for /predict, an objective to be measured and not guaranteed.

## Options considered

- Abort on 5xx ratio only.
- Abort on 5xx ratio and p99 latency.

## Decision

Proposed (E1 + E2 proposal): the canary continues while the 5xx ratio is below 1 percent. The p99 objective of 20 ms is reported but not used to abort, because it is a demo objective that is not yet measured.

## Consequences

Canary analysis uses chronosml_http_requests_total (status label) from CONTRACT section 4. The thresholds stay configurable in the rollout config.

## How to change

E1 and E2 update this ADR and the AnalysisTemplate values. Using p99 as an abort criterion should follow real measurements.
