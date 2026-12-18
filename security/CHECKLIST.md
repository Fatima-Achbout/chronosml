# Release security checklist

Owner: Engineer 3. Run the commands from the repository root before a release. Each item states the command. A command marked "planned" is delivered by the named task and is a blocking gap until then. Results are saved to `reports/` (gitignored), never committed, and never copied into docs as measurements. All data is SYNTHETIC.

An item passes only on exit code 0 with a readable report. A missing tool or report is a failure.

| # | Item | Command | Status |
|---|---|---|---|
| 1 | Required checks configured on `main` (nine CONTRACT section 9 jobs, no force push) | Check the GitHub branch protection settings; list the jobs with `python -m pytest tests/security/test_t051_threat_model.py` | Manual plus existing test |
| 2 | Owners declared | `python -m pytest tests/repo/test_t002_codeowners.py` | Existing |
| 3 | Unit and integration tests | `python -m pytest tests -m "not live"` | Existing |
| 4 | No secrets in Git or images | `bash infrastructure/ci/run-gate.sh secrets` | Planned T-062 |
| 5 | Static code scan, no ERROR finding | `bash infrastructure/ci/run-gate.sh semgrep` | Planned T-060 |
| 6 | Dockerfile policy (pinned base, USER 10001) | `python -m pytest tests/static/test_t015_dockerfile_policy.py` | Existing |
| 7 | Image scan, no CRITICAL/HIGH with a fix | `bash infrastructure/ci/run-gate.sh trivy` | Planned T-061 |
| 8 | Dataset schema, provenance and label check (VP-1, VP-3, VP-2) | `bash infrastructure/ci/run-gate.sh cleanlab` | Planned T-075 |
| 9 | Model scan and format allow-list (VP-4) | `bash infrastructure/ci/run-gate.sh modelscan` | Planned T-076 |
| 10 | Evaluation against champion (VP-5) | `python -m pytest tests/ml/test_t050_training.py` for the training entry point; the comparison is delivered by T-073 | Partial |
| 11 | Artifacts signed by digest | `bash infrastructure/ci/run-gate.sh cosign-sign` | Planned T-067 |
| 12 | Signatures verified (VP-6) | `bash infrastructure/ci/run-gate.sh verify` | Planned T-067 |
| 13 | No incident freeze active (VP-7) | `bash infrastructure/ci/run-gate.sh promotion-freeze` | Planned T-087 |
| 14 | Sealed Secrets only in `gitops/` | `python -m pytest tests/static/test_t021_secrets.py` | Existing |
| 15 | Exceptions have owner, justification and unexpired date | Review the exception file of each gate (`.trivyignore` for Trivy) | Planned T-061 |
| 16 | Threat model, rules and validation points consistent | `python -m pytest tests/security/test_t051_threat_model.py` | Existing |
| 17 | Alias `champion` unchanged after any failed check | Compare the `model_version` field of the inference API ready endpoint before and after the run | Manual, automated by T-080 |
| 18 | Deploy only verified digests | `bash infrastructure/ci/run-gate.sh deploy` after `verify` passes | Planned T-085 |
