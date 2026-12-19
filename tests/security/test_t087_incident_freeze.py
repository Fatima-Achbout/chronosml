"""T-087: promotion freeze during an incident (ADR-0019, project.txt section 17 Sprint 5 task 4).

Host tests (stdlib, pytest, PyYAML): security/policy/approve.py asks a fake VictoriaMetrics (http.server on an
ephemeral port) for the firing incident alerts of promotion.yaml. Gate reports and the candidate come from the
T-077 test world (generated in tmp_path). The live test imports ALERTS series into the pinned VictoriaMetrics
image and checks the same decisions. SYNTHETIC data, no real scan, signature or alert is involved.
"""
import http.server
import json
import os
import re
import socket
import threading
import time
import urllib.parse
import urllib.request
import uuid
from datetime import timedelta

import pytest
import yaml

from tests._lib import images
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker

t077 = load_module(REPO_ROOT / "tests" / "security" / "test_t077_promotion_policy.py", "t087_t077_world")
approve = t077.approve
NOW = t077.NOW
RULES = REPO_ROOT / "observability" / "alerts" / "chronosml-rules.yml"
INCIDENT = ["InferenceHighErrorRate", "InferenceLatencyP99AboveObjective", "ConsumerLagHigh"]
# the T-077 world candidate has candidate_version "7" and sha256 MODEL_SHA: these arguments name it as the
# recorded previous champion (a real rollback target); other values name a different model
PREV_VERSION = ["--rollback", "--previous-champion-version", "7"]
PREV_SHA = ["--rollback", "--previous-champion-sha256", t077.MODEL_SHA]
PREV_BOTH = PREV_VERSION + ["--previous-champion-sha256", t077.MODEL_SHA]


class FakeVM:
    """Fake VictoriaMetrics: answers /api/v1/query like the real one for the ALERTS selector it is given."""

    def __init__(self, firing=(), broken=False):
        self.firing = list(firing)
        self.broken = broken
        self.queries = []
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query).get("query", [""])[0]
                owner.queries.append((parsed.path, query))
                if owner.broken:
                    body, status = b"not json", 200
                else:
                    match = re.search(r'alertname=~"([^"]*)"', query)
                    wanted = set(match.group(1).split("|")) if match and 'alertstate="firing"' in query else set()
                    result = [{"metric": {"__name__": "ALERTS", "alertname": name, "alertstate": "firing"},
                               "value": [1, "1"]} for name in owner.firing if name in wanted]
                    body = json.dumps({"status": "success", "data": {"resultType": "vector", "result": result}}).encode()
                    status = 200
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = "http://127.0.0.1:%d" % self.server.server_address[1]

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def vm():
    fake = FakeVM()
    yield fake
    fake.close()


@pytest.fixture
def world(tmp_path, monkeypatch, vm):
    monkeypatch.setenv("VM_URL", vm.url)
    monkeypatch.delenv("CHRONOSML_PROMOTION_FREEZE", raising=False)
    w = t077.World(tmp_path)
    stamp = (NOW - timedelta(hours=1)).timestamp()
    for path in w.reports.rglob("*"):
        if path.is_file():
            os.utime(path, (stamp, stamp))
    return w


def reasons(record):
    return " | ".join(record["reasons"])


def closed_port_url():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return "http://127.0.0.1:%d" % sock.getsockname()[1]


# ================================================================== policy and wiring
def test_incident_alerts_are_alert_names_of_the_rules_file():
    policy, _ = approve.load_policy(approve.DEFAULT_POLICY)
    rules = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    names = {rule["alert"] for group in rules["groups"] for rule in group["rules"] if "alert" in rule}
    assert policy["incident_alerts"] == INCIDENT
    assert set(policy["incident_alerts"]) <= names


def test_pipeline_approve_command_passes_vm_url_and_rollback_flag():
    from mlops.pipeline import pipeline as pl

    argv = pl.load_config()["commands"]["approve"]
    for item in ("--vm-url={vm_url}", "--rollback={rollback}", "--previous-champion-version={previous_champion_version}",
                 "--previous-champion-sha256={previous_champion_sha256}"):
        assert item in argv


def _pipeline_run(tmp_path, config_update=None, registry=None, runner=None):
    from mlops.pipeline import pipeline as pl
    from mlops.pipeline import registry as reg
    from mlops.pipeline import steps as st

    config = pl.load_config()
    config["paths"]["work_dir"] = str(tmp_path / "work")
    config.update(config_update or {})
    return pl.PipelineRun(REPO_ROOT, config, registry or reg.InMemoryRegistry(),
                          runner=runner or (lambda argv, cwd=None: st.CommandResult(0)), run_id="r")


def test_pipeline_values_take_vm_url_from_the_environment_and_never_roll_back(tmp_path, monkeypatch):
    monkeypatch.setenv("VM_URL", "http://vm.example:8428")
    values = _pipeline_run(tmp_path).ctx.values
    assert values["vm_url"] == "http://vm.example:8428" and values["rollback"] == "false"
    # a free-form config key must not turn a freshly trained candidate into a rollback
    forced = _pipeline_run(tmp_path, {"rollback": True, "previous_champion_version": "1"}).ctx.values
    assert forced["rollback"] == "false"
    assert forced["previous_champion_version"] == "" and forced["previous_champion_sha256"] == ""
    monkeypatch.delenv("VM_URL")
    assert _pipeline_run(tmp_path).ctx.values["vm_url"] == ""


def test_pipeline_training_run_with_rollback_config_is_frozen_during_an_incident(tmp_path, monkeypatch):
    """A normal training run with config rollback: true is denied by the real policy logic during an incident
    and leaves the champion alias unchanged."""
    import copy

    from mlops.pipeline import pipeline as pl
    from mlops.pipeline import registry as reg
    from tests.ml import test_t074_pipeline_steps as t074

    monkeypatch.setenv("VM_URL", "http://vm.invalid:8428")
    policy, _ = approve.load_policy(approve.DEFAULT_POLICY)
    firing = json.dumps({"status": "success", "data": {"resultType": "vector", "result": [
        {"metric": {"alertname": "InferenceHighErrorRate", "alertstate": "firing"}, "value": [1, "1"]}]}})

    class PolicyRunner(t074.FakeRunner):
        """The approve command applies the real check_incident to the argv the pipeline built."""

        def __call__(self, argv, cwd=None):
            if self.classify(argv) != "approve":
                return super().__call__(argv, cwd)
            self.calls.append(list(argv))
            self.kinds.append("approve")
            flag = lambda name: next((a.split("=", 1)[1] for a in argv if a.startswith(name + "=")), "")  # noqa: E731
            decision = approve.Decision()
            approve.check_incident(
                decision, policy, flag("--vm-url"), {}, flag("--rollback") == "true", lambda url: firing,
                {"version": flag("--previous-champion-version"), "sha256": flag("--previous-champion-sha256")},
                argv[argv.index("--candidate-version") + 1], "a" * 64)
            return t074.st.CommandResult(0 if not decision.reasons else 1, "", "\n".join(decision.reasons))

    config = copy.deepcopy(pl.load_config())
    config["paths"]["work_dir"] = str(tmp_path / "work")
    for key, name in (("validate_data", "cleanlab"), ("scan_model", "modelscan"),
                      ("sign", "cosign-sign"), ("verify", "verify")):
        config["reports"][key] = str(tmp_path / "reports" / name / "report.txt")
    config["reports"]["approve"] = "{approval_record}"
    config["rollback"] = True
    champion_dir = tmp_path / "champion-src"
    champion_dir.mkdir()
    (champion_dir / "model.json").write_text("{}", encoding="utf-8")
    registry = reg.InMemoryRegistry()
    registry.add_version(champion_dir, {reg.TAG_STAGE: "candidate"}, champion=True)

    runner = PolicyRunner(config)
    record = pl.run_pipeline(REPO_ROOT, config, registry, runner=runner, run_id="run-1", git_sha="abc123")
    assert "approve" in runner.kinds
    assert record.status != "promoted"
    assert registry.alias[reg.ALIAS] == "1" and registry.alias_moves == []
    steps = {s["name"]: s for s in json.loads(
        (tmp_path / "work" / "run-1" / "lineage.json").read_text(encoding="utf-8"))["steps"]}
    assert steps["request_approval"]["status"] == "failed" and steps["promote"]["status"] == "skipped"


# ================================================================== host: decisions
def test_no_firing_alert_gives_the_normal_decision(world, vm):
    code, record = world.run()
    assert code == 0 and record["approved"] is True, record
    check = next(c for c in record["checks"] if c["name"] == "incident freeze")
    assert check["passed"] and "no incident alert firing" in check["detail"]
    path, query = vm.queries[-1]
    assert path == "/api/v1/query" and 'alertstate="firing"' in query
    assert all(name in query for name in INCIDENT)


@pytest.mark.parametrize("name", INCIDENT)
def test_firing_incident_alert_denies_with_reason_incident(world, vm, name):
    vm.firing = [name]
    code, record = world.run()
    assert code == 1 and record["approved"] is False
    assert reasons(record).startswith("incident: alert(s) firing: " + name), record["reasons"]


def test_a_firing_alert_outside_the_incident_list_does_not_freeze(world, vm):
    vm.firing = ["ForecastStale", "DeadLetterEventsIncreasing"]
    code, record = world.run()
    assert code == 0, record


def test_victoriametrics_down_denies_fail_closed(world, monkeypatch):
    monkeypatch.setenv("VM_URL", closed_port_url())
    code, record = world.run()
    assert code == 1 and "incident check unavailable" in reasons(record)


def test_unexpected_victoriametrics_answer_denies(world, vm):
    vm.broken = True
    code, record = world.run()
    assert code == 1 and "incident check unavailable" in reasons(record)


@pytest.mark.parametrize("value", [None, "", "ftp://vm:8428", "not a url"])
def test_missing_or_invalid_vm_url_is_denied(world, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("VM_URL")
    else:
        monkeypatch.setenv("VM_URL", value)
    code, record = world.run()
    assert code == 1 and "incident check unavailable" in reasons(record)


def test_vm_url_argument_overrides_the_environment(world, vm, monkeypatch):
    monkeypatch.delenv("VM_URL")
    code, record = world.run(extra=["--vm-url", vm.url])
    assert code == 0, record


@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes"])
def test_manual_freeze_denies_without_asking_victoriametrics(world, vm, monkeypatch, value):
    monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", value)
    code, record = world.run()
    assert code == 1 and "incident: manual promotion freeze" in reasons(record)
    assert vm.queries == []


@pytest.mark.parametrize("value", ["false", "0", ""])
def test_manual_freeze_off_values_do_not_freeze(world, monkeypatch, value):
    monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", value)
    code, record = world.run()
    assert code == 0, record


def test_unsigned_candidate_is_denied_regardless_of_the_incident_state(world, vm, monkeypatch):
    (world.cand / "model.json.sig").unlink()
    code, record = world.run()  # no incident
    assert code == 1 and "signature missing" in reasons(record) and "incident" not in reasons(record)
    vm.firing = ["ConsumerLagHigh"]  # incident
    code, record = world.run()
    assert code == 1 and "signature missing" in reasons(record) and "incident: alert(s) firing" in reasons(record)
    code, record = world.run(extra=PREV_VERSION)  # matching rollback: not frozen, but still unsigned
    assert code == 1 and "signature missing" in reasons(record) and "incident: alert" not in reasons(record)
    monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", "true")
    code, record = world.run(extra=PREV_BOTH)
    assert code == 1 and "signature missing" in reasons(record)


def test_matching_previous_champion_is_allowed_during_an_incident(world, vm, monkeypatch):
    vm.firing = ["InferenceHighErrorRate"]
    assert world.run()[0] == 1  # a new candidate is frozen
    for extra in (PREV_VERSION, PREV_SHA, PREV_BOTH):
        code, record = world.run(extra=extra)
        assert code == 0 and record["approved"] is True, record
        check = next(c for c in record["checks"] if c["name"] == "incident freeze")
        assert check["passed"] and "recorded previous champion" in check["detail"]
        assert "InferenceHighErrorRate" in check["detail"] and t077.MODEL_SHA in check["detail"]
    monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", "true")  # manual freeze
    code, record = world.run(extra=PREV_BOTH)
    assert code == 0, record
    assert "manual freeze" in next(c for c in record["checks"] if c["name"] == "incident freeze")["detail"]


def test_matching_rollback_proceeds_when_the_incident_state_is_unreadable(world, monkeypatch):
    monkeypatch.setenv("VM_URL", closed_port_url())
    assert world.run()[0] == 1  # a new candidate is denied
    code, record = world.run(extra=PREV_BOTH)
    assert code == 0, record
    monkeypatch.delenv("VM_URL")
    assert world.run(extra=PREV_BOTH)[0] == 0


MISMATCHES = {
    "other version": ["--rollback", "--previous-champion-version", "6"],
    "other sha256": ["--rollback", "--previous-champion-sha256", "0" * 64],
    "right version, other sha256": ["--rollback", "--previous-champion-version", "7",
                                    "--previous-champion-sha256", "0" * 64],
    "other version, right sha256": ["--rollback", "--previous-champion-version", "6",
                                    "--previous-champion-sha256", t077.MODEL_SHA],
    "no identity": ["--rollback"],
    "empty identity": ["--rollback=true", "--previous-champion-version=", "--previous-champion-sha256="],
}


@pytest.mark.parametrize("extra", list(MISMATCHES.values()), ids=list(MISMATCHES))
def test_rollback_to_another_model_is_frozen_during_an_alert(world, vm, extra):
    vm.firing = ["ConsumerLagHigh"]
    code, record = world.run(extra=extra)
    assert code == 1 and record["approved"] is False
    assert reasons(record).startswith("incident"), record["reasons"]
    assert "rollback target is not the recorded previous champion" in reasons(record)
    assert "ConsumerLagHigh" in reasons(record)


@pytest.mark.parametrize("extra", list(MISMATCHES.values()), ids=list(MISMATCHES))
def test_rollback_to_another_model_is_frozen_during_a_manual_freeze(world, monkeypatch, extra):
    monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", "true")
    code, record = world.run(extra=extra)
    assert code == 1 and reasons(record).startswith("incident")
    assert "rollback target is not the recorded previous champion" in reasons(record)


@pytest.mark.parametrize("extra", list(MISMATCHES.values()), ids=list(MISMATCHES))
@pytest.mark.parametrize("vm_state", ["down", "missing"])
def test_rollback_to_another_model_is_denied_when_victoriametrics_is_unreadable(world, monkeypatch, extra, vm_state):
    if vm_state == "down":
        monkeypatch.setenv("VM_URL", closed_port_url())
    else:
        monkeypatch.delenv("VM_URL")
    code, record = world.run(extra=extra)
    assert code == 1 and "incident check unavailable" in reasons(record)


def test_malformed_previous_champion_sha256_is_invalid_input(world):
    assert world.run(extra=["--rollback", "--previous-champion-sha256", "xyz"])[0] == 2


def test_matching_rollback_still_needs_a_passing_verification(world, vm):
    vm.firing = ["ConsumerLagHigh"]
    t077.write(world.reports / "verify" / "report.txt", "BLOCKED: signature of m is invalid\nverify: FAILED\n")
    world.record_steps()
    code, record = world.run(extra=PREV_BOTH)
    assert code == 1 and "gate verify: failed" in reasons(record)


def test_matching_rollback_without_a_signature_is_denied(world, vm):
    vm.firing = ["ConsumerLagHigh"]
    (world.cand / "model.json.sig").unlink()
    code, record = world.run(extra=PREV_BOTH)
    assert code == 1 and "signature missing" in reasons(record)


def test_rollback_flag_false_is_a_normal_promotion(world, vm):
    vm.firing = ["ConsumerLagHigh"]
    code, record = world.run(extra=["--rollback=false", "--previous-champion-version", "7"])
    assert code == 1 and reasons(record).startswith("incident: alert(s) firing")


def test_a_mismatched_rollback_without_incident_is_a_normal_promotion(world):
    assert world.run(extra=MISMATCHES["other version"])[0] == 0


# ================================================================== live: pinned VictoriaMetrics image
def _post(url, data):
    request = urllib.request.Request(url, data=data.encode("utf-8"), method="POST")
    with urllib.request.urlopen(request, timeout=10) as response:
        return response.status


def _import_alert(base, name):
    line = 'ALERTS{alertname="%s",alertstate="firing",service="inference-api"} 1\n' % name
    assert _post(base + "/api/v1/import/prometheus", line) in (200, 204)
    urllib.request.urlopen(base + "/internal/force_flush", timeout=10).read()
    # the imported series becomes searchable after a short delay: wait until VictoriaMetrics returns it
    selector = urllib.parse.urlencode({"query": 'ALERTS{alertname="%s",alertstate="firing"}' % name})
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        urllib.request.urlopen(base + "/internal/resetRollupResultCache", timeout=10).read()
        with urllib.request.urlopen(base + "/api/v1/query?" + selector, timeout=10) as response:
            if json.loads(response.read())["data"]["result"]:
                return
        time.sleep(1)
    pytest.fail("the imported ALERTS series %s is not visible after 60 s" % name)


@pytest.mark.live
def test_live_decisions_against_the_pinned_victoriametrics(tmp_path, monkeypatch):
    require_docker()
    port = images.free_port()
    name = "chronosml-test-vm-" + uuid.uuid4().hex[:10]
    with images.container(PINNED_IMAGES["victoriametrics"], name=name, ports={8428: port}):
        base = "http://127.0.0.1:%d" % port
        images.wait_http(base + "/health", timeout=120)
        monkeypatch.setenv("VM_URL", base)
        monkeypatch.delenv("CHRONOSML_PROMOTION_FREEZE", raising=False)
        world = t077.World(tmp_path)
        stamp = (NOW - timedelta(hours=1)).timestamp()
        for path in world.reports.rglob("*"):
            if path.is_file():
                os.utime(path, (stamp, stamp))
        policy, _ = approve.load_policy(approve.DEFAULT_POLICY)

        assert approve.query_firing_alerts(base, policy["incident_alerts"]) == []
        code, record = world.run()  # no ALERTS series: the normal decision
        assert code == 0, record

        _import_alert(base, "ForecastStale")  # not an incident alert: no freeze
        assert approve.query_firing_alerts(base, policy["incident_alerts"]) == []
        assert world.run()[0] == 0

        _import_alert(base, "ConsumerLagHigh")
        assert approve.query_firing_alerts(base, policy["incident_alerts"]) == ["ConsumerLagHigh"]
        code, record = world.run()
        assert code == 1 and "incident: alert(s) firing: ConsumerLagHigh" in reasons(record)
        (world.cand / "model.json.sig").rename(world.cand / "model.json.sig.off")
        code, record = world.run()  # unsigned candidate: denied whatever the incident state
        assert code == 1 and "signature missing" in reasons(record)
        (world.cand / "model.json.sig.off").rename(world.cand / "model.json.sig")
        code, record = world.run(extra=["--rollback", "--previous-champion-version", "6"])  # not the previous champion
        assert code == 1 and "rollback target is not the recorded previous champion" in reasons(record)
        code, record = world.run(extra=["--rollback", "--previous-champion-sha256", "0" * 64])
        assert code == 1 and reasons(record).startswith("incident")
        code, record = world.run(extra=PREV_BOTH)  # rollback to the previous champion, verification passes
        assert code == 0, record
        monkeypatch.setenv("CHRONOSML_PROMOTION_FREEZE", "true")
        code, record = world.run()
        assert code == 1 and "manual promotion freeze" in reasons(record)
    # the container is removed by images.container; VictoriaMetrics is now unreachable on that port
    monkeypatch.delenv("CHRONOSML_PROMOTION_FREEZE")
    code, record = world.run()
    assert code == 1 and "incident check unavailable" in reasons(record)
