# Image used by the T-061 tests to run the Trivy gate (security/ci/trivy.sh).
# The base image is the one pinned in tests/_lib/tools.py PINNED_IMAGES['trivy'] (Alpine 3.20).
FROM aquasec/trivy:0.57.1

# trivy.sh needs bash (the base image only has busybox sh).
RUN apk add --no-cache bash=5.2.26-r0

# Writable cache and HOME for the non-root user. The tests mount the named Docker volume
# chronosml-test-trivy-cache on /cache so the vulnerability database is downloaded once.
RUN mkdir -p /cache /tmp && chown 10001:10001 /cache && chmod 1777 /tmp
ENV HOME=/tmp \
    TRIVY_CACHE_DIR=/cache \
    TRIVY_NO_PROGRESS=true

USER 10001
