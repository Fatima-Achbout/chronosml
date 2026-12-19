"""T-060: Semgrep CI gate entrypoint, policy, triage and exceptions (CONTRACT section 9 job 2, ADR-0013).

Host tests cover the policy script, exceptions file and documentation. Live tests run
'bash infrastructure/ci/run-gate.sh semgrep' on a writable copy of the repository in a
Docker image built from security/ci/images/semgrep (the pinned semgrep image).
"""
import datetime
import importlib.util
import json
import re

import pytest

from tests._lib import gates, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES

CI_DIR = REPO_ROOT / "security" / "ci"
SEMGREP_SH = CI_DIR / "semgrep.sh"
POLICY_PY = CI_DIR / "semgrep_policy.py"
EXCEPTIONS = REPO_ROOT / "security" / "exceptions.json"
TRIAGE = REPO_ROOT / "security" / "semgrep" / "TRIAGE.md"
DOCKERFILE = CI_DIR / "images" / "semgrep" / "Dockerfile"
RULE = "chronosml.python.unsafe-deserialization"
INJECTED = "application/inference-api/chronos_inference/injected_t060.py"
INJECTED_CODE = "import pickle\n\n\ndef load(blob):\n    return pickle.loads(blob)\n"
TODAY = datetime.date(2026, 12, 18)


def _policy():
    spec = importlib.util.spec_from_file_location("semgrep_policy_t060", POLICY_PY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _result(severity="ERROR", path="application/x.py", rule="security.semgrep.chronosml.python.eval-exec", line=3):
    return {
        "check_id": rule, "path": path, "start": {"line": line},
        "extra": {"severity": severity, "message": "bad thing"},
    }


def _entry(**changes):
    entry = {
        "tool": "semgrep", "rule_id": "chronosml.python.eval-exec", "path": "application/x.py",
        "justification": "fixture only, reviewed", "owner": "E3", "expires": "2027-06-30",
    }
    entry.update(changes)
    return entry


def _eval(results, entries, errors=None):
    report = {"results": results, "errors": errors or []}
    return _policy().evaluate(report, {"exceptions": entries}, TODAY)


# ------------------------------------------------------------------ host tests
def test_exceptions_file_is_valid():
    data = json.loads(EXCEPTIONS.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("exceptions"), list)
    known_tools = {"semgrep", "trivy", "secrets", "modelscan", "cleanlab", "config-scan", "cosign"}
    for entry in data["exceptions"]:
        for key in ("tool", "rule_id", "path", "owner", "justification", "expires"):
            value = entry.get(key)
            assert isinstance(value, str) and value.strip(), f"{key} missing in {entry}"
        assert entry["tool"] in known_tools, entry
        assert entry["tool"] != "semgrep", "Semgrep findings need zero exceptions"
        assert datetime.date.fromisoformat(entry["expires"]) > TODAY, entry


def test_entrypoint_files_use_lf_and_strict_mode():
    for path in (SEMGREP_SH, POLICY_PY, DOCKERFILE):
        assert b"\r" not in path.read_bytes(), path
    text = SEMGREP_SH.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    assert "BLOCKED: semgrep not installed" in text
    assert "semgrep scan --config security/semgrep/chronosml.yml --metrics=off --json" in text
    assert "SEMGREP_EXTRA_CONFIG" in text
    assert "--exclude" not in text and "--no-git-ignore" not in text, ".semgrepignore must not be bypassed"
    assert "reports/semgrep" in text
    assert "*.sh text eol=lf" in (REPO_ROOT / "security" / ".gitattributes").read_text(encoding="utf-8")


def test_policy_uses_only_the_standard_library():
    text = POLICY_PY.read_text(encoding="utf-8")
    imports = set(re.findall(r"^(?:import|from)\s+(\w+)", text, re.M))
    assert imports <= {"argparse", "datetime", "json", "sys", "pathlib"}, imports


def test_dockerfile_uses_the_pinned_semgrep_image():
    first = next(l for l in DOCKERFILE.read_text(encoding="utf-8").splitlines() if l.startswith("FROM "))
    assert first == "FROM " + PINNED_IMAGES["semgrep"]
    assert "USER 10001" in DOCKERFILE.read_text(encoding="utf-8")
    assert (DOCKERFILE.parent / ".dockerignore").is_file()


def test_policy_error_blocks_and_warning_info_do_not():
    code, out = _eval([_result("ERROR")], [])
    assert code == 1 and "blocking findings: 1" in "\n".join(out)
    assert "application/x.py:3" in "\n".join(out) and "eval-exec" in "\n".join(out)
    code, out = _eval([_result("WARNING"), _result("INFO")], [])
    assert code == 0 and "blocking findings: 0" in "\n".join(out)
    assert "warnings: 1" in "\n".join(out) and "info: 1" in "\n".join(out)


def test_policy_valid_exception_covers_only_its_rule_and_path():
    code, _ = _eval([_result()], [_entry()])
    assert code == 0
    code, _ = _eval([_result(path="application/y.py")], [_entry()])
    assert code == 1
    code, _ = _eval([_result(rule="security.semgrep.chronosml.python.yaml-unsafe-load")], [_entry()])
    assert code == 1
    code, _ = _eval([_result()], [_entry(tool="trivy")])
    assert code == 1


def test_policy_expiry_boundaries_and_invalid_entries_block():
    code, _ = _eval([_result()], [_entry(expires=TODAY.isoformat())])
    assert code == 0, "an exception is valid through its expiry date"
    code, out = _eval([_result()], [_entry(expires="2026-12-17")])
    assert code == 1 and "expired" in "\n".join(out)
    # an invalid entry blocks even when no finding exists
    for bad in (_entry(expires="31/12/2027"), _entry(owner=""), _entry(justification=" "),
                _entry(rule_id=""), _entry(path=""), _entry(unknown="x"), "not-an-object"):
        code, out = _eval([], [bad])
        assert code == 1, bad
    entry = _entry()
    del entry["tool"]
    assert _eval([], [entry])[0] == 1


def test_policy_scan_errors_and_missing_results_fail_closed():
    code, _ = _eval([], [], errors=[{"message": "parse failure"}])
    assert code == 1
    code, out = _policy().evaluate({}, {"exceptions": []}, TODAY)
    assert code == 2 and "BLOCKED" in "\n".join(out)
    code, _ = _policy().evaluate({"results": []}, {"nope": 1}, TODAY)
    assert code == 1


def test_policy_cli_missing_inputs_exit_2(tmp_path, capsys):
    policy = _policy()
    assert policy.main(["--report", str(tmp_path / "none.json"), "--exceptions", str(EXCEPTIONS)]) == 2
    report = tmp_path / "r.json"
    report.write_text(json.dumps({"results": [], "errors": []}), encoding="utf-8")
    assert policy.main(["--report", str(report), "--exceptions", str(tmp_path / "none.json")]) == 2
    assert policy.main(["--report", str(report), "--exceptions", str(EXCEPTIONS)]) == 0
    assert "RESULT: PASS" in capsys.readouterr().out


def test_triage_document_covers_process_and_artifact():
    text = TRIAGE.read_text(encoding="utf-8")
    for needle in ("report-semgrep", "reports/semgrep", "security/exceptions.json", "ERROR", "WARNING", "INFO",
                   "Engineer 3", "expires", "justification", "owner", "rule_id", "tool", ".semgrepignore",
                   "YYYY-MM-DD"):
        assert needle in text, needle
    assert "false positive" in text.lower()


# ------------------------------------------------------------------ live tests
@pytest.fixture(scope="module")
def semgrep_image():
    return images.build_image(DOCKERFILE.parent, "semgrep-gate")


def _run(image, tmp_path, mutate=None):
    repo = images.repo_copy(tmp_path)
    if mutate:
        mutate(repo)
    code, out, report = gates.run_gate("semgrep", image, [], repo)
    return code, out, report, repo


def _write_exceptions(entries):
    def mutate(repo):
        (repo / "security" / "exceptions.json").write_text(json.dumps({"exceptions": entries}), encoding="utf-8")
    return mutate


def _inject(repo):
    (repo / INJECTED).write_text(INJECTED_CODE, encoding="utf-8")


def _exception_for_injected(expires):
    return {
        "tool": "semgrep", "rule_id": RULE, "path": INJECTED,
        "justification": "test fixture: synthetic finding injected by the T-060 test",
        "owner": "E3", "expires": expires,
    }


@pytest.mark.live
def test_gate_passes_on_the_repository(tmp_path, semgrep_image):
    code, out, report, repo = _run(semgrep_image, tmp_path)
    assert code == 0, out[-4000:]
    assert "blocking findings: 0" in out and "RESULT: PASS" in out
    assert "blocking findings: 0" in report
    raw = json.loads((repo / "reports" / "semgrep" / "semgrep.json").read_text(encoding="utf-8"))
    assert raw["paths"]["scanned"], "the gate did not scan any file"
    assert not [p for p in raw["paths"]["scanned"] if p.startswith(("tests/", "security/semgrep/"))]


@pytest.mark.live
def test_semgrepignore_exclusion_is_respected(tmp_path, semgrep_image):
    def mutate(repo):
        (repo / "tests" / "hostile_t060.py").write_text(
            "import pickle\n\n\ndef dump(obj):\n    return pickle.dumps(obj)\n", encoding="utf-8")

    code, out, report, _ = _run(semgrep_image, tmp_path, mutate)
    assert code == 0, out[-4000:]
    assert "hostile_t060" not in out and "hostile_t060" not in report


@pytest.mark.live
def test_injected_pickle_loads_blocks_and_is_named(tmp_path, semgrep_image):
    code, out, report, _ = _run(semgrep_image, tmp_path, _inject)
    assert code == 1, out[-4000:]
    for text in (out, report):
        assert "unsafe-deserialization" in text
        assert INJECTED in text
        assert "blocking findings: 1" in text


@pytest.mark.live
def test_expired_exception_blocks(tmp_path, semgrep_image):
    def mutate(repo):
        _inject(repo)
        _write_exceptions([_exception_for_injected("2000-01-01")])(repo)

    code, out, _, _ = _run(semgrep_image, tmp_path, mutate)
    assert code == 1, out[-4000:]
    assert "expired" in out and INJECTED in out


@pytest.mark.live
def test_valid_exception_lets_the_finding_pass(tmp_path, semgrep_image):
    def mutate(repo):
        _inject(repo)
        _write_exceptions([_exception_for_injected("2099-12-31")])(repo)

    code, out, report, _ = _run(semgrep_image, tmp_path, mutate)
    assert code == 0, out[-4000:]
    assert "covered by a valid exception" in out and "blocking findings: 0" in report


@pytest.mark.live
def test_gate_without_semgrep_exits_2(tmp_path):
    repo = images.repo_copy(tmp_path)
    code, out, report = gates.run_gate("semgrep", "bash", [], repo)
    assert code == 2, out
    assert "BLOCKED: semgrep not installed" in out
    assert "BLOCKED: semgrep not installed" in report
