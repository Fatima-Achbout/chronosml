"""T-052: Semgrep baseline rules, critical-finding definition and rule tests.

Host tests check the rule file, the annotations, .semgrepignore and the README.
Live tests run the pinned semgrep image with metrics off and no network.
"""
import json
import re
import shutil

import pytest
import yaml

from tests._lib.paths import REPO_ROOT
from tests._lib.tools import docker_run, require_docker

SEMGREP_DIR = REPO_ROOT / "security" / "semgrep"
RULES_FILE = SEMGREP_DIR / "chronosml.yml"
README = SEMGREP_DIR / "README.md"
IGNORE_FILE = REPO_ROOT / ".semgrepignore"
SEVERITIES = {"ERROR", "WARNING", "INFO"}
RULE_TEST_SUFFIXES = {".py", ".js", ".ts", ".go", ".java", ".rb", ".php", ".sh", ".yaml", ".json", ".tf"}
ANNOTATION = re.compile(r"(?:#|//)\s*(ruleid|ok):\s*(\S+)")

# Repository folders scanned by the gate (those that exist), plus tests/ so that
# the .semgrepignore exclusion is exercised on real files.
SCAN_DIRS = ["application", "models", "mlops", "data", "security", "infrastructure", "gitops", "tests"]

# ERROR results in existing files that are true findings, as "path:rule-id".
# Each one must be listed in the README triage section for T-060. Empty means
# the baseline scan found no ERROR result (no false positive to refine either).
KNOWN_TRUE_FINDINGS = set()

# One bad snippet per rule: every rule must be reported on generated bad code.
BAD_SNIPPETS = {
    "chronosml.python.unsafe-deserialization":
        "import pickle\n\n\ndef f(blob):\n    return pickle.loads(blob)\n",
    "chronosml.python.yaml-unsafe-load":
        "import yaml\n\n\ndef f(text):\n    return yaml.load(text)\n",
    "chronosml.python.subprocess-shell-true":
        "import subprocess\n\n\ndef f(name):\n    subprocess.run('ls ' + name, shell=True)\n",
    "chronosml.python.eval-exec":
        "def f(expr):\n    return eval(expr)\n",
    "chronosml.python.sql-string-building":
        "def f(cursor, value):\n    cursor.execute(f\"SELECT * FROM t WHERE id = {value}\")\n",
    "chronosml.python.hardcoded-secret":
        "db_password = 'hunter2-fake'\n",
    "chronosml.python.tls-verify-disabled":
        "import requests\n\n\ndef f(url):\n    return requests.get(url, verify=False)\n",
    "chronosml.python.tempfile-mktemp":
        "import tempfile\n\n\ndef f():\n    return tempfile.mktemp()\n",
    "chronosml.python.uvicorn-debug-reload":
        "import uvicorn\n\n\ndef f(app):\n    uvicorn.run(app, reload=True)\n",
    "chronosml.python.log-secret-env":
        "import logging\nimport os\n\nlogger = logging.getLogger('x')\nlogger.info('%s', os.environ['API_TOKEN'])\n",
}
IGNORED_DIRS = ["tests", "security/semgrep", ".agent-loop", "reports"]


def _rules():
    data = yaml.safe_load(RULES_FILE.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("rules"), list) and data["rules"]
    return data["rules"]


def _annotations():
    found = []
    for path in sorted(SEMGREP_DIR.iterdir()):
        if path.is_file() and path.suffix in RULE_TEST_SUFFIXES:
            for line in path.read_text(encoding="utf-8").splitlines():
                match = ANNOTATION.search(line)
                if match:
                    found.append((match.group(1), match.group(2)))
    return found


def _semgrep(args, mounts, workdir, timeout=900, network="none"):
    """Run semgrep in the pinned image: metrics off, read-only mounts, no network by default."""
    require_docker()
    cmd = ["semgrep"] + args + ["--metrics=off", "--disable-version-check"]
    return docker_run("semgrep", cmd, mounts=mounts, workdir=workdir, network=network, timeout=timeout)


def _scan_json(root, targets, workdir="/src"):
    res = _semgrep(
        ["scan", "--config", "security/semgrep/chronosml.yml", "--json", "--quiet"] + targets,
        mounts=[(root, workdir, "ro")], workdir=workdir,
    )
    assert res.returncode == 0, "semgrep scan failed (%s):\n%s\n%s" % (res.returncode, res.stdout[-2000:], res.stderr[-3000:])
    data = json.loads(res.stdout)
    assert data["errors"] == [], "semgrep reported errors: %s" % data["errors"]
    return data


def _matches(check_id, rule_id):
    return check_id == rule_id or check_id.endswith("." + rule_id)


def _stage(tmp_path, with_dirs):
    """Copy the existing scan folders and .semgrepignore into tmp_path (never write in the repo)."""
    root = tmp_path / "snapshot"
    root.mkdir()
    shutil.copy2(IGNORE_FILE, root / ".semgrepignore")
    skip = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")
    copied = []
    for name in with_dirs:
        src = REPO_ROOT / name
        if src.is_dir():
            shutil.copytree(src, root / name, ignore=skip)
            copied.append(name)
    return root, copied


# ------------------------------------------------------------------ host tests
def test_every_rule_is_well_formed():
    ids = set()
    for rule in _rules():
        rid = rule.get("id", "")
        assert rid.startswith("chronosml."), "rule id must start with 'chronosml.': %r" % rid
        assert rid not in ids, "duplicate rule id %s" % rid
        ids.add(rid)
        assert rule.get("severity") in SEVERITIES, "%s: bad severity %r" % (rid, rule.get("severity"))
        assert str(rule.get("message", "")).strip(), "%s: message is required" % rid
        meta = rule.get("metadata")
        assert isinstance(meta, dict) and meta, "%s: metadata is required" % rid
        assert meta.get("cwe") or meta.get("category"), "%s: metadata needs cwe or category" % rid
        assert rule.get("languages"), "%s: languages is required" % rid
    assert any(r["severity"] == "ERROR" for r in _rules())
    assert any(r["severity"] == "WARNING" for r in _rules())


def test_required_rules_exist_with_the_specified_severity():
    sev = {r["id"]: r["severity"] for r in _rules()}
    errors = {
        "unsafe-deserialization", "yaml-unsafe-load", "subprocess-shell-true", "eval-exec",
        "sql-string-building", "hardcoded-secret", "tls-verify-disabled",
    }
    warnings = {"tempfile-mktemp", "uvicorn-debug-reload", "log-secret-env"}
    for name in errors:
        assert sev.get("chronosml.python." + name) == "ERROR", name
    for name in warnings:
        assert sev.get("chronosml.python." + name) == "WARNING", name


def test_every_rule_has_ruleid_and_ok_annotations():
    ann = _annotations()
    positives = {rid for kind, rid in ann if kind == "ruleid"}
    negatives = {rid for kind, rid in ann if kind == "ok"}
    rule_ids = {r["id"] for r in _rules()}
    for rid in rule_ids:
        assert rid in positives, "%s has no ruleid annotation in security/semgrep" % rid
        assert rid in negatives, "%s has no ok annotation in security/semgrep" % rid
    unknown = (positives | negatives) - rule_ids
    assert not unknown, "annotations for unknown rules: %s" % sorted(unknown)


# Regexes are built from fragments so this file does not match them itself.
SECRET_PATTERNS = {
    "aws access key": re.compile("AK" + "IA[0-9A-Z]{16}"),
    "private key block": re.compile("-----" + "BEGIN .*PRIVATE" + " KEY-----"),
    "github token": re.compile("gh" + "p_[A-Za-z0-9]{36}"),
    "slack token": re.compile("xo" + "x[abp]-[A-Za-z0-9-]{10,}"),
    "api secret key": re.compile(r"\bs" + "k-[A-Za-z0-9]{20,}"),
}


def test_semgrep_folder_contains_no_secret_shaped_values():
    for path in sorted(SEMGREP_DIR.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for name, rx in SECRET_PATTERNS.items():
            assert not rx.search(text), "%s looks like a %s: use an obviously fake value" % (path, name)


def test_bad_snippets_cover_every_rule():
    assert set(BAD_SNIPPETS) == {r["id"] for r in _rules()}


def test_semgrepignore_lists_tests_with_the_documented_reason():
    lines = IGNORE_FILE.read_text(encoding="utf-8").splitlines()
    entries = [ln.strip() for ln in lines if ln.strip() and not ln.lstrip().startswith("#")]
    for entry in ["tests/", "security/semgrep/", ".agent-loop/", "reports/"]:
        assert entry in entries, "%s missing from .semgrepignore" % entry
    idx = lines.index("tests/")
    comment = []
    for ln in reversed(lines[:idx]):
        if not ln.lstrip().startswith("#"):
            break
        comment.append(ln.lstrip("# ").strip())
    reason = " ".join(reversed(comment)).lower()
    for phrase in ("hostile inputs", "pickle payloads", "fake passwords", "not shipped in images"):
        assert phrase in reason, "reason for tests/ must mention %r, got %r" % (phrase, reason)


def test_readme_documents_critical_findings_rule_authoring_and_exceptions():
    text = README.read_text(encoding="utf-8")
    low = text.lower()
    assert "critical" in low and "blocking" in low
    assert re.search(r"critical[^\n]*\bERROR\b", text) or re.search(r"\bERROR\b[^\n]*critical", text)
    assert "WARNING" in text and "INFO" in text and "reported only" in low
    assert "no registry pack" in low, "README must state that no registry pack is blocking (or list the packs)"
    assert "how to add a rule" in low
    assert "semgrep --test" in text and "semgrep --validate" in text
    assert "# nosemgrep: <rule-id>" in text
    assert "security/exceptions.json" in text and "T-060" in text
    for word in ("owner", "justification", "expiry"):
        assert word in low
    # the documented reason for excluding tests/
    for phrase in ("hostile inputs", "pickle payloads", "fake passwords", "not shipped in images"):
        assert phrase in low, "README must document the tests/ exclusion reason: %r" % phrase
    assert ".semgrepignore" in text


def test_readme_triage_section_matches_known_findings():
    text = README.read_text(encoding="utf-8")
    match = re.search(r"^## Triage for T-060\s*\n(.*?)(?=^## |\Z)", text, re.S | re.M)
    assert match, "README needs a '## Triage for T-060' section"
    section = match.group(1)
    if KNOWN_TRUE_FINDINGS:
        for item in KNOWN_TRUE_FINDINGS:
            assert item in section, "true finding %s must be listed in the README triage section" % item
    else:
        assert "No ERROR finding" in section


# ------------------------------------------------------------------ live tests
def _stage_rules(tmp_path):
    """Copy the rules and rule tests (no .git, so semgrep makes no git calls)."""
    root = tmp_path / "rules"
    shutil.copytree(SEMGREP_DIR, root / "security" / "semgrep", ignore=shutil.ignore_patterns("__pycache__"))
    return root


@pytest.mark.live
def test_semgrep_validate_rules(tmp_path):
    """Validate the rule file with metrics off.

    Single documented exception to 'no network': semgrep 1.95.0 --validate
    always runs the registry pack p/semgrep-rule-lints (a checker for rule
    files) and cannot do so with the network disabled (verified: name
    resolution of semgrep.dev fails). No ChronosML rule comes from the
    registry, and no code is scanned. Every other semgrep call uses network=none.
    """
    root = _stage_rules(tmp_path)
    res = _semgrep(
        ["--validate", "--config", "security/semgrep/chronosml.yml"],
        mounts=[(root, "/src", "ro")], workdir="/src", network="bridge",
    )
    assert res.returncode == 0, res.stdout[-2000:] + res.stderr[-3000:]


@pytest.mark.live
def test_semgrep_rule_tests_pass(tmp_path):
    root = _stage_rules(tmp_path)
    res = _semgrep(["--test", "security/semgrep"], mounts=[(root, "/src", "ro")], workdir="/src")
    out = res.stdout + res.stderr
    assert res.returncode == 0, out[-3000:]
    assert "All tests passed" in out, out[-3000:]


@pytest.mark.live
def test_generated_bad_code_reports_each_rule_and_ignore_file_is_honoured(tmp_path):
    root = tmp_path / "bad"
    root.mkdir()
    shutil.copy2(IGNORE_FILE, root / ".semgrepignore")
    (root / "security" / "semgrep").mkdir(parents=True)
    shutil.copy2(RULES_FILE, root / "security" / "semgrep" / "chronosml.yml")
    (root / "src").mkdir()
    for i, (rid, code) in enumerate(sorted(BAD_SNIPPETS.items())):
        (root / "src" / ("bad_%02d.py" % i)).write_text(code, encoding="utf-8")
    # The same bad code in ignored folders must not be reported.
    ignored = ["tests", "security/semgrep", ".agent-loop", "reports"]
    for d in ignored:
        (root / d).mkdir(parents=True, exist_ok=True)
        (root / d / "ignored_bad.py").write_text(BAD_SNIPPETS["chronosml.python.eval-exec"], encoding="utf-8")

    data = _scan_json(root, ["."])
    by_path = {}
    for res in data["results"]:
        by_path.setdefault(res["path"], []).append(res)
    src_hits = [r for p, rs in by_path.items() if p.startswith("src/") for r in rs]
    severity = {r["id"]: r["severity"] for r in _rules()}
    for rid in BAD_SNIPPETS:
        hits = [r for r in src_hits if _matches(r["check_id"], rid)]
        assert hits, "rule %s did not report on generated bad code" % rid
        assert all(h["extra"]["severity"] == severity[rid] for h in hits), rid
    leaked = [p for p in by_path if p.split("/")[0] in {"tests", ".agent-loop", "reports"} or p.startswith("security/semgrep/")]
    assert not leaked, ".semgrepignore not honoured for: %s" % leaked
    assert not any(p.startswith("tests/") for p in data["paths"]["scanned"])


@pytest.mark.live
def test_repository_scan_has_no_error_result(tmp_path):
    root, copied = _stage(tmp_path, SCAN_DIRS)
    assert "security" in copied and "tests" in copied
    data = _scan_json(root, copied)
    scanned = data["paths"]["scanned"]
    assert scanned, "the repository scan did not scan any file"
    assert not [p for p in scanned if p.startswith("tests/") or p.startswith("security/semgrep/")]
    errors = [r for r in data["results"] if r["extra"]["severity"] == "ERROR"]
    unexpected = [
        "%s:%s:%s" % (r["path"], r["start"]["line"], r["check_id"]) for r in errors
        if not any(k.startswith(r["path"] + ":") and _matches(r["check_id"], k.split(":", 1)[1])
                   for k in KNOWN_TRUE_FINDINGS)
    ]
    assert not unexpected, "ERROR results (fix, refine the rule or triage in the README): %s" % unexpected
