"""Run 'docker compose config' and return the parsed result."""
import json

from tests._lib import tools
from tests._lib.paths import REPO_ROOT


class ComposeError(Exception):
    """docker compose config failed; the message contains its stderr."""


def config(files, env_file, profiles=()):
    """Return the resolved Compose model (dict) from 'docker compose config --format json'."""
    cmd = ["docker", "compose"]
    for f in files:
        cmd += ["-f", str(f)]
    cmd += ["--env-file", str(env_file)]
    for p in profiles:
        cmd += ["--profile", p]
    cmd += ["config", "--format", "json"]
    res = tools.run(cmd, timeout=120)
    if res.returncode != 0:
        raise ComposeError("%s failed (exit %d):\n%s" % (" ".join(cmd), res.returncode, res.stderr))
    return json.loads(res.stdout)
