# security/audit

Owner: Engineer 3. Implements project.txt section 17 Sprint 6 tasks 1 and 4 (final code, container, dependency, secret and signature review; security report). All data is SYNTHETIC. This folder holds no result: every finding is parsed from the output of a tool run by the audit command and written to `reports/security-audit/` (gitignored).

## Files

| File | Role |
|---|---|
| `run_audit.py` | The audit command. Standard library only; needs Docker, except for `--only pin-check`. |
| `run_audit.ps1` | Windows PowerShell 5.1 wrapper (`-Quick`, `-DryRun`, `-ModelDir`, `-VerifyImage`, ...). |

The committed report with scope, controls, residual risks and the `Findings` placeholder is [../SECURITY_REPORT.md](../SECURITY_REPORT.md).

## Usage

From the repository root:

```bash
python security/audit/run_audit.py --quick        # semgrep, secrets, pin-check, modelscan
python security/audit/run_audit.py                # every check whose inputs are available
python security/audit/run_audit.py --dry-run      # print the plan, run nothing
```

```powershell
.\security\audit\run_audit.ps1 -Quick
.\security\audit\run_audit.ps1 -ModelDir C:\models\champion
.\security\audit\run_audit.ps1 -VerifyImage 'registry.local/app@sha256:<digest>' -CosignPublicKey cosign.pub
```

The command copies the tracked and not ignored files of the repository (or of `--repo-root`) to a temporary folder, runs the gates there and removes the folder. The repository itself is never written, and ignored files such as `.env` are never audited. Output folder: `reports/security-audit/AUDIT-YYYYMMDD-NN/` (`NN` counts the audits of the day; `--output-dir` and `--id` change it).

## Checks

| Check (`--only`) | What runs | Where |
|---|---|---|
| `pin-check` | Every `requirements*.txt` line uses `==`, every Dockerfile `FROM` (and `COPY --from`) has a fixed tag or digest, every GitHub action uses a release tag or a commit SHA. | Host, no Docker. |
| `semgrep` | `run-gate.sh semgrep` | `security/ci/images/semgrep`. |
| `secrets` | `run-gate.sh secrets` on the repository files. | Pinned Python image (`PINNED_IMAGES['python']`). |
| `modelscan` | `run-gate.sh modelscan --model <dir>` on the `--model-dir` directories (a champion exported from the registry), else the committed fixture `tests/fixtures/model`. The report says which one. | `security/modelscan`. |
| `sealed-secrets` | `security/sealed-secrets/check_sealed.py`. Manifests it reports as `PENDING` become findings with status `pending`. | Config-scan image. |
| `config-scan` | `run-gate.sh config-scan` (offline). | `security/ci/images/config-scan`. |
| `trivy-fs` | `run-gate.sh trivy --fs .` | `security/ci/images/trivy`, network on, vulnerability database in the volume `chronosml-audit-trivy-cache`. |
| `trivy-image` | Builds the producer, inference-api, forecaster, console, training and runner images from the copy, saves each and runs `run-gate.sh trivy --input <archive>`. | Same Trivy image. |
| `secrets-image` | `security/secrets/check_secrets.py --image <ref>` on the same six images. Runs on the host because it needs the Docker daemon. | Host. |
| `cosign-verify` | `run-gate.sh verify` for each `--verify-image <repo>@sha256:<digest>` and `--verify-model <dir>`. Key mode: needs `--cosign-public-key <file>`. Runs only when an input is given. | `security/ci/images/cosign`. |
| `provenance-verify` | `security/provenance/verify.py --root <--provenance-root>` in key mode. Runs only when the input is given. | `security/provenance`. |

`--quick` runs `semgrep`, `secrets`, `pin-check` and `modelscan` only. `--only a,b` runs the named checks (not with `--quick`). A check that did not run is listed under `not_run` and in the report, never as passed. The images of the audited services are removed at the end (`--keep-images` keeps them); the images that run the gates stay in the Docker cache with the label `chronosml-audit=1`.

## Output

`summary.json` keys: `schema` (`chronosml-security-audit/1`), `id`, `generated_at` (UTC), `mode` (`quick` or `full`), `synthetic_data` (always true), `git_commit`, `verdict`, `verdict_reason`, `counts`, `findings`, `checks`, `not_run`, `exceptions`, `mitigations`, `residual_risks`, `inputs`, `tool_images`.

- `findings[]` has `tool`, `id`, `severity` (`critical`, `high`, `medium`, `low`, `info`), `location`, `status` and `detail`. Status is `blocked` (a blocking finding), `excepted` (covered by a valid, unexpired exception), `pending` (reported as pending by its tool, for example a sealed manifest that is not sealed yet) or `info` (listed only). `counts` has one number per status and `total`. There is no count of passed items.
- `checks[]` has `name`, `tool`, `status` (`passed`, `blocked`, `pending`, `error`), `exit_code`, `note` and the raw reports kept under `raw/<check>/` (the output of the gate and the files it wrote under `reports/`).
- `exceptions[]` lists every entry of `security/exceptions.json` and `security/trivy/.trivyignore` with owner, expiry and state (`active`, `expired`, `invalid`). An expired or invalid entry is itself a blocking finding (tool `exceptions`).
- `SECURITY_REPORT.md` is rendered from the same data: verdict, scope, findings table, exceptions in force, mitigations mapped to the THREAT_MODEL ids, residual risks.

Verdict, computed only from the findings and the checks that ran:

| Verdict | Condition | Exit code |
|---|---|---|
| `FAIL` | at least one `blocked` finding, a tool that could not run (a blocking finding with id `gate-cannot-run`), or no check ran | 1 |
| `PASS_WITH_PENDING` | no blocking finding, at least one `pending` finding | 0 |
| `PASS` | no blocking finding and nothing pending | 0 |

Exit code 2 means a usage or tooling error (no Docker, a bad argument, an unexpected failure); nothing is written. Gates fail closed: a missing tool, input or report is a blocking finding, never a pass.

## Limits

- The findings describe the repository at the time of the run. Trivy results depend on the vulnerability database of that day, and exceptions expire (the committed ones on 2027-03-31). Re-run the audit instead of reading an old report.
- Without `--model-dir` the model check covers the committed fixture, not a champion model. The report states it.
- Without `--verify-image`, `--verify-model` and `--provenance-root` no signature or provenance is verified. Keyless verification (`--cosign-mode keyless`) needs network access to the Sigstore services and the GitHub OIDC identity of the release; the local audit is meant for key mode.
- The audit does not replace the CI gates. It runs the same gates once, over everything, and collects the output.

Tests: `python -m pytest tests/security/test_t094_audit.py` (host tests with a fake runner, live tests with the real gates in Docker).
