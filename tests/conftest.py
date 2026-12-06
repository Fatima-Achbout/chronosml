"""Shared pytest configuration for the ChronosML test suite."""
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]

NO_SKIP_MESSAGE = "skips are not allowed (acceptance must be meaningful)"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    report = outcome.get_result()
    if report.skipped:  # covers pytest.skip, skipif and xfail (xfailed reports as skipped)
        report.outcome = "failed"
        report.longrepr = NO_SKIP_MESSAGE
        if hasattr(report, "wasxfail"):
            del report.wasxfail


@pytest.fixture(scope="session")
def repo_root() -> Path:
    from tests._lib.paths import REPO_ROOT

    return REPO_ROOT