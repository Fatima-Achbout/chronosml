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

Proposed default: fraud threshold 0.5 through env FRAUD_THRESHOLD. Drift thresholds are set by E2 after the first model; no drift value is proposed here. The decider is E2.

## Consequences

The threshold stays configurable by environment variable and is returned in each /predict response.

## How to change

E2 changes FRAUD_THRESHOLD or documents drift thresholds in this ADR. A change of the default in CONTRACT needs a PR approved by all three engineers.
