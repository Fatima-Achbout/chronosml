"""T-061: Trivy image and filesystem gate (CONTRACT section 9 job 4, ADR-0013).

Host tests check the policy files, the entrypoint and the documentation. Live tests run
'bash infrastructure/ci/run-gate.sh trivy ...' in a Docker image built from
security/ci/images/trivy (the pinned Trivy image plus bash), on a writable temporary copy
of the gate files, so nothing is written inside the repository.

The vulnerability database is cached in the named Docker volume 'chronosml-test-trivy-cache'
(documented in security/trivy/README.md). It is deliberately NOT removed after the run so the
next run does not download the database again; remove it with 'docker volume rm
chronosml-test-trivy-cache'. A failed database download fails the tests.

The tests that require 'image scan exits 0' or 'the exception has not expired' depend on the
current date and on the CVE database: they can start failing over time.
"""
import json
import re
import secrets
import shutil
import uuid
from datetime import date

import pytest
import yaml

from tests._lib import images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, docker_run, require_docker, run

CI_DIR = REPO_ROOT / "security" / "ci"
TRIVY_SH = CI_DIR / "trivy.sh"
TRIVY_DIR = REPO_ROOT / "security" / "trivy"
CONFIG = TRIVY_DIR / "trivy.yaml"
IGNOREFILE = TRIVY_DIR / ".trivyignore"
DOCKERFILE = CI_DIR / "images" / "trivy" / "Dockerfile"
CACHE_VOLUME = "chronosml-test-trivy-cache"
KNOWN_CVE = "CVE-2020-14343"  # PyYAML < 5.4, CRITICAL, fixed in 5.4
VULNERABLE_REQ = "PyYAML==5.3\n"
FIXED_REQ = "PyYAML==6.0.2\n"
SERVICES = ("producer", "inference-api")
DEPENDS_ON_DATE = ("depend on the current date", "CVE database")
TODAY = date(2026, 12, 19)  # fixed: the exception test does not depend on the real date
COMMENT_META = re.compile(r"^#\s*owner=(\S+)\s+justification=(.+)\s+expires=(\d{4}-\d{2}-\d{2})$")


# ------------------------------------------------------------------ host tests
def test_config_matches_the_specification():
    data = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert data["severity"] == ["CRITICAL", "HIGH"]
    assert data["vulnerability"]["ignore-unfixed"] is True
    assert data["exit-code"] == 1
    assert data["scan"]["scanners"] == ["vuln", "secret"]


def _meta(text):
    match = COMMENT_META.match(text.strip())
    return match.groups() if match else None


def _justified(owner, justification, expires):
    try:
        return bool(owner and owner.strip() and justification and justification.strip()
                    and date.fromisoformat(str(expires)) > TODAY)
    except ValueError:
        return False


def test_committed_ignorefile_entries_are_all_justified_and_unexpired():
    """Every non-comment entry of .trivyignore is covered by a justified, unexpired entry of security/exceptions.json
    (same rule id) or by the comment block directly above it (owner, justification, expiry). CVE entries are never
    accepted without justification."""
    data = json.loads((REPO_ROOT / "security" / "exceptions.json").read_text(encoding="utf-8"))
    assert set(data) == {"exceptions"}
    for item in data["exceptions"]:
        assert _justified(item.get("owner"), item.get("justification"), item.get("expires")), item
    covered = {item["rule_id"] for item in data["exceptions"] if "rule_id" in item}
    lines = IGNOREFILE.read_text(encoding="utf-8").splitlines()
    for number, line in enumerate(lines):
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        meta = _meta(lines[number - 1]) if number else None
        in_comment = meta is not None and _justified(*meta)
        assert in_comment or entry in covered, "%s line %d: entry %r has no justified, unexpired exception" % (
            IGNOREFILE, number + 1, entry)
        if entry.startswith("CVE-"):
            assert in_comment or entry in covered, entry


def test_exception_check_rejects_unjustified_and_expired_entries():
    assert _justified("engineer-1", "reason", "2027-03-31")
    assert not _justified("engineer-1", "", "2027-03-31")
    assert not _justified("", "reason", "2027-03-31")
    assert not _justified("engineer-1", "reason", "2026-12-19")  # expiry must be later than TODAY
    assert not _justified("engineer-1", "reason", "not-a-date")
    assert _meta("# owner=eng justification=because expires=2027-01-01") == ("eng", "because", "2027-01-01")
    assert _meta("# CVE-2020-14343") is None


def test_entrypoint_files_use_lf_and_fail_closed():
    for path in (TRIVY_SH, DOCKERFILE, CONFIG, IGNOREFILE):
        assert b"\r" not in path.read_bytes(), path
    text = TRIVY_SH.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    for needle in ("BLOCKED: trivy not installed", "--fs", "--input", "reports/trivy",
                   "security/trivy/trivy.yaml", "security/trivy/.trivyignore", "exit 2"):
        assert needle in text, needle
    assert "*.sh text eol=lf" in (REPO_ROOT / "security" / ".gitattributes").read_text(encoding="utf-8")


def test_dockerfile_uses_the_pinned_trivy_image():
    text = DOCKERFILE.read_text(encoding="utf-8")
    first = next(l for l in text.splitlines() if l.startswith("FROM "))
    assert first == "FROM " + PINNED_IMAGES["trivy"]
    assert "apk add --no-cache bash=" in text, "bash must be pinned"
    assert "USER 10001" in text
    assert (DOCKERFILE.parent / ".dockerignore").is_file()


def test_readmes_document_policy_cache_and_test_decay():
    trivy = (TRIVY_DIR / "README.md").read_text(encoding="utf-8")
    ci = (CI_DIR / "README.md").read_text(encoding="utf-8")
    for needle in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "unfixed", "secret", CACHE_VOLUME, "owner=", "justification=",
                   "expires=YYYY-MM-DD", "review", "approv", "cache", "--fs", "--input"):
        assert needle.lower() in trivy.lower(), needle
    for text in (trivy, ci):
        for needle in DEPENDS_ON_DATE:
            assert needle in text, needle
        assert "start failing over time" in text
    assert "trivy.sh" in ci and "images/trivy/Dockerfile" in ci


# ------------------------------------------------------------------ live helpers
@pytest.fixture(scope="module")
def trivy_image():
    require_docker()
    return images.build_image(DOCKERFILE.parent, "trivy-gate")


@pytest.fixture(scope="module")
def warm_cache(trivy_image):
    """Download the vulnerability DB once into the named volume; a failed download fails the tests."""
    res = run(["docker", "run", "--rm", "--label", images.TEST_LABEL, "-v", f"{CACHE_VOLUME}:/cache",
               "--entrypoint", "trivy", trivy_image, "image", "--download-db-only"], timeout=1200)
    assert res.returncode == 0, "vulnerability DB download failed:\n" + ((res.stdout or "") + (res.stderr or ""))[-3000:]
    return CACHE_VOLUME


def _workdir(tmp_path):
    """Writable copy of the gate files: the gate runs from this directory, reports land here."""
    work = tmp_path / "work"
    for rel in ("security/ci/trivy.sh", "security/trivy/trivy.yaml", "security/trivy/.trivyignore",
                "infrastructure/ci/run-gate.sh"):
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)
    return work


def _gate(image, work, args, scan_dir=None, cache=CACHE_VOLUME, offline=True):
    """Run the gate through run-gate.sh in `image`; return (exit_code, output)."""
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "--rm", "--name", name, "--label", images.TEST_LABEL,
           "-v", f"{work.as_posix()}:/work:rw", "-w", "/work", "-v", f"{cache}:/cache"]
    if scan_dir is not None:
        cmd += ["-v", f"{scan_dir.as_posix()}:/scan:ro"]
    if offline:
        cmd += ["--network", "none", "-e", "TRIVY_SKIP_DB_UPDATE=true", "-e", "TRIVY_SKIP_JAVA_DB_UPDATE=true"]
    cmd += ["--entrypoint", "bash", image, "infrastructure/ci/run-gate.sh", "trivy", *args]
    try:
        res = run(cmd, timeout=1800)
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def _report(work):
    return json.loads((work / "reports" / "trivy" / "trivy.json").read_text(encoding="utf-8"))


def _vuln_ids(report):
    return sorted({v["VulnerabilityID"] for r in report.get("Results") or [] for v in r.get("Vulnerabilities") or []})


def _secret_rules(report):
    return sorted({s["RuleID"] for r in report.get("Results") or [] for s in r.get("Secrets") or []})


def _scan_dir(tmp_path, name, requirements=None, files=None):
    path = tmp_path / name
    path.mkdir()
    if requirements:
        (path / "requirements.txt").write_text(requirements, encoding="utf-8")
    for file, content in (files or {}).items():
        (path / file).write_text(content, encoding="utf-8")
    return path


def _write_ignorefile(work, ids, expires="2099-12-31"):
    lines = ["# test exceptions generated by T-061"]
    for vuln_id in ids:
        lines.append(f"# owner=test-suite justification=synthetic fixture pin, not shipped expires={expires}")
        lines.append(vuln_id)
    (work / "security" / "trivy" / ".trivyignore").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ------------------------------------------------------------------ live tests
@pytest.mark.live
def test_no_argument_exits_2(tmp_path, trivy_image, warm_cache):
    code, out = _gate(trivy_image, _workdir(tmp_path), [])
    assert code == 2, out
    assert "BLOCKED" in out


@pytest.mark.live
def test_missing_trivy_binary_exits_2(tmp_path):
    require_docker()
    work = _workdir(tmp_path)
    res = docker_run("bash", ["bash", "security/ci/trivy.sh", "--fs", "/work"], mounts=[(work, "/work", "rw")],
                     workdir="/work", entrypoint="", network="none")
    assert res.returncode == 2, res.stdout + res.stderr
    assert "BLOCKED: trivy not installed" in res.stdout
    res = docker_run("bash", ["bash", "security/ci/trivy.sh"], mounts=[(work, "/work", "rw")],
                     workdir="/work", entrypoint="", network="none")
    assert res.returncode == 2, res.stdout + res.stderr


@pytest.mark.live
def test_missing_target_exits_2(tmp_path, trivy_image, warm_cache):
    work = _workdir(tmp_path)
    for args in (["--fs"], ["--fs", "/nonexistent"], ["--input", "/nonexistent.tar"], ["--bogus", "x"]):
        code, out = _gate(trivy_image, work, args)
        assert code == 2, (args, out)
        assert "BLOCKED" in out


@pytest.mark.live
def test_failed_database_download_fails_the_gate(tmp_path, trivy_image):
    work = _workdir(tmp_path)
    scan = _scan_dir(tmp_path, "scan", FIXED_REQ)
    # fresh anonymous volume (no DB) and no network: the download must fail and the gate must not pass
    cmd_net = ["docker", "run", "--rm", "--network", "none", "--label", images.TEST_LABEL, "-v", "/cache",
               "-v", f"{work.as_posix()}:/work:rw", "-v", f"{scan.as_posix()}:/scan:ro", "-w", "/work",
               "--entrypoint", "bash", trivy_image, "infrastructure/ci/run-gate.sh", "trivy", "--fs", "/scan"]
    res = run(cmd_net, timeout=900)
    assert res.returncode == 2, (res.stdout or "") + (res.stderr or "")
    assert "BLOCKED: trivy did not produce a report" in res.stdout


@pytest.mark.live
def test_vulnerable_pin_blocks_and_report_lists_the_cve(tmp_path, trivy_image, warm_cache):
    work = _workdir(tmp_path)
    scan = _scan_dir(tmp_path, "scan", VULNERABLE_REQ)
    code, out = _gate(trivy_image, work, ["--fs", "/scan"], scan_dir=scan)
    assert code == 1, out[-4000:]
    assert KNOWN_CVE in out
    assert KNOWN_CVE in _vuln_ids(_report(work))
    assert KNOWN_CVE in (work / "reports" / "trivy" / "trivy.txt").read_text(encoding="utf-8")
    assert "PyYAML" in out
    assert (work / "reports" / "trivy" / "report.txt").is_file()


@pytest.mark.live
def test_fixed_version_passes(tmp_path, trivy_image, warm_cache):
    work = _workdir(tmp_path)
    scan = _scan_dir(tmp_path, "scan", FIXED_REQ)
    code, out = _gate(trivy_image, work, ["--fs", "/scan"], scan_dir=scan)
    assert code == 0, out[-4000:]
    assert _vuln_ids(_report(work)) == []
    assert _secret_rules(_report(work)) == []


@pytest.mark.live
def test_generated_aws_style_key_blocks(tmp_path, trivy_image, warm_cache):
    work = _workdir(tmp_path)
    fake_key = "AKIA" + secrets.token_hex(8).upper()  # generated now, never committed
    scan = _scan_dir(tmp_path, "scan", FIXED_REQ, {"deploy.env": f"AWS_ACCESS_KEY_ID={fake_key}\n"})
    code, out = _gate(trivy_image, work, ["--fs", "/scan"], scan_dir=scan)
    assert code == 1, out[-4000:]
    assert _secret_rules(_report(work)), "the secret finding is missing from the JSON report"
    assert "deploy.env" in out


@pytest.mark.live
def test_justified_exception_suppresses_and_expired_one_blocks(tmp_path, trivy_image, warm_cache):
    scan = _scan_dir(tmp_path, "scan", VULNERABLE_REQ)
    first = _workdir(tmp_path / "a")
    code, out = _gate(trivy_image, first, ["--fs", "/scan"], scan_dir=scan)
    assert code == 1, out[-4000:]
    ids = _vuln_ids(_report(first))
    assert KNOWN_CVE in ids

    valid = _workdir(tmp_path / "b")
    _write_ignorefile(valid, ids)
    code, out = _gate(trivy_image, valid, ["--fs", "/scan"], scan_dir=scan)
    assert code == 0, out[-4000:]
    assert _vuln_ids(_report(valid)) == []

    expired = _workdir(tmp_path / "c")
    _write_ignorefile(expired, ids, expires="2000-01-01")
    code, out = _gate(trivy_image, expired, ["--fs", "/scan"], scan_dir=scan)
    assert code == 1, out[-4000:]
    assert "expired" in out and KNOWN_CVE in out


@pytest.mark.live
def test_ignorefile_entries_without_required_fields_are_rejected(tmp_path, trivy_image, warm_cache):
    scan = _scan_dir(tmp_path, "scan", FIXED_REQ)
    bad_contents = {
        "no comment": f"{KNOWN_CVE}\n",
        "no owner": f"# justification=because expires=2099-12-31\n{KNOWN_CVE}\n",
        "no justification": f"# owner=me expires=2099-12-31\n{KNOWN_CVE}\n",
        "no expiry": f"# owner=me justification=because\n{KNOWN_CVE}\n",
        "bad date": f"# owner=me justification=because expires=31/12/2099\n{KNOWN_CVE}\n",
        "blank line between": f"# owner=me justification=because expires=2099-12-31\n\n{KNOWN_CVE}\n",
    }
    for label, content in bad_contents.items():
        work = _workdir(tmp_path / label.replace(" ", "_"))
        (work / "security" / "trivy" / ".trivyignore").write_text(content, encoding="utf-8")
        code, out = _gate(trivy_image, work, ["--fs", "/scan"], scan_dir=scan)
        assert code == 1, (label, out[-2000:])
        assert "BLOCKED" in out and ".trivyignore" in out, label


@pytest.mark.live
@pytest.mark.parametrize("service", SERVICES)
def test_built_images_pass_the_gate(tmp_path, trivy_image, warm_cache, service):
    image = images.build_image(REPO_ROOT / "application" / service, service)
    scan = tmp_path / "scan"
    scan.mkdir()
    archive = scan / f"{service}.tar"
    res = run(["docker", "save", "-o", str(archive), image], timeout=900)
    assert res.returncode == 0, res.stderr
    work = _workdir(tmp_path)
    code, out = _gate(trivy_image, work, ["--input", f"/scan/{service}.tar"], scan_dir=scan)
    assert code == 0, f"{service}: image scan blocked (date and CVE database dependent):\n{out[-5000:]}"
    assert _vuln_ids(_report(work)) == []
