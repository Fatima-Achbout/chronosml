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
COPY training/train.py training/tracking.py training/metrics.py training/evaluate.py training/params.yaml training/params.v2.yaml training/params.fixture.yaml ./
COPY evaluation/report.py ./

USER 10001
ENTRYPOINT ["python", "/app/train.py"]
