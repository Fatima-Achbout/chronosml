"""T-069: Semgrep, Trivy, secrets and Cosign gates wired into ci.yml (CONTRACT.md section 9)."""
import re

import pytest

from tests._lib import tools, workflow
from tests._lib.paths import REPO_ROOT

CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SEMGREP_REQ = REPO_ROOT / "security" / "semgrep" / "requirements.txt"
PUSH_EXPR = "${{ github.event_name == 'push' && github.ref == 'refs/heads/main' }}"
RELEASE_TAG = re.compile(r"^v\d+\.\d+\.\d+$")


def _wf():
    return workflow.load_workflow(CI)


def _steps(job_id):
    return _wf()["jobs"][job_id]["steps"]


def _gate_index(job_id, gate_call):
    for i, step in enumerate(_steps(job_id)):
        if gate_call in step.get("run", ""):
            return i
    pytest.fail("no step running %r in job %s" % (gate_call, job_id))


def _tag(image_key):
    return tools.PINNED_IMAGES[image_key].rsplit(":", 1)[1]


def _uses_before(job_id, index, action):
    return [s for s in _steps(job_id)[:index] if str(s.get("uses", "")).startswith(action + "@")]


def test_semgrep_installed_at_pinned_version_before_gate():
    lines = [ln.strip() for ln in SEMGREP_REQ.read_text(encoding="utf-8").splitlines()
             if ln.strip() and not ln.strip().startswith("#")]
    assert lines == ["semgrep==" + _tag("semgrep")]
    idx = _gate_index("semgrep", "infrastructure/ci/run-gate.sh semgrep")
    installs = [s for s in _steps("semgrep")[:idx]
                if "pip install -r security/semgrep/requirements.txt" in s.get("run", "")]
    assert len(installs) == 1
    setup_py = _uses_before("semgrep", _steps("semgrep").index(installs[0]), "actions/setup-python")
    assert setup_py


def test_semgrep_job_runs_secrets_gate_with_own_report():
    steps = _steps("semgrep")
    semgrep_idx = _gate_index("semgrep", "run-gate.sh semgrep")
    secrets_idx = _gate_index("semgrep", "run-gate.sh secrets")
    assert secrets_idx > semgrep_idx
    uploads = {s["with"]["name"]: s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")}
    assert {"report-semgrep", "report-secrets"} <= set(uploads)
    assert uploads["report-secrets"]["with"]["path"] == "reports/secrets/"
    assert uploads["report-secrets"]["if"] == "always()"
    assert steps.index(uploads["report-secrets"]) > secrets_idx


def test_trivy_installed_at_pinned_version_before_gates():
    steps = _steps("trivy")
    image_idx = _gate_index("trivy", 'run-gate.sh trivy "${{ steps.image.outputs.ref }}"')
    installs = _uses_before("trivy", image_idx, "aquasecurity/setup-trivy")
    assert len(installs) == 1
    action, tag = installs[0]["uses"].split("@")
    assert RELEASE_TAG.match(tag), tag
    assert installs[0]["with"]["version"] == "v" + _tag("trivy")
    fs_idx = _gate_index("trivy", "run-gate.sh trivy --fs .")
    assert fs_idx > image_idx
    assert steps[fs_idx].get("if") == "matrix.service == 'producer'"
    uploads = [s["with"]["name"] for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact@")]
    assert "report-trivy-${{ matrix.service }}" in uploads
    assert "report-trivy-fs" in uploads
    assert len(uploads) == len(set(uploads))


@pytest.mark.parametrize("job_id,gate", [("cosign-sign", "cosign-sign"), ("verify", "verify")])
def test_cosign_installed_at_pinned_version_keyless_with_push_image(job_id, gate):
    idx = _gate_index(job_id, "run-gate.sh %s " % gate)
    installs = _uses_before(job_id, idx, "sigstore/cosign-installer")
    assert len(installs) == 1
    tag = installs[0]["uses"].split("@")[1]
    assert RELEASE_TAG.match(tag), tag
    assert installs[0]["with"]["cosign-release"] == _tag("cosign")
    job = _wf()["jobs"][job_id]
    assert job["env"]["PUSH_IMAGE"] == PUSH_EXPR
    assert job["env"]["PUSH_IMAGE"] == _wf()["jobs"]["build"]["env"]["PUSH_IMAGE"]
    assert "COSIGN_MODE" not in CI.read_text(encoding="utf-8")  # keyless is the default mode
    if job_id == "cosign-sign":
        assert job["permissions"]["id-token"] == "write"


def test_test_job_runs_new_folders_not_live():
    steps = _steps("test")
    runs = [s.get("run", "") for s in steps]
    pytest_idx = next(i for i, r in enumerate(runs) if 'python -m pytest tests/app tests/ml tests/security -m "not live"' in r)
    install_idx = next(i for i, r in enumerate(runs) if "pip install -r tests/requirements-app.txt" in r)
    assert install_idx < pytest_idx


def test_dockerfile_policy_step_lists_e2_e3_folders():
    step = next(s for s in _steps("test") if "_lib.dockerfile_policy" in s.get("run", ""))
    for folder in ("application", "models", "mlops", "security"):
        assert "../%s" % folder in step["run"], folder


def test_every_uses_is_pinned_to_a_release_tag():
    text = CI.read_text(encoding="utf-8")
    uses = re.findall(r"uses:\s*(\S+)", text)
    assert uses
    for ref in uses:
        tag = ref.split("@", 1)[1]
        assert re.match(r"^v\d+(\.\d+){0,2}$", tag), ref
    assert not re.search(r"@(main|master)\b", text)
    assert ":latest" not in text


def test_actionlint_reports_no_errors():
    tools.require_docker()
    res = tools.docker_run(
        "actionlint", ["-color", "/repo/.github/workflows/ci.yml"],
        entrypoint="actionlint", timeout=300,
    )
    assert res.returncode == 0, res.stdout + res.stderr
