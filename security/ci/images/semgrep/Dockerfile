# Image used by the T-060 tests to run the Semgrep gate (security/ci/semgrep.sh).
# The base image is the one pinned in tests/_lib/tools.py PINNED_IMAGES['semgrep'].
FROM semgrep/semgrep:1.95.0

# semgrep.sh needs bash. The base image already has it; install it only if missing.
RUN command -v bash >/dev/null 2>&1 || apk add --no-cache bash

# Writable HOME for semgrep when run as the non-root user.
ENV HOME=/tmp \
    SEMGREP_SEND_METRICS=off

USER 10001
