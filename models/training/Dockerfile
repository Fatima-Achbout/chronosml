# Build context: models/  (docker build -f models/training/Dockerfile models)
# Training and evaluation image for the SYNTHETIC-data XGBoost baseline.
# mlflow-skinny is the tracking client for train.py --mlflow (version pinned to infrastructure/images/mlflow).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp \
    HOME=/tmp

WORKDIR /app
COPY training/requirements.txt .
RUN pip install -r requirements.txt
COPY artifact/chronosml_artifact.py ./
COPY training/train.py training/tracking.py training/metrics.py training/evaluate.py training/params.yaml training/params.fixture.yaml ./
# models/evaluation/report.py runs in this image from a read-only mount (-v models/evaluation:/eval:ro,
# python /eval/report.py). COPY evaluation/report.py ./ needs '!evaluation/report.py' in
# Dockerfile.dockerignore (outside the T-088 scope); see models/README.md.

USER 10001
ENTRYPOINT ["python", "/app/train.py"]
