# Build context: application/inference-api/ (CONTRACT section 8). Synthetic data only.
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TMPDIR=/tmp 

# The python base image sets GPG_KEY (a public fingerprint). Clear it: no secret-looking ENV may have a value.
ENV GPG_KEY=

# Apply the Debian security updates published after the base image was built (Trivy gate, T-061).
RUN apt-get update \
    && apt-get upgrade -y --no-install-recommends \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY chronos_inference ./chronos_inference

# Runs with --read-only and tmpfs /tmp: nothing is written outside /tmp.
USER 10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "chronos_inference"]
