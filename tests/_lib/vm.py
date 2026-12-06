"""Throw-away VictoriaMetrics container (pinned image) for live PromQL evaluation tests.

Usage:
    with vm.running() as server:
        server.import_lines(['m{a="b"} 1 1700000000000'])
        server.query('max(m)')

The container listens on a random 127.0.0.1 port and is always removed on exit.
Only the Python standard library is used besides the Docker CLI.
"""
import contextlib
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from tests._lib import tools

CONTAINER_PORT = 8428
START_TIMEOUT = 120


class VMError(Exception):
    """Raised when VictoriaMetrics does not start or answers with an error."""


class Server:
    def __init__(self, base_url):
        self.base_url = base_url

    def _request(self, path, data=None, params=None, timeout=30):
        url = self.base_url + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body = data.encode("utf-8") if isinstance(data, str) else data
        req = urllib.request.Request(url, data=body, method="POST" if body is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise VMError("%s -> HTTP %d: %s" % (path, exc.code, exc.read().decode("utf-8", "replace"))) from exc

    def import_lines(self, lines):
        """POST Prometheus text lines ('name{l="v"} value timestamp_ms') and flush them to search."""
        if not lines:
            return
        self._request("/api/v1/import/prometheus", data="\n".join(lines) + "\n")
        self._request("/internal/force_flush")

    def query(self, expr, at=None):
        """Instant query; returns the list of result vectors ([] when the result is empty)."""
        params = {"query": expr}
        if at is not None:
            params["time"] = str(at)
        _, text = self._request("/api/v1/query", params=params)
        payload = json.loads(text)
        if payload.get("status") != "success":
            raise VMError("query failed: %s" % text)
        return payload["data"]["result"]

    def delete_series(self, selector):
        self._request("/api/v1/admin/tsdb/delete_series", data="", params={"match[]": selector})

    def wait_for(self, expr, timeout=30):
        """Poll until `expr` returns at least one series; raise VMError on timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = self.query(expr)
            if result:
                return result
            time.sleep(0.5)
        raise VMError("no data for %r after %ss" % (expr, timeout))


def _published_port(name):
    res = tools.run(["docker", "port", name, "%d/tcp" % CONTAINER_PORT], timeout=30)
    if res.returncode != 0 or not res.stdout.strip():
        raise VMError("docker port failed: %s" % (res.stderr or res.stdout))
    # e.g. '127.0.0.1:49153' (possibly several lines)
    return int(res.stdout.strip().splitlines()[0].rsplit(":", 1)[1])


@contextlib.contextmanager
def running():
    """Start the pinned victoria-metrics image on a random 127.0.0.1 port; remove it on exit."""
    tools.require_docker()
    name = "chronosml-t-vm-%s" % uuid.uuid4().hex[:10]
    cmd = [
        "docker", "run", "-d", "--rm", "--name", name,
        "-p", "127.0.0.1::%d" % CONTAINER_PORT,
        tools.PINNED_IMAGES["victoriametrics"],
        # Without this, instant queries ignore the newest 30 s of samples.
        "-search.latencyOffset=0s",
        "-retentionPeriod=1d",
        "-storageDataPath=/tmp/vmdata",
    ]
    res = tools.run(cmd, timeout=600)
    if res.returncode != 0:
        raise VMError("docker run failed: %s" % (res.stderr or res.stdout))
    try:
        server = Server("http://127.0.0.1:%d" % _published_port(name))
        deadline = time.time() + START_TIMEOUT
        while True:
            try:
                status, _ = server._request("/health", timeout=5)
                if status == 200:
                    break
            except (VMError, OSError):
                pass
            if time.time() > deadline:
                logs = tools.run(["docker", "logs", "--tail", "50", name], timeout=30)
                raise VMError("victoria-metrics not healthy after %ss:\n%s%s" % (
                    START_TIMEOUT, logs.stdout, logs.stderr))
            time.sleep(0.5)
        yield server
    finally:
        tools.run(["docker", "rm", "-f", name], timeout=60)
