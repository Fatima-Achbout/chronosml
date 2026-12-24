"""kubeconform helper (pinned Docker image from tests/_lib/tools.py)."""
import functools
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

KUBERNETES_VERSION = "1.30.0"
CRD_SCHEMA_LOCATION = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
)

# Schemas come from raw.githubusercontent.com, which sometimes answers 429 or 503 for a few minutes.
# Only a failed download is tried again: an invalid manifest is a result and is returned at once.
DOWNLOAD_ERROR = "failed downloading schema"
RETRY_DELAYS = (5, 10, 20, 40, 60)


@functools.cache
def _schema_cache():
    """Folder shared by every kubeconform call of the test session, removed when Python exits."""
    return tempfile.TemporaryDirectory(prefix="kubeconform-", ignore_cleanup_errors=True)


def run_kubeconform(args, stdin=None, mounts=()):
    """Run kubeconform with the shared schema cache; retry while a schema cannot be downloaded."""
    mounts = [(REPO_ROOT, "/repo", "ro"), *mounts, (Path(_schema_cache().name), "/schema-cache", "rw")]
    for delay in (*RETRY_DELAYS, None):
        res = tools.docker_run("kubeconform", ["-cache", "/schema-cache", *args], stdin=stdin, mounts=mounts)
        if delay is None or res.returncode == 0 or DOWNLOAD_ERROR not in res.stdout + res.stderr:
            return res
        time.sleep(delay)


def download(url, timeout=120):
    """Return the body of url; retry when the server or the network fails, never on a 4xx except 429."""
    for delay in (*RETRY_DELAYS, None):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read()
        except OSError as exc:
            lasting = isinstance(exc, urllib.error.HTTPError) and exc.code < 500 and exc.code != 429
            if delay is None or lasting:
                raise
        time.sleep(delay)


def kubeconform(paths_or_text, crds=False):
    """Validate manifests with kubeconform -strict -summary; returns CompletedProcess.

    paths_or_text: a manifest string (sent on stdin), or a path / list of paths
    (files or directories inside the repository, mounted read-only).
    crds=True adds the datreeio CRDs-catalog schema location.
    """
    args = ["-strict", "-summary", "-kubernetes-version", KUBERNETES_VERSION]
    if crds:
        args += ["-schema-location", "default", "-schema-location", CRD_SCHEMA_LOCATION]
    if isinstance(paths_or_text, (str, bytes)) and not isinstance(paths_or_text, Path):
        text = paths_or_text.decode("utf-8") if isinstance(paths_or_text, bytes) else paths_or_text
        if "\n" in text or text.lstrip().startswith(("apiVersion", "---", "#")):
            return run_kubeconform(args + ["-"], stdin=text)
        paths_or_text = [text]
    elif isinstance(paths_or_text, Path):
        paths_or_text = [paths_or_text]
    targets = []
    for item in paths_or_text:
        p = Path(item)
        if not p.is_absolute():
            p = REPO_ROOT / p
        targets.append("/repo/" + p.resolve().relative_to(REPO_ROOT).as_posix())
    return run_kubeconform(args + targets)
