# Build context: infrastructure/images/mlflow/
# Official MLflow image plus the two drivers the server needs here:
# psycopg2-binary (PostgreSQL backend store) and boto3 (MinIO artifact store).
FROM ghcr.io/mlflow/mlflow:v2.17.2

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    HOME=/tmp

RUN pip install psycopg2-binary==2.9.10 boto3==1.35.49

USER 10001
EXPOSE 5000
