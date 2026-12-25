"""A missing tool image is pulled again when the registry fails, and a lasting failure is reported."""
import subprocess

import pytest

from tests._lib import tools


@pytest.fixture
def docker(monkeypatch):
    calls, codes = [], []

    def run(cmd, **kwargs):
        calls.append(cmd[1])
        return subprocess.CompletedProcess(cmd, codes.pop(0), "", "registry error")

    monkeypatch.setattr(tools, "run", run)
    monkeypatch.setattr(tools.time, "sleep", lambda seconds: calls.append("wait"))
    tools.ensure_image.cache_clear()
    yield calls, codes
    tools.ensure_image.cache_clear()


def test_a_present_image_is_not_pulled(docker):
    calls, codes = docker
    codes += [0]
    tools.ensure_image("demo:1")
    assert calls == ["image"]


def test_a_failed_pull_is_tried_again(docker):
    calls, codes = docker
    codes += [1, 1, 0]
    tools.ensure_image("demo:1")
    assert calls == ["image", "pull", "wait", "pull"]


def test_a_lasting_failure_is_reported(docker):
    calls, codes = docker
    codes += [1] * (len(tools.PULL_DELAYS) + 2)
    with pytest.raises(pytest.fail.Exception, match="registry error"):
        tools.ensure_image("demo:1")
