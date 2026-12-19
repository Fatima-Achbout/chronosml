# Image used by the T-092 tests to run security/provenance/collect.py and verify.py with cosign and bash.
# Base: PINNED_IMAGES['python'] in tests/_lib/tools.py; the cosign binary comes from PINNED_IMAGES['cosign'].
# The scripts use only the Python standard library and are mounted from the repository (read-only).
FROM python:3.12-slim-bookworm

COPY --from=gcr.io/projectsigstore/cosign:v2.4.1 /ko-app/cosign /usr/local/bin/cosign

# Writable HOME for the non-root user (cosign keeps small state files there); the repository is read-only.
ENV HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /work
USER 10001
