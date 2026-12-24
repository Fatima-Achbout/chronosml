"""T-022: GitHub Actions CI part 1 (CONTRACT.md section 9, jobs 1-4)."""
from tests._lib import contract, tools, workflow
from tests._lib.paths import REPO_ROOT

CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
RUN_GATE = REPO_ROOT / "infrastructure" / "ci" / "run-gate.sh"
EXPECTED_JOBS = contract.ci_jobs()  # full list since T-023 (jobs 1-9)


def _wf():
    return workflow.load_workflow(CI)


def test_repository_checks_have_history_and_host_dependencies():
    steps = _wf()["jobs"]["test"]["steps"]
    first_test = next(i for i, step in enumerate(steps) if "pytest tests/repo" in step.get("run", ""))
    setup = steps[:first_test]
    checkout = next(step for step in setup if step.get("uses", "").startswith("actions/checkout@"))
    assert str(checkout["with"]["fetch-depth"]) == "0"
    assert any("pip install -r tests/requirements-app.txt" in step.get("run", "") for step in setup)


def test_actionlint_reports_no_errors():
    tools.require_docker()
    res = tools.docker_run(
        "actionlint", ["-color", "/repo/.github/workflows/ci.yml"],
        entrypoint="actionlint", timeout=300,
    )
    assert res.returncode == 0, res.stdout + res.stderr


def test_triggers_and_inputs():
    wf = _wf()
    assert wf["name"] == "ChronosML CI"
    on = wf["on"]
    assert {"pull_request", "push", "workflow_dispatch"} <= set(on)
    assert on["push"]["branches"] == ["main"]
    retraining = on["workflow_dispatch"]["inputs"]["retraining"]
    assert retraining["type"] == "boolean"
    assert retraining["default"] is False
    assert "concurrency" in wf and "github.ref" in wf["concurrency"]["group"]


def test_job_ids_and_needs_chain():
    wf = _wf()
    ids = workflow.job_ids(wf)
    assert ids == EXPECTED_JOBS
    jobs = wf["jobs"]
    assert workflow.needs(jobs["test"]) == []
    for previous, current in zip(EXPECTED_JOBS, EXPECTED_JOBS[1:]):
        assert workflow.needs(jobs[current]) == [previous], current


def test_no_continue_on_error():
    assert not list(workflow.find_key(_wf(), "continue-on-error"))
    assert "continue-on-error" not in CI.read_text(encoding="utf-8")


def test_permissions_least_privilege():
    wf = _wf()
    assert wf["permissions"] == {"contents": "read"}
    for job_id, job in wf["jobs"].items():
        perms = job.get("permissions", {})
        if job_id in ("build", "cosign-sign"):
            assert perms.get("packages") == "write", job_id
        else:
            assert perms.get("packages") != "write", job_id
    assert CI.read_text(encoding="utf-8").count("packages: write") == 2


def test_no_latest_tags():
    assert ":latest" not in CI.read_text(encoding="utf-8")


def test_build_job_contract():
    wf = _wf()
    build = wf["jobs"]["build"]
    assert build["strategy"]["matrix"]["service"] == ["producer", "inference-api", "forecaster", "console", "mlflow"]
    text = CI.read_text(encoding="utf-8")
    assert "is missing" in text and "exit 1" in text
    # The MLflow server image has its own context: the chart cannot start without a published image.
    assert 'mlflow) context="infrastructure/images/mlflow"' in text
    assert (REPO_ROOT / "infrastructure" / "images" / "mlflow" / "Dockerfile").is_file()
    assert wf["jobs"]["trivy"]["strategy"]["matrix"]["service"] == build["strategy"]["matrix"]["service"]
    uses = [s["uses"] for s in build["steps"] if "uses" in s]
    for action in ("docker/setup-buildx-action", "docker/login-action", "docker/build-push-action"):
        matching = [u for u in uses if u.startswith(action + "@")]
        assert matching, action
        for u in matching:
            assert u.split("@")[1].startswith("v") and "." not in u.split("@")[1], u
    assert "ghcr.io/${owner}/chronosml-${{ matrix.service }}:${GITHUB_SHA::7}" in text
    assert "github.ref == 'refs/heads/main'" in text and "github.event_name == 'push'" in text


def test_gates_and_report_uploads():
    jobs = _wf()["jobs"]
    runs = {j: "\n".join(s.get("run", "") for s in jobs[j]["steps"]) for j in jobs}
    assert "infrastructure/ci/run-gate.sh semgrep" in runs["semgrep"]
    assert "infrastructure/ci/run-gate.sh trivy" in runs["trivy"]
    assert "python -m pytest tests/repo tests/static tests/stubs" in runs["test"]
    assert 'python -m pytest tests/app tests/ml tests/security -m "not live"' in runs["test"]
    assert "python -m pytest application" in runs["test"]
    assert "_lib.dockerfile_policy" in runs["test"]
    for job_id in ("semgrep", "trivy"):
        uploads = [s for s in jobs[job_id]["steps"] if str(s.get("uses", "")).startswith("actions/upload-artifact@v4")]
        assert uploads and all(str(u.get("if")).startswith("always()") for u in uploads), job_id


def test_run_gate_is_lf():
    assert b"\r" not in RUN_GATE.read_bytes()


def _run_gate(tmp_path, gate_body, extra=""):
    """Run run-gate.sh in the pinned bash image; the tmp dir is the writable workdir."""
    sec = tmp_path / "sec"
    sec.mkdir()
    if gate_body is not None:
        with (sec / "demo.sh").open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(gate_body)
    script = (
        "chmod +x /work/sec/*.sh 2>/dev/null; cd /work && "
        "SECURITY_DIR=/work/sec bash /repo/infrastructure/ci/run-gate.sh demo" + extra
    )
    res = tools.docker_run(
        "bash", ["bash", "-c", script],
        mounts=[(REPO_ROOT, "/repo", "ro"), (tmp_path, "/work", "rw")],
        timeout=300,
    )
    return res


def test_run_gate_missing_gate_exits_2(tmp_path):
    tools.require_docker()
    res = _run_gate(tmp_path, None)
    assert res.returncode == 2, res.stdout + res.stderr
    assert "BLOCKED: gate demo not delivered (CONTRACT section 9)" in res.stdout


def test_run_gate_non_executable_entrypoint_runs_with_bash(tmp_path):
    tools.require_docker()
    sec = tmp_path / "sec"
    sec.mkdir()
    with (sec / "demo.sh").open("w", encoding="utf-8", newline="\n") as fh:
        fh.write("#!/usr/bin/env bash\necho ran-without-x-bit\nexit 3\n")
    # No chmod +x: the entrypoint must still run, and its exit code is propagated.
    script = (
        "chmod a-x /work/sec/demo.sh; test ! -x /work/sec/demo.sh && cd /work && "
        "SECURITY_DIR=/work/sec bash /repo/infrastructure/ci/run-gate.sh demo"
    )
    res = tools.docker_run(
        "bash", ["bash", "-c", script],
        mounts=[(REPO_ROOT, "/repo", "ro"), (tmp_path, "/work", "rw")],
        timeout=300,
    )
    assert res.returncode == 3, res.stdout + res.stderr
    assert "ran-without-x-bit" in res.stdout
    assert "BLOCKED" not in res.stdout


def test_run_gate_pass_writes_report(tmp_path):
    tools.require_docker()
    res = _run_gate(tmp_path, "#!/usr/bin/env bash\necho gate-ok \"$@\"\nexit 0\n", " arg1")
    assert res.returncode == 0, res.stdout + res.stderr
    report = tmp_path / "reports" / "demo" / "report.txt"
    assert report.is_file()
    assert "gate-ok arg1" in report.read_text(encoding="utf-8")


def test_run_gate_failure_propagates_exit_code(tmp_path):
    tools.require_docker()
    res = _run_gate(tmp_path, "#!/usr/bin/env bash\necho gate-fail\nexit 1\n")
    assert res.returncode == 1, res.stdout + res.stderr
    assert "gate-fail" in (tmp_path / "reports" / "demo" / "report.txt").read_text(encoding="utf-8")
