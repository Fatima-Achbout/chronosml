#!/usr/bin/env python3
"""End-to-end latency and throughput measurement of the Kafka path (T-089).

Path under test: producer -> Redpanda -> inference API consumer -> PostgreSQL `decisions`.
Standard library only on the host. Kafka, the database and the metrics are reached through the
`docker compose` CLI (rpk and psql run inside the stack), so no Kafka client is needed here.

What it does, in order:
  1. stops the stack producer and waits until the consumer is idle,
  2. records the Redpanda offsets of the transactions topic and of the DLQ topic and the database
     time (start of the run window),
  3. starts a one-off producer container (`docker compose run`) with PRODUCER_RATE_EPS and, for the
     spike profile, a PRODUCER_RATE_SCHEDULE file (ADR-0017), until the expected number of events is
     published, then stops it and samples the consumer lag while it runs,
  4. waits until every published event has a decision (or the drain timeout),
  5. computes from the database, with a parameterised query over the run window, the per-decision
     latency `decisions.created_at - decisions.event_timestamp`, the decision throughput per
     second, and reads the maximum consumer lag and the DLQ count,
  6. writes <output-dir>/E2E-YYYYMMDD-NN/result.json and result.md.

Every number is computed from the run. Nothing here is a result. The data is SYNTHETIC; the numbers
describe one run on one machine and are not real-world performance.

CLOCK CAVEAT: event_timestamp is stamped by the producer container and created_at by PostgreSQL
(now(), the start time of the INSERT transaction). Under Docker Compose both containers share the
clock of one host kernel, so the difference carries no clock skew. event_timestamp has millisecond
precision (truncated). On several hosts (multi-node Kind, remote) the difference would include the
clock offset between nodes: do not use this measurement there without synchronised clocks.
"""
import argparse
import csv
import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Tuple

SCRIPT = Path(__file__).resolve()
REPO_ROOT = SCRIPT.parents[2]
sys.path.insert(0, str(SCRIPT.parent))
import measure_inference as mi  # noqa: E402  (shared statistics and environment capture)

DEFAULT_OUTPUT = REPO_ROOT / "reports" / "perf"
DEFAULT_RATE = 50.0
DEFAULT_PEAK_FACTOR = 10.0
DEFAULT_DURATION_S = {"baseline": 60.0, "spike": 390.0}
EVIDENCE_ID_RE = re.compile(r"^E2E-[0-9]{8}-[0-9]{2}$")
TOPIC = "transactions"
DLQ_TOPIC = "transactions.dlq"
BROKERS = "redpanda:9092"
LAG_METRIC = "chronosml_consumer_lag"
VM_URL = "http://victoriametrics:8428"
SPIKE_RAMP_STEPS = 5
# (name, weight) of the phases of the spike profile, same shape as measure_inference.py / k6 spike.js
SPIKE_PHASES = (("baseline", 2.0), ("ramp_up", 0.5), ("peak", 3.0), ("ramp_down", 1.0))
SPIKE_TOTAL_WEIGHT = 6.5
CLOCK_CAVEAT = (
    "event_timestamp is stamped by the producer container, created_at by PostgreSQL now() (start of the INSERT "
    "transaction). Under Docker Compose both use the clock of one host kernel, so the difference carries no clock "
    "skew. event_timestamp has millisecond precision (truncated). On several hosts the difference would include "
    "the clock offset between nodes."
)


class MeasureError(Exception):
    """The stack could not be driven or read. The message is shown to the operator."""


# ------------------------------------------------------------------ profile and schedule

def build_steps(profile: str, rate: float, duration: float,
                peak_factor: float = DEFAULT_PEAK_FACTOR) -> List[Tuple[float, float]]:
    """Step function (offset_seconds, rate) for PRODUCER_RATE_SCHEDULE (ADR-0017)."""
    if rate <= 0 or duration <= 0:
        raise ValueError("rate and duration must be positive")
    if profile == "baseline":
        return [(0.0, rate)]
    if profile != "spike":
        raise ValueError("unknown profile: %s" % profile)
    if peak_factor < 1:
        raise ValueError("peak factor must be at least 1")
    peak = rate * peak_factor
    unit = duration / SPIKE_TOTAL_WEIGHT
    steps: List[Tuple[float, float]] = [(0.0, rate)]
    t = SPIKE_PHASES[0][1] * unit
    ramp = SPIKE_PHASES[1][1] * unit / SPIKE_RAMP_STEPS
    for i in range(1, SPIKE_RAMP_STEPS + 1):  # ramp up in steps, the last one reaches the peak
        steps.append((t, rate + (peak - rate) * i / SPIKE_RAMP_STEPS))
        t += ramp
    t = (SPIKE_PHASES[0][1] + SPIKE_PHASES[1][1] + SPIKE_PHASES[2][1]) * unit
    ramp = SPIKE_PHASES[3][1] * unit / SPIKE_RAMP_STEPS
    for i in range(1, SPIKE_RAMP_STEPS + 1):  # ramp down, the last step is the base rate
        steps.append((t, peak - (peak - rate) * i / SPIKE_RAMP_STEPS))
        t += ramp
    return steps


def expected_events(steps: Sequence[Tuple[float, float]], duration: float) -> float:
    """Integral of the step function over [0, duration]."""
    total = 0.0
    for i, (offset, rate) in enumerate(steps):
        end = steps[i + 1][0] if i + 1 < len(steps) else duration
        total += rate * max(0.0, min(end, duration) - offset)
    return total


def phase_bounds(profile: str, duration: float) -> List[Tuple[str, float, float]]:
    if profile == "baseline":
        return [("baseline", 0.0, duration)]
    unit = duration / SPIKE_TOTAL_WEIGHT
    out, start = [], 0.0
    for name, weight in SPIKE_PHASES:
        out.append((name, start, start + weight * unit))
        start += weight * unit
    return out


def schedule_csv(steps: Sequence[Tuple[float, float]]) -> str:
    return "offset_seconds,rate\n" + "".join("%.3f,%.3f\n" % s for s in steps)


# ------------------------------------------------------------------ parsing

def parse_high_watermark(text: str) -> int:
    """Sum of HIGH-WATERMARK over the partitions of `rpk topic describe -p` output."""
    header: Optional[List[str]] = None
    total, rows = 0, 0
    for line in text.splitlines():
        cells = line.split()
        if not cells:
            continue
        if "HIGH-WATERMARK" in cells:
            header = cells
            continue
        if header is None or not cells[0].isdigit():
            continue
        from_end = len(header) - header.index("HIGH-WATERMARK")
        if len(cells) < from_end:
            continue
        total += int(cells[-from_end])
        rows += 1
    if header is None or rows == 0:
        raise MeasureError("cannot read HIGH-WATERMARK from rpk output: %r" % text[-300:])
    return total


def parse_max_series(text: str, metric: str) -> Optional[float]:
    """Largest sample of `metric` in a Prometheus text exposition, or None when absent."""
    values = []
    for line in text.splitlines():
        if line.startswith(metric) and not line.startswith("#"):
            m = re.match(r"^%s(?:\{.*\})?\s+([^\s]+)" % re.escape(metric), line)
            if m:
                try:
                    values.append(float(m.group(1)))
                except ValueError:
                    pass
    return max(values) if values else None


def parse_vm_scalar(text: str) -> Optional[float]:
    """First value of a VictoriaMetrics instant-query answer, or None when there is no series."""
    try:
        data = json.loads(text)
        if data.get("status") != "success":
            return None
        result = data["data"]["result"]
        return float(result[0]["value"][1]) if result else None
    except (ValueError, KeyError, IndexError, TypeError):
        return None


# ------------------------------------------------------------------ statistics

def summarize_rows(rows: Sequence[Sequence[float]], phases: Sequence[Tuple[str, float, float]]) -> dict:
    """rows: (latency_ms, created_epoch_s, event_epoch_s) of every decision in the window."""
    n = len(rows)
    out: dict = {"decisions": n, "latency_ms": None, "negative_latency_count": 0, "throughput": None,
                 "phases": {}}
    if not n:
        return out
    lat = [r[0] for r in rows]
    out["negative_latency_count"] = sum(1 for v in lat if v < 0)
    out["latency_ms"] = {
        "p50": mi.percentile(lat, 50), "p95": mi.percentile(lat, 95), "p99": mi.percentile(lat, 99),
        "max": max(lat), "min": min(lat), "mean": sum(lat) / n,
    }
    created = [r[1] for r in rows]
    first, last = min(created), max(created)
    per_second: Dict[int, int] = {}
    for c in created:
        sec = int(c - first)
        per_second[sec] = per_second.get(sec, 0) + 1
    span = last - first
    out["throughput"] = {
        "first_decision_epoch_s": first,
        "last_decision_epoch_s": last,
        "decision_span_s": span,
        "mean_decisions_per_s": (n / span) if span > 0 else None,
        "max_decisions_per_s": max(per_second.values()),
        "per_second": [[s, per_second.get(s, 0)] for s in range(0, int(span) + 1)],
    }
    t0 = min(r[2] for r in rows)
    last_name = phases[-1][0] if phases else None
    for name, lo, hi in phases:
        # events stamped after the nominal end (producer start-up lag, overshoot) belong to the last phase
        sel = [r for r in rows if lo <= r[2] - t0 < hi or (name == last_name and r[2] - t0 >= hi)]
        if not sel:
            out["phases"][name] = {"decisions": 0, "latency_ms": None}
            continue
        values = [r[0] for r in sel]
        out["phases"][name] = {
            "start_offset_s": lo, "end_offset_s": hi, "decisions": len(sel),
            "latency_ms": {"p50": mi.percentile(values, 50), "p95": mi.percentile(values, 95),
                           "p99": mi.percentile(values, 99), "max": max(values)},
        }
    return out


# ------------------------------------------------------------------ stack access (injectable)

class Stack:
    """Runs commands against one Compose project. Tests replace it with a fake."""

    def __init__(self, project: str, files: Sequence[str], env_file: Optional[str], cwd: Path = REPO_ROOT,
                 timeout: float = 180.0):
        self.base = ["docker", "compose", "-p", project]
        for f in files:
            self.base += ["-f", f]
        if env_file:
            self.base += ["--env-file", env_file]
        self.cwd, self.timeout = cwd, timeout

    def _run(self, cmd: List[str], input: Optional[str] = None, timeout: Optional[float] = None,
             check: bool = True) -> str:
        try:
            res = subprocess.run(cmd, cwd=str(self.cwd), capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=timeout or self.timeout, input=input)
        except (OSError, subprocess.SubprocessError) as exc:
            raise MeasureError("%s failed: %s" % (" ".join(cmd[:4]), type(exc).__name__))
        if check and res.returncode != 0:
            raise MeasureError("%s failed (exit %d): %s" % (" ".join(cmd[-4:]), res.returncode,
                                                            (res.stderr or res.stdout)[-600:]))
        return res.stdout

    def compose(self, args: Sequence[str], input: Optional[str] = None, timeout: Optional[float] = None,
                check: bool = True) -> str:
        return self._run(self.base + list(args), input, timeout, check)

    def docker(self, args: Sequence[str], check: bool = True) -> str:
        return self._run(["docker"] + list(args), check=check)

    def psql(self, sql: str, variables: Optional[Dict[str, str]] = None) -> str:
        """Run `sql` through psql inside the postgres container. Values reach the query only as psql
        variables (:'name'), which psql quotes as literals: nothing is concatenated into the SQL."""
        args = ["exec", "-T", "postgres", "sh", "-c",
                'psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -A -t -F , '
                + " ".join("-v %s=%s" % (k, _shell_quote(v)) for k, v in (variables or {}).items()) + " -f -"]
        return self.compose(args, input=sql)

    def http_get(self, service: str, url: str) -> str:
        code = "import urllib.request;print(urllib.request.urlopen(%r,timeout=10).read().decode())" % url
        return self.compose(["exec", "-T", service, "python", "-c", code])

    def high_watermark(self, topic: str) -> int:
        out = self.compose(["exec", "-T", "redpanda", "rpk", "topic", "describe", topic, "-p",
                            "-X", "brokers=" + BROKERS])
        return parse_high_watermark(out)


def _shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"


# ------------------------------------------------------------------ measurement

WINDOW_QUERY = (
    "SELECT transaction_id, "
    "extract(epoch FROM (created_at - event_timestamp)) * 1000.0, "
    "extract(epoch FROM created_at), extract(epoch FROM event_timestamp) "
    "FROM decisions WHERE created_at >= :'win_start'::timestamptz AND created_at <= :'win_end'::timestamptz "
    "ORDER BY created_at, transaction_id;\n"
)
COUNT_QUERY = "SELECT count(*) FROM decisions WHERE created_at >= :'win_start'::timestamptz;\n"


def db_now(stack: Stack) -> str:
    out = stack.psql("SELECT now();\n").strip()
    if not out:
        raise MeasureError("PostgreSQL returned no time")
    return out


def decisions_since(stack: Stack, start: str) -> int:
    return int(stack.psql(COUNT_QUERY, {"win_start": start}).strip() or 0)


def fetch_rows(stack: Stack, start: str, end: str) -> Tuple[List[str], List[List[float]]]:
    out = stack.psql(WINDOW_QUERY, {"win_start": start, "win_end": end})
    ids, rows = [], []
    for line in out.splitlines():
        parts = line.strip().split(",")
        if len(parts) != 4:
            continue
        ids.append(parts[0])
        rows.append([float(parts[1]), float(parts[2]), float(parts[3])])
    return ids, rows


def sample_lag(stack: Stack) -> Optional[float]:
    try:
        return parse_max_series(stack.http_get("inference-api", "http://127.0.0.1:8000/metrics"), LAG_METRIC)
    except MeasureError:
        return None


def vm_max_lag(stack: Stack, window_s: float) -> Optional[float]:
    """max over the window of the consumer lag stored in VictoriaMetrics (None when not available)."""
    from urllib.parse import quote

    query = "max(max_over_time(%s[%ds]))" % (LAG_METRIC, int(window_s) + 1)
    try:
        return parse_vm_scalar(stack.http_get("inference-api", "%s/api/v1/query?query=%s" % (VM_URL, quote(query))))
    except MeasureError:
        return None


def wait_idle(stack: Stack, quiet_s: float, timeout_s: float, sleep: Callable[[float], None] = time.sleep) -> None:
    """Wait until the number of decisions stops growing for quiet_s seconds."""
    deadline = time.monotonic() + timeout_s
    last, since = None, time.monotonic()
    while time.monotonic() < deadline:
        count = int(stack.psql("SELECT count(*) FROM decisions;\n").strip() or 0)
        if count != last:
            last, since = count, time.monotonic()
        elif time.monotonic() - since >= quiet_s:
            return
        sleep(1.0)
    raise MeasureError("the consumer did not become idle within %g s" % timeout_s)


def run_measurement(stack: Stack, cfg: dict, run_dir: Path, sleep: Callable[[float], None] = time.sleep) -> dict:
    """Drive the path and return the raw measurements (no file written)."""
    profile, rate, duration = cfg["profile"], cfg["rate"], cfg["duration_s"]
    steps = build_steps(profile, rate, duration, cfg["peak_factor"])
    target = int(cfg["events"]) if cfg.get("events") else int(round(expected_events(steps, duration)))
    if target < 1:
        raise MeasureError("the profile produces no event")
    # 1. quiet system
    stack.compose(["stop", "producer"], check=False)
    wait_idle(stack, 3.0, 120.0, sleep)
    hwm0, dlq0 = stack.high_watermark(TOPIC), stack.high_watermark(DLQ_TOPIC)
    win_start = db_now(stack)
    # 2. drive
    run_dir.mkdir(parents=True, exist_ok=True)
    name = "chronosml-perf-" + uuid.uuid4().hex[:8]
    cmd = ["run", "-d", "--no-deps", "--name", name, "-e", "PRODUCER_RATE_EPS=%g" % steps[0][1]]
    if profile != "baseline":
        sched = run_dir / "schedule.csv"
        sched.write_text(schedule_csv(steps), encoding="utf-8")
        cmd += ["-v", "%s:/perf/schedule.csv:ro" % sched.as_posix(), "-e", "PRODUCER_RATE_SCHEDULE=/perf/schedule.csv"]
    cmd.append("producer")
    lag_samples: List[float] = []
    published, timed_out = 0, False
    stack.compose(cmd)
    t_run = time.monotonic()
    try:
        deadline = t_run + duration * 2 + 120
        while True:
            published = stack.high_watermark(TOPIC) - hwm0
            lag = sample_lag(stack)
            if lag is not None:
                lag_samples.append(lag)
            if published >= target:
                break
            if time.monotonic() > deadline:
                timed_out = True
                break
            sleep(0.2)
    finally:
        stack.docker(["stop", "-t", "15", name], check=False)
        stack.docker(["rm", "-f", name], check=False)
    drive_s = time.monotonic() - t_run
    events = stack.high_watermark(TOPIC) - hwm0
    dlq = stack.high_watermark(DLQ_TOPIC) - dlq0
    expected_decisions = events - dlq
    # 3. drain
    drain_deadline = time.monotonic() + cfg["drain_timeout_s"]
    while decisions_since(stack, win_start) < expected_decisions and time.monotonic() < drain_deadline:
        lag = sample_lag(stack)
        if lag is not None:
            lag_samples.append(lag)
        sleep(0.5)
    sleep(1.0)  # a duplicate or late row would show up now
    win_end = db_now(stack)
    window_s = max(1.0, (datetime.fromisoformat(win_end.replace(" ", "T")) -
                         datetime.fromisoformat(win_start.replace(" ", "T"))).total_seconds())
    ids, rows = fetch_rows(stack, win_start, win_end)
    vm = vm_max_lag(stack, window_s + 15)
    scrape_max = max(lag_samples) if lag_samples else None
    return {
        "steps": steps, "target_events": target, "events_published": events, "dlq_count": dlq,
        "expected_decisions": expected_decisions, "timed_out": timed_out, "drive_s": drive_s,
        "window": {"start": win_start, "end": win_end, "seconds": window_s},
        "rows": rows, "ids": ids,
        "lag": {"victoriametrics_max": vm, "scrape_max": scrape_max, "scrape_samples": len(lag_samples),
                "value": vm if vm is not None else scrape_max,
                "source": "victoriametrics" if vm is not None else ("metrics scrape" if lag_samples else "unavailable")},
        "producer_container": name,
    }


# ------------------------------------------------------------------ output

def next_evidence_id(output_root: Path, now: Optional[datetime] = None) -> str:
    day = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
    taken = 0
    if output_root.is_dir():
        for child in output_root.iterdir():
            m = re.fullmatch(r"E2E-%s-([0-9]{2})" % day, child.name)
            if m:
                taken = max(taken, int(m.group(1)))
    if taken >= 99:
        raise ValueError("no free evidence id left for %s" % day)
    return "E2E-%s-%02d" % (day, taken + 1)


def build_result(evidence_id: str, cfg: dict, raw: dict, environment: dict) -> dict:
    stats = summarize_rows(raw["rows"], phase_bounds(cfg["profile"], cfg["duration_s"]))
    complete = (not raw["timed_out"] and stats["decisions"] == raw["expected_decisions"]
                and len(set(raw["ids"])) == len(raw["ids"]))
    return {
        "evidence_id": evidence_id,
        "synthetic_data": True,
        "note": "Computed from this run only. Data is SYNTHETIC; not real-world performance.",
        "clock_caveat": CLOCK_CAVEAT,
        "latency_definition": "decisions.created_at - decisions.event_timestamp, per decision, in ms",
        "complete": complete,
        "profile": {
            "name": cfg["profile"], "rate_eps": cfg["rate"],
            "peak_factor": cfg["peak_factor"] if cfg["profile"] == "spike" else 1.0,
            "duration_s": cfg["duration_s"], "rate_schedule": [list(s) for s in raw["steps"]],
            "target_events": raw["target_events"], "drive_wall_s": raw["drive_s"],
        },
        "environment": environment,
        "events_published": raw["events_published"],
        "dlq_count": raw["dlq_count"],
        "expected_decisions": raw["expected_decisions"],
        "window": raw["window"],
        "query": WINDOW_QUERY.strip(),
        "decisions": stats["decisions"],
        "latency_ms": stats["latency_ms"],
        "negative_latency_count": stats["negative_latency_count"],
        "throughput": stats["throughput"],
        "phases": stats["phases"],
        "max_consumer_lag": raw["lag"],
    }


def render_markdown(r: dict) -> str:
    def f(v, spec="%.3f"):
        return "n/a" if v is None else spec % v

    env, lat, thr, lag, prof = r["environment"], r["latency_ms"] or {}, r["throughput"] or {}, r["max_consumer_lag"], r["profile"]
    lines = [
        "# End-to-end result %s" % r["evidence_id"],
        "",
        "Generated by `application/perf/measure_e2e.py`. All data is SYNTHETIC; the numbers describe this run on this "
        "machine only and are not real-world performance. Copy values into `docs/evidence/load-test-report.md` by hand.",
        "",
        "- Start (UTC): %s" % env["start_utc"],
        "- End (UTC): %s" % env["end_utc"],
        "- Run complete: %s" % ("yes" if r["complete"] else "NO (see counts below)"),
        "",
        "## Environment",
        "",
        "- Stack: Docker Compose project `%s`, files `%s`" % (env["compose_project"], ", ".join(env["compose_files"])),
        "- OS: %s" % env["os"],
        "- CPU: %s (%s logical CPUs)" % (env["cpu_model"], env["cpu_count"]),
        "- RAM (bytes): %s" % env["ram_bytes"],
        "- Docker: %s" % env["docker_version"],
        "- Container limits: `%s`" % json.dumps(env["container_limits"], sort_keys=True),
        "- Git SHA: %s" % env["git_sha"],
        "",
        "## Clock caveat",
        "",
        r["clock_caveat"],
        "",
        "## Load profile",
        "",
        "- Profile: %s, base rate %g events/s, peak factor %g, duration %g s" % (
            prof["name"], prof["rate_eps"], prof["peak_factor"], prof["duration_s"]),
        "- Rate schedule (offset s, events/s): `%s`" % json.dumps(prof["rate_schedule"]),
        "- Events published (Redpanda offsets): %d (target %d)" % (r["events_published"], prof["target_events"]),
        "- DLQ count: %d" % r["dlq_count"],
        "- Decisions in the run window: %d (expected %d)" % (r["decisions"], r["expected_decisions"]),
        "",
        "## End-to-end latency (`decisions.created_at - event_timestamp`)",
        "",
        "- p50: %s ms" % f(lat.get("p50")),
        "- p95: %s ms" % f(lat.get("p95")),
        "- p99: %s ms" % f(lat.get("p99")),
        "- max: %s ms, min: %s ms, mean: %s ms" % (f(lat.get("max")), f(lat.get("min")), f(lat.get("mean"))),
        "- Negative latencies: %d" % r["negative_latency_count"],
        "",
        "## Throughput and lag",
        "",
        "- Decision throughput: mean %s decisions/s over %s s, maximum %s decisions/s in one second" % (
            f(thr.get("mean_decisions_per_s"), "%.2f"), f(thr.get("decision_span_s"), "%.1f"),
            f(thr.get("max_decisions_per_s"), "%d")),
        "- Maximum consumer lag: %s messages (source: %s; VictoriaMetrics %s, scrape %s over %d samples)" % (
            f(lag["value"], "%g"), lag["source"], f(lag["victoriametrics_max"], "%g"), f(lag["scrape_max"], "%g"),
            lag["scrape_samples"]),
        "",
        "## Phases (by event time since the first event)",
        "",
    ]
    for name, ph in r["phases"].items():
        pl = ph["latency_ms"]
        lines.append("- %s: %d decisions%s" % (name, ph["decisions"], "" if not pl else
                     ", p50 %s ms, p95 %s ms, p99 %s ms" % (f(pl["p50"]), f(pl["p95"]), f(pl["p99"]))))
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="End-to-end latency and throughput of the Kafka path (Compose stack).")
    p.add_argument("--profile", choices=("baseline", "spike"), default="baseline")
    p.add_argument("--rate", type=float, default=DEFAULT_RATE, help="base rate in events/s (default %(default)g)")
    p.add_argument("--peak-factor", type=float, default=DEFAULT_PEAK_FACTOR)
    p.add_argument("--duration", default=None, help="schedule length, for example 60s, 6m30s (default 60s baseline, 6m30s spike)")
    p.add_argument("--events", type=int, default=None, help="stop after this many events (default: the schedule integral)")
    p.add_argument("--project", default=None, help="Compose project name (default: the directory name)")
    p.add_argument("--compose-file", action="append", default=None, help="repeatable, default docker-compose.yml")
    p.add_argument("--env-file", default=None, help="Compose env file (default .env)")
    p.add_argument("--drain-timeout", type=float, default=120.0, help="seconds to wait for the last decision")
    p.add_argument("--output-dir", default=str(DEFAULT_OUTPUT), help="root folder, default reports/perf (gitignored)")
    p.add_argument("--id", default=None, help="evidence id E2E-YYYYMMDD-NN (default: next free id of today, UTC)")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        duration = mi.parse_duration(args.duration) if args.duration else DEFAULT_DURATION_S[args.profile]
        build_steps(args.profile, args.rate, duration, args.peak_factor)
        if args.events is not None and args.events < 1:
            raise ValueError("events must be positive")
        output_root = Path(args.output_dir)
        if mi.inside(output_root, mi.EVIDENCE_DIR):
            raise ValueError("refusing to write inside docs/evidence: copy numbers by hand (docs/runbooks/load-tests.md)")
        evidence_id = args.id or next_evidence_id(output_root)
        if not EVIDENCE_ID_RE.match(evidence_id):
            raise ValueError("evidence id must match E2E-YYYYMMDD-NN: %r" % evidence_id)
        run_dir = output_root / evidence_id
        if run_dir.exists():
            raise ValueError("%s already exists; choose another --id" % run_dir)
    except (ValueError, OSError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    files = args.compose_file or ["docker-compose.yml"]
    project = args.project or os.environ.get("COMPOSE_PROJECT_NAME") or REPO_ROOT.name.lower()
    stack = Stack(project, files, args.env_file)
    cfg = {"profile": args.profile, "rate": args.rate, "peak_factor": args.peak_factor, "duration_s": duration,
           "events": args.events, "drain_timeout_s": args.drain_timeout}
    start_utc = mi.utc_now()
    try:
        raw = run_measurement(stack, cfg, run_dir)
        end_utc = mi.utc_now()
        environment = mi.capture_environment([])
        environment["start_utc"], environment["end_utc"] = start_utc, end_utc
        environment["compose_project"], environment["compose_files"] = project, files
        limits = {}
        for service in ("inference-api", "postgres", "redpanda", "producer"):
            ids = stack.compose(["ps", "-q", service], check=False).split()
            if ids:
                limits[service] = mi.container_limits(ids[:1])[ids[0]]
        environment["container_limits"] = limits or {"available": False}
    except MeasureError as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 1
    result = build_result(evidence_id, cfg, raw, environment)
    (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (run_dir / "result.md").write_text(render_markdown(result), encoding="utf-8")
    print("%s: %d events, %d decisions, complete=%s (%s)" % (
        evidence_id, result["events_published"], result["decisions"], result["complete"], run_dir))
    return 0 if result["complete"] else 3


if __name__ == "__main__":
    sys.exit(main())
