"""T-078: Cleanlab and ModelScan gates wired into ci.yml (CONTRACT.md section 9 jobs 5-6)."""
import subprocess

import pytest

from tests._lib import tools, workflow
from tests._lib.paths import REPO_ROOT

CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
CLEANLAB_REQ = "security/cleanlab/requirements.txt"
MODELSCAN_REQ = "security/modelscan/requirements.txt"
IF_CHANGED = "steps.changes.outputs.run == 'true'"


def _steps(job_id):
    return workflow.load_workflow(CI)["jobs"][job_id]["steps"]


def _index(job_id, needle, key="run"):
    for i, step in enumerate(_steps(job_id)):
        if needle in str(step.get(key, "")):
            return i
    pytest.fail("no step with %r in %s of job %s" % (needle, key, job_id))


def _pinned(path):
    lines = [ln.strip() for ln in (REPO_ROOT / path).read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert lines and all("==" in ln for ln in lines), path


# ---------------------------------------------------------------- workflow


def test_cleanlab_install_is_pinned_and_before_gate():
    _pinned(CLEANLAB_REQ)
    install = _index("cleanlab", "pip install -r " + CLEANLAB_REQ)
    gate = _index("cleanlab", "run-gate.sh cleanlab")
    assert _index("cleanlab", "actions/setup-python", key="uses") < install < gate
    assert _steps("cleanlab")[install]["if"] == IF_CHANGED


def test_cleanlab_regenerates_dataset_and_checks_md5_before_gate():
    steps = _steps("cleanlab")
    regen = _index("cleanlab", "python data/generate_dataset.py --out data/creditcard.csv")
    gate = _index("cleanlab", "run-gate.sh cleanlab")
    assert _index("cleanlab", "pip install -r " + CLEANLAB_REQ) < regen < gate
    run = steps[regen]["run"]
    # default arguments only: the DVC md5 describes the default dataset
    for flag in ("--rows", "--seed", "--fraud-rate", "--profile"):
        assert flag not in run
    assert "data/creditcard.csv.dvc" in run and "md5" in run
    assert run.index("generate_dataset.py") < run.index("creditcard.csv.dvc")
    assert "exit 1" in run
    assert steps[regen]["if"] == IF_CHANGED
    assert steps[gate]["if"] == IF_CHANGED


def test_modelscan_install_is_pinned_and_before_gate():
    _pinned(MODELSCAN_REQ)
    install = _index("modelscan", "pip install -r " + MODELSCAN_REQ)
    gate = _index("modelscan", "run-gate.sh modelscan")
    assert _index("modelscan", "actions/setup-python", key="uses") < install < gate
    assert _steps("modelscan")[install]["if"] == IF_CHANGED


def test_modelscan_model_dir_defaults_to_fixture_and_accepts_dispatch_input():
    wf = workflow.load_workflow(CI)
    inp = wf["on"]["workflow_dispatch"]["inputs"]["model_dir"]
    assert inp["type"] == "string"
    step = _steps("modelscan")[_index("modelscan", "run-gate.sh modelscan")]
    assert step["env"]["MODEL_DIR"] == "${{ inputs.model_dir || 'tests/fixtures/model' }}"
    assert (REPO_ROOT / "tests" / "fixtures" / "model").is_dir()


def test_ml_gates_stay_fail_closed_and_ordered():
    wf = workflow.load_workflow(CI)
    assert workflow.needs(wf["jobs"]["cleanlab"]) == ["trivy"]
    assert workflow.needs(wf["jobs"]["modelscan"]) == ["cleanlab"]
    for job_id in ("cleanlab", "modelscan"):
        for step in _steps(job_id):
            assert "continue-on-error" not in step, job_id


def test_actionlint_reports_no_errors():
    tools.require_docker()
    res = tools.docker_run(
        "actionlint", ["-color", "/repo/.github/workflows/ci.yml"],
        entrypoint="actionlint", timeout=300,
    )
    assert res.returncode == 0, res.stdout + res.stderr


# ------------------------------------------------- detect-changes.sh (bash image)


def _git(cwd, *args):
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false", *args],
        cwd=str(cwd), check=True, capture_output=True, text=True, timeout=60,
    )


def _repo_with_change(tmp_path, changed_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "README.md").write_text("base\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    target = repo / changed_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("changed\n", encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "change")
    return repo


def _detect(repo):
    """Run detect-changes.sh in the pinned bash image (which has no git and no network).

    The real `git diff --name-only HEAD~1 HEAD` of the tmp repository runs on the host; a tiny
    `git` shim in the container replays that output, so the script's own matching logic is
    what is under test.
    """
    work = repo.parent
    names = subprocess.run(
        ["git", "diff", "--name-only", "HEAD~1", "HEAD"], cwd=str(repo), check=True,
        capture_output=True, text=True, timeout=60,
    ).stdout
    assert names.strip(), "the tmp repository must contain a change"
    (work / "changed.txt").write_text(names, encoding="utf-8", newline="\n")
    (work / "git").write_text(
        '#!/usr/bin/env bash\n[ "$1 $2" = "diff --name-only" ] || exit 1\ncat /work/changed.txt\n',
        encoding="utf-8", newline="\n",
    )
    script = (REPO_ROOT / "infrastructure" / "ci" / "detect-changes.sh").read_bytes()
    (work / "detect-changes.sh").write_bytes(script)
    inner = (
        "mkdir -p /tmp/bin && cp /work/git /tmp/bin/git && chmod +x /tmp/bin/git && "
        "PATH=/tmp/bin:$PATH EVENT_NAME=push BASE_SHA=abc123 HEAD_SHA=def456 "
        "bash /work/detect-changes.sh"
    )
    return tools.docker_run("bash", ["bash", "-c", inner], mounts=[(work, "/work", "ro")], timeout=300)


@pytest.mark.live
@pytest.mark.parametrize("path,expected", [
    ("security/cleanlab_check.py", "true"),
    ("security/cleanlab/thresholds.yaml", "true"),
    ("security/modelscan/modelscan_policy.py", "true"),
    ("security/policy/promotion.yaml", "true"),
    ("data/creditcard.csv.dvc", "true"),
    ("models/training/train.py", "true"),
    ("mlops/drift/drift.py", "true"),
    ("security/semgrep/chronosml.yml", "false"),
    ("security/cleanlab_check.py.bak/x.txt", "false"),
    ("docs/runbooks/deploy.md", "false"),
])
def test_detect_changes_trigger_paths(tmp_path, path, expected):
    tools.require_docker()
    repo = _repo_with_change(tmp_path, path)
    res = _detect(repo)
    assert res.returncode == 0, res.stdout + res.stderr
    lines = [ln for ln in res.stdout.splitlines() if ln.startswith("run=")]
    assert lines == ["run=" + expected], res.stdout + res.stderr


# A push whose pipeline failed is not released: the next push must still see its data change.
RELEASE_SHIM = """#!/usr/bin/env bash
case "$1" in
  log) echo 'deploy: aaaaaaa [skip ci]' ;;
  merge-base) [ "$3" = aaaaaaa ] && exit %d ;;
  diff) if [ "$3" = aaaaaaa ]; then echo data/creditcard.csv.dvc; else echo docs/x.md; fi ;;
  *) exit 1 ;;
esac
"""


@pytest.mark.live
@pytest.mark.parametrize("event,ancestor_rc,expected", [
    ("push", 0, "true"),          # diff against the last release: the unreleased data change is seen
    ("push", 1, "false"),         # release commit not in the history: falls back to BASE_SHA
    ("pull_request", 0, "false"),  # a pull request always compares with its own base
])
def test_detect_changes_push_compares_with_last_release(tmp_path, event, ancestor_rc, expected):
    tools.require_docker()
    (tmp_path / "git").write_text(RELEASE_SHIM % ancestor_rc, encoding="utf-8", newline="\n")
    (tmp_path / "detect-changes.sh").write_bytes(
        (REPO_ROOT / "infrastructure" / "ci" / "detect-changes.sh").read_bytes())
    inner = ("mkdir -p /tmp/bin && cp /work/git /tmp/bin/git && chmod +x /tmp/bin/git && "
             "PATH=/tmp/bin:$PATH EVENT_NAME=%s BASE_SHA=bbbbbbb HEAD_SHA=ccccccc bash /work/detect-changes.sh" % event)
    res = tools.docker_run("bash", ["bash", "-c", inner], mounts=[(tmp_path, "/work", "ro")], timeout=300)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "run=" + expected in res.stdout.splitlines(), res.stdout + res.stderr
