"""Run external tools through pinned Docker images (never ':latest')."""
import functools
import subprocess
import time

import pytest

from tests._lib.paths import REPO_ROOT

PINNED_IMAGES = {
    "terraform": "hashicorp/terraform:1.9.8",
    "helm": "alpine/helm:3.16.2",
    "kubeconform": "ghcr.io/yannh/kubeconform:v0.6.7",
    "actionlint": "rhysd/actionlint:1.7.3",
    "k6": "grafana/k6:0.54.0",
    "promtool": "prom/prometheus:v2.54.1",
    "victoriametrics": "victoriametrics/victoria-metrics:v1.102.1",
    "vmalert": "victoriametrics/vmalert:v1.102.1",
    "bash": "bash:5.2",
    "yq": "mikefarah/yq:4.44.3",
    "python": "python:3.12-slim-bookworm",
    "postgres": "postgres:16-alpine",
    "redpanda": "redpandadata/redpanda:v24.2.7",
    "minio": "pgsty/minio:RELEASE.2026-08-04T00-00-00Z",
    "mc": "pgsty/mc:RELEASE.2026-11-12T00-00-00Z",
    "semgrep": "semgrep/semgrep:1.95.0",
    "trivy": "aquasec/trivy:0.77.0",
    "cosign": "gcr.io/projectsigstore/cosign:v2.4.1",
    "registry": "registry:2.8.3",
}


def run(cmd, timeout=600, input=None):
    """Run a host command; return CompletedProcess with text output."""
    return subprocess.run(
        cmd, capture_output=True, text=True, timeout=timeout, input=input,
        encoding="utf-8", errors="replace",
    )


def require_docker():
    """Fail (never skip) when Docker is unavailable."""
    try:
        res = run(["docker", "version"], timeout=60)
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.fail(f"Docker is required but 'docker version' could not run: {exc}")
    if res.returncode != 0:
        pytest.fail(
            "Docker is required but 'docker version' failed (is the daemon running?):\n"
            + res.stderr
        )


def _mount_spec(host, container, mode="ro"):
    # as_posix() yields 'C:/path', which Docker on Windows accepts.
    return f"{host.as_posix() if hasattr(host, 'as_posix') else str(host).replace(chr(92), '/')}:{container}:{mode}"


PULL_DELAYS = (5, 10, 20, 40)


@functools.cache
def ensure_image(image):
    """Pull image when it is missing, and again while the registry fails; a test never runs twice."""
    if run(["docker", "image", "inspect", image], timeout=60).returncode == 0:
        return
    for delay in (*PULL_DELAYS, None):
        res = run(["docker", "pull", "--quiet", image])
        if res.returncode == 0:
            return
        if delay is None:
            pytest.fail(f"docker pull {image} failed {len(PULL_DELAYS) + 1} times:\n{res.stderr}")
        time.sleep(delay)


def docker_run(image_key, args, mounts=None, workdir=None, entrypoint=None,
               stdin=None, network=None, timeout=600):
    """docker run --rm with the repo mounted read-only at /repo by default.

    mounts: list of (host_path, container_path[, mode]) tuples; when None the
    repository root is mounted read-only at /repo.
    """
    ensure_image(PINNED_IMAGES[image_key])
    cmd = ["docker", "run", "--rm"]
    if stdin is not None:
        cmd.append("-i")
    if mounts is None:
        mounts = [(REPO_ROOT, "/repo", "ro")]
    for m in mounts:
        cmd += ["-v", _mount_spec(*m)]
    if workdir:
        cmd += ["-w", workdir]
    if network:
        cmd += ["--network", network]
    if entrypoint is not None:
        cmd += ["--entrypoint", entrypoint]
    cmd.append(PINNED_IMAGES[image_key])
    cmd += list(args)
    return run(cmd, timeout=timeout, input=stdin)
