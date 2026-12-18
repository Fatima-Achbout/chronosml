# .github/workflows/

## Purpose

GitHub Actions workflow structure (build stages, required tests, artifact tags, promotion, rollback). Engineer 1 owns the structure; Engineers 2 and 3 contribute jobs.

## Owner

Engineer 1 (Platform/DevOps).

## Contributions

Engineer 2 and Engineer 3 contribute to this folder via pull request reviewed by Engineer 1 (docs/CONTRACT.md section 10).

## ci.yml: jobs with Engineer 2 and 3 content

The nine jobs, their order and their `needs` chain are fixed by docs/CONTRACT.md section 9. Every gate runs through `infrastructure/ci/run-gate.sh` (ADR-0013) and fails closed. Every `uses:` is pinned to a release tag and no tool is installed as latest.

| Job | Engineer 2 / 3 content |
|---|---|
| `test` | Installs `tests/requirements-app.txt`, then runs `python -m pytest tests/app tests/ml tests/security -m "not live"`. The Dockerfile policy step covers `infrastructure`, `application`, `models`, `mlops` and `security`. |
| `semgrep` | Installs semgrep from `security/semgrep/requirements.txt` (same version as `PINNED_IMAGES['semgrep']`), runs the semgrep gate, then the `secrets` gate. Each has its own report artifact (`report-semgrep`, `report-secrets`). |
| `build` | Builds the Engineer 2 service images (unchanged). |
| `trivy` | Installs trivy with `aquasecurity/setup-trivy` at the version of `PINNED_IMAGES['trivy']`, scans each image (`report-trivy-<service>`), and runs `run-gate.sh trivy --fs .` once, in the `producer` leg, with the artifact `report-trivy-fs`. |
| `cleanlab`, `modelscan` | Engineer 3 gates, run only when `data/`, `models/` or `mlops/` change or when retraining is requested. |
| `cosign-sign`, `verify` | Install cosign at the version of `PINNED_IMAGES['cosign']` and run in keyless mode. `PUSH_IMAGE` has the same expression as in `build`, so an empty digest list means "nothing to sign" only when no image was pushed (T-067). |
| `deploy` | Engineer 1 only: updates image tags in `gitops/`. |

## Live tests are not run in CI

The live Engineer 2 and Engineer 3 tests (`-m live`) need local image builds, so `ci.yml` runs them with `-m "not live"` filtered out. They are run locally (`python -m pytest tests -m live`) and by the retraining pipeline.
