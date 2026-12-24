"""T-023: CI part 2 (CONTRACT.md section 9, jobs 5-9) and update_image_tag.py."""
import subprocess
import sys

import pytest

from tests._lib import contract, tools, workflow
from tests._lib.paths import REPO_ROOT

CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SCRIPT = REPO_ROOT / "infrastructure" / "scripts" / "update_image_tag.py"
DETECT = REPO_ROOT / "infrastructure" / "ci" / "detect-changes.sh"
GUARD = "!failure() && !cancelled()"
ORIGINAL = """\
# header comment
namespace: chronosml-app

name: producer
port: 8001

image:
  repository: ghcr.io/CHANGE_ME_OWNER/chronosml-producer
  # the tag below is replaced by CI
  tag: '0000000'   # placeholder

env:
  TAG: keep-me
  tag: not-the-image-tag
"""


def _wf():
    return workflow.load_workflow(CI)


def _run(args):
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, timeout=60
    )


def _values(tmp_path, text=ORIGINAL, newline=None):
    path = tmp_path / "values.yaml"
    with path.open("w", encoding="utf-8", newline=newline) as fh:
        fh.write(text)
    return path


# ---------------------------------------------------------------- workflow


def test_actionlint_reports_no_errors():
    tools.require_docker()
    res = tools.docker_run(
        "actionlint", ["-color", "/repo/.github/workflows/ci.yml"],
        entrypoint="actionlint", timeout=300,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_job_order_matches_contract_and_each_needs_previous():
    wf = _wf()
    expected = contract.ci_jobs()
    assert expected == ["test", "semgrep", "build", "trivy", "cleanlab", "modelscan",
                        "cosign-sign", "verify", "deploy"]
    assert workflow.job_ids(wf) == expected
    jobs = wf["jobs"]
    assert workflow.needs(jobs[expected[0]]) == []
    for previous, current in zip(expected, expected[1:]):
        assert workflow.needs(jobs[current]) == [previous], current


@pytest.mark.parametrize("job_id", ["cosign-sign", "verify", "deploy"])
def test_late_jobs_have_failure_guard(job_id):
    cond = str(_wf()["jobs"][job_id]["if"])
    assert GUARD in cond, job_id


def test_deploy_runs_only_on_main_push():
    cond = str(_wf()["jobs"]["deploy"]["if"])
    assert "github.event_name == 'push'" in cond
    assert "github.ref == 'refs/heads/main'" in cond
    for job_id in ("cosign-sign", "verify"):
        assert "refs/heads/main" not in str(_wf()["jobs"][job_id]["if"])


def test_cleanlab_and_modelscan_are_gated_by_changes_step():
    jobs = _wf()["jobs"]
    for job_id, gate in (("cleanlab", "cleanlab"), ("modelscan", "modelscan")):
        steps = jobs[job_id]["steps"]
        change = [s for s in steps if s.get("id") == "changes"]
        assert len(change) == 1, job_id
        assert "detect-changes.sh" in change[0]["run"]
        assert change[0]["env"]["RETRAINING"] == "${{ inputs.retraining }}"
        gate_steps = [s for s in steps if "run-gate.sh %s" % gate in s.get("run", "")]
        assert len(gate_steps) == 1, job_id
        assert gate_steps[0]["if"] == "steps.changes.outputs.run == 'true'"
        checkout = steps[0]
        assert checkout["with"]["fetch-depth"] == 0
    text = CI.read_text(encoding="utf-8")
    assert "dorny/paths-filter" not in text and "tj-actions/changed-files" not in text


def test_signing_and_verify_use_build_digests():
    jobs = _wf()["jobs"]
    for job_id, gate in (("cosign-sign", "cosign-sign"), ("verify", "verify")):
        steps = jobs[job_id]["steps"]
        downloads = [s for s in steps if str(s.get("uses", "")).startswith("actions/download-artifact@")]
        assert downloads and downloads[0]["with"]["pattern"] == "digest-*", job_id
        runs = "\n".join(s.get("run", "") for s in steps)
        assert "run-gate.sh %s " % gate in runs, job_id
        assert "@${digest}" in runs, job_id
    assert any(str(s.get("uses", "")).startswith("sigstore/cosign-installer@")
               for s in jobs["cosign-sign"]["steps"])


def test_id_token_write_only_in_cosign_sign():
    wf = _wf()
    assert "id-token" not in wf["permissions"]
    for job_id, job in wf["jobs"].items():
        perms = job.get("permissions", {})
        if job_id == "cosign-sign":
            assert perms == {"contents": "read", "id-token": "write", "packages": "write"}
        else:
            assert "id-token" not in perms, job_id
    assert CI.read_text(encoding="utf-8").count("id-token: write") == 1


def test_contents_write_only_in_deploy():
    wf = _wf()
    assert wf["permissions"] == {"contents": "read"}
    for job_id, job in wf["jobs"].items():
        perms = job.get("permissions", {})
        if job_id == "deploy":
            assert perms == {"contents": "write"}
        else:
            assert perms.get("contents") != "write", job_id
    assert CI.read_text(encoding="utf-8").count("contents: write") == 1


def test_no_continue_on_error():
    assert not list(workflow.find_key(_wf(), "continue-on-error"))
    assert "continue-on-error" not in CI.read_text(encoding="utf-8")


def test_deploy_steps_update_tags_and_push():
    steps = _wf()["jobs"]["deploy"]["steps"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "for svc in producer inference-api forecaster console" in runs
    assert ("python infrastructure/scripts/update_image_tag.py "
            '--file "gitops/envs/local/values-${svc}.yaml" --tag "${short_sha}"') in runs
    assert ('--file "gitops/envs/test/values-inference-api.yaml" --tag "${short_sha}"') in runs
    assert ('--file "gitops/envs/local/values-mlops.yaml" --parent mlflow --tag "${short_sha}"') in runs
    assert "git add gitops/envs/local gitops/envs/test/values-inference-api.yaml" in runs
    assert 'git commit -m "deploy: ${short_sha} [skip ci]"' in runs
    assert "git push" in runs
    assert ":latest" not in CI.read_text(encoding="utf-8")


def test_detect_changes_script_is_lf_and_uses_git_diff():
    data = DETECT.read_bytes()
    assert b"\r" not in data
    text = data.decode("utf-8")
    assert "git diff --name-only" in text
    assert "(data|models|mlops)/" in text
    for trigger in ("cleanlab_check", "cleanlab/", "modelscan/", "policy/"):
        assert trigger in text, trigger


# ------------------------------------------------------- update_image_tag.py


def test_tag_replaced_and_rest_byte_identical(tmp_path):
    path = _values(tmp_path)
    before = path.read_bytes()
    res = _run(["--file", str(path), "--tag", "abc1234"])
    assert res.returncode == 0, res.stderr
    after = path.read_bytes()
    assert after == before.replace(b"tag: '0000000'", b"tag: 'abc1234'")
    assert b"tag: not-the-image-tag" in after and b"TAG: keep-me" in after


def test_apply_then_restore_original_is_exact(tmp_path):
    path = _values(tmp_path)
    before = path.read_bytes()
    assert _run(["--file", str(path), "--tag", "deadbeef"]).returncode == 0
    assert path.read_bytes() != before
    assert _run(["--file", str(path), "--tag", "0000000"]).returncode == 0
    assert path.read_bytes() == before


def test_crlf_and_missing_final_newline_preserved(tmp_path):
    text = ORIGINAL.replace("\n", "\r\n").rstrip("\r\n")
    path = _values(tmp_path, text, newline="")
    before = path.read_bytes()
    assert _run(["--file", str(path), "--tag", "v1.2.3"]).returncode == 0
    assert path.read_bytes() == before.replace(b"'0000000'", b"'v1.2.3'")
    assert b"\r\n" in path.read_bytes() and not path.read_bytes().endswith(b"\n")


def test_unquoted_value_and_semver(tmp_path):
    path = _values(tmp_path, "image:\n  repository: r\n  tag: abc1234\nother: 1\n")
    assert _run(["--file", str(path), "--tag", "1.2.3"]).returncode == 0
    assert path.read_text(encoding="utf-8") == "image:\n  repository: r\n  tag: 1.2.3\nother: 1\n"


@pytest.mark.parametrize("tag", ["latest", "", "abc", "ABCDEF1", "v1.2", "abc1234\n", "1.2.3-rc1"])
def test_invalid_tags_rejected_without_change(tmp_path, tag):
    path = _values(tmp_path)
    before = path.read_bytes()
    res = _run(["--file", str(path), "--tag", tag])
    assert res.returncode != 0
    assert res.stderr.strip().startswith("error:")
    assert path.read_bytes() == before


def test_missing_file_fails(tmp_path):
    res = _run(["--file", str(tmp_path / "nope.yaml"), "--tag", "abc1234"])
    assert res.returncode != 0
    assert "cannot read" in res.stderr


@pytest.mark.parametrize("text", [
    "name: x\n",
    "image:\n  repository: r\nother:\n  tag: abc1234\n",
    "  image:\n    tag: abc1234\n",
])
def test_missing_key_fails(tmp_path, text):
    path = _values(tmp_path, text)
    res = _run(["--file", str(path), "--tag", "abc1234"])
    assert res.returncode != 0
    assert "not found" in res.stderr
    assert path.read_text(encoding="utf-8") == text


def test_dry_run_prints_diff_and_does_not_write(tmp_path):
    path = _values(tmp_path)
    before = path.read_bytes()
    res = _run(["--file", str(path), "--tag", "abc1234", "--dry-run"])
    assert res.returncode == 0, res.stderr
    assert "-  tag: '0000000'   # placeholder" in res.stdout
    assert "+  tag: 'abc1234'   # placeholder" in res.stdout
    assert res.stdout.startswith("--- ")
    assert path.read_bytes() == before


def test_real_gitops_values_files_accept_a_tag(tmp_path):
    for svc in ("producer", "inference-api", "forecaster"):
        src = REPO_ROOT / "gitops" / "envs" / "local" / ("values-%s.yaml" % svc)
        copy = tmp_path / src.name
        copy.write_bytes(src.read_bytes())
        res = _run(["--file", str(copy), "--tag", "abc1234", "--dry-run"])
        assert res.returncode == 0, (svc, res.stderr)
        assert "abc1234" in res.stdout or "no change" in res.stdout


NESTED = """\
image:
  tag: '1111111'
mlflow:
  enabled: true
  image:
    # comment
    repository: ghcr.io/o/chronosml-mlflow
    tag: '0000000'
  database: mlflow
prefect:
  image:
    tag: '2222222'
"""


def test_parent_updates_only_the_nested_image(tmp_path):
    path = _values(tmp_path, NESTED)
    res = _run(["--file", str(path), "--parent", "mlflow", "--tag", "abc1234", "--repository", "ghcr.io/p/chronosml-mlflow"])
    assert res.returncode == 0, res.stderr
    assert path.read_text(encoding="utf-8") == NESTED.replace("0000000", "abc1234").replace("ghcr.io/o/", "ghcr.io/p/")


@pytest.mark.parametrize("parent", ["absent", "enabled"])
def test_unknown_parent_fails_without_change(tmp_path, parent):
    path = _values(tmp_path, NESTED)
    res = _run(["--file", str(path), "--parent", parent, "--tag", "abc1234"])
    assert res.returncode == 2 and "not found" in res.stderr
    assert path.read_text(encoding="utf-8") == NESTED


def test_parent_without_image_does_not_reach_the_next_block(tmp_path):
    text = "mlflow:\n  enabled: true\nprefect:\n  image:\n    tag: '2222222'\n"
    path = _values(tmp_path, text)
    assert _run(["--file", str(path), "--parent", "mlflow", "--tag", "abc1234"]).returncode == 2
    assert path.read_text(encoding="utf-8") == text


def test_real_mlops_values_accept_a_tag(tmp_path):
    src = REPO_ROOT / "gitops" / "envs" / "local" / "values-mlops.yaml"
    res = _run(["--file", str(src), "--parent", "mlflow", "--tag", "abc1234", "--dry-run"])
    assert res.returncode == 0, res.stderr
    assert "abc1234" in res.stdout or "no change" in res.stdout
