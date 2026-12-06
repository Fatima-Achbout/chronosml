# ADR 0011: Dedicated chaos test namespace chronosml-test

## Status

Proposed

## Decider

E1 (contract PR required)

## Contract reference

CONTRACT.md section 8 rule 8; project.txt section 11

## Context

project.txt section 11 says chaos experiments run only in test environments, bounded and recoverable. CONTRACT section 8.8 lists four namespaces: chronosml-app, chronosml-data, chronosml-mlops, chronosml-obs. It has no test namespace.

## Options considered

- Run chaos in an existing namespace.
- Add a dedicated namespace chronosml-test.

## Decision

Proposed (E1 proposal, not yet part of the contract): a dedicated namespace chronosml-test. Chaos Mesh experiments are limited to this namespace. This is not final until a contract PR adding it to section 8.8 is approved by all three engineers.

## Consequences

Until the contract PR is approved, this namespace is an assumption and must stay configurable. Chaos Mesh must not target the four contract namespaces.

## How to change

Open a PR on docs/CONTRACT.md section 8.8 (version bump and changelog line), approved by E1, E2 and E3. Then set this ADR to Accepted.
