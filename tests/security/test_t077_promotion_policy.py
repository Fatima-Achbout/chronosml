"""T-077: promotion security policy security/policy/approve.py and promotion.yaml (project.txt section 15 and 18,
CONTRACT section 7 failure rule). Host test: stdlib, pytest and PyYAML only; every input is generated in tmp_path
(fake gate reports, fake candidate model). SYNTHETIC data, no real signature or scan is involved.
"""
import hashlib
import http.server
import importlib.util
import json
import os
import subprocess
import sys
import threading
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from tests._lib.paths import REPO_ROOT

POLICY_DIR = REPO_ROOT / "security" / "policy"
POLICY = POLICY_DIR / "promotion.yaml"
APPROVE = POLICY_DIR / "approve.py"
NOW = datetime(2026, 12, 19, 12, 0, 0, tzinfo=timezone.utc)

spec = importlib.util.spec_from_file_location("t077_approve", APPROVE)
approve = importlib.util.module_from_spec(spec)
sys.modules["t077_approve"] = approve
spec.loader.exec_module(approve)

MODEL_BYTES = b'{"learner": {"synthetic": true}}'
MODEL_SHA = hashlib.sha256(MODEL_BYTES).hexdigest()
DATA_MD5 = "d41d8cd98f00b204e9800998ecf8427e"
DATA_SHA = hashlib.sha256(b"synthetic dataset").hexdigest()
ISSUER = "https://token.actions.githubusercontent.com"
IDENTITY = r"^https://github\.com/CHANGE_ME_OWNER/chronosml/\.github/workflows/ci\.yml@refs/heads/main$"

STEPS = {"cleanlab": "validate_data", "modelscan": "scan_model", "cosign-sign": "sign", "verify": "verify"}


class _NoAlertsHandler(http.server.BaseHTTPRequestHandler):
    """Fake VictoriaMetrics: /api/v1/query always answers an empty result (no alert firing)."""

    def do_GET(self):
        body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": []}}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class World:
    """A complete passing scenario in tmp_path; tests mutate it, then call run()."""

    def __init__(self, tmp_path):
        self.root = tmp_path
        self.pinned = {}
        self.cand = tmp_path / "model"
        self.reports = tmp_path / "reports"
        self.lineage_path = tmp_path / "lineage.json"
        self.out = tmp_path / "out" / "approval.json"
        self.cand.mkdir()
        (self.cand / "model.json").write_bytes(MODEL_BYTES)
        (self.cand / "model.json.sha256").write_text(MODEL_SHA + "  model.json\n", encoding="utf-8")
        (self.cand / "model.json.sig").write_text("c2ln\n", encoding="utf-8")
        self.metadata = {"model_name": "chronosml-fraud", "version": "0", "data_version": DATA_MD5}
        self.write_metadata()
        write(self.reports / "cleanlab" / "report.txt", "ChronosML cleanlab gate.\ndecision: PASS (exit code 0)\n")
        self.cleanlab = {"decision": "pass", "exit_code": 0, "data_md5": DATA_MD5, "data_sha256": DATA_SHA}
        self.write_json(self.reports / "cleanlab" / "summary.json", self.cleanlab)
        write(self.reports / "modelscan" / "report.txt", "RESULT: PASSED\n")
        self.modelscan = {"result": "PASSED", "exit_code": 0, "model_sha256": MODEL_SHA}
        self.write_json(self.reports / "modelscan" / "summary.json", self.modelscan)
        write(self.reports / "cosign-sign" / "report.txt",
              "cosign-sign: mode keyless, 0 image(s), 1 model(s)\nSIGNED model %s/model.json -> sig\n"
              "cosign-sign: all inputs signed\n" % self.cand)
        write(self.reports / "verify" / "report.txt",
              "verify: mode keyless, 0 image(s), 1 model(s)\nverify: pinned issuer %s\n"
              "verify: pinned identity regexp %s\nVERIFIED model %s/model.json\nverify: all inputs verified\n"
              % (ISSUER, IDENTITY, self.cand))
        self.lineage = {"candidate_version": "7", "data_version": DATA_MD5, "data_sha256": DATA_SHA, "steps": []}
        self.record_steps()

    def write_metadata(self):
        self.write_json(self.cand / "metadata.json", self.metadata)

    @staticmethod
    def write_json(path, data):
        write(path, json.dumps(data))

    def record_steps(self):
        self.lineage["steps"] = [
            {"name": step, "status": "passed", "exit_code": 0,
             "report_sha256": sha(self.reports / gate / "report.txt"), "reason": None}
            for gate, step in STEPS.items()]
        self.write_lineage()

    def write_lineage(self):
        self.write_json(self.lineage_path, self.lineage)

    def step(self, gate):
        return next(s for s in self.lineage["steps"] if s["name"] == STEPS[gate])

    def args(self):
        return ["--candidate-dir", str(self.cand), "--lineage", str(self.lineage_path),
                "--reports-dir", str(self.reports), "--out", str(self.out)]

    def pin_mtime(self, path, timestamp):
        """Give a report file an explicit mtime that run() keeps (stale and future cases)."""
        self.pinned[path] = timestamp
        os.utime(path, (timestamp, timestamp))

    def stamp_reports(self):
        """Every report file is dated from the fixed decision clock (NOW - 1 h) unless pinned, so the tests
        do not depend on the real wall clock."""
        stamp = (NOW - timedelta(hours=1)).timestamp()
        for path in self.reports.rglob("*"):
            if path.is_file():
                value = self.pinned.get(path, stamp)
                os.utime(path, (value, value))

    def run(self, now=NOW, extra=()):
        self.stamp_reports()
        code = approve.main(self.args() + list(extra), now=now)
        return code, (json.loads(self.out.read_text(encoding="utf-8")) if self.out.is_file() else None)


@pytest.fixture
def world(tmp_path, monkeypatch):
    # T-087: the approval queries VictoriaMetrics for firing incident alerts. A fake VM on an ephemeral port
    # answers with no firing alert, so the 'all gates passed' case still approves.
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _NoAlertsHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("VM_URL", "http://127.0.0.1:%d" % server.server_address[1])
    monkeypatch.delenv("CHRONOSML_PROMOTION_FREEZE", raising=False)
    w = World(tmp_path)
    stamp = (NOW - timedelta(hours=1)).timestamp()
    for path in w.reports.rglob("*"):
        if path.is_file():
            os.utime(path, (stamp, stamp))
    yield w
    server.shutdown()
    server.server_close()


def reasons_text(record):
    return " | ".join(record["reasons"])


def test_all_gates_passed_is_approved(world):
    code, record = world.run()
    assert code == 0, record
    assert record["approved"] is True and record["reasons"] == []
    assert record["candidate_version"] == "7" and record["model_sha256"] == MODEL_SHA
    assert all(item["passed"] for item in record["checks"])
    assert (world.out.with_suffix(".txt")).read_text(encoding="utf-8").startswith("ChronosML promotion approval")


def test_approval_json_keys_and_policy_sha256(world):
    code, record = world.run()
    assert set(record) == {"approved", "candidate_version", "model_sha256", "checks", "reasons", "policy_sha256", "decided_at"}
    assert record["policy_sha256"] == hashlib.sha256(POLICY.read_bytes()).hexdigest()
    assert record["decided_at"] == "2026-12-19T12:00:00Z"
    assert code == 0


@pytest.mark.parametrize("gate", sorted(STEPS))
def test_missing_gate_report_is_denied(world, gate):
    (world.reports / gate / "report.txt").unlink()
    code, record = world.run()
    assert code == 1 and record["approved"] is False
    assert "gate %s: report missing" % gate in reasons_text(record)


@pytest.mark.parametrize("gate", sorted(STEPS))
def test_missing_lineage_step_is_denied(world, gate):
    world.lineage["steps"] = [s for s in world.lineage["steps"] if s["name"] != STEPS[gate]]
    world.write_lineage()
    code, record = world.run()
    assert code == 1
    assert "gate %s: missing, step %s not recorded" % (gate, STEPS[gate]) in reasons_text(record)


@pytest.mark.parametrize("gate", sorted(STEPS))
def test_failed_gate_step_is_denied(world, gate):
    world.step(gate).update(status="failed", exit_code=1)
    world.write_lineage()
    code, record = world.run()
    assert code == 1
    assert "gate %s: failed" % gate in reasons_text(record)


def test_cleanlab_blocked_summary_is_denied(world):
    world.cleanlab.update(decision="block", exit_code=1)
    world.write_json(world.reports / "cleanlab" / "summary.json", world.cleanlab)
    code, record = world.run()
    assert code == 1 and "gate cleanlab: failed (decision='block'" in reasons_text(record)


def test_modelscan_blocked_summary_is_denied(world):
    world.modelscan.update(result="BLOCKED", exit_code=1)
    world.write_json(world.reports / "modelscan" / "summary.json", world.modelscan)
    code, record = world.run()
    assert code == 1 and "gate modelscan: failed (result='BLOCKED'" in reasons_text(record)


@pytest.mark.parametrize("gate,text", [("cosign-sign", "cosign-sign: FAILED\nBLOCKED: signing failed\n"),
                                       ("verify", "BLOCKED: signature of m is invalid\nverify: FAILED\n")])
def test_failed_sign_or_verify_report_is_denied(world, gate, text):
    write(world.reports / gate / "report.txt", text)
    world.record_steps()
    code, record = world.run()
    assert code == 1 and "gate %s: failed" % gate in reasons_text(record)


def test_report_changed_after_the_run_is_denied(world):
    write(world.reports / "modelscan" / "report.txt", "RESULT: PASSED\nedited\n")
    code, record = world.run()
    assert code == 1 and "gate modelscan: report sha256 mismatch" in reasons_text(record)


def test_unrecorded_report_sha256_is_denied(world):
    world.step("verify")["report_sha256"] = None
    world.write_lineage()
    code, record = world.run()
    assert code == 1 and "gate verify: report sha256 not recorded" in reasons_text(record)


@pytest.mark.parametrize("gate", sorted(STEPS))
def test_stale_report_is_denied(world, gate):
    old = (NOW - timedelta(days=3)).timestamp()
    path = world.reports / gate / "report.txt"
    world.pin_mtime(path, old)
    code, record = world.run()
    assert code == 1 and "gate %s: report stale" % gate in reasons_text(record)


def test_report_dated_in_the_future_is_denied(world):
    future = (NOW + timedelta(days=1)).timestamp()
    world.pin_mtime(world.reports / "cleanlab" / "report.txt", future)
    code, record = world.run()
    assert code == 1 and "gate cleanlab: report dated in the future" in reasons_text(record)


def test_model_changed_after_scan_is_denied(world):
    (world.cand / "model.json").write_bytes(MODEL_BYTES + b" ")
    code, record = world.run()
    text = reasons_text(record)
    assert code == 1
    assert "model sha256 mismatch" in text and "scanned by modelscan" in text and "model.json.sha256" in text


def test_modelscan_without_model_sha_is_denied(world):
    world.modelscan["model_sha256"] = None
    world.write_json(world.reports / "modelscan" / "summary.json", world.modelscan)
    code, record = world.run()
    assert code == 1 and "scanned by modelscan None" in reasons_text(record)


def test_sha_named_by_verify_report_must_match(world):
    other = "f" * 64
    with open(world.reports / "verify" / "report.txt", "a", encoding="utf-8", newline="\n") as handle:
        handle.write("model_sha256: %s\n" % other)
    world.record_steps()
    code, record = world.run()
    assert code == 1 and "verify report %s" % other in reasons_text(record)


def test_missing_signature_file_is_denied(world):
    (world.cand / "model.json.sig").unlink()
    code, record = world.run()
    assert code == 1 and "signature missing" in reasons_text(record)


def test_data_version_mismatch_lineage_vs_metadata_is_denied(world):
    world.metadata["data_version"] = "0" * 32
    world.write_metadata()
    code, record = world.run()
    assert code == 1
    assert "data_version mismatch: lineage" in reasons_text(record)


def test_data_version_not_the_cleanlab_dataset_hash_is_denied(world):
    other = "1" * 32
    world.metadata["data_version"] = other
    world.write_metadata()
    world.lineage["data_version"] = other
    world.write_lineage()
    code, record = world.run()
    assert code == 1
    assert "is not the dataset hash scanned by cleanlab" in reasons_text(record)


def test_data_version_may_be_the_dataset_sha256(world):
    world.metadata["data_version"] = DATA_SHA
    world.write_metadata()
    world.lineage["data_version"] = DATA_SHA
    world.write_lineage()
    code, record = world.run()
    assert code == 0, record


@pytest.mark.parametrize("mode_line,reason", [
    ("verify: mode key, 0 image(s), 1 model(s)", "signer identity not allowed: verify mode 'key'"),
])
def test_key_mode_signature_is_not_allowed(world, mode_line, reason):
    text = (world.reports / "verify" / "report.txt").read_text(encoding="utf-8").replace(
        "verify: mode keyless, 0 image(s), 1 model(s)", mode_line)
    write(world.reports / "verify" / "report.txt", text)
    world.record_steps()
    code, record = world.run()
    assert code == 1 and reason in reasons_text(record)


def test_other_signer_identity_is_denied(world):
    text = (world.reports / "verify" / "report.txt").read_text(encoding="utf-8").replace(
        "CHANGE_ME_OWNER", "someone-else")
    write(world.reports / "verify" / "report.txt", text)
    world.record_steps()
    code, record = world.run()
    assert code == 1 and "signer identity not allowed: verify pinned issuer/identity" in reasons_text(record)


def test_requested_candidate_version_must_match_lineage(world):
    code, record = world.run(extra=["--candidate-version", "8"])
    assert code == 1 and "candidate version mismatch" in reasons_text(record)
    code, record = world.run(extra=["--candidate-version", "7"])
    assert code == 0


def test_denied_reasons_accumulate(world):
    (world.reports / "cleanlab" / "report.txt").unlink()
    (world.cand / "model.json.sig").unlink()
    code, record = world.run()
    assert code == 1 and len(record["reasons"]) >= 2


# ---- exit code 2: missing or invalid input (fail closed)
def policy_copy(world, mutate):
    data = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    mutate(data)
    path = world.root / "policy.yaml"
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("mutate", [
    lambda d: d["required_gates"].pop("modelscan"),
    lambda d: d.pop("max_report_age_seconds"),
    lambda d: d.update(max_report_age_seconds=0),
    lambda d: d.update(allow_exceptions_for_model_gates=True),
    lambda d: d.update(surprise=1),
    lambda d: d["signature"].update(allowed_modes=[]),
    lambda d: d["signature"].update(identity_regexp="("),
    lambda d: d.pop("incident_alerts"),
    lambda d: d.update(incident_alerts=[]),
    lambda d: d.update(incident_alerts=['x"} or vector(1) #']),
])
def test_malformed_policy_exits_2(world, mutate):
    path = policy_copy(world, mutate)
    code, record = world.run(extra=["--policy", str(path)])
    assert code == 2 and record is None


def test_unparsable_or_missing_policy_exits_2(world):
    bad = world.root / "bad.yaml"
    bad.write_text("version: [unclosed\n", encoding="utf-8")
    assert world.run(extra=["--policy", str(bad)])[0] == 2
    assert world.run(extra=["--policy", str(world.root / "absent.yaml")])[0] == 2
    bad.write_text("- just\n- a list\n", encoding="utf-8")
    assert world.run(extra=["--policy", str(bad)])[0] == 2


def test_shipped_policy_is_valid_and_requires_the_four_gates():
    policy, digest = approve.load_policy(POLICY)
    assert set(policy["required_gates"]) == {"cleanlab", "modelscan", "cosign-sign", "verify"}
    assert policy["allow_exceptions_for_model_gates"] is False
    assert digest == hashlib.sha256(POLICY.read_bytes()).hexdigest()


def test_invalid_inputs_exit_2(world):
    world.lineage_path.write_text("{not json", encoding="utf-8")
    assert world.run()[0] == 2
    world.lineage_path.unlink()
    assert world.run()[0] == 2
    world.write_lineage()
    (world.cand / "model.json").unlink()
    assert world.run()[0] == 2


def test_missing_metadata_or_reports_dir_or_candidate_exits_2(world):
    (world.cand / "metadata.json").unlink()
    assert world.run()[0] == 2
    world.write_metadata()
    saved = world.reports
    world.reports = world.root / "no-reports"
    assert world.run()[0] == 2
    world.reports = saved
    world.cand = world.root / "no-candidate"
    assert world.run()[0] == 2


def test_missing_required_argument_exits_2():
    assert approve.main(["--lineage", "x.json"]) == 2


def test_cli_exit_codes_through_a_subprocess(world):
    cmd = [sys.executable, str(APPROVE)] + world.args()
    cmd[cmd.index("--out") + 1] = str(world.out)
    ok = subprocess.run(cmd, capture_output=True, text=True, check=False)
    # the reports are one hour old at real time? Their mtime is 2026-12-19; the real clock decides: only
    # assert the contract (approved -> 0, otherwise 1) and that approval.json agrees with the exit code.
    record = json.loads(world.out.read_text(encoding="utf-8"))
    assert ok.returncode == (0 if record["approved"] else 1)
    bad = subprocess.run([sys.executable, str(APPROVE), "--candidate-dir", str(world.cand), "--lineage",
                          str(world.root / "absent.json"), "--out", str(world.out)],
                         capture_output=True, text=True, check=False)
    assert bad.returncode == 2


def test_no_exception_mechanism_in_the_code():
    source = APPROVE.read_text(encoding="utf-8")
    assert "exceptions.json" not in source
    policy = yaml.safe_load(POLICY.read_text(encoding="utf-8"))
    assert policy["allow_exceptions_for_model_gates"] is False


def test_readme_documents_policy_and_pipeline_call():
    text = (POLICY_DIR / "README.md").read_text(encoding="utf-8")
    for needle in ("promotion.yaml", "approve.py", "--candidate-dir", "--lineage", "--reports-dir",
                   "request_approval", "exit 0", "exit 1", "exit 2", "SYNTHETIC"):
        assert needle in text, needle
