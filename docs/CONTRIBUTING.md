# Contributing to ChronosML

Ownership follows docs/CONTRACT.md section 10 and is enforced through `docs/CODEOWNERS`.

## Branch naming

`main` is protected: nobody pushes to it directly.

| Pattern | Use |
|---|---|
| `task/<id>` | Work on a planned task, for example `task/T-002` |
| `feature/<area>-<topic>` | New functionality, for example `feature/observability-dashboards` |
| `fix/<topic>` | Bug fixes, for example `fix/compose-healthcheck` |

## Pull requests

- Every change reaches `main` through a pull request using `docs/pull_request_template.md`.
- One owner per folder. A change in a folder you do not own is a cross-area change: open a PR and get the review of that folder's owner.
- Never merge anything that breaks `docker compose up` from a clean checkout.
- Definition of done: code tested, documented, runnable by another engineer, observable where relevant.
- Never commit secrets. Use only the placeholder values from `.env.example`.
- Never record measurements you did not take. Latency, throughput and scaling figures need hardware, load, duration and percentiles.

## Contract changes

Any change to `docs/CONTRACT.md` requires a pull request approved by all three engineers (E1 Platform/DevOps, E2 ML/MLOps/AIOps, E3 DevSecOps/SecMLOps). Bump the version and add a changelog line in the same PR.

## Commit messages

Format: `<type>(<area>): <summary>`, with the task ID in the body or footer when one exists.

- Types: `feat`, `fix`, `docs`, `test`, `ci`, `chore`, `refactor`.
- Areas: `infra`, `gitops`, `observability`, `ci`, `compose`, `app`, `mlops`, `data`, `models`, `security`, `tests`, `docs`.
- Imperative present tense, summary under 72 characters. Example: `docs(docs): add CODEOWNERS (T-002)`.

## Required CI checks

The workflow `.github/workflows/ci.yml` runs these jobs in order (CONTRACT.md section 9). All of them are required status checks:

1. `test`
2. `semgrep`
3. `build`
4. `trivy`
5. `cleanlab`
6. `modelscan`
7. `cosign-sign`
8. `verify`
9. `deploy`

## Manual GitHub settings

These settings are applied by hand in the GitHub UI (Settings > Branches > Branch protection rule for `main`). They are not automated.

1. Require a pull request before merging; disallow direct pushes to `main`.
2. Require review from Code Owners (uses `docs/CODEOWNERS`) with at least 1 approval.
3. Require status checks to pass before merging, and select the nine jobs listed above.
4. Require branches to be up to date before merging.
5. Do not allow force pushes or deletion of `main`.

Placeholder handles: `docs/CODEOWNERS` uses the placeholder teams `@chronosml/e1-platform`, `@chronosml/e2-ml` and `@chronosml/e3-security` because the real GitHub handles are unknown. Replace them with real users or teams before enabling code-owner review. Until then GitHub cannot resolve the owners.

GitHub reads `CODEOWNERS` and `pull_request_template.md` from `docs/`, so no other `.github/` files are needed for these rules.
