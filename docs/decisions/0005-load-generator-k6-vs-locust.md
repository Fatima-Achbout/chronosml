# ADR 0005: Load generator: k6 vs Locust and traffic profile

## Status

Proposed

## Decider

E1

## Contract reference

CONTRACT.md section 11 #5; section 4; project.txt sections 5 and 11

## Context

project.txt section 9 says the load generator and traffic profile are E1 decisions to propose and document. Sprint 5 needs reproducible baseline and spike tests. The figures '< 20 ms' and 'x10 traffic peak' are demonstration objectives, not guaranteed performance.

## Options considered

- k6.
- Locust.

## Decision

Proposed default (E1 proposal): k6 for spike tests because of low RAM, Locust kept optional (CONTRACT section 11). Traffic profile proposal: a baseline with a constant arrival rate (constant-arrival-rate executor), and a spike profile that raises the rate to x10 the baseline. Baseline rate, spike duration and ramp are not fixed here. The numbers are demo objectives to be measured and reported with hardware, load, duration and p50/p95/p99 percentiles.

## Consequences

Load scripts are written in Sprint 5 with the rate as a parameter. No result is claimed before a real run.

## How to change

E1 edits this ADR and the load test parameters. Switching tool needs no contract change.
