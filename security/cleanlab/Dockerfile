# Build context: security/cleanlab  (docker build -t chronosml-cleanlab:local security/cleanlab)
# Libraries only (cleanlab, scikit-learn, numpy, PyYAML). The gate script is not copied: mount the
# repository read-only and run, from a writable working directory holding a copy of the gate files:
#   docker run --rm -v "$PWD:/repo:ro" -v "$WORK:/work" -w /work --entrypoint "" chronosml-cleanlab:local \
#     bash infrastructure/ci/run-gate.sh cleanlab --data /data/creditcard.csv
# numpy is pinned to the same version as tests/requirements-app.txt so a dataset regenerated here
# matches the DVC md5 (data/generate_dataset.py is byte-reproducible for one numpy version).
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
CMD ["python", "-c", "import cleanlab, sklearn, numpy, yaml; print('cleanlab', cleanlab.__version__)"]
