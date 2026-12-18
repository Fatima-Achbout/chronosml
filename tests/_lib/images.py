"""Build and run local Docker images for tests (never ':latest', always cleaned up)."""
import contextlib
import socket
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

from tests._lib.tools import run

TEST_LABEL = "chronosml-test=1"
_TAIL = 4000


def _fail_tail(what, res):
    log = (res.stdout or "") + (res.stderr or "")
    pytest.fail(f"{what} failed (exit {res.returncode}):\n{log[-_TAIL:]}")


def build_image(context, tag, dockerfile=None, build_args=None, timeout=1800):
    """docker build with the layer cache; returns the tag 'chronosml-test/<name>:local'.

    `tag` is either a bare name ('api') or 'chronosml-test/api:local'.
    """
    name = tag
    if name.startswith("chronosml-test/"):
        name = name[len("chronosml-test/"):]
    if name.endswith(":local"):
        name = name[: -len(":local")]
    assert name and ":" not in name, f"bad image name: {tag}"
    full = f"chronosml-test/{name}:local"
    cmd = ["docker", "build", "--label", TEST_LABEL, "-t", full]
    if dockerfile is not None:
        cmd += ["-f", str(dockerfile)]
    for key, value in (build_args or {}).items():
        cmd += ["--build-arg", f"{key}={value}"]
    cmd.append(str(context))
    try:
        res = run(cmd, timeout=timeout)
    except subprocess.TimeoutExpired:
        pytest.fail(f"docker build of {full} timed out after {timeout}s")
    if res.returncode != 0:
        _fail_tail(f"docker build of {full}", res)
    return full


@contextlib.contextmanager
def network():
    """Create a uuid-suffixed Docker network and always remove it."""
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    res = run(["docker", "network", "create", "--label", TEST_LABEL, name], timeout=120)
    if res.returncode != 0:
        _fail_tail(f"docker network create {name}", res)
    try:
        yield name
    finally:
        run(["docker", "network", "rm", name], timeout=120)


def free_port():
    """Return a free TCP port on 127.0.0.1."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _mount(mount):
    host, target, *mode = mount
    host = host.as_posix() if hasattr(host, "as_posix") else str(host).replace("\\", "/")
    return f"{host}:{target}:{mode[0] if mode else 'ro'}"


@contextlib.contextmanager
def container(image, args=None, env=None, mounts=None, network=None, ports=None,
              user=None, read_only=False, name=None):
    """Start a detached container; always remove it (even on failure).

    args: command and arguments after the image. env: dict. mounts: list of
    (host, container[, mode]). ports: dict {container_port: host_port} bound to
    127.0.0.1. Yields a handle with .name, .logs(), .wait(timeout) and .exec(cmd).
    """
    cname = name or f"chronosml-test-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "-d", "--label", TEST_LABEL, "--name", cname]
    if network:
        cmd += ["--network", network]
    if user is not None:
        cmd += ["--user", str(user)]
    if read_only:
        cmd.append("--read-only")
    for key, value in (env or {}).items():
        cmd += ["-e", f"{key}={value}"]
    for mount in mounts or []:
        cmd += ["-v", _mount(mount)]
    for cport, hport in (ports or {}).items():
        cmd += ["-p", f"127.0.0.1:{hport}:{cport}"]
    cmd.append(image)
    cmd += [str(a) for a in (args or [])]
    handle = _Container(cname)
    try:
        res = run(cmd, timeout=300)
        if res.returncode != 0:
            _fail_tail(f"docker run {image}", res)
        yield handle
    finally:
        run(["docker", "rm", "-f", "-v", cname], timeout=120)


class _Container:
    def __init__(self, name):
        self.name = name

    def logs(self):
        res = run(["docker", "logs", self.name], timeout=120)
        return (res.stdout or "") + (res.stderr or "")

    def wait(self, timeout=300):
        """Wait for exit; return the exit code (pytest.fail on timeout)."""
        try:
            res = run(["docker", "wait", self.name], timeout=timeout)
        except subprocess.TimeoutExpired:
            pytest.fail(f"container {self.name} did not exit within {timeout}s:\n{self.logs()[-_TAIL:]}")
        if res.returncode != 0:
            _fail_tail(f"docker wait {self.name}", res)
        return int(res.stdout.strip())

    def exec(self, cmd, timeout=120):
        return run(["docker", "exec", self.name, *cmd], timeout=timeout)


def wait_http(url, timeout=60):
    """Poll `url` until it answers HTTP 2xx; pytest.fail on timeout."""
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=3) as resp:
                if 200 <= resp.status < 300:
                    return resp.status
                last = f"HTTP {resp.status}"
        except urllib.error.HTTPError as exc:
            last = f"HTTP {exc.code}"
        except (urllib.error.URLError, OSError) as exc:
            last = repr(exc)
        time.sleep(0.5)
    pytest.fail(f"{url} not ready after {timeout}s (last: {last})")


def repo_copy(tmp_path):
    """Copy the git-tracked files of the repository to tmp_path/repo; return that path.

    For tools that must write next to the sources, so the repository stays clean.
    """
    from tests._lib.paths import REPO_ROOT

    res = run(["git", "-C", str(REPO_ROOT), "ls-files", "-z"], timeout=120)
    if res.returncode != 0:
        _fail_tail("git ls-files", res)
    dest = Path(tmp_path) / "repo"
    dest.mkdir(parents=True, exist_ok=True)
    import shutil

    for rel in filter(None, res.stdout.split("\0")):
        src = REPO_ROOT / rel
        if not src.is_file():
            continue  # deleted in the working tree but still indexed
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
    return dest
