# Build context: infrastructure/images/mlflow/
# Official MLflow image plus the two drivers the server needs here:
# psycopg[binary] (PostgreSQL backend store) and boto3 (MinIO artifact store).
FROM ghcr.io/mlflow/mlflow:v3.18.0

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp

# Apply the Debian security updates published after the base image was built, and remove the build tools
# of the base image: the server does not use them and their copies of wheel and jaraco.context carry fixed HIGH
# vulnerabilities (Trivy gate, T-061).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

RUN pip install "psycopg[binary]==3.3.9" boto3==1.35.49 \
    && pip uninstall -y setuptools wheel

# Prefect executes training jobs. Keep this service dedicated to tracking and registry APIs.
ENV MLFLOW_SERVER_ENABLE_JOB_EXECUTION=false \
    MLFLOW_DISABLE_TELEMETRY=true

USER 10001
EXPOSE 5000
