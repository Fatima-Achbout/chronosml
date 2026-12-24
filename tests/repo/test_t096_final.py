"""Final repository-level acceptance checks (T-096).

These checks read the repository and its git history. They do not run the whole
suite: the full run is `python -m pytest tests` (see tests/README.md).
"""
import re
import subprocess

import pytest

from tests._lib import dockerfile_policy, paths

ROOT = paths.REPO_ROOT
TESTS = ROOT / "tests"
FIRST_TASK, LAST_TASK = 46, 95
RUN_ID = re.compile(r"^(SC1|SC2|SC3|LOAD|CHAOS|E2E)-[0-9]{8}-[0-9]{2}$")
PICKLE_SUFFIXES = (".pkl", ".pickle", ".joblib", ".dill")


def _git(*args):
    res = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True,
                         text=True, timeout=120)
    return res


def _tracked():
    res = _git("ls-files")
    assert res.returncode == 0, res.stderr
    return res.stdout.splitlines()


@pytest.mark.parametrize("number", range(FIRST_TASK, LAST_TASK + 1))
def test_every_task_has_a_test_file(number):
    found = sorted(TESTS.glob("**/test_t%03d_*.py" % number))
    assert found, "no tests/**/test_t%03d_*.py for task T-%03d" % (number, number)


def test_evidence_runs_are_complete_and_no_report_is_tracked():
    """A committed run has a valid id, a filled summary with a verdict, and only files that it lists."""
    runs = ROOT / "docs" / "evidence" / "runs"
    problems = []
    for run in sorted(runs.iterdir()) if runs.is_dir() else []:
        if not RUN_ID.match(run.name) or not (run / "summary.md").is_file():
            problems.append("%s: bad id or no summary.md" % run.name)
            continue
        text = (run / "summary.md").read_text(encoding="utf-8")
        if run.name not in text or "TODO(" in text:
            problems.append("%s: summary.md does not name the run or is not filled" % run.name)
        if not re.search(r"^## Verdict\s*\n+(PASS|FAIL)\b", text, re.M):
            problems.append("%s: no PASS or FAIL verdict" % run.name)
        for f in run.rglob("*"):
            rel = f.relative_to(run).as_posix()
            if f.is_file() and rel != "summary.md" and rel not in text:
                problems.append("%s: %s is not listed in summary.md" % (run.name, rel))
    assert not problems, problems
    reports = [f for f in _tracked() if f.startswith("reports/")]
    assert not reports, reports


def test_dataset_is_untracked_and_ignored():
    assert "data/creditcard.csv" not in _tracked()
    res = _git("check-ignore", "-q", "data/creditcard.csv")
    assert res.returncode == 0, "data/creditcard.csv must be gitignored"


def test_no_pickle_like_file_is_tracked():
    bad = [f for f in _tracked() if f.lower().endswith(PICKLE_SUFFIXES)]
    assert not bad, bad


def test_dockerfiles_of_e2_e3_folders_pass_policy():
    files = []
    for folder in ("application", "models", "mlops", "security"):
        files += dockerfile_policy.find_dockerfiles(ROOT / folder)
    assert files
    problems = []
    for f in files:
        problems += ["%s: %s" % (f.relative_to(ROOT).as_posix(), v)
                     for v in dockerfile_policy.check(f)]
    assert not problems, problems


def _t045_merge_commit():
    res = _git("log", "--format=%H %s", "--grep=T-045", "--regexp-ignore-case")
    assert res.returncode == 0, res.stderr
    for line in res.stdout.splitlines():
        sha, _, subject = line.partition(" ")
        if re.match(r"^Merge\b.*\bT-045\b", subject):
            return sha
    pytest.fail("cannot find the T-045 merge commit in the git history "
                "(run from a full checkout, not from an archive or shallow clone)")


def test_contract_unchanged_since_t045():
    sha = _t045_merge_commit()
    res = _git("diff", "--quiet", sha, "--", "docs/CONTRACT.md")
    assert res.returncode == 0, "docs/CONTRACT.md changed since %s (T-045 merge)" % sha


def test_every_proposed_adr_is_in_handover_open_items():
    handover = (ROOT / "docs" / "handover.md").read_text(encoding="utf-8")
    assert "## Open items" in handover
    open_items = handover.split("## Open items", 1)[1]
    proposed = []
    for adr in sorted((ROOT / "docs" / "decisions").glob("0*.md")):
        m = re.search(r"^## Status\s*\n+\s*(\w+)", adr.read_text(encoding="utf-8"), re.M)
        assert m, adr.name
        if m.group(1) == "Proposed":
            proposed.append(adr.name[:4])
    assert proposed
    missing = [a for a in proposed if "ADR-%s" % a not in open_items]
    assert not missing, missing


def test_docs_explain_full_suite_groups_subsets_and_duration():
    readme = (TESTS / "README.md").read_text(encoding="utf-8")
    handover = (ROOT / "docs" / "handover.md").read_text(encoding="utf-8")
    for name, text in (("tests/README.md", readme), ("docs/handover.md", handover)):
        assert "python -m pytest tests" in text, name
        assert "15 minutes" in text, name
        assert "warm" in text.lower(), name
    assert "## Long-running live tests" in readme
    for group in ("Platform", "Application", "ML", "Security"):
        assert re.search(r"^\| %s \|" % group, readme, re.M), group
    assert '-m "not live"' in readme and "-m live" in readme
    assert "test_t096_final.py" in readme and "test_t096_final.py" in handover
