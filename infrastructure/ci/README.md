# CI helpers

Owner: Engineer 1. Used by `.github/workflows/ci.yml` (CONTRACT section 9).

`run-gate.sh <gate> [args]` runs one security gate supplied by Engineer 3.

- Entrypoint: `${SECURITY_DIR:-security/ci}/<gate>.sh` (ADR-0013). Gate `cleanlab` runs `python security/cleanlab_check.py`.
- The entrypoint is run with `bash <entry>` when it is a readable regular file, even without the executable bit (Windows checkouts and the orchestrator cannot record git file modes).
- Missing entrypoint: prints `BLOCKED: gate <gate> not delivered (CONTRACT section 9)` and exits 2 (fail closed).
- Otherwise the output is teed to `reports/<gate>/report.txt` and the exit code is the gate's.

Run it from the repository root, for example `bash infrastructure/ci/run-gate.sh trivy ghcr.io/<owner>/chronosml-producer:<sha>`.


`detect-changes.sh` decides whether the `cleanlab` and `modelscan` gates run: it reads `EVENT_NAME`, `BASE_SHA`, `HEAD_SHA` and `RETRAINING`, runs `git diff --name-only`, and writes `run=true|false` to `$GITHUB_OUTPUT`. It runs when `data/`, `models/`, `mlops/`, `security/cleanlab_check.py`, `security/cleanlab/`, `security/modelscan/` or `security/policy/` changed, or on `workflow_dispatch` with `retraining=true`. If the diff cannot be computed it runs the gates (fail closed).

Release jobs (`cosign-sign`, `verify`, `deploy`) use `if: ${{ !failure() && !cancelled() }}`, so skipped gates do not block them but a failed gate stops every later job. `deploy` also requires a push to `main`. It runs `infrastructure/scripts/update_image_tag.py` on each `gitops/envs/local/values-<svc>.yaml` and pushes `deploy: <short sha> [skip ci]`. The ArgoCD sync after that push is a manual verification step (no live cluster in CI).

`retry.sh <command>` repeats a command that depends on the network: 5 attempts, waiting 5, 10, 20 and 40 seconds. It returns the exit code of the last attempt, so a lasting failure still stops the pipeline. The workflow uses it for the image builds and pushes, the package installs, the Trivy database, the signatures and their verification, and the GitOps push. `registry-login.sh <registry>` does the same for the registry login and passes the token through standard input. Tests and scan gates are never retried, because a finding is a result. For the actions that install Trivy and Cosign, a `.curlrc` makes their downloads retry.
