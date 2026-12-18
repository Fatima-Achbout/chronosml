# Image used by the T-067 tests to run the cosign gates (security/ci/cosign-sign.sh and verify.sh).
# Base: PINNED_IMAGES['bash'] in tests/_lib/tools.py; the cosign binary comes from PINNED_IMAGES['cosign'].
FROM bash:5.2

COPY --from=gcr.io/projectsigstore/cosign:v2.4.1 /ko-app/cosign /usr/local/bin/cosign

# Writable HOME for the non-root user (cosign keeps small state files there).
RUN mkdir -p /tmp && chmod 1777 /tmp
ENV HOME=/tmp

USER 10001
