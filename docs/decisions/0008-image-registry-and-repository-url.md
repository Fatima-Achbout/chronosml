# ADR 0008: Image registry and GitHub repository URL

## Status

Proposed

## Decider

E1

## Contract reference

CONTRACT.md section 11 #8; section 9

## Context

CONTRACT section 9 pushes images to ghcr.io. The GitHub owner and repository are not known yet.

## Options considered

- ghcr.io with the owner placeholder.
- Another registry (not proposed in the sources).

## Decision

Proposed default: ghcr.io/<owner>/chronosml-<service>. Until the owner and repository are known, gitops/ uses the placeholder CHANGE_ME_OWNER for the owner and the repository URL. This is an E1 proposal for the placeholder.

## Consequences

Replacing CHANGE_ME_OWNER is a single search and replace in gitops/ and CI. Images are tagged with the Git short SHA, never only latest (CONTRACT section 8).

## How to change

When the owner is known, E1 replaces CHANGE_ME_OWNER and marks this ADR Accepted.
