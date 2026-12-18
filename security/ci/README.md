# security/ci

Owner: Engineer 3. Gate entrypoints run by `bash infrastructure/ci/run-gate.sh <gate>` from the repository root (CONTRACT section 9, ADR-0013). Gates fail closed: exit 0 only on an explicit pass.

## semgrep (T-060)

- `semgrep.sh`: runs `semgrep scan --config security/semgrep/chronosml.yml --metrics=off --json` on the repository (plus the optional rule file `SEMGREP_EXTRA_CONFIG`), honouring the root `.semgrepignore`. It writes the raw JSON to `reports/semgrep/semgrep.json` and passes it to `semgrep_policy.py`. Exit 2 with `BLOCKED: semgrep not installed` when Semgrep is absent.
- `semgrep_policy.py` (standard library only): `ERROR` results block unless a valid, unexpired entry of `security/exceptions.json` covers them; `WARNING` and `INFO` are listed only; an invalid or expired entry blocks. Exit codes: 0 pass, 1 blocked, 2 input missing.
- `images/semgrep/Dockerfile`: the pinned Semgrep image (plus bash if missing), used by `tests/security/test_t060_semgrep_gate.py`.

Triage, exceptions and the CI artifact `report-semgrep`: [../semgrep/TRIAGE.md](../semgrep/TRIAGE.md).

Run the semgrep gate locally with the pinned image from the repository root:

```bash
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash semgrep/semgrep:1.95.0 infrastructure/ci/run-gate.sh semgrep
```

## trivy (T-061)

- `trivy.sh`: `trivy.sh <image-ref>` (as called by the `ci.yml` trivy job), `trivy.sh --fs <dir>`, `trivy.sh --input <image.tar>`. It validates `security/trivy/.trivyignore` first (every entry needs `# owner=<name> justification=<text> expires=YYYY-MM-DD` above it and must not be expired), runs Trivy with `security/trivy/trivy.yaml`, writes the JSON and table reports under `reports/trivy/` and returns Trivy's exit code. No argument, no `trivy` binary or no report gives exit 2 (fail closed); an invalid or expired exception gives exit 1.
- `images/trivy/Dockerfile`: the pinned Trivy image (`PINNED_IMAGES['trivy']`) plus pinned bash, used by `tests/security/test_t061_trivy_gate.py`. The tests cache the vulnerability database in the named Docker volume `chronosml-test-trivy-cache` (kept between runs; remove it with `docker volume rm chronosml-test-trivy-cache`).

Policy, exceptions, DB caching and review cadence: [../trivy/README.md](../trivy/README.md).

The tests that require 'the image scan exits 0' or 'the exception has not expired' depend on the current date and the CVE database. They will start failing over time: re-triage, update the pins in `application/*/requirements.txt` or the base image, or renew a justified exception.

Run the trivy gate locally on a directory with the pinned image from the repository root:

```bash
docker build -t chronosml-trivy-gate security/ci/images/trivy
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash chronosml-trivy-gate infrastructure/ci/run-gate.sh trivy --fs application
```
