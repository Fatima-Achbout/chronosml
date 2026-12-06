# STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
# Build context: infrastructure/stubs/forecaster/
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TMPDIR=/tmp

WORKDIR /app
COPY forecaster_core.py app.py ./

USER 10001
EXPOSE 8002
ENTRYPOINT ["python", "/app/app.py"]
