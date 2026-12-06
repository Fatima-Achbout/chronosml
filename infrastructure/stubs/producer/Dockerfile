# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
# Build context: infrastructure/stubs/producer/
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY producer_core.py app.py ./

USER 10001
EXPOSE 8001
ENTRYPOINT ["python", "/app/app.py"]
