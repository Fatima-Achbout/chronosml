# ADR 0009: Target environment

## Status

Proposed

## Decider

All

## Contract reference

CONTRACT.md section 11 #9; project.txt section 9

## Context

project.txt section 9 asks whether the target is local only, a local cluster or remote, and notes that production infrastructure is out of scope.

## Options considered

- Local only.
- Remote cluster (not defined in the sources).

## Decision

Proposed default: local only (CONTRACT section 11). The decider is all three engineers.

## Consequences

Terraform, Helm and GitOps target a local cluster. No cloud resources are created.

## How to change

A remote target requires a new ADR and a contract PR approved by all three engineers.
