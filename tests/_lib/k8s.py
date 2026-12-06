"""kubeconform helper (pinned Docker image from tests/_lib/tools.py)."""
from pathlib import Path

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

KUBERNETES_VERSION = "1.30.0"
CRD_SCHEMA_LOCATION = (
    "https://raw.githubusercontent.com/datreeio/CRDs-catalog/main/"
    "{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"
)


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
            return tools.docker_run("kubeconform", args + ["-"], stdin=text)
        paths_or_text = [text]
    elif isinstance(paths_or_text, Path):
        paths_or_text = [paths_or_text]
    targets = []
    for item in paths_or_text:
        p = Path(item)
        if not p.is_absolute():
            p = REPO_ROOT / p
        targets.append("/repo/" + p.resolve().relative_to(REPO_ROOT).as_posix())
    return tools.docker_run("kubeconform", args + targets)
