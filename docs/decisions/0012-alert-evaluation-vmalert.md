# ADR 0012: Alert evaluation with vmalert

## Status

Proposed

## Decider

E1 (contract PR required)

## Contract reference

CONTRACT.md section 1; project.txt section 8 sprint 4

## Context

Sprint 4 requires alert thresholds and an alert-inspection procedure. CONTRACT section 1 does not list a component that evaluates alert rules.

## Options considered

- Add vmalert (VictoriaMetrics component).
- Use Grafana alerting.
- No automated alerts.

## Decision

Proposed (E1 proposal): add vmalert as a new component with a small budget of 0.1 CPU / 128 MiB. It is not listed in CONTRACT section 1, so adding it requires a contract PR approved by all three engineers. Not final until then.

## Consequences

The budget is an E1 estimate, to be checked by measurement. Until the contract is changed, alert rules can be written as files but vmalert is not part of the agreed stack.

## How to change

Open a PR on docs/CONTRACT.md sections 1 and 8 (version bump and changelog), approved by all three engineers. Then set this ADR to Accepted.
