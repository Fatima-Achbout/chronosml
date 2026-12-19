# Image used by the T-084 tests to run the config-scan gate (security/ci/config-scan.sh).
# Base: PINNED_IMAGES['trivy'] in tests/_lib/tools.py (Alpine 3.24); the helm binary comes from
# PINNED_IMAGES['helm'] (a static binary). bash, python3 and PyYAML are pinned Alpine 3.24 packages.
FROM aquasec/trivy:0.77.0

COPY --from=alpine/helm:3.16.2 /usr/bin/helm /usr/local/bin/helm

RUN apk add --no-cache bash=5.3.9-r1 python3=3.14.11-r0 py3-yaml=6.0.3-r2

# Writable HOME, trivy cache and temporary directory for the non-root user.
RUN mkdir -p /cache /tmp && chown 10001:10001 /cache && chmod 1777 /tmp
ENV HOME=/tmp \
    TRIVY_CACHE_DIR=/cache \
    TRIVY_NO_PROGRESS=true

USER 10001
