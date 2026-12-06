# Tests

Shared pytest harness for ChronosML (shared folder: change via pull request).

## Layout

- `tests/repo/`: repository structure and convention checks.
- `tests/static/`: static validation (lint, template, schema) of configs.
- `tests/stubs/`: tests for the E1-owned stubs of Engineer 2/3 deliverables.
- `tests/e2e/`: end-to-end tests (need Docker, marked `live`).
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

## No-skip rule

Skipped and xfailed tests are turned into failures by `tests/conftest.py`
("skips are not allowed (acceptance must be meaningful)"). A missing prerequisite
(for example Docker) fails the test. Tests must not write inside the repository; use `tmp_path`.
