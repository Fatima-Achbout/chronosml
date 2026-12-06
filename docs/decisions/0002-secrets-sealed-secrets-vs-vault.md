# ADR 0002: Secrets: Sealed Secrets vs Vault

## Status

Proposed

## Decider

E1 + E3

## Contract reference

CONTRACT.md section 11 #2; section 3

## Context

NF-03 forbids plaintext secrets in Git. project.txt section 9 lists Sealed Secrets vs Vault as open, decided with Engineer 3. E3 owes a secrets decision and list of secrets to seal in Sprint 3.

## Options considered

- Sealed Secrets.
- Vault.

## Decision

Proposed default (E1 proposal, E1+E3 to confirm): Sealed Secrets, because it uses less RAM (CONTRACT section 11). Local dev keeps using an untracked .env copied from .env.example with placeholder values only.

## Consequences

Kubernetes secrets are committed only as sealed objects. Secret names come from CONTRACT section 3 (marked secret). E3 supplies the final list.

## How to change

E1 and E3 update this ADR in a PR; if Vault is chosen, Helm values and gitops/ change accordingly.
