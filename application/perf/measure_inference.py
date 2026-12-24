#!/usr/bin/env python3
"""Open-loop latency and throughput measurement for POST /predict (T-083).

Standard library plus httpx. The script sends requests at a target arrival rate whether or
not earlier requests have finished (open loop, like the k6 arrival-rate executors of
tests/load/k6), records the client-side latency and status of every request and writes
reports/perf/<ID>/result.json and result.md.

Every number in the report is computed from the run. Nothing here is a result: no latency
or throughput value is stored in this file. The 20 ms p99 figure is an experimental
objective (project.txt sections 5 and 11), not a guarantee. The payloads are SYNTHETIC.
The script never writes into docs/evidence: copy numbers into
docs/evidence/load-test-report.md by hand (docs/runbooks/load-tests.md).

Profiles (defaults follow ADR-0005 and tests/load/k6):
  baseline  constant arrival rate, --rate for --duration (default 50 req/s, 5m)
  spike     --rate for 2/6.5 of the duration, ramp to --rate x --peak-factor in 0.5/6.5, hold
            3/6.5, ramp back down in 1/6.5 (default 50 req/s, x10, 6m30s)
"""
import argparse
import asyncio
import csv
import json
import os
import platform
import random
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

SCRIPT = Path(__file__).resolve()
REPO_ROOT = SCRIPT.parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "reports" / "perf"
DEFAULT_PAYLOADS = REPO_ROOT / "tests" / "fixtures" / "events" / "sample.jsonl"
EVIDENCE_DIR = REPO_ROOT / "docs" / "evidence"

OBJECTIVE_P99_MS = 20.0  # experimental objective, project.txt sections 5 and 11
ERROR_RATE_LIMIT = 0.01  # same criterion as the k6 threshold http_req_failed rate<0.01
DEFAULT_RATE = 50.0
DEFAULT_PEAK_FACTOR = 10.0
DEFAULT_DURATION_S = {"baseline": 300.0, "spike": 390.0}
SPIKE_STAGES = ((2.0, False), (0.5, True), (3.0, None), (1.0, False))  # (weight, ramp direction)
SPIKE_TOTAL_WEIGHT = 6.5
EVIDENCE_ID_RE = re.compile(r"^LOAD-[0-9]{8}-[0-9]{2}$")
FEATURE_NAMES = ["Time"] + ["V%d" % i for i in range(1, 29)]
HTTP_HISTOGRAM = "chronosml_http_request_duration_seconds"
INFERENCE_HISTOGRAM = "chronosml_inference_duration_seconds"


# ------------------------------------------------------------------ statistics

def percentile(values: Sequence[float], q: float) -> float:
    """Percentile with linear interpolation (same definition as numpy.percentile). q in [0, 100]."""
    if not values:
        raise ValueError("percentile of an empty sample")
    if not 0 <= q <= 100:
        raise ValueError("q must be between 0 and 100")
    data = sorted(values)
    pos = (len(data) - 1) * q / 100.0
    lo = int(pos)
    hi = min(lo + 1, len(data) - 1)
    return data[lo] + (data[hi] - data[lo]) * (pos - lo)


def parse_duration(text: str) -> float:
    """'90', '30s', '5m', '1h', '2m30s' -> seconds."""
    text = text.strip().lower()
    if re.fullmatch(r"[0-9]+(\.[0-9]+)?", text):
        value = float(text)
    else:
        if not re.fullmatch(r"([0-9]+(\.[0-9]+)?[hms])+", text):
            raise ValueError("invalid duration: %r (use for example 30s, 5m, 2m30s)" % text)
        value = sum(float(n) * {"h": 3600, "m": 60, "s": 1}[u] for n, u in re.findall(r"([0-9.]+)([hms])", text))
    if value <= 0:
        raise ValueError("duration must be positive")
    return value


# ------------------------------------------------------------------ arrival schedule

class Schedule:
    """Piecewise-linear arrival rate. stages: (duration_s, rate_start, rate_end)."""

    def __init__(self, stages: Sequence[Tuple[float, float, float]]):
        self.stages = [tuple(float(x) for x in s) for s in stages]
        self.total = sum(s[0] for s in self.stages)

    def cumulative(self, t: float) -> float:
        """Expected number of requests sent by time t (integral of the rate)."""
        done, start = 0.0, 0.0
        for dur, r0, r1 in self.stages:
            dt = min(max(t - start, 0.0), dur)
            done += r0 * dt + (r1 - r0) * dt * dt / (2.0 * dur)
            if t <= start + dur:
                break
            start += dur
        return done

    @property
    def expected_requests(self) -> float:
        return self.cumulative(self.total)

    def time_of(self, k: int) -> float:
        """Intended send time of the k-th request (1-based), by bisection."""
        lo, hi = 0.0, self.total
        for _ in range(40):
            mid = (lo + hi) / 2.0
            if self.cumulative(mid) < k:
                lo = mid
            else:
                hi = mid
        return hi


def build_schedule(profile: str, rate: float, duration: float, peak_factor: float = DEFAULT_PEAK_FACTOR) -> Schedule:
    if rate <= 0:
        raise ValueError("rate must be positive")
    if profile == "baseline":
        return Schedule([(duration, rate, rate)])
    if profile == "spike":
        if peak_factor < 1:
            raise ValueError("peak factor must be at least 1")
        peak = rate * peak_factor
        levels = [(rate, rate), (rate, peak), (peak, peak), (peak, rate)]
        return Schedule([(duration * w / SPIKE_TOTAL_WEIGHT, a, b) for (w, _), (a, b) in zip(SPIKE_STAGES, levels)])
    raise ValueError("unknown profile: %s" % profile)


# ------------------------------------------------------------------ payloads

def load_payloads(path: Path) -> List[dict]:
    """Request bodies (without transaction_id) from fixture events (.jsonl) or dataset rows (.csv)."""
    out: List[dict] = []
    if path.suffix.lower() == ".csv":
        with path.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                out.append({"features": {k: float(row[k]) for k in FEATURE_NAMES}, "amount": float(row["Amount"])})
    else:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                event = json.loads(line)
                out.append({"features": event["features"], "amount": event["amount"]})
    if not out:
        raise ValueError("no payload in %s" % path)
    return out


def make_body(payload: dict, rng: random.Random) -> bytes:
    request = {"transaction_id": str(uuid.UUID(int=rng.getrandbits(128), version=4))}
    request.update(payload)
    return json.dumps(request).encode("utf-8")


# ------------------------------------------------------------------ open-loop load

async def run_load(base_url: str, schedule: Schedule, payloads: List[dict], timeout: float,
                   max_connections: int, seed: int = 0) -> dict:
    """Send requests on the schedule; return raw records and timing. Never waits for responses."""
    import httpx

    rng = random.Random(seed)
    url = base_url.rstrip("/") + "/predict"
    records: List[list] = []  # [sent_at_s, latency_ms, status (0 = no response), error or None]
    versions: Dict[str, int] = {}
    lags: List[float] = []
    limits = httpx.Limits(max_connections=max_connections, max_keepalive_connections=max_connections)
    # The httpx pool scans its whole queue at every response: with thousands of queued requests the generator
    # spends all its CPU there and stops sending. The queue is kept here; the wait stays part of the latency.
    slots = asyncio.Semaphore(max_connections)
    async with httpx.AsyncClient(limits=limits, timeout=timeout) as client:

        async def one(body: bytes, t0: float) -> None:
            start = time.perf_counter()
            status, error = 0, None
            try:
                await asyncio.wait_for(slots.acquire(), timeout)
                try:
                    resp = await client.post(url, content=body, headers={"Content-Type": "application/json"})
                finally:
                    slots.release()
                status = resp.status_code
                version = resp.headers.get("X-Model-Version")
                if version is None and status == 200:
                    try:
                        version = resp.json().get("model_version")
                    except ValueError:
                        version = None
                if version:
                    versions[version] = versions.get(version, 0) + 1
            except asyncio.TimeoutError:
                error = "PoolTimeout"  # no free connection within the timeout
            except httpx.HTTPError as exc:
                error = type(exc).__name__
            end = time.perf_counter()
            records.append([round(start - t0, 6), round((end - start) * 1000.0, 4), status, error])

        pending = set()
        sent = 0
        t0 = time.perf_counter()
        while True:
            now = time.perf_counter() - t0
            if now >= schedule.total:
                break
            due = int(schedule.cumulative(now))
            while sent < due:
                sent += 1
                lags.append(max(0.0, now - schedule.time_of(sent)) * 1000.0)
                task = asyncio.ensure_future(one(make_body(payloads[(sent - 1) % len(payloads)], rng), t0))
                pending.add(task)
                task.add_done_callback(pending.discard)
            await asyncio.sleep(0.001)
        if pending:
            await asyncio.wait(set(pending))
        elapsed = time.perf_counter() - t0
    records.sort(key=lambda r: r[0])
    return {"records": records, "versions": versions, "elapsed_s": elapsed, "send_lag_ms": lags, "sent": sent}


def summarize(records: Sequence[Sequence], elapsed_s: float, lags: Sequence[float]) -> dict:
    """Client-side statistics from the raw records."""
    n = len(records)
    latencies = [r[1] for r in records]
    ok = sum(1 for r in records if 200 <= r[2] < 300)
    failures = n - ok
    out = {
        "requests": n,
        "successful": ok,
        "failed": failures,
        "error_rate": (failures / n) if n else None,
        "status_counts": {},
        "wall_time_s": elapsed_s,
        "achieved_throughput_rps": (n / elapsed_s) if elapsed_s > 0 else None,
        "latency_ms": None,
        "send_lag_ms": {"max": max(lags), "mean": sum(lags) / len(lags)} if lags else None,
    }
    for r in records:
        key = str(r[2]) if r[2] else "no_response"
        out["status_counts"][key] = out["status_counts"].get(key, 0) + 1
    if n:
        out["latency_ms"] = {
            "p50": percentile(latencies, 50),
            "p95": percentile(latencies, 95),
            "p99": percentile(latencies, 99),
            "max": max(latencies),
            "min": min(latencies),
            "mean": sum(latencies) / n,
        }
    return out


# ------------------------------------------------------------------ server-side histograms

_SAMPLE_RE = re.compile(r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})?\s+([^\s]+)(?:\s+\d+)?$")
_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"')


def parse_histogram(text: str, metric: str, match: Optional[Dict[str, str]] = None) -> Dict[float, float]:
    """Cumulative bucket counts {le: count} of `metric`, summed over series whose labels match."""
    buckets: Dict[float, float] = {}
    for line in text.splitlines():
        if not line.startswith(metric + "_bucket"):
            continue
        m = _SAMPLE_RE.match(line.strip())
        if not m or m.group(1) != metric + "_bucket":
            continue
        labels = dict(_LABEL_RE.findall(m.group(2) or ""))
        if "le" not in labels or any(labels.get(k) != v for k, v in (match or {}).items()):
            continue
        le = float("inf") if labels["le"] in ("+Inf", "Inf") else float(labels["le"])
        buckets[le] = buckets.get(le, 0.0) + float(m.group(3))
    return buckets


def histogram_delta(before: Dict[float, float], after: Dict[float, float]) -> Optional[Dict[float, float]]:
    """Per-bucket difference; None when the counters went backwards (restart) or nothing changed shape."""
    if not after:
        return None
    delta = {le: after[le] - before.get(le, 0.0) for le in after}
    if any(v < 0 for v in delta.values()):
        return None
    return delta


def histogram_quantile(q: float, buckets: Dict[float, float]) -> Optional[float]:
    """Estimate of the q-quantile (0..1) from cumulative buckets, linear inside a bucket (as PromQL)."""
    if not buckets:
        return None
    bounds = sorted(buckets)
    total = buckets[bounds[-1]]
    if total <= 0:
        return None
    rank = q * total
    prev_bound, prev_count = 0.0, 0.0
    for bound in bounds:
        count = buckets[bound]
        if count >= rank:
            if bound == float("inf"):
                return prev_bound if prev_bound > 0 else None
            if count == prev_count:
                return bound
            return prev_bound + (bound - prev_bound) * (rank - prev_count) / (count - prev_count)
        prev_bound, prev_count = bound, count
    return None


def server_side(before_text: Optional[str], after_text: Optional[str], reason: str = "") -> dict:
    """Estimated server-side percentiles in ms, labelled as estimates."""
    note = ("ESTIMATE: percentiles interpolated from histogram buckets of /metrics, difference between the "
            "scrapes after and before the run. Precision is limited by the bucket widths.")
    if before_text is None or after_text is None:
        return {"available": False, "reason": reason or "metrics not scraped", "estimate": True}
    out = {"available": True, "estimate": True, "note": note, "histograms": {}}
    selectors = {
        HTTP_HISTOGRAM: {"method": "POST", "path": "/predict"},
        INFERENCE_HISTOGRAM: {},
    }
    for metric, match in selectors.items():
        before = parse_histogram(before_text, metric, match)
        after = parse_histogram(after_text, metric, match)
        delta = histogram_delta(before, after)
        if delta is None or not delta or delta[max(delta)] <= 0:
            out["histograms"][metric] = {"available": False, "reason": "no observations or counter reset"}
            continue
        entry = {"available": True, "observations": delta[max(delta)]}
        for name, q in (("p50", 0.50), ("p95", 0.95), ("p99", 0.99)):
            est = histogram_quantile(q, delta)
            entry[name + "_ms_estimate"] = None if est is None else est * 1000.0
        out["histograms"][metric] = entry
    return out


def scrape(url: str, timeout: float) -> Tuple[Optional[str], str]:
    import httpx

    try:
        resp = httpx.get(url, timeout=timeout)
        if resp.status_code != 200:
            return None, "GET %s returned %d" % (url, resp.status_code)
        return resp.text, ""
    except httpx.HTTPError as exc:
        return None, "GET %s failed: %s" % (url, type(exc).__name__)


# ------------------------------------------------------------------ environment

def _run(cmd: List[str], timeout: float = 15.0, cwd: Optional[Path] = None) -> Optional[str]:
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, cwd=cwd, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout.strip() if res.returncode == 0 else None


def cpu_model() -> str:
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(errors="replace").splitlines():
            if line.lower().startswith("model name"):
                return line.split(":", 1)[1].strip()
    if sys.platform == "darwin":
        brand = _run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if brand:
            return brand
    return os.environ.get("PROCESSOR_IDENTIFIER") or platform.processor() or "unavailable"


def ram_bytes() -> Optional[int]:
    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        for line in meminfo.read_text(errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) * 1024
    if sys.platform == "win32":
        import ctypes

        class _Status(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

        status = _Status()
        status.dwLength = ctypes.sizeof(_Status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys)
    if sys.platform == "darwin":
        value = _run(["sysctl", "-n", "hw.memsize"])
        if value and value.isdigit():
            return int(value)
    return None


def container_limits(names: Sequence[str]) -> dict:
    """Memory and CPU limits of the named containers (0 or null means unlimited)."""
    out = {}
    for name in names:
        raw = _run(["docker", "inspect", "--format", "{{json .HostConfig}}", name])
        if raw is None:
            out[name] = {"available": False, "reason": "docker inspect failed (container not found or Docker unavailable)"}
            continue
        try:
            host = json.loads(raw)
        except ValueError:
            out[name] = {"available": False, "reason": "unreadable docker inspect output"}
            continue
        nano = host.get("NanoCpus") or 0
        out[name] = {
            "available": True,
            "memory_limit_bytes": host.get("Memory") or None,
            "cpu_limit": (nano / 1e9) if nano else None,
        }
    return out


def capture_environment(containers: Sequence[str]) -> dict:
    return {
        "os": platform.platform(),
        "cpu_count": os.cpu_count(),
        "cpu_model": cpu_model(),
        "ram_bytes": ram_bytes(),
        "python": platform.python_version(),
        "docker_version": _run(["docker", "version", "--format", "{{.Server.Version}}"]) or "unavailable",
        "container_limits": container_limits(containers),
        "git_sha": _run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT) or "unavailable",
    }


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ evidence id and output

def next_evidence_id(output_root: Path, now: Optional[datetime] = None) -> str:
    day = (now or datetime.now(timezone.utc)).strftime("%Y%m%d")
    taken = 0
    if output_root.is_dir():
        for child in output_root.iterdir():
            m = re.fullmatch(r"LOAD-%s-([0-9]{2})" % day, child.name)
            if m:
                taken = max(taken, int(m.group(1)))
    if taken >= 99:
        raise ValueError("no free evidence id left for %s" % day)
    return "LOAD-%s-%02d" % (day, taken + 1)


def inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def evaluate_objective(summary: dict) -> dict:
    """'objective met' only when client-side p99 is under OBJECTIVE_P99_MS and the error rate under ERROR_RATE_LIMIT."""
    latency, rate = summary["latency_ms"], summary["error_rate"]
    reasons = []
    if latency is None:
        reasons.append("no request was recorded")
    else:
        if not latency["p99"] < OBJECTIVE_P99_MS:
            reasons.append("client-side p99 %.3f ms is not below %g ms" % (latency["p99"], OBJECTIVE_P99_MS))
        if rate is not None and not rate < ERROR_RATE_LIMIT:
            reasons.append("error rate %.4f is not below %g" % (rate, ERROR_RATE_LIMIT))
    return {
        "objective": "client-side p99 < %g ms and error rate < %g (experimental demonstration objective, not a guarantee)"
                     % (OBJECTIVE_P99_MS, ERROR_RATE_LIMIT),
        "p99_threshold_ms": OBJECTIVE_P99_MS,
        "error_rate_limit": ERROR_RATE_LIMIT,
        "result": "objective not met" if reasons else "objective met",
        "reasons": reasons,
    }


def render_markdown(result: dict) -> str:
    s, env, prof, ev = result["client"], result["environment"], result["profile"], result["objective_evaluation"]
    lat = s["latency_ms"] or {}

    def f(v, spec="%.3f"):
        return "n/a" if v is None else spec % v

    lines = [
        "# Inference performance result %s" % result["evidence_id"],
        "",
        "Generated by `application/perf/measure_inference.py`. All data is SYNTHETIC; the numbers describe this run on this "
        "machine only and are not real-world performance. Copy values into `docs/evidence/load-test-report.md` by hand.",
        "",
        "- Start (UTC): %s" % env["start_utc"],
        "- End (UTC): %s" % env["end_utc"],
        "- Target: %s" % result["target"],
        "- Model version seen: %s" % env["model_version"],
        "",
        "## Environment",
        "",
        "- OS: %s" % env["os"],
        "- CPU: %s (%s logical CPUs)" % (env["cpu_model"], env["cpu_count"]),
        "- RAM (bytes): %s" % env["ram_bytes"],
        "- Docker: %s" % env["docker_version"],
        "- Container limits: `%s`" % json.dumps(env["container_limits"], sort_keys=True),
        "- Git SHA: %s" % env["git_sha"],
        "",
        "## Load profile",
        "",
        "- Profile: %s" % prof["name"],
        "- Base rate: %g req/s, peak factor %g, peak rate %g req/s" % (prof["rate"], prof["peak_factor"], prof["peak_rate"]),
        "- Duration: %g s" % prof["duration_s"],
        "- Payloads: %s (%d distinct bodies, fresh transaction_id each)" % (prof["payloads"], prof["payload_count"]),
        "- Max connections: %d, request timeout: %g s" % (prof["max_connections"], prof["timeout_s"]),
        "",
        "## Client-side results",
        "",
        "- Requests: %d (successful %d, failed %d)" % (s["requests"], s["successful"], s["failed"]),
        "- Achieved throughput: %s req/s (target base rate above, expected requests %.0f)"
        % (f(s["achieved_throughput_rps"], "%.2f"), prof["expected_requests"]),
        "- Error rate: %s" % f(s["error_rate"], "%.4f"),
        "- Status counts: `%s`" % json.dumps(s["status_counts"], sort_keys=True),
        "- p50: %s ms" % f(lat.get("p50")),
        "- p95: %s ms" % f(lat.get("p95")),
        "- p99: %s ms" % f(lat.get("p99")),
        "- max: %s ms" % f(lat.get("max")),
        "- Generator send lag (max / mean): %s / %s ms; a large value means the load generator, not the target, was the limit"
        % (f((s["send_lag_ms"] or {}).get("max")), f((s["send_lag_ms"] or {}).get("mean"))),
        "",
        "## Server-side percentiles (ESTIMATES from histogram buckets)",
        "",
    ]
    srv = result["server_side"]
    if not srv["available"]:
        lines.append("Not available: %s" % srv["reason"])
    else:
        lines.append(srv["note"])
        lines.append("")
        for metric, entry in srv["histograms"].items():
            if entry["available"]:
                lines.append("- `%s`: %d observations, p50 ~ %s ms, p95 ~ %s ms, p99 ~ %s ms (estimates)" % (
                    metric, entry["observations"], f(entry["p50_ms_estimate"]), f(entry["p95_ms_estimate"]),
                    f(entry["p99_ms_estimate"])))
            else:
                lines.append("- `%s`: not available (%s)" % (metric, entry["reason"]))
    lines += [
        "",
        "## Objective",
        "",
        "Criterion: %s." % ev["objective"],
        "",
        "Result: **%s**" % ev["result"],
    ]
    lines += ["- %s" % r for r in ev["reasons"]]
    lines.append("")
    return "\n".join(lines)


# ------------------------------------------------------------------ main

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Open-loop latency and throughput measurement of POST /predict.")
    p.add_argument("--base-url", default="http://127.0.0.1:8000", help="inference API base URL (default %(default)s)")
    p.add_argument("--profile", choices=("baseline", "spike"), default="baseline")
    p.add_argument("--rate", type=float, default=DEFAULT_RATE, help="base arrival rate in req/s (default %(default)g)")
    p.add_argument("--peak-factor", type=float, default=DEFAULT_PEAK_FACTOR, help="spike peak = rate x factor (default %(default)g)")
    p.add_argument("--duration", default=None, help="for example 30s, 5m (default: 5m baseline, 6m30s spike)")
    p.add_argument("--payloads", default=str(DEFAULT_PAYLOADS), help=".jsonl fixture events or a .csv dataset (generate_dataset.py)")
    p.add_argument("--timeout", type=float, default=10.0, help="per-request timeout in seconds")
    p.add_argument("--max-connections", type=int, default=200)
    p.add_argument("--metrics-url", default=None, help="default <base-url>/metrics")
    p.add_argument("--container", action="append", default=None, help="container name to read limits from (repeatable, default inference-api)")
    p.add_argument("--output-dir", default=str(DEFAULT_OUTPUT), help="root folder, default reports/perf (gitignored)")
    p.add_argument("--id", default=None, help="evidence id LOAD-YYYYMMDD-NN (default: next free id of today, UTC)")
    p.add_argument("--seed", type=int, default=0)
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        duration = parse_duration(args.duration) if args.duration else DEFAULT_DURATION_S[args.profile]
        schedule = build_schedule(args.profile, args.rate, duration, args.peak_factor)
        payload_path = Path(args.payloads)
        payloads = load_payloads(payload_path)
        if args.max_connections < 1 or args.timeout <= 0:
            raise ValueError("max-connections and timeout must be positive")
        output_root = Path(args.output_dir)
        if inside(output_root, EVIDENCE_DIR):
            raise ValueError("refusing to write inside docs/evidence: copy numbers by hand (docs/runbooks/load-tests.md)")
        evidence_id = args.id or next_evidence_id(output_root)
        if not EVIDENCE_ID_RE.match(evidence_id):
            raise ValueError("evidence id must match LOAD-YYYYMMDD-NN: %r" % evidence_id)
        run_dir = output_root / evidence_id
        if run_dir.exists():
            raise ValueError("%s already exists; choose another --id" % run_dir)
    except (ValueError, OSError, KeyError) as exc:
        print("error: %s" % exc, file=sys.stderr)
        return 2

    metrics_url = args.metrics_url or args.base_url.rstrip("/") + "/metrics"
    containers = args.container if args.container else ["inference-api"]
    environment = capture_environment(containers)
    before, why_before = scrape(metrics_url, args.timeout)
    environment["start_utc"] = utc_now()
    raw = asyncio.run(run_load(args.base_url, schedule, payloads, args.timeout, args.max_connections, args.seed))
    environment["end_utc"] = utc_now()
    after, why_after = scrape(metrics_url, args.timeout)

    versions = raw["versions"]
    environment["model_version"] = max(versions, key=versions.get) if versions else "unknown"
    summary = summarize(raw["records"], raw["elapsed_s"], raw["send_lag_ms"])
    result = {
        "evidence_id": evidence_id,
        "synthetic_data": True,
        "note": "Computed from this run only. Targets are experimental objectives, not guarantees.",
        "target": args.base_url,
        "profile": {
            "name": args.profile,
            "rate": args.rate,
            "peak_factor": args.peak_factor if args.profile == "spike" else 1.0,
            "peak_rate": args.rate * (args.peak_factor if args.profile == "spike" else 1.0),
            "duration_s": duration,
            "expected_requests": schedule.expected_requests,
            "payloads": str(payload_path),
            "payload_count": len(payloads),
            "max_connections": args.max_connections,
            "timeout_s": args.timeout,
            "seed": args.seed,
        },
        "environment": environment,
        "model_versions_seen": versions,
        "client": summary,
        "server_side": server_side(before, after, why_before or why_after),
        "objective_evaluation": evaluate_objective(summary),
        "requests": raw["records"],
        "requests_columns": ["sent_at_s", "latency_ms", "status (0 = no response)", "error"],
    }
    run_dir.mkdir(parents=True)
    (run_dir / "result.json").write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    (run_dir / "result.md").write_text(render_markdown(result), encoding="utf-8")
    print("%s: %s (%s)" % (evidence_id, result["objective_evaluation"]["result"], run_dir))
    return 0 if summary["successful"] > 0 else 3


if __name__ == "__main__":
    sys.exit(main())
