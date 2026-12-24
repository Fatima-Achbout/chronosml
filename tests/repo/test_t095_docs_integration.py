"""T-095: the README, the handover and the runbooks match the delivered Engineer 2 and 3 code.

Host-only checks: every script named in a runbook exists, host-capable Python scripts answer --help,
PowerShell scripts answer -DryRun, the handover maps the sprint outputs of project.txt sections 14 and 17,
and no evidence template carries a PASS verdict. Nothing here starts Docker or a cluster, and nothing is written
inside the repository.
"""
import ast
import os
import re
import subprocess
import sys

import pytest

from tests._lib import paths, pwsh

ROOT = paths.REPO_ROOT
RUNBOOKS = ROOT / "docs" / "runbooks"
EVIDENCE = ROOT / "docs" / "evidence"
HANDOVER = ROOT / "docs" / "handover.md"
README = ROOT / "README.md"
PROJECT = ROOT / "project.txt"

SCRIPT_TOKEN = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9_./\\-]+\.(?:py|ps1|sh)\b")
# Tokens that look like scripts but are not (a Kubernetes annotation domain).
NOT_SCRIPTS = {"autoscaling.keda.sh"}
# Modules a host test may import (tests/README.md, "Host versus Docker") plus the standard library.
HOST_MODULES = set(sys.stdlib_module_names) | {
    "pytest", "yaml", "fastapi", "uvicorn", "pydantic", "httpx", "numpy", "psycopg", "sklearn"}
# Code that runs only inside an image: it imports image-only packages lazily and has no --help.
IMAGE_ONLY = {"mlops/demo/replay_in_image.py"}
# Real scripts that the runbooks must reference (T-095 specification).
REQUIRED_REFERENCES = [
    "mlops/demo/scenario2.ps1",
    "mlops/demo/check_expected.py",
    "mlops/demo/scenario3_forecast.py",
    "security/scenarios/scenario1.ps1",
    "security/scenarios/check_expected.py",
    "application/perf/measure_inference.py",
    "application/perf/measure_e2e.py",
    "security/audit/run_audit.ps1",
    "models/evaluation/report.py",
    "infrastructure/scripts/demo.ps1",
    "infrastructure/scripts/compose.ps1",
]
SEARCH_ROOTS = ["infrastructure", "security", "mlops", "application", "models", "data", "tests"]


def _normalise(token):
    token = token.replace("\\", "/")
    while token.startswith("./"):
        token = token[2:]
    return token


def _referenced_scripts():
    """Map repository-relative script path -> set of runbooks that name it."""
    by_name = {}
    for root in SEARCH_ROOTS:
        for p in (ROOT / root).rglob("*"):
            if p.suffix in (".py", ".ps1", ".sh") and p.is_file() and "__pycache__" not in p.parts:
                by_name.setdefault(p.name, []).append(p.relative_to(ROOT).as_posix())
    found, unresolved = {}, []
    for doc in sorted(RUNBOOKS.glob("*.md")):
        for raw in SCRIPT_TOKEN.findall(doc.read_text(encoding="utf-8")):
            token = _normalise(raw)
            if token in NOT_SCRIPTS:
                continue
            if "/" in token:
                rel = token
            else:
                candidates = by_name.get(token, [])
                if len(candidates) != 1:
                    unresolved.append((doc.name, token, candidates))
                    continue
                rel = candidates[0]
            found.setdefault(rel, set()).add(doc.name)
    assert not unresolved, "script names that match no file or several files: %s" % unresolved
    return found


REFERENCED = _referenced_scripts()


def _top_level_imports(path):
    """Modules imported outside functions and classes (what a bare `--help` has to import)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    modules = set()

    def visit(node):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            if isinstance(child, ast.Import):
                modules.update(a.name.split(".")[0] for a in child.names)
            elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
                modules.add(child.module.split(".")[0])
            visit(child)

    visit(tree)
    return modules


def _is_host_capable(rel):
    path = ROOT / rel
    local = {p.stem for p in path.parent.glob("*.py")} | {p.name for p in path.parent.iterdir() if p.is_dir()}
    third_party = {m for m in _top_level_imports(path) if m not in HOST_MODULES and m not in local}
    return not third_party


PY_SCRIPTS = sorted(r for r in REFERENCED if r.endswith(".py") and not r.startswith("tests/") and r not in IMAGE_ONLY)
PS_SCRIPTS = sorted(r for r in REFERENCED if r.endswith(".ps1"))
HOST_PY = [r for r in PY_SCRIPTS if (ROOT / r).is_file() and _is_host_capable(r)]

# Arguments that make each PowerShell script print its commands and exit 0.
PS_DRY_RUN_ARGS = {
    "infrastructure/scripts/compose.ps1": [["-Action", "init", "-DryRun"], ["-Action", "up", "-Stubs", "-DryRun"]],
    "infrastructure/scripts/demo.ps1": [["-Target", "compose", "-Action", "reset", "-Stubs", "-Force", "-DryRun"]],
    "infrastructure/scripts/kind.ps1": [["-Action", "create", "-DryRun"]],
    "infrastructure/scripts/upload-dataset.ps1": [["-DryRun"]],
    "infrastructure/scripts/seal-secrets.ps1": [
        ["-DryRun", "-EnvFile", str(ROOT / ".env.example"), "-AllowDevPlaceholders"]],
    "mlops/demo/scenario2.ps1": [["-Mode", "local", "-DryRun"], ["-Mode", "stack", "-DryRun"]],
    "security/scenarios/scenario1.ps1": [["-Mode", "local", "-DryRun"], ["-Mode", "stack", "-DryRun"]],
    "security/audit/run_audit.ps1": [["-Quick", "-DryRun"]],
}


def test_every_script_referenced_in_runbooks_exists():
    assert len(REFERENCED) >= 30, sorted(REFERENCED)
    missing = [r for r in REFERENCED if not (ROOT / r).is_file()]
    assert not missing, missing


def test_runbooks_reference_the_delivered_e2_e3_scripts():
    missing = [r for r in REQUIRED_REFERENCES if r not in REFERENCED]
    assert not missing, missing


def test_runbook_script_references_are_not_stale_stub_only():
    # the scenario runbooks must name the real scripts, not only the stubs
    assert "security/scenarios/scenario1.ps1" in REFERENCED
    assert "scenario-1-blocked-release.md" in REFERENCED["security/scenarios/scenario1.ps1"]
    assert "scenario-2-progressive-model-rollout.md" in REFERENCED["mlops/demo/scenario2.ps1"]
    assert "scenario-3-predictive-scaling.md" in REFERENCED["mlops/demo/scenario3_forecast.py"]
    assert "load-tests.md" in REFERENCED["application/perf/measure_e2e.py"]
    assert "demo.md" in REFERENCED["security/audit/run_audit.ps1"]
    assert "demo.md" in REFERENCED["models/evaluation/report.py"] or \
        "scenario-2-progressive-model-rollout.md" in REFERENCED["models/evaluation/report.py"]


def test_host_capable_python_scripts_were_found():
    assert len(HOST_PY) >= 12, HOST_PY
    for rel in ("mlops/demo/scenario2.py", "security/scenarios/scenario1_poisoning.py",
                "application/perf/measure_inference.py", "application/perf/measure_e2e.py",
                "models/evaluation/report.py"):
        assert rel in HOST_PY, rel


@pytest.mark.parametrize("rel", HOST_PY)
def test_host_python_script_answers_help(rel):
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    proc = subprocess.run([sys.executable, rel, "--help"], cwd=str(ROOT), capture_output=True, text=True,
                          timeout=120, env=env)
    assert proc.returncode == 0, (rel, proc.stdout[-500:], proc.stderr[-1500:])
    assert "usage" in proc.stdout.lower(), rel


def test_every_referenced_powershell_script_has_a_dry_run_case():
    assert set(PS_SCRIPTS) <= set(PS_DRY_RUN_ARGS), sorted(set(PS_SCRIPTS) - set(PS_DRY_RUN_ARGS))
    assert "security/audit/run_audit.ps1" in PS_DRY_RUN_ARGS


@pytest.mark.parametrize("rel", sorted(PS_DRY_RUN_ARGS))
def test_powershell_script_dry_run_exits_zero(rel):
    assert (ROOT / rel).is_file(), rel
    assert pwsh.parse_ok(ROOT / rel) == [], rel
    for args in PS_DRY_RUN_ARGS[rel]:
        proc = pwsh.run_ps(ROOT / rel, args)
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, (rel, args, out[-1500:])
        assert out.strip(), (rel, args)


def test_demo_script_dry_run_calls_the_delivered_scripts():
    expected = {
        "scenario1": "security/scenarios/scenario1_poisoning.py",
        "scenario2": "mlops/demo/scenario2.py",
        "scenario3": "mlops/demo/scenario3_forecast.py",
        "audit": "security/audit/run_audit.py",
        "perf": "application/perf/measure_e2e.py",
    }
    demo = ROOT / "infrastructure" / "scripts" / "demo.ps1"
    for action, needle in expected.items():
        proc = pwsh.run_ps(demo, ["-Target", "compose", "-Action", action, "-DryRun"])
        out = proc.stdout + proc.stderr
        assert proc.returncode == 0, (action, out[-1500:])
        assert needle in out, (action, out[-1500:])
        assert (ROOT / needle).is_file(), needle


# ---- handover mapping of project.txt sections 14 and 17 ----

def _project_sprints(start, end):
    text = PROJECT.read_text(encoding="utf-8")
    block = text.split(start, 1)[1].split(end, 1)[0]
    sprints = re.findall(r"^SPRINT (\d) - .+$", block, re.M)
    outputs = re.findall(r"^\s*Output:", block, re.M)
    return [int(s) for s in sprints], len(outputs)


# Files that deliver each sprint output. Every path must exist and be named in the handover row.
E2_ROWS = {
    1: ["data/README.md", "data/DATASET.md", "data/generate_dataset.py", "models/training/train.py",
        "models/artifact/ARTIFACT.md", "application/schemas/README.md"],
    2: ["application/producer/README.md", "application/inference-api/README.md", "application/db/init.sql",
        "tests/e2e/test_t058_real_mvp.py"],
    3: ["mlops/dvc/README.md", "mlops/mlflow/README.md", "mlops/PROMOTION.md", "models/export/export_model.py"],
    4: ["mlops/drift/README.md", "mlops/flows/README.md", "mlops/promotion/README.md",
        "mlops/pipeline/README.md", "mlops/monitoring/README.md"],
    5: ["application/forecaster/README.md", "application/perf/README.md", "application/perf/measure_inference.py"],
    6: ["models/evaluation/report.py", "models/evaluation/REPORT_TEMPLATE.md", "application/perf/measure_e2e.py",
        "mlops/demo/README.md", "mlops/demo/scenario2.ps1"],
}
E3_ROWS = {
    1: ["security/THREAT_MODEL.md", "security/CHECKLIST.md", "security/semgrep/chronosml.yml"],
    2: ["security/semgrep/TRIAGE.md", "security/trivy/trivy.yaml", "security/secrets/README.md"],
    3: ["security/ci/cosign-sign.sh", "security/ci/verify.sh", "security/cosign/SIGNING.md",
        "security/sealed-secrets/README.md"],
    4: ["security/cleanlab/README.md", "security/modelscan/README.md", "security/policy/approve.py"],
    5: ["security/config/README.md", "security/deploy/verify_release.py", "security/FAILSAFE.md"],
    6: ["security/SECURITY_REPORT.md", "security/scenarios/README.md", "security/provenance/README.md",
        "security/audit/README.md"],
}
# Sprints whose output also needs a real manual run (measurement, GitHub Actions, load).
NEEDS_MANUAL_RUN = {("E2", 5), ("E2", 6), ("E3", 3), ("E3", 5), ("E3", 6)}
ROW_STATUSES = ("Done (automated tests)", "Done (static)", "Pending manual run")


def _handover():
    return HANDOVER.read_text(encoding="utf-8")


def _row(prefix, n):
    m = re.search(r"^\|\s*%s-S%d\s*\|.*$" % (prefix, n), _handover(), re.M)
    assert m, "no handover row %s-S%d" % (prefix, n)
    return m.group(0)


def test_project_txt_sections_have_six_sprints_each():
    sprints, outputs = _project_sprints("14. SPRINT-BY-SPRINT TASKS FOR ENGINEER 2", "15. QUALITY BAR")
    assert sprints == [1, 2, 3, 4, 5, 6]
    assert outputs >= 5
    sprints, outputs = _project_sprints("17. SPRINT-BY-SPRINT TASKS FOR ENGINEER 3", "18. QUALITY BAR")
    assert sprints == [1, 2, 3, 4, 5, 6]
    assert outputs >= 6


@pytest.mark.parametrize("prefix,rows", [("E2", E2_ROWS), ("E3", E3_ROWS)])
def test_handover_maps_every_sprint_output(prefix, rows):
    assert sorted(rows) == [1, 2, 3, 4, 5, 6]
    for n, files in rows.items():
        row = _row(prefix, n)
        assert any(s in row for s in ROW_STATUSES), row
        assert "Pending E2/E3 deliverable" not in row, row
        for rel in files:
            assert (ROOT / rel).exists(), rel
            assert rel in row, (prefix, n, rel)
        if (prefix, n) in NEEDS_MANUAL_RUN:
            assert "Pending manual run" in row, row
        assert "Done (automated tests)" in row, row


def test_handover_row_tests_exist():
    names = {p.name for p in (ROOT / "tests").rglob("test_t*.py")}
    checked = 0
    for prefix in ("E2", "E3"):
        for n in range(1, 7):
            row = _row(prefix, n)
            tests = re.findall(r"test_t\d{3}_\w+\.py", row)
            assert tests, row
            for t in tests:
                checked += 1
                assert t in names, (prefix, n, t)
    assert checked >= 40


def test_handover_has_no_unsupported_claims():
    text = _handover()
    assert "TODO(measure)" in text
    for needle in ("Pending manual run", "live Kubernetes", "GitHub Actions", "scaling"):
        assert needle in text, needle
    assert ":latest" not in text
    # a handover row must not claim a real measurement
    assert not re.search(r"\b\d+(\.\d+)?\s*ms\b", text.replace("20 ms", "").replace("below 20 ms", ""))


def test_handover_open_items_list_adrs_and_contract_prs():
    open_items = _handover().split("## Open items", 1)[1]
    for adr in ("ADR-0016", "ADR-0017", "ADR-0018", "ADR-0019"):
        assert re.search(r"^\| %s \|.*\| Proposed \|$" % adr, open_items, re.M), adr
    prs = open_items.split("### Contract pull requests needed", 1)[1].split("###", 1)[0]
    assert "ADR-0017" in prs and "ADR-0018" in prs
    assert "docs/CONTRACT.md" in prs
    assert "TODO(measure)" in open_items


def test_readme_stub_status_and_real_stack_quick_start():
    text = README.read_text(encoding="utf-8")
    stub = text.split("## Stub status", 1)[1].split("\n## ", 1)[0]
    for name in ("application/producer", "application/inference-api", "application/forecaster"):
        assert "`%s`" % name in stub, name
    assert "Delivered" in stub and "platform tests" in stub
    quick = text.split("## Quick start", 1)[1].split("## Kind and GitOps", 1)[0]
    assert quick.index("-Action init") < quick.index("docker compose up -d --wait")
    for folder in ("application", "data", "models", "mlops", "security"):
        assert "(%s/README.md)" % folder in text, folder
        assert (ROOT / folder / "README.md").is_file(), folder


def test_runbook_index_mentions_the_real_script_folders():
    text = (RUNBOOKS / "README.md").read_text(encoding="utf-8")
    for needle in ("mlops/demo/", "security/scenarios/", "application/perf/", "security/audit/",
                   "models/evaluation/"):
        assert needle in text, needle


def test_no_evidence_template_contains_pass():
    templates = sorted(p for p in EVIDENCE.glob("*.md") if p.name != "README.md")
    assert len(templates) == 5, [p.name for p in templates]
    for p in templates:
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"\bPASS\b", text), p.name
        assert "Verdict" in text and "NOT RUN" in text, p.name
        assert "TODO(measure)" in text, p.name
    assert not (EVIDENCE / "runs").exists()


def test_runbooks_do_not_record_a_pass_verdict():
    for doc in RUNBOOKS.glob("*.md"):
        text = doc.read_text(encoding="utf-8")
        assert not re.search(r"\|\s*Verdict\s*\|\s*PASS", text), doc.name
        assert ":latest" not in text, doc.name
