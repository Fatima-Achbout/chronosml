# ADR 0014: Metrics retention period for VictoriaMetrics

## Status

Proposed

## Decider

E1

## Contract reference

CONTRACT.md section 4; section 8

## Context

CONTRACT section 4 sets scraping every 15 s and section 8 sets the victoriametrics budget (0.5 CPU / 512 MiB). No retention period is defined.

## Options considered

- 15 days.
- Longer periods (more disk and memory).

## Decision

Proposed (E1 proposal): 15d, set through the VictoriaMetrics retention flag and kept configurable.

## Consequences

Metric history older than 15 days is dropped. Evidence for scenarios must be exported into the evidence pack before then.

## How to change

E1 changes the retention value in Compose and Helm values and updates this ADR.
