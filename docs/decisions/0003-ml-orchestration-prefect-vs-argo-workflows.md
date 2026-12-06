# ADR 0003: ML orchestration: Prefect vs Argo Workflows

## Status

Proposed

## Decider

E2

## Contract reference

CONTRACT.md section 11 #3; section 1 (prefect, port 4200)

## Context

project.txt section 9 lists Prefect vs Argo Workflows as open, decided with Engineer 2. CONTRACT section 1 already lists a prefect service on port 4200 owned by E2 (flows) and E1 (runtime).

## Options considered

- Prefect.
- Argo Workflows.

## Decision

Proposed default: Prefect (CONTRACT section 11). The decider is E2. E1 only records the runtime impact: a prefect service (port 4200, budget 0.5 CPU / 1 GiB in CONTRACT section 8) and env var PREFECT_API_URL.

## Consequences

If Argo Workflows is chosen, the prefect service and PREFECT_API_URL would be removed or replaced through a contract PR, and the resource budget re-evaluated.

## How to change

E2 decides and updates this ADR. Any contract change needs a PR approved by all three engineers.
