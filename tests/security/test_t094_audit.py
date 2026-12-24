"""T-094: final security audit command (security/audit/run_audit.py) and committed security report.

Host tests import the audit module and check its parsers, the pin check and the verdict rule on temporary
trees. Live tests run the real command (gates through infrastructure/ci/run-gate.sh in their images) on a copy
of the repository in tmp_path: --quick on a clean copy, --quick on a copy with injected violations, and the
sealed-secrets check, whose PENDING items must be listed as findings with status pending. Fake secrets are
generated at run time. All output goes to tmp_path, never into the repository.
"""
import importlib.util
import json
import re
import secrets
import shutil
import subprocess
import sys

import pytest

from tests._lib import images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker

AUDIT_PY = REPO_ROOT / "security" / "audit" / "run_audit.py"
AUDIT_PS1 = REPO_ROOT / "security" / "audit" / "run_audit.ps1"
REPORT_MD = REPO_ROOT / "security" / "SECURITY_REPORT.md"
THREAT_MODEL = REPO_ROOT / "security" / "THREAT_MODEL.md"
SECURITY_README = REPO_ROOT / "security" / "README.md"
CHECK_SEALED = REPO_ROOT / "security" / "sealed-secrets" / "check_sealed.py"

SUMMARY_KEYS = ("schema", "id", "generated_at", "mode", "synthetic_data", "git_commit", "verdict", "verdict_reason",
                "counts", "findings", "checks", "not_run", "exceptions", "mitigations", "residual_risks", "inputs",
                "tool_images")
FINDING_KEYS = {"tool", "id", "severity", "location", "status", "detail"}
FINDING_STATUSES = {"blocked", "excepted", "pending", "info"}
QUICK_NAMES = {"semgrep", "secrets", "pin-check", "modelscan"}
PEM_HEADER = "-----BEGIN RSA " + "PRIV" + "ATE KEY-----"


def load_audit():
    spec = importlib.util.spec_from_file_location("chronosml_run_audit", AUDIT_PY)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


audit = load_audit()


def run_audit(out_dir, repo_root, *args, timeout=3300):
    cmd = [sys.executable, str(AUDIT_PY), "--repo-root", str(repo_root), "--output-dir", str(out_dir), *args]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace")
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def only_audit_folder(out_dir):
    folders = [p for p in out_dir.iterdir() if p.is_dir()]
    assert len(folders) == 1, [p.name for p in folders]
    assert re.fullmatch(r"AUDIT-[0-9]{8}-[0-9]{2}", folders[0].name), folders[0].name
    return folders[0]


def load_summary(folder):
    return json.loads((folder / "summary.json").read_text(encoding="utf-8"))


def neutralise_known_false_positive(repo):
    """Reword a docstring line of the copy that the secrets scanner reads as 'secrets: <literal>'.

    The line is in security/config/check_config.py (not owned by this task). The audit reports it faithfully on
    the real repository; the copy is reworded so that the clean baseline of the tests depends on the inputs only.
    """
    target = repo / "security" / "config" / "check_config.py"
    if target.is_file():
        text = target.read_text(encoding="utf-8")
        target.write_text(re.sub(r"(?m)^(\s*)secrets:(\s+\[k8s-secret-literal\])", r"\1credentials:\2", text),
                          encoding="utf-8", newline="\n")


@pytest.fixture(scope="module")
def clean_copy(tmp_path_factory):
    repo = images.repo_copy(tmp_path_factory.mktemp("t094-clean"))
    neutralise_known_false_positive(repo)
    return repo


# ------------------------------------------------------------------ host tests: verdict and parsers
def check(name, status="passed"):
    return {"name": name, "tool": name, "status": status}


def test_verdict_is_computed_from_the_findings():
    blocked = audit.make_finding("semgrep", "r", "high", "a.py:1", "blocked")
    pending = audit.make_finding("sealed-secrets", "p", "medium", "gitops/x", "pending")
    info = audit.make_finding("semgrep", "w", "medium", "b.py:2", "info")
    excepted = audit.make_finding("semgrep", "e", "high", "c.py:3", "excepted")
    ran = [check("semgrep")]
    assert audit.compute_verdict([], ran)[0] == "PASS"
    assert audit.compute_verdict([info, excepted], ran)[0] == "PASS"
    assert audit.compute_verdict([pending], ran)[0] == "PASS_WITH_PENDING"
    assert audit.compute_verdict([pending, info], ran)[0] == "PASS_WITH_PENDING"
    assert audit.compute_verdict([blocked], ran)[0] == "FAIL"
    assert audit.compute_verdict([pending, blocked, info], ran)[0] == "FAIL"
    assert audit.compute_verdict([], [check("semgrep", "not_run")])[0] == "FAIL", "no check ran must fail closed"
    assert audit.compute_verdict([], [])[0] == "FAIL"


def test_a_tool_that_cannot_run_is_a_blocking_finding():
    a = audit.Audit(REPO_ROOT, REPO_ROOT, REPO_ROOT, None, None, "AUDIT-20000101-01", {})
    for code in (None, 2, 127):
        record = a.finish("semgrep", "semgrep", code, [], "BLOCKED: semgrep not installed", [])
        assert record["status"] == "error"
        assert [f["id"] for f in record["findings"]] == ["gate-cannot-run"]
        assert record["findings"][0]["status"] == "blocked"
    # exit 1 without any parsed finding must still block
    record = a.finish("semgrep", "semgrep", 1, [], "RESULT: BLOCKED", [])
    assert record["findings"][0]["status"] == "blocked"
    # exit 0 with nothing parsed is the only pass
    assert a.finish("semgrep", "semgrep", 0, [], "", [])["status"] == "passed"


def test_sealed_pending_lines_become_pending_findings(tmp_path):
    # A repository whose secrets are not sealed yet.
    shutil.copy(REPO_ROOT / ".env.example", tmp_path)
    shutil.copytree(REPO_ROOT / "gitops", tmp_path / "gitops", ignore=shutil.ignore_patterns("*.sealed.yaml"))
    shutil.copytree(REPO_ROOT / "infrastructure" / "helm", tmp_path / "infrastructure" / "helm")
    res = subprocess.run([sys.executable, str(CHECK_SEALED), "--root", str(tmp_path)], capture_output=True,
                         text=True, timeout=120, encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stdout + res.stderr
    pending_lines = [ln for ln in res.stdout.splitlines() if ln.startswith("PENDING")]
    assert pending_lines, "gitops/secrets holds no sealed manifest, check_sealed.py must report pending items"
    findings = audit.parse_sealed_output(res.stdout)
    assert len(findings) == len(pending_lines)
    assert {f["status"] for f in findings} == {"pending"}
    assert {f["tool"] for f in findings} == {"sealed-secrets"}
    assert all(f["location"].startswith("gitops/secrets/") for f in findings)
    a = audit.Audit(REPO_ROOT, REPO_ROOT, REPO_ROOT, None, None, "AUDIT-20000101-01", {})
    record = a.finish("sealed-secrets", "sealed-secrets", 0, findings, res.stdout, [])
    assert record["status"] == "pending", "pending items must never be reported as passed"
    assert audit.compute_verdict(findings, [record])[0] == "PASS_WITH_PENDING"


def test_sealed_failure_lines_are_blocking_findings():
    out = "FAIL: gitops/secrets/chronosml-data/chronosml-postgres.sealed.yaml: plaintext in spec.template\nFAIL: 1 violation(s)\n"
    findings = audit.parse_sealed_output(out)
    assert len(findings) == 1
    assert findings[0]["status"] == "blocked"
    assert findings[0]["location"] == "gitops/secrets/chronosml-data/chronosml-postgres.sealed.yaml"


def test_pin_check_accepts_the_repository():
    findings, examined = audit.pin_check(REPO_ROOT)
    assert findings == [], findings
    assert examined["requirements"] > 0 and examined["dockerfiles"] > 0 and examined["workflows"] > 0


def test_pin_check_flags_each_kind_of_violation(tmp_path):
    (tmp_path / "svc").mkdir()
    (tmp_path / "svc" / "requirements.txt").write_text("fastapi==0.1.0\nrequests>=2.0\nflask\n", encoding="utf-8")
    (tmp_path / "svc" / "Dockerfile").write_text(
        "FROM python:3.12-slim-bookworm AS build\nFROM python:latest\nFROM debian\nFROM build\n"
        "COPY --from=build /a /b\n", encoding="utf-8")
    wf = tmp_path / ".github" / "workflows"
    wf.mkdir(parents=True)
    (wf / "ci.yml").write_text(
        "jobs:\n  a:\n    steps:\n      - uses: actions/checkout@v4\n      - uses: actions/setup-python@main\n"
        "      - uses: ./local\n      - uses: org/act@" + "a" * 40 + "\n", encoding="utf-8")
    findings, _ = audit.pin_check(tmp_path)
    got = sorted((f["id"], f["location"]) for f in findings)
    assert got == sorted([
        ("unpinned-requirement", "svc/requirements.txt:2"),
        ("unpinned-requirement", "svc/requirements.txt:3"),
        ("unpinned-base-image", "svc/Dockerfile:2"),
        ("unpinned-base-image", "svc/Dockerfile:3"),
        ("unpinned-action", ".github/workflows/ci.yml:5"),
    ]), got
    assert {f["status"] for f in findings} == {"blocked"}


def test_expired_exception_is_a_blocking_finding():
    import datetime
    today = datetime.date(2026, 12, 19)
    doc = {"exceptions": [
        {"tool": "semgrep", "rule_id": "r1", "path": "a.py", "justification": "j", "owner": "o", "expires": "2026-01-01"},
        {"tool": "semgrep", "rule_id": "r2", "path": "a.py", "justification": "j", "owner": "o", "expires": "2027-03-31"},
        {"tool": "semgrep", "rule_id": "r3", "path": "a.py", "justification": "", "owner": "o", "expires": "2027-03-31"},
    ]}
    entries = audit.parse_exceptions_json(doc, today)
    assert [e["state"] for e in entries] == ["expired", "active", "invalid"]
    findings = audit.exception_findings(entries)
    assert len(findings) == 2 and {f["status"] for f in findings} == {"blocked"}


def test_dry_run_runs_nothing():
    res = subprocess.run([sys.executable, str(AUDIT_PY), "--quick", "--dry-run"], capture_output=True, text=True,
                         timeout=60, encoding="utf-8", errors="replace")
    assert res.returncode == 0, res.stderr
    for name in QUICK_NAMES:
        assert f"check {name}" in res.stdout
    for name in ("trivy-fs", "trivy-image", "sealed-secrets", "config-scan"):
        assert f"not run: {name}" in res.stdout
    assert "AUDIT-" not in res.stdout.split("output:")[0], "a dry run must not create an audit"


def test_bad_usage_exits_2_and_writes_nothing(tmp_path):
    code, out = run_audit(tmp_path / "o", REPO_ROOT, "--quick", "--only", "semgrep", timeout=120)
    assert code == 2, out
    code, out = run_audit(tmp_path / "o", REPO_ROOT, "--only", "no-such-check", timeout=120)
    assert code == 2, out
    assert not (tmp_path / "o").exists() or not list((tmp_path / "o").iterdir())


# ------------------------------------------------------------------ host tests: committed report
def threat_ids():
    ids = sorted(set(re.findall(r"^\| (TM-\d{2}) \|", THREAT_MODEL.read_text(encoding="utf-8"), re.M)))
    assert len(ids) >= 8, ids
    return ids


def test_committed_report_has_the_required_sections():
    text = REPORT_MD.read_text(encoding="utf-8")
    headings = re.findall(r"^## (.+)$", text, re.M)
    for required in ("Scope", "Controls and mitigations", "Residual risks", "Findings"):
        assert required in headings, headings
    assert "SYNTHETIC" in text
    low = text.lower()
    for risk in ("admission controller", "github oidc", "cleanlab", "single-node", "sealed secrets controller key"):
        assert risk in low, f"residual risk missing: {risk}"
    assert "backup" in low
    for path in re.findall(r"\]\(([^)#]+)\)", text):
        if not path.startswith("http"):
            assert (REPORT_MD.parent / path).exists(), f"broken link {path}"


def test_committed_report_maps_every_threat_model_id():
    text = REPORT_MD.read_text(encoding="utf-8")
    controls = text.split("## Controls and mitigations", 1)[1].split("\n## ", 1)[0]
    for tid in threat_ids():
        rows = [ln for ln in controls.splitlines() if ln.startswith(f"| {tid} ")]
        assert len(rows) == 1, f"{tid} must have exactly one row in the controls table"
        assert len(rows[0].split("|")) >= 5 and rows[0].split("|")[3].strip(), f"{tid} has no mitigation"


def test_committed_report_findings_section_is_not_run_and_has_no_fabricated_result():
    text = REPORT_MD.read_text(encoding="utf-8")
    findings = text.split("\n## Findings", 1)[1]
    assert "NOT RUN" in findings
    assert "generated by the audit command" in findings
    assert "python security/audit/run_audit.py" in findings
    # no findings table and no numbers of findings, severities or verdicts anywhere in the file
    assert not re.search(r"^\|\s*Tool\s*\|", findings, re.M)
    assert not re.search(r"\b\d+\s+(?:blocking|pending|excepted|critical|high|medium|low)?\s*(?:findings?|vulnerabilit\w+|issues?)\b",
                         text, re.I), "fabricated finding count"
    assert not re.search(r"(?i)\b(?:blocked|pending|excepted|info)\s*[:=]\s*\d+", text)
    assert not re.search(r"\bCVE-\d{4}-\d+", text)
    assert not re.search(r"(?i)verdict\W+(?:PASS|FAIL)\b", text)
    assert not re.search(r"\b0 findings?\b|\bno findings\b", text, re.I)


def test_security_readme_documents_the_audit():
    text = SECURITY_README.read_text(encoding="utf-8")
    for needle in ("run_audit.py", "run_audit.ps1", "--quick", "SECURITY_REPORT.md", "audit/README.md", "NOT RUN"):
        assert needle in text, needle
    assert (REPO_ROOT / "security" / "audit" / "README.md").is_file()
    assert AUDIT_PS1.is_file()


# ------------------------------------------------------------------ live tests
@pytest.mark.live
def test_quick_audit_writes_summary_with_a_verdict_derived_from_the_inputs(tmp_path, clean_copy):
    require_docker()
    out_dir = tmp_path / "out"
    code, out = run_audit(out_dir, clean_copy, "--quick")
    folder = only_audit_folder(out_dir)
    summary = load_summary(folder)
    for key in SUMMARY_KEYS:
        assert key in summary, f"summary.json lacks {key}"
    assert summary["schema"] == "chronosml-security-audit/1"
    assert summary["id"] == folder.name
    assert summary["mode"] == "quick"
    assert summary["synthetic_data"] is True
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", summary["generated_at"])
    assert {c["name"] for c in summary["checks"]} == QUICK_NAMES
    assert {n["name"] for n in summary["not_run"]} >= {"trivy-fs", "trivy-image", "sealed-secrets", "config-scan"}
    for f in summary["findings"]:
        assert FINDING_KEYS <= set(f), f
        assert f["status"] in FINDING_STATUSES, f
    counts = summary["counts"]
    for status in FINDING_STATUSES:
        assert counts[status] == sum(1 for f in summary["findings"] if f["status"] == status)
    assert counts["total"] == len(summary["findings"])
    # the verdict follows from the findings and the exit code follows from the verdict
    blocked = [f for f in summary["findings"] if f["status"] == "blocked"]
    assert not blocked, blocked
    assert summary["verdict"] == "PASS", summary["verdict_reason"]
    assert code == 0, out
    # every check really ran a tool: exit code recorded, raw output kept
    for c in summary["checks"]:
        assert c["status"] == "passed", f"clean copy: check {c['name']} is {c['status']}"
        assert c["exit_code"] == 0
    assert (folder / "raw").is_dir()
    assert any((folder / "raw" / n).exists() for n in ("semgrep", "secrets", "modelscan"))
    report = (folder / "SECURITY_REPORT.md").read_text(encoding="utf-8")
    assert "**PASS**" in report
    assert "SYNTHETIC" in report
    assert re.search(r"fixture", report), "the report must say that the fixture model was checked"
    for tid in ("TM-02", "TM-03", "TM-04"):
        assert tid in report


@pytest.mark.live
def test_injected_violations_give_fail_and_are_listed(tmp_path, clean_copy):
    require_docker()
    repo = tmp_path / "injected"
    import shutil
    shutil.copytree(clean_copy, repo)
    req = repo / "application" / "producer" / "requirements.txt"
    lines = req.read_text(encoding="utf-8").rstrip("\n").split("\n")
    req.write_text("\n".join(lines) + "\nleftpad>=1.0\n", encoding="utf-8", newline="\n")
    injected_line = len(lines) + 1
    leak = repo / "deploy-notes" / f"key-{secrets.token_hex(4)}.txt"
    leak.parent.mkdir(parents=True)
    leak.write_text(f"{PEM_HEADER}\nnot-a-real-key\n", encoding="utf-8")

    out_dir = tmp_path / "out"
    code, out = run_audit(out_dir, repo, "--quick")
    assert code == 1, out
    summary = load_summary(only_audit_folder(out_dir))
    assert summary["verdict"] == "FAIL"
    assert summary["counts"]["blocked"] >= 2
    blocked = [f for f in summary["findings"] if f["status"] == "blocked"]
    pins = [f for f in blocked if f["tool"] == "pin-check" and f["id"] == "unpinned-requirement"]
    assert [f["location"] for f in pins] == [f"application/producer/requirements.txt:{injected_line}"], blocked
    keys = [f for f in blocked if f["tool"] == "secrets" and f["id"] == "private-key"]
    assert [f["location"].split(":")[0] for f in keys] == [leak.relative_to(repo).as_posix()], blocked
    by_name = {c["name"]: c for c in summary["checks"]}
    assert by_name["pin-check"]["status"] == "blocked"
    assert by_name["secrets"]["status"] == "blocked"
    assert by_name["semgrep"]["status"] == "passed"
    assert by_name["modelscan"]["status"] == "passed"
    report = (out_dir / summary["id"] / "SECURITY_REPORT.md").read_text(encoding="utf-8")
    assert "**FAIL**" in report
    assert "unpinned-requirement" in report and "private-key" in report
    assert "leftpad" not in json.dumps(summary["inputs"])


@pytest.mark.live
def test_pending_sealed_secrets_are_findings_and_never_passed(tmp_path, clean_copy):
    require_docker()
    assert not list((clean_copy / "gitops" / "secrets").rglob("*.sealed.yaml")), "no sealed manifest is committed"
    out_dir = tmp_path / "out"
    code, out = run_audit(out_dir, clean_copy, "--only", "sealed-secrets")
    summary = load_summary(only_audit_folder(out_dir))
    assert code == 0, out
    pending = [f for f in summary["findings"] if f["status"] == "pending"]
    assert pending, summary["findings"]
    assert {f["tool"] for f in pending} == {"sealed-secrets"}
    expected = {f"gitops/secrets/{ns}/{name}.sealed.yaml"
                for name, namespaces in (("chronosml-postgres", ("chronosml-data", "chronosml-app", "chronosml-mlops")),
                                         ("chronosml-minio", ("chronosml-data", "chronosml-app", "chronosml-mlops")),
                                         ("chronosml-grafana", ("chronosml-obs",)))
                for ns in namespaces}
    assert {f["location"] for f in pending} == expected
    assert summary["counts"]["pending"] == len(expected)
    assert summary["counts"]["blocked"] == 0
    assert summary["verdict"] == "PASS_WITH_PENDING"
    (check_record,) = summary["checks"]
    assert check_record["name"] == "sealed-secrets"
    assert check_record["status"] == "pending", "pending items must never be reported as passed"
    assert all(f["status"] != "info" for f in summary["findings"])
    report = (out_dir / summary["id"] / "SECURITY_REPORT.md").read_text(encoding="utf-8")
    assert "PASS_WITH_PENDING" in report
    for path in expected:
        row = [ln for ln in report.splitlines() if path in ln and ln.startswith("|")]
        assert row and all("| pending |" in ln for ln in row), path
    scope = [ln for ln in report.splitlines() if ln.startswith("| sealed-secrets | sealed-secrets |")]
    assert len(scope) == 1 and "| pending |" in scope[0] and "passed" not in scope[0], scope
