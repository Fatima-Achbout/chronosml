"""T-089: end-to-end latency and throughput measurement on the Kafka path (application/perf/measure_e2e.py).

Pure logic is tested on the host with a fake stack. One live test runs the real Compose stack
(tests/e2e/compose.e2e.yml + compose.real.yml, unique project) with a short run and checks the
report against a recomputation from the database rows. The data is SYNTHETIC; the numbers say
nothing about real-world performance.
"""
import importlib.util
import json
import re
import subprocess
from datetime import datetime, timezone

import numpy as np
import pytest

from tests._lib import tools
from tests._lib.paths import REPO_ROOT

SCRIPT = REPO_ROOT / "application" / "perf" / "measure_e2e.py"
PROJECT = "chronosml-t089"
NETWORK = "chronosml-t089"
COMPOSE_FILES = ["docker-compose.yml", "tests/e2e/compose.e2e.yml", "tests/e2e/compose.real.yml"]
UP_TIMEOUT = 1200
EVENTS = 200
RATE = 50


def _load():
    spec = importlib.util.spec_from_file_location("measure_e2e", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


me = _load()


# ---------------------------------------------------------------- pure logic

def test_schedules_follow_the_k6_shape_and_adr_0017_format():
    base = me.build_steps("baseline", 50, 60)
    assert base == [(0.0, 50)]
    assert me.expected_events(base, 60) == pytest.approx(3000)
    spike = me.build_steps("spike", 50, 390)
    offsets = [s[0] for s in spike]
    assert offsets == sorted(offsets) and len(set(offsets)) == len(offsets)
    assert spike[0] == (0.0, 50) and max(r for _, r in spike) == 500 and spike[-1][1] == 50
    assert spike[1][0] == pytest.approx(120)
    assert me.expected_events(spike, 390) > me.expected_events(base, 390) * 2
    text = me.schedule_csv(spike)
    assert text.splitlines()[0] == "offset_seconds,rate" and len(text.splitlines()) == len(spike) + 1
    bounds = me.phase_bounds("spike", 390)
    assert [b[0] for b in bounds] == ["baseline", "ramp_up", "peak", "ramp_down"]
    assert bounds[-1][2] == pytest.approx(390)
    with pytest.raises(ValueError):
        me.build_steps("nope", 50, 60)
    with pytest.raises(ValueError):
        me.build_steps("baseline", 0, 60)


def test_parsers():
    rpk = ("PARTITION  LEADER  EPOCH  REPLICAS  LOG-START-OFFSET  HIGH-WATERMARK\n"
           "0          0       1      [0]       0                 120\n"
           "1          0       1      [0]       0                 80\n")
    assert me.parse_high_watermark(rpk) == 200
    rpk2 = rpk.replace("HIGH-WATERMARK", "HIGH-WATERMARK  LAST-STABLE-OFFSET").replace("120", "120  120") \
        .replace("80", "80  80")
    assert me.parse_high_watermark(rpk2) == 200
    with pytest.raises(me.MeasureError):
        me.parse_high_watermark("nothing useful")
    prom = ('# TYPE chronosml_consumer_lag gauge\n'
            'chronosml_consumer_lag{topic="transactions",group="g"} 12\n'
            'chronosml_consumer_lag{topic="x",group="g"} 40\n')
    assert me.parse_max_series(prom, "chronosml_consumer_lag") == 40
    assert me.parse_max_series("# nothing\n", "chronosml_consumer_lag") is None
    assert me.parse_vm_scalar('{"status":"success","data":{"result":[{"metric":{},"value":[1,"7"]}]}}') == 7
    assert me.parse_vm_scalar('{"status":"success","data":{"result":[]}}') is None
    assert me.parse_vm_scalar("not json") is None


def test_summarize_rows_equals_numpy():
    rows = [[float(i % 17) + 0.25, 1000.0 + i * 0.02, 999.9 + i * 0.02] for i in range(300)]
    out = me.summarize_rows(rows, me.phase_bounds("baseline", 10))
    lat = [r[0] for r in rows]
    for q, key in ((50, "p50"), (95, "p95"), (99, "p99")):
        assert out["latency_ms"][key] == pytest.approx(float(np.percentile(lat, q)))
    assert out["decisions"] == 300 and out["negative_latency_count"] == 0
    assert out["throughput"]["max_decisions_per_s"] == 50
    assert out["throughput"]["mean_decisions_per_s"] == pytest.approx(300 / (299 * 0.02))
    assert out["phases"]["baseline"]["decisions"] == 300
    assert me.summarize_rows([], [])["latency_ms"] is None
    assert me.summarize_rows([[-1.0, 5.0, 5.001]], [("baseline", 0, 1)])["negative_latency_count"] == 1


def test_evidence_id_counter_and_evidence_dir_refused(tmp_path, capsys):
    now = datetime(2026, 12, 19, tzinfo=timezone.utc)
    assert me.next_evidence_id(tmp_path, now) == "E2E-20261219-01"
    (tmp_path / "E2E-20261219-03").mkdir()
    (tmp_path / "LOAD-20261219-09").mkdir()
    assert me.next_evidence_id(tmp_path, now) == "E2E-20261219-04"
    assert me.EVIDENCE_ID_RE.match("E2E-20261219-04")
    assert me.main(["--output-dir", str(REPO_ROOT / "docs" / "evidence" / "runs")]) == 2
    assert "docs/evidence" in capsys.readouterr().err
    assert me.main(["--id", "bad", "--output-dir", str(tmp_path)]) == 2


class FakeStack:
    """Stands in for a Compose stack: 200 events were published and all got a decision."""

    def __init__(self):
        self.commands = []
        self.driving = False
        self.n = EVENTS

    def compose(self, args, input=None, timeout=None, check=True):
        self.commands.append(list(args))
        if args[0] == "run":
            self.driving = True
        return ""

    def docker(self, args, check=True):
        self.commands.append(["docker"] + list(args))
        return ""

    def high_watermark(self, topic):
        if topic == me.DLQ_TOPIC:
            return 7
        return 1000 + (self.n if self.driving else 0)

    def http_get(self, service, url):
        if "victoriametrics" in url:
            return '{"status":"success","data":{"result":[{"value":[1,"3"]}]}}'
        return 'chronosml_consumer_lag{topic="transactions",group="g"} 9\n'

    def psql(self, sql, variables=None):
        if "win_end" in (variables or {}):
            return "".join("%s,%s,%s,%s\n" % ("id-%d" % i, 5 + i % 9, 1000 + i * 0.02, 999.99 + i * 0.02)
                           for i in range(self.n))
        if "count(*)" in sql:
            return "%d\n" % (self.n if self.driving or variables else 0)
        return "2026-12-19 06:00:00.000000+00\n" if not self.driving else "2026-12-19 06:00:10.000000+00\n"


def test_run_measurement_with_fake_stack(tmp_path):
    stack = FakeStack()
    cfg = {"profile": "spike", "rate": 50.0, "peak_factor": 10.0, "duration_s": 6.5, "events": EVENTS,
           "drain_timeout_s": 5.0}
    raw = me.run_measurement(stack, cfg, tmp_path / "run", sleep=lambda s: None)
    assert stack.commands[0] == ["stop", "producer"]
    run = next(c for c in stack.commands if c[0] == "run")
    assert "PRODUCER_RATE_SCHEDULE=/perf/schedule.csv" in run and run[-1] == "producer" and "--no-deps" in run
    assert (tmp_path / "run" / "schedule.csv").read_text(encoding="utf-8").startswith("offset_seconds,rate")
    assert ["docker", "rm", "-f", raw["producer_container"]] in stack.commands
    assert raw["events_published"] == EVENTS and raw["dlq_count"] == 0
    assert raw["lag"]["source"] == "victoriametrics" and raw["lag"]["value"] == 3 and raw["lag"]["scrape_max"] == 9
    result = me.build_result("E2E-20261219-01", cfg, raw, {
        "start_utc": "a", "end_utc": "b", "compose_project": "p", "compose_files": ["f"], "os": "o", "cpu_model": "c",
        "cpu_count": 1, "ram_bytes": 1, "docker_version": "d", "container_limits": {}, "git_sha": "g"})
    assert result["complete"] is True and result["decisions"] == EVENTS
    assert result["latency_ms"]["p99"] == pytest.approx(float(np.percentile([5 + i % 9 for i in range(EVENTS)], 99)))
    assert "clock" in result["clock_caveat"] and result["synthetic_data"] is True
    md = me.render_markdown(result)
    assert "SYNTHETIC" in md and "Clock caveat" in md and "p99" in md


def test_incomplete_run_is_reported_not_hidden(tmp_path):
    stack = FakeStack()
    real_psql = stack.psql

    def short(sql, variables=None):
        if variables and "win_end" in variables:
            return "".join(real_psql(sql, variables).splitlines(True)[:150])
        return "150\n" if variables and "count(*)" in sql else real_psql(sql, variables)

    stack.psql = short
    cfg = {"profile": "baseline", "rate": 50.0, "peak_factor": 10.0, "duration_s": 4.0, "events": EVENTS,
           "drain_timeout_s": 0.2}
    raw = me.run_measurement(stack, cfg, tmp_path / "run", sleep=lambda s: None)
    result = me.build_result("E2E-20261219-01", cfg, raw, {})
    assert raw["expected_decisions"] == EVENTS
    assert result["decisions"] == 150 and result["complete"] is False


def test_script_has_no_hard_coded_results():
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"""["']?p(50|95|99)["']?\s*[:=]\s*[0-9]""", text)
    assert "decisions.created_at - decisions.event_timestamp" in text and ":'win_start'" in text
    assert "docs/evidence" in text and "write_text" in text


def test_runbook_documents_the_end_to_end_measurement():
    text = (REPO_ROOT / "docs" / "runbooks" / "load-tests.md").read_text(encoding="utf-8")
    for needle in ("application/perf/measure_e2e.py", "E2E-", "PRODUCER_RATE_SCHEDULE", "created_at",
                   "event_timestamp", "clock", "consumer lag", "DLQ", "SYNTHETIC", "TODO(measure)"):
        assert needle in text, needle
    assert "measure_e2e.py" in (REPO_ROOT / "application" / "perf" / "README.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- live

def _compose(args, timeout=180, input=None):
    cmd = ["docker", "compose", "-p", PROJECT]
    for f in COMPOSE_FILES:
        cmd += ["-f", f]
    cmd += ["--env-file", ".env.example"] + list(args)
    return subprocess.run(cmd, cwd=str(REPO_ROOT), capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, input=input)


@pytest.mark.live
def test_live_short_run_matches_database_recomputation(tmp_path, monkeypatch):
    tools.require_docker()
    monkeypatch.setenv("CHRONOS_E2E_NETWORK", NETWORK)
    try:
        up = _compose(["up", "-d", "--build", "--wait"], timeout=UP_TIMEOUT)
        assert up.returncode == 0, up.stdout[-2000:] + up.stderr[-3000:]
        argv = ["--project", PROJECT, "--env-file", ".env.example", "--profile", "baseline", "--rate", str(RATE),
                "--events", str(EVENTS), "--duration", "10s", "--output-dir", str(tmp_path / "perf"),
                "--drain-timeout", "120"]
        for f in COMPOSE_FILES:
            argv += ["--compose-file", f]
        code = me.main(argv)
        runs = list((tmp_path / "perf").iterdir())
        assert len(runs) == 1 and re.fullmatch(r"E2E-[0-9]{8}-01", runs[0].name), runs
        result = json.loads((runs[0] / "result.json").read_text(encoding="utf-8"))
        assert (runs[0] / "result.md").is_file()
        assert code == 0 and result["complete"] is True, result
        assert result["events_published"] >= EVENTS and result["events_published"] <= EVENTS + 150
        assert result["dlq_count"] == 0
        assert result["decisions"] == result["events_published"], result
        lat = result["latency_ms"]
        assert lat["min"] >= 0 and result["negative_latency_count"] == 0
        assert lat["p50"] <= lat["p95"] <= lat["p99"] <= lat["max"]
        assert result["max_consumer_lag"]["value"] is not None
        assert result["throughput"]["mean_decisions_per_s"] > 0
        env = result["environment"]
        for field in ("os", "cpu_model", "cpu_count", "docker_version", "git_sha", "start_utc", "end_utc"):
            assert env.get(field), field

        # recomputation from the database rows, done here and not by the script
        win = result["window"]
        sql = ("select extract(epoch from (created_at - event_timestamp)) * 1000.0 from decisions "
               "where created_at >= '%s'::timestamptz and created_at <= '%s'::timestamptz" % (win["start"], win["end"]))
        res = _compose(["exec", "-T", "postgres", "sh", "-c",
                        'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -A -t'], input=sql + ";\n")
        assert res.returncode == 0, res.stderr[-1000:]
        values = [float(x) for x in res.stdout.split()]
        assert len(values) == result["decisions"]
        assert min(values) >= 0
        for q, key in ((50, "p50"), (95, "p95"), (99, "p99")):
            assert lat[key] == pytest.approx(float(np.percentile(values, q)), rel=1e-6, abs=1e-6), key
        assert lat["max"] == pytest.approx(max(values), rel=1e-6, abs=1e-6)
    finally:
        _compose(["down", "-v", "--remove-orphans"], timeout=300)
