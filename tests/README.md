# Tests

Shared pytest harness for ChronosML (shared folder: change via pull request).

## Layout

- `tests/repo/`: repository structure and convention checks. `test_t095_docs_integration.py` checks that every script named in the runbooks exists, that host-capable Python scripts answer `--help`, that PowerShell scripts run with `-DryRun`, that the handover maps the sprint outputs of project.txt sections 14 and 17, and that no evidence template contains PASS.
- `tests/static/`: static validation (lint, template, schema) of configs.
- `tests/stubs/`: tests for the E1-owned stubs of Engineer 2/3 deliverables.
- `tests/e2e/`: end-to-end tests (need Docker, marked `live`).
- `tests/app/`: Engineer 2 application tests (producer, inference API, forecaster).
- `tests/ml/`: Engineer 2 data, models and mlops tests.
- `tests/security/`: Engineer 3 security gate and policy tests.
- `tests/fixtures/`: test data.
- `tests/load/`: load-test scripts and their checks.
- `tests/_lib/`: helpers (`paths.py`, `tools.py`, `yamlutil.py`).

## Running

    pip install -r tests/requirements-dev.txt
    python -m pytest tests                       # full suite (acceptance), Docker required
    python -m pytest tests -m "not live"         # static checks only
    python -m pytest tests -m live               # live tests (containers), Docker required

Live tests are marked `live` and exist in several folders (including `tests/static`), so select them by marker, not by folder. The static set starts no live container, but the external tools still run in pinned Docker images.

External tools (terraform, helm, kubeconform, actionlint, k6, promtool, VictoriaMetrics, yq)
run in pinned Docker images defined in `tests/_lib/tools.py`. Tests marked `live` start
containers, and all tools need Docker, so Docker must be running.

kubeconform runs without network, with the Kubernetes schemas kept in `tests/_lib/schemas/`. When a
manifest uses a new kind, add it to `tests/_lib/update_schemas.py`, run
`python -m tests._lib.update_schemas` and commit the result.

## Long-running live tests

Live tests start Docker containers (Compose stacks, pinned tool images, local images built from the Dockerfiles of `application/`, `models/`, `mlops/` and `security/`). They are grouped by marker (`live`) and by folder:

| Group | Folder | Content |
|---|---|---|
| Platform | `tests/static`, `tests/stubs`, `tests/e2e` | Pinned tool images (terraform, helm, promtool and others), stub stack, real MVP stack |
| Application | `tests/app` | Producer, inference API, forecaster images and performance scripts |
| ML | `tests/ml` | Training, DVC, MLflow, drift, Prefect and scenario 2 and 3 scripts |
| Security | `tests/security` | Semgrep, Trivy, Cleanlab, ModelScan, Cosign gates, scenario 1 and the audit |

With a warm Docker build cache the full suite should take about 15 minutes or less. The first run builds the local images and is slower.

Run a subset (Docker must be running for all of them):

    python -m pytest tests -m "not live"                  # no long-running container tests
    python -m pytest tests -m live                        # only the live tests
    python -m pytest tests/security                       # one group
    python -m pytest tests/ml tests/app                   # several groups
    python -m pytest tests/e2e -m live                    # live tests of one folder
    python -m pytest tests -k t093                        # one task by its test file name
    python -m pytest tests/repo/test_t096_final.py        # final repository acceptance checks

`tests/repo/test_t096_final.py` checks the final state: a test file per task T-046 to T-095, no `docs/evidence/runs` or tracked `reports/` file, `data/creditcard.csv` untracked and ignored, no tracked pickle-like file, Dockerfile policy for the E2 and E3 folders, `docs/CONTRACT.md` unchanged since the T-045 merge and every Proposed ADR listed in `docs/handover.md`. It needs the git history, so run it from a checkout and not from an archive.

## Host versus Docker

Host tests may import only the Python standard library, pytest, PyYAML and the host-installed fastapi, uvicorn, pydantic, httpx, numpy, psycopg and scikit-learn. Install them with `pip install -r tests/requirements-app.txt` (versions pinned with `==`). Everything else (xgboost, pandas, prophet, statsmodels, evidently, prefect, mlflow, dvc, cleanlab, modelscan, semgrep, trivy, cosign, Kafka clients) runs only inside Docker:

- Third-party images are pinned in `PINNED_IMAGES` (`tests/_lib/tools.py`), never `:latest`.
- Local images are built from a small Dockerfile in the owning folder with `tests/_lib/images.py` (`build_image`, `container`, `network`, `wait_http`, `free_port`, `repo_copy`). Tags are `chronosml-test/<name>:local`, and containers and networks are always removed.
- Code in hyphenated folders such as `application/inference-api` is imported with `tests/_lib/imports.py` (`load_module`).
- Tests that start containers are marked `live`.

## No-skip rule

Skipped and xfailed tests are turned into failures by `tests/conftest.py`
("skips are not allowed (acceptance must be meaningful)"). A missing prerequisite
(for example Docker) fails the test. Tests must not write inside the repository; use `tmp_path`.
