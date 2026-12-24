"""The kubeconform helper retries failed downloads and never hides an invalid manifest."""
import io
import subprocess
import urllib.error

import pytest

from tests._lib import k8s

UNREACHABLE = "failed validation: failed downloading schema at https://example.test: 503"
INVALID = "Deployment demo is invalid: additional properties 'x' not allowed"


@pytest.fixture
def waits(monkeypatch):
    seen = []
    monkeypatch.setattr(k8s.time, "sleep", seen.append)
    return seen


def _answers(monkeypatch, *outputs):
    left = [subprocess.CompletedProcess([], code, out, "") for code, out in outputs]
    monkeypatch.setattr(k8s.tools, "docker_run", lambda *a, **k: left.pop(0))
    return left


def test_a_failed_schema_download_is_retried(monkeypatch, waits):
    left = _answers(monkeypatch, (1, UNREACHABLE), (1, UNREACHABLE), (0, "Valid: 1"))
    assert k8s.kubeconform("kind: Demo\n").returncode == 0
    assert left == [] and waits == list(k8s.RETRY_DELAYS[:2])


def test_an_invalid_manifest_is_reported_at_once(monkeypatch, waits):
    left = _answers(monkeypatch, (1, INVALID), (0, "never reached"))
    assert k8s.kubeconform("kind: Demo\n").returncode == 1
    assert len(left) == 1 and waits == []


def test_a_lasting_outage_still_fails(monkeypatch, waits):
    _answers(monkeypatch, *[(1, UNREACHABLE)] * (len(k8s.RETRY_DELAYS) + 1))
    assert k8s.kubeconform("kind: Demo\n").returncode == 1
    assert waits == list(k8s.RETRY_DELAYS)


@pytest.mark.parametrize("code, calls", [(503, 2), (429, 2), (404, 1)])
def test_download_retries_only_temporary_errors(monkeypatch, waits, code, calls):
    seen = []

    def urlopen(url, timeout):
        seen.append(url)
        if len(seen) == 1:
            raise urllib.error.HTTPError(url, code, "error", {}, None)
        return io.BytesIO(b"body")

    monkeypatch.setattr(k8s.urllib.request, "urlopen", urlopen)
    if code == 404:
        with pytest.raises(urllib.error.HTTPError):
            k8s.download("https://example.test")
    else:
        assert k8s.download("https://example.test") == b"body"
    assert len(seen) == calls
