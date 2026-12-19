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

## config-scan (T-084)

- `config-scan.sh` (no argument): renders every chart of `infrastructure/helm` with every `gitops/envs/*/values-*.yaml` into a temporary directory (`helm template`; no `helm` gives exit 2), runs `trivy config` (HIGH and CRITICAL) on the rendered manifests, `docker-compose.yml`, the Compose stub override and the Dockerfiles, then `../config/check_config.py` (standard library and PyYAML) with the ChronosML rules: custom service pods non-root (uid 10001), read-only root filesystem, no privilege escalation, all capabilities dropped, no privileged, `hostPath`, `hostNetwork` or `hostPID`, CPU and memory limits, pinned images, secrets only through `secretKeyRef` or `envFrom` of the Secrets inventoried in `../SECRETS.md`, Compose host ports on `127.0.0.1`, k6 scripts that take the target from an environment variable with a local default and hold no credentials, Chaos Mesh manifests limited to `chronosml-test` (ADR-0011) with a bounded duration. Rules, exception format and limits: [../config/README.md](../config/README.md).
- Exceptions only through `../exceptions.json` (entries with `"tool": "config-scan"`, each with owner, justification and expiry). A covered finding is printed with its owner, expiry and justification; an invalid or expired entry blocks.
- Reports under `reports/config-scan/`: `result.txt` (ends with `RESULT: PASSED` or `RESULT: BLOCKED`), `findings.json`, `trivy-config.json`.
- Exit codes: 0 pass, 1 blocked, 2 the gate cannot run or decide (no `helm`, no `trivy`, no python or PyYAML, a missing input, a failed render, no Trivy report): fail closed.
- `images/config-scan/Dockerfile`: the pinned Trivy image (`PINNED_IMAGES['trivy']`) with the pinned helm binary (`PINNED_IMAGES['helm']`) and pinned bash, python3 and PyYAML, used by `tests/security/test_t084_config_scan.py`. The tests run the gate offline with `TRIVY_SKIP_CHECK_UPDATE=true` (the checks bundled in the Trivy binary).

The tests that require 'the exception has not expired' (the three `KSV014` entries of `../exceptions.json` expire on 2027-03-31) and any scan result tied to the current vulnerability database or to downloaded Trivy checks depend on the current date. They will start failing over time: renew or remove the exception after review, and re-triage new findings.

Run the gate locally with the pinned image from the repository root:

```bash
docker build -t chronosml-config-scan security/ci/images/config-scan
docker run --rm -v "$PWD:/work" -w /work -e TRIVY_SKIP_CHECK_UPDATE=true --entrypoint bash chronosml-config-scan infrastructure/ci/run-gate.sh config-scan
```

The container writes `reports/` into the mounted repository (gitignored).

## secrets (T-062)

- `secrets.sh`: gate entrypoint. `secrets.sh` scans the git-tracked files of the current directory, `secrets.sh --image <ref>` inspects a local image (`Config.Env` and `docker history --no-trunc`). It runs `security/secrets/check_secrets.py` (standard library only). Exit 0 clean, 1 finding, 2 the gate cannot run (no python or no scanner: fail closed).
- The scanner reports private key blocks, AWS access key ids, high-entropy literals assigned to secret-named keys, Kubernetes `Secret` objects with data, tracked `.env` files and values of the CONTRACT secret variables that differ from the `.env.example` placeholders. Rules, exit codes and limits: [../secrets/README.md](../secrets/README.md). Inventory of the secrets: [../SECRETS.md](../SECRETS.md).
- The workflow job that calls the gate is added in T-069.

Run it from the repository root:

```bash
bash infrastructure/ci/run-gate.sh secrets
bash infrastructure/ci/run-gate.sh secrets --image <image-ref>
```

With the pinned python image (no git inside, the files are walked):

```bash
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash python:3.12-slim-bookworm infrastructure/ci/run-gate.sh secrets
```

## modelscan (T-076)

- `modelscan.sh [--model] [<model_dir> ...]`: model directories from the arguments, else the environment variable `MODEL_DIR`, else `tests/fixtures/model` (when CI has no candidate model it checks the committed fixture and says so). For each directory it runs the format allow-list and sha256/metadata verification with `../modelscan/chronosml_artifact.py` (vendored copy of `models/artifact/chronosml_artifact.py`) and `modelscan -p <dir> -r json`. A CRITICAL, HIGH or MEDIUM issue, any modelscan error, a forbidden or unexpected file or a tampered sha256 blocks; "no supported files" passes only for a valid XGBoost JSON artifact.
- Exit codes: 0 pass, 1 blocked, 2 the gate cannot run or decide (no `modelscan` binary, no python, missing directory or report): fail closed.
- Reports under `reports/modelscan/`: `result.txt` (ends with `RESULT: PASSED` or `RESULT: BLOCKED (<reason>)`) and `summary.json` with `result` and `model_sha256` (read by T-077), plus the raw modelscan output.
- The image is built from `../modelscan/Dockerfile` (pinned modelscan); the tests run the gate in it, and once in the pinned `bash` image without modelscan (exit 2).

Policy, severities and the verified exit-code mapping of modelscan: [../modelscan/README.md](../modelscan/README.md).

```bash
docker build -t chronosml-modelscan security/modelscan
docker run --rm -v "$PWD:/work" -w /work --entrypoint bash chronosml-modelscan infrastructure/ci/run-gate.sh modelscan --model <dir>
```

## cosign-sign and verify (T-067)

- `cosign-sign.sh` (CI job 7) and `verify.sh` (CI job 8): arguments are image references by digest (`repo@sha256:<64 hex>`; tag-only references are rejected with exit 2) and `--model <dir>` (signs or verifies `<dir>/model.json`; signature `model.json.sig`, plus `model.json.bundle` and `model.json.pem` in keyless mode).
- `COSIGN_MODE=keyless` (default, GitHub OIDC) or `key` (`COSIGN_KEY` file and `COSIGN_PASSWORD` from a secret to sign, `COSIGN_PUBLIC_KEY` to verify; transparency log off). Keyless verification pins the issuer `https://token.actions.githubusercontent.com` and the identity regexp `CHRONOSML_SIGNER_IDENTITY_REGEXP` (default: `ci.yml` of this repository on `refs/heads/main`, owner placeholder per ADR-0008).
- Empty input (pull requests push no images): exit 0 with `NOTHING TO SIGN: no pushed image digests` only when `PUSH_IMAGE` is `false`; `PUSH_IMAGE=true` gives exit 1; `PUSH_IMAGE` unset gives exit 2. A missing `cosign` gives exit 2. A missing or invalid signature gives exit 1.
- `CHRONOSML_COSIGN_EXTRA_ARGS` adds cosign flags and is test only (image commands only, for example `--allow-http-registry` for a local registry).
- `images/cosign/Dockerfile`: the pinned bash image with the cosign binary from the pinned cosign image, used by `tests/security/test_t067_cosign.py` (starts a pinned `registry:2` container, key mode only).

What is signed, where signatures live and where they are verified: [../cosign/SIGNING.md](../cosign/SIGNING.md). Decision: [ADR-0010](../../docs/decisions/0010-cosign-mode.md).

```bash
docker build -t chronosml-cosign-gate security/ci/images/cosign
docker run --rm -v "$PWD:/work" -w /work -e PUSH_IMAGE=false --entrypoint bash chronosml-cosign-gate infrastructure/ci/run-gate.sh cosign-sign
```
