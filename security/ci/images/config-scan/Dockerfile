# Image used by the T-084 tests to run the config-scan gate (security/ci/config-scan.sh).
# Base: PINNED_IMAGES['trivy'] in tests/_lib/tools.py (Alpine 3.20); the helm binary comes from
# PINNED_IMAGES['helm'] (a static binary). bash, python3 and PyYAML are pinned Alpine 3.20 packages.
FROM aquasec/trivy:0.57.1

COPY --from=alpine/helm:3.16.2 /usr/bin/helm /usr/local/bin/helm

RUN apk add --no-cache bash=5.2.26-r0 python3=3.12.13-r0 py3-yaml=6.0.1-r3

# Writable HOME, trivy cache and temporary directory for the non-root user.
RUN mkdir -p /cache /tmp && chown 10001:10001 /cache && chmod 1777 /tmp
ENV HOME=/tmp \
    TRIVY_CACHE_DIR=/cache \
    TRIVY_NO_PROGRESS=true

USER 10001
