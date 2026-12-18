# Dockerfile guidelines

These rules apply to every service image (CONTRACT.md section 8). They are enforced by `tests/_lib/dockerfile_policy.py`. Engineer 2 and Engineer 3 write the application Dockerfiles; Engineer 1 owns the rules and the check.

## Rules

| # | Rule | Checked automatically |
|---|---|---|
| 1 | Pinned base image: every `FROM` has an explicit tag or digest, never `latest`. Prefer a `-slim` variant. | yes |
| 2 | Run as non-root: the final stage sets the numeric `USER 10001`. | yes |
| 3 | No secrets in the image: no `ENV`/`ARG` whose name contains `PASSWORD`, `SECRET`, `TOKEN` or `KEY` with a non-empty default. Secrets come from the environment at run time (`.env.example` placeholders for dev). | yes |
| 4 | No `ADD` from a URL. Use `COPY`, or download with a pinned checksum in a `RUN`. | yes |
| 5 | A `.dockerignore` sits next to the Dockerfile (exclude `.git`, `.env`, tests, caches, data). | yes |
| 6 | No `--privileged` anywhere. | yes |
| 7 | `EXPOSE` the port given for the service in CONTRACT.md section 1. | review |
| 8 | Read-only root filesystem friendly: write only to `/tmp` (set `TMPDIR=/tmp`) or mounted volumes; no bytecode (`PYTHONDONTWRITEBYTECODE=1`). | review |
| 9 | Logs go to stdout/stderr (`PYTHONUNBUFFERED=1`), never to files. | review |
| 10 | Build context is the service folder, or the repository root when the image needs shared files. State which one in a comment and in the folder README. | review |

## Enforcement (blocking)

Rules 1 to 6 are blocking for every Dockerfile under `infrastructure/`, `application/`, `models/`, `mlops/` and `security/`, present and future. `tests/static/test_t015_dockerfile_policy.py::test_e2_e3_dockerfiles_pass` applies `tests/_lib/dockerfile_policy.check` to each of them and fails on any violation. Files whose name ends in `.dockerignore` (for example `models/training/Dockerfile.dockerignore`) are ignore files, not Dockerfiles, and are skipped.

Runtime hardening of the `producer` and `inference-api` images is checked live by `tests/app/test_t059_image_hardening.py`. For each image the test verifies that:

- `docker inspect` reports `Config.User` `10001`;
- no `ENV` whose name contains `PASSWORD`, `SECRET`, `TOKEN` or `KEY` has a value;
- the container runs with `--read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges:true`;
- the exact healthcheck command of `docker-compose.yml` succeeds inside the running container;
- logs are one line per record on stdout and respect `LOG_LEVEL`;
- the image size is printed (information only, no threshold).

## Reference skeleton

```dockerfile
# Build context: <service folder>/
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .

USER 10001
EXPOSE 8000
ENTRYPOINT ["python", "/app/app.py"]
```

Reference implementations: `infrastructure/stubs/inference-api/Dockerfile`, `infrastructure/images/mlflow/Dockerfile`.

## Image tagging

- Every image built by CI is tagged with the git short SHA (`git rev-parse --short HEAD`), for example `ghcr.io/<owner>/inference-api:3f2a9c1`.
- On a release, the same image also gets the semantic version tag (`1.2.0`).
- An image is never published with only `latest`. `latest` may exist as an extra convenience tag but deployments reference the SHA or semver tag.

## Running the check

From the repository root:

```bash
python -m pytest tests/static/test_t015_dockerfile_policy.py
```

Directly, from the `tests/` folder (used by CI later):

```bash
python -m _lib.dockerfile_policy ../infrastructure ../application
```

The command prints `OK` or `FAIL` per Dockerfile and exits with 1 when any violation is found.
