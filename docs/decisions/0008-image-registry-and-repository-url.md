# ADR 0008: Image registry and GitHub repository URL

## Status

Accepted

## Decider

E1

## Contract reference

CONTRACT.md section 11 #8; section 9

## Context

CONTRACT section 9 pushes images to ghcr.io. The GitHub owner and repository were not known when this record was written. The repository is now https://github.com/Fatima-Achbout/chronosml.

## Options considered

- ghcr.io with the owner placeholder.
- Another registry (not proposed in the sources).

## Decision

Images are named ghcr.io/<owner>/chronosml-<service>, with the owner in lowercase: ghcr.io/fatima-achbout/chronosml-<service>. ArgoCD reads https://github.com/Fatima-Achbout/chronosml.git, and the signer identity pins the same repository with the case GitHub uses in its OIDC certificates.

## Consequences

The placeholder CHANGE_ME_OWNER is no longer used in gitops/, the charts or the policies. security/deploy/verify_release.py still blocks it, so a new placeholder can never be deployed. Images are tagged with the Git short SHA, never only latest (CONTRACT section 8).

## How to change

If the repository moves, replace the owner in gitops/, infrastructure/helm/, security/policy/promotion.yaml and security/ci/verify.sh. CI computes the owner from the repository that runs it.
