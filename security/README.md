# security/

Owner: Engineer 3 (DevSecOps / SecMLOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

Security policy and checks for code, images, secrets, data and models. Gates fail closed: a missing tool, input, report, signature or threshold gives a non-zero exit with a readable reason, and exit 0 only on an explicit pass (CONTRACT section 9, ADR-0013). All test data is synthetic, and fake secrets are generated at test time, never committed.

## Planned layout

- `ci`: gate entrypoints run by `infrastructure/ci/run-gate.sh`.
- `semgrep`: static analysis rules.
- `trivy`: image and filesystem scan policy.
- `secrets`: secret scanning.
- `sealed-secrets`: sealed secret handling.
- `cosign`: signing and verification.
- `cleanlab`: training data quality check.
- `modelscan`: model artifact scan.
- `policy`: severity thresholds and approved exceptions.
- `config`: shared gate configuration.
- `deploy`: deployment-side checks.
- `provenance`: artifact and deployment provenance.
- `scenarios`: poisoning scenario and rejection tests.
- `audit`: final audit and security report.

## Status

The folder is empty apart from this file. Each later task fills its part and updates this README.
