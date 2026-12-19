import re

from tests._lib import contract, paths

DOC = paths.REPO_ROOT / "docs" / "runbooks" / "gitops-release.md"
HEADINGS = [
    "Purpose",
    "Release flow",
    "Artifacts and tags",
    "Signed artifacts",
    "Deploy",
    "Verify",
    "Blocked release",
    "Deliverables of E2 and E3",
    "Manual evidence steps",
]
JOBS = ["test", "semgrep", "build", "trivy", "cleanlab", "modelscan", "cosign-sign", "verify", "deploy"]
ROOT_FILES = {"README.md", "docker-compose.yml", ".env.example", ".gitignore", "project.txt"}


def _text():
    return DOC.read_text(encoding="utf-8")


def _prose():
    """Text without fenced code blocks."""
    return re.sub(r"^```.*?^```", "", _text(), flags=re.M | re.S)


def _section(title):
    m = re.search(r"^## %s\s*$" % re.escape(title), _text(), re.M)
    assert m, "missing section: " + title
    rest = _text()[m.end():]
    nxt = re.search(r"^## ", rest, re.M)
    return rest[: nxt.start()] if nxt else rest


def test_all_headings_present():
    headings = re.findall(r"^## (.+?)\s*$", _text(), re.M)
    assert re.match(r"^# GitOps release runbook$", _text().splitlines()[0])
    for h in HEADINGS:
        assert h in headings, h
    assert [h for h in headings if h in HEADINGS] == HEADINGS


def test_contract_has_the_nine_jobs_in_order():
    rows = contract._table(contract._section(9), ["#", "Job"])
    assert [r["Job"].strip("`") for r in rows] == JOBS


def test_nine_jobs_listed_in_contract_order():
    section = _section("Release flow")
    rows = []
    for line in section.splitlines():
        m = re.match(r"^\|\s*(\d+)\s*\|\s*`([a-z-]+)`\s*\|", line)
        if m:
            rows.append((int(m.group(1)), m.group(2)))
    assert rows == list(enumerate(JOBS, 1))


def test_release_flow_covers_gates_and_conditional_jobs():
    section = _section("Release flow")
    assert "ADR-0013" in section and "fail" in section.lower() and "closed" in section
    assert "Conditional jobs 5 and 6" in section
    assert "retraining" in section
    assert "run-gate.sh" in section


def test_signed_artifacts_documented_without_invented_identity():
    section = _section("Signed artifacts")
    for svc in ("producer", "inference-api", "forecaster"):
        assert "chronosml-" + svc in section
    assert "model.json.sig" in section and "model.json" in section
    assert "ADR-0010" in section
    assert "<CERTIFICATE_IDENTITY_FROM_E3>" in section
    assert "cosign verify" in section
    assert "github.com" not in section.lower()


def test_deploy_and_verify_commands():
    deploy = _section("Deploy")
    assert "update_image_tag.py" in deploy and "auto-sync" in deploy
    for step in ("25 percent", "50 percent", "100 percent"):
        assert step in deploy
    verify = _section("Verify")
    assert "argocd app get" in verify
    assert "kubectl argo rollouts get rollout inference-api -n chronosml-app" in verify
    assert "cosign verify" in verify
    assert "/ready" in verify and "model_version" in verify


def test_blocked_release_and_evidence_sections():
    blocked = _section("Blocked release")
    assert "nothing is pushed to `gitops/`" in blocked
    assert "previous version keeps running" in blocked
    evidence = _section("Manual evidence steps")
    for item in ("CI run URL", "ArgoCD history", "Timestamps", "Signature verification"):
        assert item in evidence
    assert "<CI_RUN_URL>" in evidence and "<TIMESTAMPS_UTC>" in evidence


def _backtick_paths():
    out = []
    for tok in re.findall(r"`([^`\n]+)`", _prose()):
        if re.search(r"[\s<>$*:@{}\[\]()=,|]", tok) or tok.startswith(("/", "-", "http")):
            continue
        # tokens without a slash (model.json, metadata.json) are artifact names, not repo paths
        if "/" in tok or tok in ROOT_FILES:
            out.append(tok)
    return out


def test_backticked_repo_paths_exist_or_are_listed_deliverables():
    found = _backtick_paths()
    assert ".github/workflows/ci.yml" in found
    assert "infrastructure/ci/run-gate.sh" in found
    deliverables = _section("Deliverables of E2 and E3")
    for tok in found:
        if (paths.REPO_ROOT / tok.rstrip("/")).exists():
            continue
        if tok.startswith(("application/", "security/")):
            # a path that is still missing must be listed as a deliverable of E2 or E3
            assert "`%s`" % tok in deliverables, tok
        elif tok in ("model.json", "model.json.sig"):
            continue
        else:
            raise AssertionError(tok)
    # the deliverables section lists at least one E2 and one E3 path
    listed = re.findall(r"`((?:application|security)/[^`]+)`", deliverables)
    assert any(p.startswith("application/") for p in listed)
    assert any(p.startswith("security/") for p in listed)


def test_adr_links_resolve():
    text = _text()
    for adr in ("0008", "0010", "0013"):
        links = re.findall(r"\[([^\]]*ADR-%s[^\]]*)\]\(([^)]+)\)" % adr, text)
        assert links, adr
        for _label, target in links:
            assert target.startswith("../decisions/%s-" % adr), target
            assert (DOC.parent / target).resolve().is_file(), target
    for _label, target in re.findall(r"\[([^\]]+)\]\(([^)#]+)\)", text):
        if "://" not in target:
            assert (DOC.parent / target).resolve().exists(), target


def test_no_concrete_digest_or_signature_value():
    for n, line in enumerate(_text().splitlines(), 1):
        assert not re.search(r"sha256:[0-9a-f]{64}", line), n
        assert not re.search(r"\b[0-9a-f]{64}\b", line), n
        assert not re.search(r"MEUC[A-Za-z0-9+/=]{20,}|-----BEGIN", line), n
