# ADR 0001: Local cluster: Kind vs K3s

## Status

Proposed

## Decider

E1

## Contract reference

CONTRACT.md section 11 #1; project.txt section 9

## Context

project.txt section 9 lists Kind vs K3s as open and says E1 proposes and documents it. Sprint 3 needs a local cluster and documented resource requirements. Target is a 16 GB laptop.

## Options considered

- Kind: Kubernetes in Docker containers.
- K3s: lightweight Kubernetes distribution.

## Decision

Proposed default (E1 proposal): Kind with 1 control-plane node and 1 worker node. CONTRACT section 11 gives the reason: simple on laptops, runs in Docker.

## Consequences

Cluster config and Sprint 3 docs target Kind. Resource needs are measured and documented in Sprint 3, not assumed here.

## How to change

Open a PR changing this ADR and the cluster config under infrastructure/. Cluster choice is decided by E1.
