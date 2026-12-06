"""helm lint / helm template through the pinned Docker image (tests/_lib/tools.py).

The repository is mounted read-only at /repo; helm never writes inside it.
Paths may be absolute inside the repository or relative to the repository root.
"""
from pathlib import Path

from tests._lib import tools
from tests._lib.paths import REPO_ROOT


class HelmError(Exception):
    """helm exited non-zero; str() carries the command and its stderr."""

    def __init__(self, args_list, result):
        self.result = result
        super().__init__("helm %s failed (exit %d):\n%s" % (
            " ".join(args_list), result.returncode, result.stderr or result.stdout))


def _repo_path(path):
    p = Path(path)
    if not p.is_absolute():
        p = REPO_ROOT / p
    return "/repo/" + p.resolve().relative_to(REPO_ROOT).as_posix()


def _values_args(values_files):
    args = []
    for values in values_files or []:
        args += ["--values", _repo_path(values)]
    return args


def lint(chart, values):
    """helm lint --strict; returns the CompletedProcess (caller checks returncode).

    values: a values file or a list of values files.
    """
    if isinstance(values, (str, Path)):
        values = [values]
    args = ["lint", "--strict", _repo_path(chart)] + _values_args(values)
    return tools.docker_run("helm", args)


def template(chart, release, namespace, values_files, set_values=None, set_files=None):
    """helm template; returns the rendered manifest text, raises HelmError on failure.

    set_values: dict key -> value, passed with --set-string (always strings, so a tag
    such as '0000000' is never turned into a number; '' sets an empty string).
    set_files: dict key -> repository file, passed with --set-file.
    """
    if isinstance(values_files, (str, Path)):
        values_files = [values_files]
    args = ["template", release, _repo_path(chart), "--namespace", namespace]
    args += _values_args(values_files)
    for key, value in (set_values or {}).items():
        args += ["--set-string", "%s=%s" % (key, value)]
    for key, path in (set_files or {}).items():
        args += ["--set-file", "%s=%s" % (key, _repo_path(path))]
    result = tools.docker_run("helm", args)
    if result.returncode != 0:
        raise HelmError(args, result)
    return result.stdout
