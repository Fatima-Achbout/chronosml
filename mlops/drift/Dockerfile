# Build context: mlops/drift  (docker build -t chronosml-drift:local mlops/drift)
# Drift and data-quality monitor (EvidentlyAI) for SYNTHETIC data. A monitor, not a gate: it writes
# report.html, report.json and summary.json and exits 0 when they were produced (2 on error).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp \
    HOME=/tmp

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY drift.py policy.py windows.py evidently_runner.py thresholds.yaml ./

WORKDIR /work
USER 10001
ENTRYPOINT ["python", "/app/drift.py"]
