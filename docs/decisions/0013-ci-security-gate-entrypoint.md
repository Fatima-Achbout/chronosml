# ADR 0013: CI security gate entrypoint convention

## Status

Proposed

## Decider

E3 to confirm

## Contract reference

CONTRACT.md section 9; project.txt NF-03

## Context

CONTRACT section 9 says E3 delivers each check as a command returning exit code 0 on pass and non-zero on block. It names one script, security/cleanlab_check.py for the cleanlab job. Other entrypoint paths are not defined. NF-03 requires images, data and models to be checked before promotion.

## Options considered

- One script per job under security/ci/.
- Entrypoints declared in a manifest file.
- Inline commands in the workflow.

## Decision

Proposed (E1 proposal): CI job N of CONTRACT section 9 calls security/ci/<job-name>.sh. The exception is cleanlab, which uses security/cleanlab_check.py as stated in the contract. The runner executes a shell entrypoint with `bash <entry>` when it is a readable regular file, with or without the executable bit, because Windows checkouts cannot record git file modes. A missing entrypoint is a blocking failure (exit 2, fail closed, NF-03). The first delivered entrypoint is security/ci/semgrep.sh (T-060): it exits 2 when semgrep is missing, 1 on a blocking finding or an invalid or expired exception, 0 on pass. E3 confirms. The convention is not in the contract.

## Consequences

The workflow never skips a gate whose script is absent. E1 stubs under infrastructure/stubs/ may stand in during development and carry the STUB header.

## How to change

E3 confirms or amends this ADR. Recording it in CONTRACT section 9 needs a PR approved by all three engineers.
