# Build context: application/inference-api/ (CONTRACT section 8). Synthetic data only.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY chronos_inference ./chronos_inference

# Runs with --read-only and tmpfs /tmp: nothing is written outside /tmp.
USER 10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "chronos_inference"]
