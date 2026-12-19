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

## Documents

- [THREAT_MODEL.md](THREAT_MODEL.md): scope, assets, trust boundaries, threats TM-01 to TM-08 with controls, gates, owners and tests, and residual risks.
- [POLICY.md](POLICY.md): minimum branch, secret, image and model-release rules, severity definitions and the exception process.
- [CHECKLIST.md](CHECKLIST.md): release checklist with the command for each item.
- [VALIDATION_POINTS.md](VALIDATION_POINTS.md): data and model validation points VP-1 to VP-7 agreed with Engineer 2.
- [FAILSAFE.md](FAILSAFE.md): forecast fail-safe cases (missing, stale, invalid, hostile signals), expected behaviour, evidence commands and residual risks (T-086, `tests/security/test_t086_forecast_failsafe.py`).

The test 	ests/security/test_t051_threat_model.py checks that these documents are complete and consistent (paths exist or are planned with a task id, the nine CONTRACT section 9 jobs appear in POLICY.md, every validation point is used by a threat control).

## Status

The documents above are delivered (T-051). The gate scripts and configuration listed under Planned layout are delivered by later tasks (T-052 to T-094); each task updates this README.