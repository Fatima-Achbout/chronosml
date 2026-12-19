"""T-076: ModelScan gate security/ci/modelscan.sh (CONTRACT section 7 and section 9 job 6, VP-4).

Host tests cover the policy module (security/modelscan/modelscan_policy.py) with fake modelscan reports,
the vendored artifact module and the documentation. Live tests run 'bash infrastructure/ci/run-gate.sh
modelscan ...' in the image built from security/modelscan (pinned modelscan) on a writable temporary
copy of the gate files, and once in the pinned bash image, which has no modelscan (exit 2).

The malicious pickle is generated at test time in tmp_path only: an object whose __reduce__ returns
(os.system, ('echo inert-test-payload',)) serialised with pickle.dumps. It is NEVER unpickled (modelscan
only parses the opcodes) and is never committed.
"""
import ast
import hashlib
import importlib.util
import json
import os
import pickle
import re
import shutil
import sys
from pathlib import Path

import pytest

from tests._lib import dockerfile_policy, images
from tests._lib.gates import run_gate
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

MODELSCAN_DIR = REPO_ROOT / "security" / "modelscan"
GATE = REPO_ROOT / "security" / "ci" / "modelscan.sh"
VENDORED = MODELSCAN_DIR / "chronosml_artifact.py"
SOURCE_ARTIFACT = REPO_ROOT / "models" / "artifact" / "chronosml_artifact.py"
FIXTURE = REPO_ROOT / "tests" / "fixtures" / "model"
GATE_FILES = (
    "security/ci/modelscan.sh",
    "security/modelscan/modelscan_policy.py",
    "security/modelscan/chronosml_artifact.py",
    "infrastructure/ci/run-gate.sh",
)
UNSAFE_GLOBAL = re.compile(r"\b(os|posix|nt)\.system\b")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


policy = _load("t076_modelscan_policy", MODELSCAN_DIR / "modelscan_policy.py")


class _InertPayload:
    """Pickling this object records (os.system, ('echo inert-test-payload',)). It is never unpickled."""

    def __reduce__(self):
        return (os.system, ("echo inert-test-payload",))


def malicious_pickle_bytes():
    return pickle.dumps(_InertPayload())


def benign_pickle_bytes():
    return pickle.dumps({"weights": [1, 2, 3]})


# ------------------------------------------------------------------ host: files
def test_vendored_artifact_module_is_identical_to_its_source():
    # Compared after line-ending normalisation: git stores LF, a Windows checkout may turn the models copy into CRLF.
    ours = VENDORED.read_bytes().replace(b"\r\n", b"\n")
    source = SOURCE_ARTIFACT.read_bytes().replace(b"\r\n", b"\n")
    assert ours == source
    assert b"\r" not in VENDORED.read_bytes()


def test_gate_and_helper_use_lf_and_fail_closed():
    for path in (GATE, MODELSCAN_DIR / "modelscan_policy.py", MODELSCAN_DIR / "Dockerfile"):
        assert b"\r" not in path.read_bytes(), path
    text = GATE.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "set -euo pipefail" in text
    for needle in ("BLOCKED: ${reason}", "RESULT: BLOCKED", "modelscan not installed", "MODEL_DIR",
                   "tests/fixtures/model", "--model", "-r json", "model directory not found", "rm -f"):
        assert needle in text, needle


def test_image_follows_the_dockerfile_policy_and_pins_modelscan():
    dockerfile = MODELSCAN_DIR / "Dockerfile"
    assert dockerfile_policy.check(dockerfile) == []
    text = dockerfile.read_text(encoding="utf-8")
    first = next(line for line in text.splitlines() if line.startswith("FROM "))
    assert first == "FROM " + PINNED_IMAGES["python"]
    assert "USER 10001" in text and ":latest" not in text
    assert (MODELSCAN_DIR / ".dockerignore").is_file()
    lines = [l.strip() for l in (MODELSCAN_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    assert lines and all(re.match(r"^[A-Za-z0-9_.-]+==[0-9][^\s]*$", l) for l in lines), lines
    assert any(l.startswith("modelscan==") for l in lines)


def test_readme_documents_policy_and_exit_codes_of_the_pinned_version():
    readme = (MODELSCAN_DIR / "README.md").read_text(encoding="utf-8")
    pin = next(l.split("==")[1] for l in (MODELSCAN_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines()
               if l.startswith("modelscan=="))
    assert pin in readme
    for needle in ("CRITICAL", "HIGH", "MEDIUM", "LOW", "No supported files", "no supported files", "fail closed",
                   "summary.json", "model_sha256", "MODEL_DIR", "tests/fixtures/model", "RESULT: PASSED",
                   "RESULT: BLOCKED", "chronosml_artifact.py", "never unpickled", "ADR-0013", "T-077"):
        assert needle in readme, needle
    for code in ("0", "1", "2", "3", "4"):
        assert re.search(r"^\| `%s` \|" % code, readme, re.M), "exit code %s not in the mapping table" % code


def test_ci_readme_documents_the_gate():
    text = (REPO_ROOT / "security" / "ci" / "README.md").read_text(encoding="utf-8")
    for needle in ("modelscan.sh", "T-076", "MODEL_DIR", "reports/modelscan", "summary.json", "../modelscan/README.md"):
        assert needle in text, needle


def test_this_test_never_unpickles_and_no_pickle_is_committed():
    tree = ast.parse(Path(__file__).read_text(encoding="utf-8"))
    unsafe = [n for n in ast.walk(tree)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
              and isinstance(n.func.value, ast.Name) and n.func.value.id in {"pickle", "cPickle", "joblib", "dill"}
              and n.func.attr in {"load", "loads", "Unpickler"}]
    assert unsafe == []
    res = run(["git", "-C", str(REPO_ROOT), "ls-files", "-co", "--exclude-standard"], timeout=120)
    assert res.returncode == 0, res.stderr
    risky = [f for f in res.stdout.splitlines() if f.lower().endswith((".pkl", ".pickle", ".joblib", ".dill"))]
    assert risky == []


# ------------------------------------------------------------------ host: policy decisions
def _scan(issues=(), errors=(), scanned=("m.pkl",)):
    summary = {"modelscan_version": "0.8.1", "scanned": {"total_scanned": len(scanned)}}
    if scanned:
        summary["scanned"]["scanned_files"] = list(scanned)
    return {"summary": summary, "issues": list(issues), "errors": list(errors)}


def _issue(severity="CRITICAL", module="posix", operator="system", source="m.pkl"):
    return {"description": "Use of unsafe operator '%s' from module '%s'" % (operator, module),
            "operator": operator, "module": module, "source": source,
            "scanner": "modelscan.scanners.PickleUnsafeOpScan", "severity": severity}


def _evaluate(rc, scan, format_problems=(), xgboost_ok=True):
    return policy.evaluate(str(FIXTURE), rc, scan, list(format_problems), xgboost_ok)


@pytest.mark.parametrize("severity", ["CRITICAL", "HIGH", "MEDIUM"])
def test_blocking_severities_block(severity):
    item = _evaluate(1, _scan([_issue(severity)]))
    assert item["result"] == "BLOCKED" and "posix.system" in item["reasons"][0]


def test_low_severity_is_listed_but_does_not_block():
    item = _evaluate(1, _scan([_issue("LOW")]))
    assert item["result"] == "PASSED" and item["issue_counts"]["LOW"] == 1 and len(item["issues"]) == 1


@pytest.mark.parametrize("severity", ["", "UNKNOWN", "info"])
def test_unknown_severity_blocks(severity):
    assert _evaluate(1, _scan([_issue(severity)]))["result"] == "BLOCKED"


def test_clean_scan_passes_only_with_a_valid_format():
    assert _evaluate(0, _scan())["result"] == "PASSED"
    item = _evaluate(0, _scan(), format_problems=["sha256 mismatch"])
    assert item["result"] == "BLOCKED" and "format allow-list" in item["reasons"][0]


def test_no_supported_files_is_accepted_only_after_a_valid_format_and_xgboost_json():
    ok = _evaluate(3, _scan(scanned=()))
    assert ok["result"] == "PASSED" and ok["no_supported_files"] is True
    bad_format = _evaluate(3, _scan(scanned=()), format_problems=["unexpected file: x.bin"])
    assert bad_format["result"] == "BLOCKED" and bad_format["no_supported_files"] is False
    not_xgb = _evaluate(3, _scan(scanned=()), xgboost_ok=False)
    assert not_xgb["result"] == "BLOCKED" and "XGBoost" in not_xgb["reasons"][0]


def test_any_modelscan_error_blocks_even_with_exit_code_3():
    error = {"category": "PICKLE_GENOPS", "description": "Parsing error: no newline", "source": "bad.pkl"}
    for rc, scanned in ((3, ()), (2, ("ok.pkl",))):
        item = _evaluate(rc, _scan(errors=[error], scanned=scanned))
        assert item["result"] == "BLOCKED" and "error" in item["reasons"][0] and item["no_supported_files"] is False


@pytest.mark.parametrize("rc,scan", [
    (0, _scan([_issue("LOW")])),          # exit 0 but an issue is listed
    (0, _scan(scanned=())),               # exit 0 but nothing was scanned
    (1, _scan()),                         # exit 1 but no issue
    (2, _scan()),                         # exit 2 without an error entry
    (3, _scan([_issue("LOW")], scanned=())),
    (3, _scan()),                         # exit 3 but a file was scanned
])
def test_exit_code_contradicting_the_report_blocks(rc, scan):
    assert _evaluate(rc, scan)["result"] == "BLOCKED"


@pytest.mark.parametrize("rc", [4, 5, -1, 127])
def test_unexpected_modelscan_exit_codes_cannot_be_decided(rc):
    with pytest.raises(policy.ToolError):
        _evaluate(rc, _scan())


@pytest.mark.parametrize("content", [None, "", "not json", "[]", '{"summary": 1}', '{"summary": {}, "issues": {}, "errors": []}',
                                      '{"summary": {}, "issues": [1], "errors": []}'])
def test_unusable_reports_raise_tool_error(tmp_path, content):
    path = tmp_path / "scan.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    with pytest.raises(policy.ToolError):
        policy.load_scan(str(path))


def _run(tmp_path, entries, capsys):
    code = policy.run(entries, str(tmp_path / "reports"))
    out = capsys.readouterr().out
    return code, out, json.loads((tmp_path / "reports" / "summary.json").read_text(encoding="utf-8"))


def test_run_writes_report_and_summary_with_the_scanned_sha(tmp_path, capsys):
    scan_path = tmp_path / "scan.json"
    scan_path.write_text(json.dumps(_scan(scanned=())), encoding="utf-8")
    code, out, summary = _run(tmp_path, [(str(FIXTURE), 3, str(scan_path))], capsys)
    assert code == 0
    assert out.rstrip("\n").splitlines()[-1] == "RESULT: PASSED"
    assert (tmp_path / "reports" / "result.txt").read_text(encoding="utf-8") == out
    expected = hashlib.sha256((FIXTURE / "model.json").read_bytes()).hexdigest()
    assert summary["result"] == "PASSED" and summary["model_sha256"] == expected and summary["exit_code"] == 0
    assert summary["models"][0]["no_supported_files"] is True and summary["gate"] == "modelscan"


def test_run_blocks_and_names_the_reason(tmp_path, capsys):
    scan_path = tmp_path / "scan.json"
    scan_path.write_text(json.dumps(_scan([_issue()])), encoding="utf-8")
    code, out, summary = _run(tmp_path, [(str(FIXTURE), 1, str(scan_path))], capsys)
    assert code == 1
    last = out.rstrip("\n").splitlines()[-1]
    assert last.startswith("RESULT: BLOCKED (") and last.endswith(")") and "posix.system" in last
    assert summary["result"] == "BLOCKED" and summary["reason"] and "posix.system" in out


def test_run_without_a_report_or_with_exit_4_exits_2(tmp_path, capsys):
    code, out, summary = _run(tmp_path, [(str(FIXTURE), 3, str(tmp_path / "missing.json"))], capsys)
    assert code == 2 and out.rstrip("\n").splitlines()[-1].startswith("RESULT: BLOCKED (")
    assert summary["result"] == "BLOCKED" and summary["exit_code"] == 2
    scan_path = tmp_path / "scan.json"
    scan_path.write_text(json.dumps(_scan(scanned=())), encoding="utf-8")
    code, _, summary = _run(tmp_path, [(str(FIXTURE), 4, str(scan_path))], capsys)
    assert code == 2 and summary["result"] == "BLOCKED"


def test_run_with_several_directories(tmp_path, capsys):
    clean, bad = tmp_path / "clean.json", tmp_path / "bad.json"
    clean.write_text(json.dumps(_scan(scanned=())), encoding="utf-8")
    bad.write_text(json.dumps(_scan([_issue()])), encoding="utf-8")
    entries = [(str(FIXTURE), 3, str(clean)), (str(FIXTURE), 1, str(bad))]
    code, out, summary = _run(tmp_path, entries, capsys)
    assert code == 1 and summary["model_sha256"] is None
    assert [m["result"] for m in summary["models"]] == ["PASSED", "BLOCKED"]
    assert out.rstrip("\n").splitlines()[-1].startswith("RESULT: BLOCKED (")


def test_cli_rejects_a_non_numeric_exit_code(tmp_path, capsys):
    assert policy.main(["--report-dir", str(tmp_path / "r"), "--entry", str(FIXTURE), "x", "none.json"]) == 2
    assert "RESULT: BLOCKED" in capsys.readouterr().out


# ------------------------------------------------------------------ live helpers
def _open(path):
    for item in [path, *path.rglob("*")]:
        os.chmod(item, 0o777 if item.is_dir() else 0o666)


def _workdir(tmp_path):
    """Writable copy of the gate files and of the model fixture (the container user is 10001)."""
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    for rel in GATE_FILES:
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)
    shutil.copytree(FIXTURE, work / "tests" / "fixtures" / "model")
    return work


def _model_copy(work, name, with_model=True):
    target = work / name
    if with_model:
        shutil.copytree(FIXTURE, target)
    else:
        target.mkdir(parents=True)
    return target


def _gate(image, work, *args):
    """Run the gate through run-gate.sh; return (exit code, stdout, run-gate report, summary or None)."""
    _open(work)
    code, stdout, report = run_gate("modelscan", image, list(args), work)
    summary_path = work / "reports" / "modelscan" / "summary.json"
    summary = json.loads(summary_path.read_text(encoding="utf-8")) if summary_path.is_file() else None
    return code, stdout, report, summary


@pytest.fixture(scope="module")
def image():
    require_docker()
    return images.build_image(MODELSCAN_DIR, "modelscan")


def _last_line(text):
    return text.rstrip("\n").splitlines()[-1]


# ------------------------------------------------------------------ live: the gate
@pytest.mark.live
@pytest.mark.parametrize("args", [["tests/fixtures/model"], ["--model", "tests/fixtures/model"], []],
                         ids=["positional", "model-flag", "default-fixture"])
def test_live_fixture_model_passes(image, tmp_path, args):
    work = _workdir(tmp_path)
    code, stdout, report, summary = _gate(image, work, *args)
    assert code == 0, stdout[-3000:]
    assert report == stdout and _last_line(report) == "RESULT: PASSED"
    assert "no supported files" in report and "format allow-list (chronosml_artifact.verify_artifact): PASSED" in report
    assert summary["result"] == "PASSED" and summary["exit_code"] == 0
    assert summary["model_sha256"] == hashlib.sha256((FIXTURE / "model.json").read_bytes()).hexdigest()
    assert summary["modelscan_version"] == "0.8.1"
    assert stdout.endswith((work / "reports" / "modelscan" / "result.txt").read_text(encoding="utf-8"))
    assert (work / "reports" / "modelscan" / "modelscan-1.json").is_file()


@pytest.mark.live
def test_live_model_dir_environment_variable_selects_the_directory(image, tmp_path):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate", with_model=False)
    (model / "model.pkl").write_bytes(malicious_pickle_bytes())
    _open(work)
    cmd = ["docker", "run", "--rm", "--network", "none", "--label", images.TEST_LABEL, "-e", "MODEL_DIR=candidate",
           "-v", f"{work.as_posix()}:/work:rw", "-w", "/work", "--entrypoint", "bash", image,
           "infrastructure/ci/run-gate.sh", "modelscan"]
    res = run(cmd, timeout=600)
    assert res.returncode == 1, res.stdout[-3000:] + res.stderr[-1000:]
    assert "candidate" in res.stdout and UNSAFE_GLOBAL.search(res.stdout)


@pytest.mark.live
@pytest.mark.parametrize("filename,with_model", [("model.pkl", False), ("model.joblib", False), ("model.pkl", True)],
                         ids=["pickle", "joblib", "pickle-next-to-valid-model"])
def test_live_malicious_pickle_blocks_and_names_the_unsafe_global(image, tmp_path, filename, with_model):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate", with_model=with_model)
    (model / filename).write_bytes(malicious_pickle_bytes())
    code, stdout, report, summary = _gate(image, work, "candidate")
    assert code == 1, stdout[-3000:]
    assert report == stdout and _last_line(report).startswith("RESULT: BLOCKED (")
    assert UNSAFE_GLOBAL.search(report), report
    assert "CRITICAL" in report and filename in report
    assert "forbidden file extension: %s" % filename in report
    assert summary["result"] == "BLOCKED" and summary["exit_code"] == 1
    assert summary["models"][0]["issue_counts"]["CRITICAL"] >= 1
    expected_sha = hashlib.sha256((FIXTURE / "model.json").read_bytes()).hexdigest() if with_model else None
    assert summary["model_sha256"] == expected_sha


@pytest.mark.live
def test_live_stray_benign_pickle_next_to_model_json_blocks(image, tmp_path):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate")
    (model / "stray.pkl").write_bytes(benign_pickle_bytes())
    code, stdout, report, summary = _gate(image, work, "candidate")
    assert code == 1, stdout[-3000:]
    assert "forbidden file extension: stray.pkl" in report
    assert "modelscan issues: 0" in report  # blocked by the allow-list alone, not by modelscan
    assert _last_line(report).startswith("RESULT: BLOCKED (") and summary["result"] == "BLOCKED"


@pytest.mark.live
@pytest.mark.parametrize("tamper", ["model", "sha-file"])
def test_live_tampered_sha256_blocks(image, tmp_path, tamper):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate")
    if tamper == "model":
        (model / "model.json").write_bytes((model / "model.json").read_bytes() + b"\n")  # still valid JSON
    else:
        (model / "model.json.sha256").write_bytes(b"0" * 64 + b"  model.json\n")
    code, stdout, report, summary = _gate(image, work, "candidate")
    assert code == 1, stdout[-3000:]
    assert "sha256 mismatch" in report and _last_line(report).startswith("RESULT: BLOCKED (")
    assert summary["result"] == "BLOCKED"


@pytest.mark.live
def test_live_unreadable_pickle_is_a_modelscan_error_and_blocks(image, tmp_path):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate", with_model=False)
    (model / "model.pkl").write_bytes(b"garbage that is not a pickle")
    code, stdout, report, summary = _gate(image, work, "candidate")
    assert code == 1, stdout[-3000:]
    assert "modelscan errors: 1" in report and "PICKLE_GENOPS" in report
    assert summary["result"] == "BLOCKED"


@pytest.mark.live
def test_live_missing_directory_exits_2_and_replaces_a_stale_summary(image, tmp_path):
    work = _workdir(tmp_path)
    code, stdout, _, summary = _gate(image, work, "tests/fixtures/model")
    assert code == 0 and summary["result"] == "PASSED"
    code, stdout, report, summary = _gate(image, work, "does-not-exist")
    assert code == 2, stdout[-3000:]
    assert "model directory not found: does-not-exist" in report and _last_line(report).startswith("RESULT: BLOCKED (")
    assert summary["result"] == "BLOCKED" and summary["exit_code"] == 2 and summary["model_sha256"] is None
    assert not (work / "reports" / "modelscan" / "modelscan-1.json").exists()


@pytest.mark.live
def test_live_several_directories_block_when_one_is_unsafe(image, tmp_path):
    work = _workdir(tmp_path)
    model = _model_copy(work, "candidate", with_model=False)
    (model / "model.pkl").write_bytes(malicious_pickle_bytes())
    code, stdout, _, summary = _gate(image, work, "tests/fixtures/model", "candidate")
    assert code == 1, stdout[-3000:]
    assert [m["result"] for m in summary["models"]] == ["PASSED", "BLOCKED"] and summary["model_sha256"] is None


@pytest.mark.live
def test_live_pinned_bash_image_without_modelscan_exits_2(tmp_path):
    require_docker()
    work = _workdir(tmp_path)
    code, stdout, report, summary = _gate("bash", work, "tests/fixtures/model")
    assert code == 2, stdout[-3000:]
    assert "BLOCKED: modelscan not installed" in report and _last_line(report) == "RESULT: BLOCKED (modelscan not installed)"
    assert summary == {"exit_code": 2, "gate": "modelscan", "model_sha256": None, "models": [],
                       "reason": "modelscan not installed", "result": "BLOCKED"}


# ------------------------------------------------------------------ live: documented exit codes of modelscan
@pytest.mark.live
def test_live_modelscan_exit_codes_match_the_documented_mapping(image, tmp_path):
    work = _workdir(tmp_path)
    cases = {"clean": {"m.json": b"{}"}, "unsafe": {"m.pkl": malicious_pickle_bytes()},
             "partial": {"ok.pkl": benign_pickle_bytes(), "bad.pkl": b"garbage"}, "ok": {"ok.pkl": benign_pickle_bytes()}}
    for name, files in cases.items():
        (work / name).mkdir()
        for filename, data in files.items():
            (work / name / filename).write_bytes(data)
    _open(work)

    def modelscan(*args):
        cmd = ["docker", "run", "--rm", "--network", "none", "--label", images.TEST_LABEL,
               "-v", f"{work.as_posix()}:/work:rw", "-w", "/work", "--entrypoint", "modelscan", image, *args]
        return run(cmd, timeout=300).returncode

    assert modelscan("-p", "ok", "-r", "json", "-o", "/tmp/o.json") == 0      # scanned, no issue
    assert modelscan("-p", "unsafe", "-r", "json", "-o", "/tmp/o.json") == 1   # issue found
    assert modelscan("-p", "partial", "-r", "json", "-o", "/tmp/o.json") == 2  # scan error, some file scanned
    assert modelscan("-p", "clean", "-r", "json", "-o", "/tmp/o.json") == 3    # no supported files
    assert modelscan("-p", "unsafe", "--no-such-option") == 4                  # usage error
