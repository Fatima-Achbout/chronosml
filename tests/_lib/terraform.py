"""Run terraform fmt/init/validate in the pinned container on a copy of a module."""
from pathlib import Path

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

STEPS = {
    "fmt": "terraform fmt -check -recursive -diff",
    "init": "terraform init -backend=false -input=false",
    "validate": "terraform validate -no-color",
}


def validate(module_dir):
    """Return {step: CompletedProcess}; stops after the first failing step.

    The repo is mounted read-only; the module is copied to /tmp so that
    .terraform/ and lock files never land in the working tree.
    """
    rel = Path(module_dir)
    if rel.is_absolute():
        rel = rel.relative_to(REPO_ROOT)
    rel = rel.as_posix()
    results = {}
    for name, command in STEPS.items():
        script = f"set -e; cp -r /repo/{rel} /tmp/module; cd /tmp/module; "
        for prev in list(STEPS)[: list(STEPS).index(name)]:
            if prev != "fmt":
                script += STEPS[prev] + " >/dev/null; "
        script += command
        res = tools.docker_run("terraform", ["-c", script], entrypoint="sh", timeout=900)
        results[name] = res
        if res.returncode != 0:
            break
    return results
