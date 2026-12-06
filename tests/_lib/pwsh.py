"""PowerShell helpers: parse a script and run it with the same shell.

Shell resolution: 'powershell' (Windows PowerShell 5.1) if on PATH, else 'pwsh' (GitHub ubuntu runners).
"""
import shutil
import subprocess

import pytest


def resolve_shell() -> str:
    for name in ("powershell", "pwsh"):
        found = shutil.which(name)
        if found:
            return found
    pytest.fail("neither 'powershell' nor 'pwsh' is on PATH; install PowerShell to run these tests")


def parse_ok(path) -> list:
    """Return the list of parse errors of a PowerShell script (empty list means it parses)."""
    shell = resolve_shell()
    command = (
        "$e = $null; $t = $null; "
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        "$env:PS_PARSE_TARGET, [ref]$t, [ref]$e); "
        "if ($e) { $e | ForEach-Object { $_.Message } }"
    )
    import os

    env = dict(os.environ, PS_PARSE_TARGET=str(path))
    proc = subprocess.run(
        [shell, "-NoProfile", "-Command", command],
        capture_output=True, text=True, timeout=120, env=env,
    )
    if proc.returncode != 0:
        return ["parser invocation failed: " + proc.stderr.strip()]
    return [line for line in proc.stdout.splitlines() if line.strip()]


def run_ps(path, args=()):
    """Run a script with the resolved shell; returns the CompletedProcess (text output)."""
    shell = resolve_shell()
    return subprocess.run(
        [shell, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(path), *args],
        capture_output=True, text=True, timeout=120,
    )
