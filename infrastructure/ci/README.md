# CI helpers

Owner: Engineer 1. Used by `.github/workflows/ci.yml` (CONTRACT section 9).

`run-gate.sh <gate> [args]` runs one security gate supplied by Engineer 3.

- Entrypoint: `${SECURITY_DIR:-security/ci}/<gate>.sh` (ADR-0013). Gate `cleanlab` runs `python security/cleanlab_check.py`.
- Missing or non-executable entrypoint: prints `BLOCKED: gate <gate> not delivered (CONTRACT section 9)` and exits 2 (fail closed).
- Otherwise the output is teed to `reports/<gate>/report.txt` and the exit code is the gate's.

Run it from the repository root, for example `bash infrastructure/ci/run-gate.sh trivy ghcr.io/<owner>/chronosml-producer:<sha>`.
