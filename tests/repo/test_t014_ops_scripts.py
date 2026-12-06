import re

import yaml

from tests._lib import paths
from tests._lib.pwsh import parse_ok, run_ps

SCRIPT = paths.REPO_ROOT / "infrastructure" / "scripts" / "compose.ps1"
RUNBOOK = paths.REPO_ROOT / "docs" / "runbooks" / "local-compose.md"
README = paths.REPO_ROOT / "README.md"
COMPOSE = paths.REPO_ROOT / "docker-compose.yml"

HEADINGS = [
    "Purpose",
    "Prerequisites",
    "Start",
    "Status and health",
    "Reset",
    "Troubleshooting",
    "Port already in use",
    "Missing variable error",
    "Container unhealthy",
    "Out of memory / Docker Desktop memory setting",
    "E2 images not yet delivered",
]
FLAGS_WITH_VALUE = {"-f", "--file", "--profile", "--tail", "-p", "--project-name", "--env-file"}


def test_script_parses_without_errors():
    assert parse_ok(SCRIPT) == []


def test_dry_run_up_stubs_ui():
    proc = run_ps(SCRIPT, ["-Action", "up", "-Stubs", "-Ui", "-DryRun"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    out = proc.stdout
    assert "docker compose" in out
    assert "-f docker-compose.yml" in out
    assert "-f infrastructure/stubs/compose.stubs.yml" in out
    assert "--profile ui" in out
    assert "up -d --wait" in out


def test_reset_without_force_exits_1():
    proc = run_ps(SCRIPT, ["-Action", "reset", "-DryRun"])
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "docker compose" not in proc.stdout


def test_reset_force_dry_run_prints_down_v():
    proc = run_ps(SCRIPT, ["-Action", "reset", "-Force", "-DryRun"])
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [l for l in proc.stdout.splitlines() if "down -v" in l]
    assert lines and "--remove-orphans" in lines[0]
    assert any("up -d --wait" in l for l in proc.stdout.splitlines())


def test_runbook_headings():
    text = RUNBOOK.read_text(encoding="utf-8")
    found = {m.group(1).strip() for m in re.finditer(r"^#{1,3}\s+(.+)$", text, re.M)}
    assert not [h for h in HEADINGS if h not in found]


def test_runbook_compose_commands_use_existing_services():
    services = set(yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"])
    text = RUNBOOK.read_text(encoding="utf-8")
    cmds = []
    for block in re.findall(r"```[^\n]*\n(.*?)```", text, re.S):
        cmds += [l.strip() for l in block.splitlines() if l.strip().startswith("docker compose")]
    assert len(cmds) >= 5
    for cmd in cmds:
        tokens = cmd.split()[2:]
        positional = []
        skip = False
        for t in tokens:
            if skip:
                skip = False
            elif t in FLAGS_WITH_VALUE:
                skip = True
            elif not t.startswith("-"):
                positional.append(t)
        assert positional, cmd
        unknown = [p for p in positional[1:] if p not in services]
        assert not unknown, "%s references unknown services %s" % (cmd, unknown)


def test_readme_links_runbook():
    text = README.read_text(encoding="utf-8")
    assert "(docs/runbooks/local-compose.md)" in text
    assert RUNBOOK.exists()
