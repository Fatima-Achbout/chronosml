"""kubeconform helper (pinned Docker image from tests/_lib/tools.py)."""
from pathlib import Path

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

KUBERNETES_VERSION = "1.30.0"
# The schemas are kept in the repository and refreshed by tests/_lib/update_schemas.py. kubeconform runs
# without network, so its result depends on the manifests only.
SCHEMAS = Path(__file__).resolve().parent / "schemas"
KUBERNETES_SCHEMAS = "/schemas/kubernetes/{{.ResourceKind}}{{.KindSuffix}}.json"
CRD_SCHEMAS = "/schemas/crds/{{.Group}}/{{.ResourceKind}}_{{.ResourceAPIVersion}}.json"


def _run(args, stdin=None):
    mounts = [(REPO_ROOT, "/repo", "ro"), (SCHEMAS, "/schemas", "ro")]
    return tools.docker_run("kubeconform", args, stdin=stdin, mounts=mounts, network="none")


def kubeconform(paths_or_text, crds=False):
    """Validate manifests with kubeconform -strict -summary; returns CompletedProcess.

    paths_or_text: a manifest string (sent on stdin), or a path / list of paths
    (files or directories inside the repository, mounted read-only).
    crds=True also accepts the custom resources of tests/_lib/schemas/crds.
    """
    args = ["-strict", "-summary", "-kubernetes-version", KUBERNETES_VERSION, "-schema-location", KUBERNETES_SCHEMAS]
    if crds:
        args += ["-schema-location", CRD_SCHEMAS]
    if isinstance(paths_or_text, (str, bytes)) and not isinstance(paths_or_text, Path):
        text = paths_or_text.decode("utf-8") if isinstance(paths_or_text, bytes) else paths_or_text
        if "\n" in text or text.lstrip().startswith(("apiVersion", "---", "#")):
            return _run(args + ["-"], stdin=text)
        paths_or_text = [text]
    elif isinstance(paths_or_text, Path):
        paths_or_text = [paths_or_text]
    targets = []
    for item in paths_or_text:
        p = Path(item)
        if not p.is_absolute():
            p = REPO_ROOT / p
        targets.append("/repo/" + p.resolve().relative_to(REPO_ROOT).as_posix())
    return _run(args + targets)
