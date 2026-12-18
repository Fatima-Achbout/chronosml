# ADR 0002: Secrets: Sealed Secrets vs Vault

## Status

Accepted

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

Sealed Secrets, because it uses less RAM (CONTRACT section 11). Proposed by E1, confirmed by E3 in T-068: the policy is `security/sealed-secrets/POLICY.md` and the final inventory is `security/SECRETS.md`. Local dev keeps using an untracked .env copied from .env.example with placeholder values only.

## Consequences

Kubernetes secrets are committed only as sealed objects. Secret names come from CONTRACT section 3 (marked secret) and the inventory in `security/SECRETS.md`. `security/sealed-secrets/check_sealed.py` verifies the manifests under `gitops/` (command in `docs/runbooks/secrets.md`, step "E3 verification"). The sealed files are generated per cluster and are not in the repository yet: the check reports them as `PENDING: seal with the cluster key`. The confirmation covers the policy, not a real cluster run.

## How to change

E1 and E3 update this ADR in a PR; if Vault is chosen, Helm values and gitops/ change accordingly.
