# ADR 0010: Cosign mode: keyless vs key pair

## Status

Proposed

## Decider

E3

## Contract reference

CONTRACT.md section 11 #10; section 9, jobs 7 and 8

## Context

CONTRACT section 9 has the cosign-sign and verify jobs. E3 sets the key or keyless setup. E1 wires the jobs.

## Options considered

- Keyless signing with GitHub OIDC.
- Key pair.

## Decision

Proposed default: keyless in CI (CONTRACT section 11). The decider is E3.

## Consequences

No signing key is stored in Git. E3 documents exactly which artifacts are signed and the verify policy.

## How to change

E3 updates this ADR; a key pair would need a secret handled per ADR 0002.
