# ADR 0006: Decision table retention

## Status

Proposed

## Decider

All

## Contract reference

CONTRACT.md section 11 #6; section 6

## Context

CONTRACT section 6 states retention is OPEN and nothing is deleted until decided. Volume postgres-data is persistent.

## Options considered

- Keep everything.
- Delete or archive rows after a period (period not defined in the sources).

## Decision

Proposed default: keep everything during the project and revisit in Sprint 6 (CONTRACT section 11). The decider is all three engineers.

## Consequences

No purge job exists. Disk growth of postgres-data must be watched.

## How to change

Agree in Sprint 6, update this ADR and, if a purge is added, the contract section 6 through a PR approved by all three engineers.
