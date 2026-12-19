# Build context: security/modelscan  (docker build -t chronosml-modelscan:local security/modelscan)
# Libraries only (pinned modelscan and its dependencies, see requirements.txt); bash comes with the
# Debian base image. The gate files are not copied: mount a working copy of the repository and run
#   docker run --rm -v "$PWD:/work" -w /work --entrypoint bash chronosml-modelscan:local \
#     infrastructure/ci/run-gate.sh modelscan --model <dir>
# Optional modelscan extras (h5py, tensorflow) are not installed: such formats are blocked by the
# allow-list anyway, and modelscan then reports a DEPENDENCY error, which also blocks.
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

WORKDIR /work
USER 10001
CMD ["modelscan", "--version"]
