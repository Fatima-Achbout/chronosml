# ChronosML security report

Owner: Engineer 3 (DevSecOps / SecMLOps). Sprint 6 deliverable (project.txt section 17, task 4: findings, mitigations, residual risks). Related: [THREAT_MODEL.md](THREAT_MODEL.md), [POLICY.md](POLICY.md), [CHECKLIST.md](CHECKLIST.md), [audit/README.md](audit/README.md).

ChronosML is a demonstration on SYNTHETIC, simulated transactions (data/generate_dataset.py). There are no real banking systems, payments or personal data. This report describes the controls of the demo platform. It is not a certification and it claims no real-world protection level. This committed file holds no scan result and no measurement: results come from running the audit command and are written to `reports/security-audit/` (gitignored).

## Scope

In scope: the repository (code, Dockerfiles, Compose files, Helm charts, GitOps manifests, workflow), the three service images (producer, inference-api, forecaster), the training and runner images, the training data and model artifacts, the secrets handling and the release signatures. The assets and trust boundaries are those of [THREAT_MODEL.md](THREAT_MODEL.md).

Out of scope: a real bank environment, production cloud infrastructure, regulatory certification, the GitHub organisation settings (branch protection, team handles), and the content of the public dataset.

## Controls and mitigations

Every threat of the THREAT_MODEL is listed with the controls that mitigate it and the command that checks them. The audit command (`python security/audit/run_audit.py`) runs the checks marked "audit".

| Threat | Mitigation | Check |
|---|---|---|
| TM-01 Poisoned training data | Schema check `data/schema.json`; Cleanlab label-issue gate `security/cleanlab_check.py`; provenance chain of data and model `security/provenance/`; promotion blocked and `champion` unchanged (scenario `security/scenarios/scenario1_poisoning.py`). | `provenance-verify` (audit, needs `--provenance-root`); `cleanlab` gate in CI; scenario 1 |
| TM-02 Vulnerable dependencies and base images | Trivy gate on the filesystem and the images (`security/ci/trivy.sh`); Semgrep gate (`security/ci/semgrep.sh`); pinned requirements and base images; USER 10001 (`docs/conventions/dockerfile-guidelines.md`). | `trivy-fs`, `trivy-image`, `semgrep`, `pin-check` (audit) |
| TM-03 Exposed secrets | Dev placeholders only in `.env.example`; secret scanner `security/secrets/check_secrets.py` on files and images; Sealed Secrets policy `security/sealed-secrets/` with plaintext Secrets forbidden; config scan of credentials in Compose, Helm and Dockerfiles. | `secrets`, `secrets-image`, `sealed-secrets`, `config-scan` (audit) |
| TM-04 Tampered or unsafe model artifact | XGBoost JSON only (`models/artifact/chronosml_artifact.py`); ModelScan gate `security/ci/modelscan.sh` with the format allow-list and sha256 check; Cosign signing and verification (`security/cosign/SIGNING.md`); provenance of the artifact. | `modelscan`, `cosign-verify`, `provenance-verify` (audit) |
| TM-05 Forged or malformed Kafka events | Schema v1 validation and dead-letter queue in the inference API (`application/schemas/`, `application/inference-api/`); Compose ports bound to 127.0.0.1; Semgrep rules on the services. | `semgrep`, `config-scan` (audit); `tests/app/` |
| TM-06 Forecast signal manipulation | Bounds and stale-signal fallback in the KEDA ScaledObject; fail-safe cases in [FAILSAFE.md](FAILSAFE.md); configuration scan of the charts and chaos manifests. | `config-scan` (audit); `tests/security/test_t086_forecast_failsafe.py` |
| TM-07 Unauthorised promotion | Promotion only through the gated pipeline and `security/policy/approve.py`; signature verified before promotion; promotion freeze during an incident (`tests/security/test_t087_incident_freeze.py`); deployment-side check `security/deploy/verify_release.py`. | `cosign-verify`, `provenance-verify` (audit); promotion policy tests |
| TM-08 CI supply chain | Dependency pin check (requirements `==`, Dockerfile `FROM` pinned, actions by release tag); CODEOWNERS review; gates called through `infrastructure/ci/run-gate.sh`, a missing gate blocks (ADR-0013); expiring exceptions with an owner (`security/exceptions.json`). | `pin-check` (audit); `tests/security/test_t069_ci_security_wiring.py` |

Exceptions are accepted only through the process in [POLICY.md](POLICY.md): each has an owner, a justification and an expiry date, and an expired or invalid entry blocks. The exceptions in force at the time of an audit are listed in its generated report.

## Residual risks

- RR-01 No admission controller: the cluster does not reject an unsigned or unscanned image at admission. Signatures are verified by the pipeline and by `security/deploy/verify_release.py`, not by the cluster.
- RR-02 Keyless signing depends on GitHub OIDC (ADR-0010): the signer identity is only as trustworthy as the GitHub workflow and its branch protection. Local audits verify in key mode only.
- RR-03 Cleanlab thresholds are calibrated on SYNTHETIC data only (`security/cleanlab/calibrate.py`). They may not transfer to other data, and a subtle or clean-label poisoning can stay under the threshold.
- RR-04 Single-node Redpanda and PostgreSQL: no replication, so a node loss loses availability and possibly recent data.
- RR-05 Sealed Secrets controller key backup: without a backup of the controller key every sealed file is undecryptable after the cluster is recreated (`security/sealed-secrets/POLICY.md`). The backup is a manual operator task that the audit cannot verify.

The residual risks listed in [THREAT_MODEL.md](THREAT_MODEL.md) (subtle poisoning, a compromised signing identity, unauthenticated Redpanda in the local demo, forecast values inside the bounds, public dev placeholders) also remain. A pending sealed manifest is a gap, not a control: it stays listed as pending until it is sealed with the cluster key.

## Findings

Status: **NOT RUN**. Verdict: NOT RUN.

This section is generated by the audit command, not written by hand. This committed file records no finding, no severity and no count, because no audit result is committed. To produce the findings:

```bash
python security/audit/run_audit.py --quick   # semgrep, secrets, pin check, modelscan
python security/audit/run_audit.py           # full audit
```

```powershell
.\security\audit\run_audit.ps1 -Quick
```

The command writes `reports/security-audit/AUDIT-YYYYMMDD-NN/summary.json` and `SECURITY_REPORT.md` from the actual tool outputs: a findings table (tool, id, severity, location, status blocked, excepted, pending or info), the exceptions in force with their expiry, mitigations, residual risks, and a verdict computed from the findings (any blocking finding gives FAIL). Sealed manifests that `security/sealed-secrets/check_sealed.py` reports as pending appear as findings with status pending and are never counted as passed. Keep the generated folder with the evidence of the demo; do not paste its numbers into this file.
