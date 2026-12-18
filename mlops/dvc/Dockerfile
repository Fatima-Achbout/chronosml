# Build context: mlops/dvc  (docker build -t chronosml-dvc:local mlops/dvc)
# DVC client for the SYNTHETIC dataset: dvc add / push / pull against the MinIO bucket 'data'.
# Credentials are never baked in: pass AWS_ACCESS_KEY_ID and AWS_SECRET_ACCESS_KEY at run time.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HOME=/home/dvc \
    TMPDIR=/tmp

# git: DVC tracks .dvc files in a git repository. The repository is a bind mount owned by
# another user, hence safe.directory '*' (system level, container only).
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/* \
    && git config --system safe.directory '*' \
    && useradd --uid 10001 --user-group --create-home --home-dir /home/dvc --shell /usr/sbin/nologin dvc

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY version_dataset.sh /app/version_dataset.sh

WORKDIR /repo
USER 10001
ENTRYPOINT ["dvc"]
