# MLOps runner image: Prefect flows (retraining and drift check) with the tools the pipeline steps call.
# Build context: the repository root (no root .dockerignore needed, BuildKit reads Dockerfile.dockerignore):
#   docker build -f mlops/runner/Dockerfile -t chronosml-runner:local .
# Content: Prefect (same version as the Compose server image), the MLflow client, XGBoost, scikit-learn,
# Evidently, cleanlab, modelscan, the cosign binary and bash. The code is copied from data/, models/,
# mlops/, security/ and infrastructure/ci/run-gate.sh to /app (read-only for the runtime user); only
# /app/reports is writable (gate reports, pipeline work directory, lineage.json). All data is SYNTHETIC.
# Run: see mlops/README.md.
FROM python:3.12-slim-bookworm

# The cosign binary comes from the image pinned as PINNED_IMAGES['cosign'] in tests/_lib/tools.py.
COPY --from=gcr.io/projectsigstore/cosign:v2.4.1 /ko-app/cosign /usr/local/bin/cosign

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp \
    HOME=/tmp \
    PYTHONPATH=/app \
    PREFECT_HOME=/tmp/prefect \
    PREFECT_SERVER_ANALYTICS_ENABLED=false \
    DO_NOT_TRACK=1

COPY mlops/runner/requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt && rm /tmp/requirements.txt

# Allow a cold Prefect API to finish database migrations before a local flow starts.
ENV PREFECT_SERVER_EPHEMERAL_STARTUP_TIMEOUT_SECONDS=120 \
    MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false \
    MLFLOW_DISABLE_TELEMETRY=true

WORKDIR /app
COPY data/ ./data/
COPY models/ ./models/
COPY mlops/ ./mlops/
COPY security/ ./security/
COPY infrastructure/ci/run-gate.sh ./infrastructure/ci/run-gate.sh
RUN mkdir -p /app/reports /app/mlruns && chown 10001:10001 /app/reports /app/mlruns

USER 10001
CMD ["python", "-m", "mlops.flows.retrain_flow", "--help"]
