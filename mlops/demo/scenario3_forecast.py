"""Scenario 3 demo: how far ahead of a traffic spike does the forecast cross each replica threshold?

All traffic is SYNTHETIC. Nothing here is a measurement of a real system: the numbers are computed by this
script from the series it builds, and are reported as computed, whatever they are.

What it does
1. Builds the demo traffic profile on a regular grid (default 30 s, the forecaster step): warm-up and
   baseline at BASE_RPS, a ramp to 10x within 30 s, a hold, a ramp down. The shape and the defaults follow
   tests/load/k6/spike.js (2 min base, 30 s ramp, 3 min hold, 1 min down, BASE_RPS 50) and ADR-0005.
2. Replays the series with a rolling origin through the forecaster core INSIDE the forecaster image
   (application/forecaster, driver mlops/demo/replay_in_image.py). At every origin the core sees only the
   samples up to that origin and forecasts the load at origin + 5 min (the value the service would publish).
3. For each replica threshold (events/s per replica x 1..max replicas, CONTRACT section 4: 100 events/s per
   replica, max 4) computes when the actual load first reaches it, when the forecast first reaches it, and
   the lead time in seconds = actual - forecast. Positive: the forecast was early. Negative: late.
4. With --live: backfills a pinned VictoriaMetrics (PINNED_IMAGES['victoriametrics']) with the same profile,
   starts the real forecaster image against it and reads chronosml_forecast_requests_per_second{horizon="5m"}
   and chronosml_forecast_timestamp_seconds from its /metrics.
5. Checks the result against mlops/demo/expected/scenario3.expected.json.

Output: reports/scenarios/SC3-YYYYMMDD-NN/forecast-lead.json and forecast-lead.md (reports/ is gitignored).

Exit codes: 0 expected-output check passed, 1 check failed (files are still written), 2 usage or tooling error.

    python mlops/demo/scenario3_forecast.py                 # replay only (needs Docker for the image)
    python mlops/demo/scenario3_forecast.py --live          # replay + live forecaster on a pinned VictoriaMetrics
"""
import argparse
import json
import math
import platform
import random
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve()
DEMO_DIR = SCRIPT.parent
REPO_ROOT = SCRIPT.parents[2]
FORECASTER_CONTEXT = REPO_ROOT / "application" / "forecaster"
DEFAULT_OUTPUT = REPO_ROOT / "reports" / "scenarios"
DEFAULT_EXPECTED = DEMO_DIR / "expected" / "scenario3.expected.json"
DEFAULT_IMAGE = "chronosml-demo/forecaster:local"
LABEL = "chronosml-demo=scenario3"
DRIVER = "/demo/replay_in_image.py"

FORECAST_METRIC = "chronosml_forecast_requests_per_second"
TIMESTAMP_METRIC = "chronosml_forecast_timestamp_seconds"
HORIZON_SECONDS = 300
SAMPLE_SECONDS = 15
SCENARIO_ID_RE = re.compile(r"^SC3-[0-9]{8}-[0-9]{2}$")
MAX_REPLICAS = 4
EVENTS_PER_REPLICA = 100.0
SYNTHETIC_NOTE = ("SYNTHETIC demo traffic. The numbers are computed from the generated series by this script, "
                  "on this machine only. They are not real-world performance and not a guarantee.")


class DemoError(Exception):
    """A tooling or input problem (exit code 2)."""


# ------------------------------------------------------------------ profile

def build_profile(base_rps=50.0, peak_factor=10.0, warmup_seconds=1800, base_seconds=120, ramp_seconds=30,
                  hold_seconds=180, down_seconds=60, step_seconds=30, noise_pct=2.0, seed=91):
    """Return the profile: offsets (s from the start), values (events/s) and the phase boundaries.

    The load is piecewise linear (warm-up and base at `base_rps`, ramp to `base_rps * peak_factor`, hold,
    ramp down) sampled every `step_seconds`, times a seeded gaussian noise of `noise_pct` percent.
    """
    for name, value in (("base_rps", base_rps), ("peak_factor", peak_factor), ("step_seconds", step_seconds),
                        ("ramp_seconds", ramp_seconds)):
        if not value > 0:
            raise DemoError("%s must be positive" % name)
    for name, value in (("warmup_seconds", warmup_seconds), ("base_seconds", base_seconds),
                        ("hold_seconds", hold_seconds), ("down_seconds", down_seconds), ("noise_pct", noise_pct)):
        if value < 0:
            raise DemoError("%s must not be negative" % name)
    peak = base_rps * peak_factor
    ramp_start = float(warmup_seconds + base_seconds)
    ramp_end = ramp_start + ramp_seconds
    hold_end = ramp_end + hold_seconds
    total = hold_end + down_seconds

    def rate(t):
        if t < ramp_start or t >= total:
            return base_rps
        if t < ramp_end:
            return base_rps + (peak - base_rps) * (t - ramp_start) / ramp_seconds
        if t < hold_end:
            return peak
        if down_seconds == 0:
            return base_rps
        return peak - (peak - base_rps) * (t - hold_end) / down_seconds

    rng = random.Random(seed)
    count = int(total // step_seconds) + 1
    offsets = [float(i * step_seconds) for i in range(count)]
    values = [max(0.0, rate(t) * (1.0 + rng.gauss(0.0, noise_pct / 100.0))) for t in offsets]
    return {
        "step_seconds": int(step_seconds), "offsets": offsets, "values": values,
        "base_rps": float(base_rps), "peak_rps": float(peak), "peak_factor": float(peak_factor),
        "phases": {"ramp_start": ramp_start, "ramp_end": ramp_end, "hold_end": hold_end, "end": float(total)},
        "noise_pct": float(noise_pct), "seed": int(seed),
        "aligned_with": "tests/load/k6/spike.js (stages base, ramp x%g in %gs, hold, down) and ADR-0005" % (
            peak_factor, ramp_seconds),
    }


def interpolate(offsets, values, t):
    """Linear interpolation of the series at offset `t` (clamped to the ends)."""
    if t <= offsets[0]:
        return values[0]
    if t >= offsets[-1]:
        return values[-1]
    lo = int((t - offsets[0]) // (offsets[1] - offsets[0]))
    lo = min(lo, len(offsets) - 2)
    span = offsets[lo + 1] - offsets[lo]
    return values[lo] + (values[lo + 1] - values[lo]) * (t - offsets[lo]) / span


# ------------------------------------------------------------------ lead times

def thresholds(events_per_replica=EVENTS_PER_REPLICA, max_replicas=MAX_REPLICAS):
    """Threshold k*events_per_replica is the load above which replica k+1 is needed (k = 1..max_replicas)."""
    if not events_per_replica > 0 or max_replicas < 1:
        raise DemoError("events per replica must be positive and max replicas at least 1")
    return [{"replicas_before": k, "replicas_after": k + 1, "events_per_second": float(k * events_per_replica)}
            for k in range(1, int(max_replicas) + 1)]


def first_crossing(offsets, values, threshold):
    """First offset whose value is >= threshold (None when it never is or the value is missing)."""
    for t, v in zip(offsets, values):
        if v is not None and v >= threshold:
            return t
    return None


def compute_lead_times(offsets, values, forecast_offsets, forecast_values, threshold_list):
    """For each threshold: first actual crossing, first forecast crossing and lead = actual - forecast.

    `forecast_offsets` are the origin offsets (the time a forecast is published). A forecast made at an origin
    predicts the load at origin + 5 min, so the published value is compared with the threshold directly.
    The resolution is the grid step: crossings are grid timestamps, not interpolated instants.
    """
    out = []
    for item in threshold_list:
        level = item["events_per_second"]
        actual = first_crossing(offsets, values, level)
        forecast = first_crossing(forecast_offsets, forecast_values, level)
        if actual is not None and forecast is not None:
            status, lead = "computed", actual - forecast
        elif actual is None and forecast is None:
            status, lead = "neither_crossed", None
        elif forecast is None:
            status, lead = "forecast_never_crossed", None
        else:
            status, lead = "actual_never_crossed", None
        out.append({**item, "actual_cross_offset_seconds": actual, "forecast_cross_offset_seconds": forecast,
                    "lead_time_seconds": lead, "status": status})
    return out


# ------------------------------------------------------------------ expected output

def check_expected(result, expected, live_required):
    """Compare a result with the expected-output file; return a list of {name, ok, detail}."""
    checks = []

    def add(name, ok, detail=""):
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    add("synthetic_data_flag", result.get("synthetic_data") is True)
    lead_spec = expected.get("lead_times", {})
    by_level = {round(t["events_per_second"], 6): t for t in result.get("lead_times", [])}
    for level in lead_spec.get("thresholds_events_per_second", []):
        entry = by_level.get(round(float(level), 6))
        if entry is None:
            add("lead_time_%g" % level, False, "no lead time entry for this threshold")
            continue
        lead = entry.get("lead_time_seconds")
        good = (entry.get("status") == lead_spec.get("required_status", "computed")
                and isinstance(lead, (int, float)) and math.isfinite(lead))
        add("lead_time_%g" % level, good, "status=%s lead=%s" % (entry.get("status"), lead))

    if not live_required:
        add("live_forecast_metric", True, "not evaluated: the run had no --live")
        return checks
    metric = expected.get("forecast_metric", {})
    stamp = expected.get("timestamp_metric", {})
    live = result.get("live") or {}
    value = live.get("value")
    add("live_forecast_present", live.get("present") is True, "metric %s" % metric.get("name", FORECAST_METRIC))
    add("live_forecast_finite", isinstance(value, (int, float)) and math.isfinite(value), "value=%r" % (value,))
    add("live_forecast_non_negative", isinstance(value, (int, float)) and math.isfinite(value) and value >= 0,
        "value=%r" % (value,))
    add("live_horizon_label", live.get("horizon_label") == metric.get("horizon_label", "5m"),
        "label=%r" % (live.get("horizon_label"),))
    age = live.get("age_seconds")
    limit = float(stamp.get("max_age_seconds", 120))
    add("live_timestamp_fresh", isinstance(age, (int, float)) and math.isfinite(age) and -5.0 <= age <= limit,
        "age=%r s, maximum %g s" % (age, limit))
    return checks


# ------------------------------------------------------------------ docker helpers

class Docker:
    """Thin wrapper around the docker CLI (injectable for tests)."""

    def run(self, args, input=None, timeout=600):
        return subprocess.run(["docker"] + list(args), capture_output=True, text=True, input=input,
                              encoding="utf-8", errors="replace", timeout=timeout)


def _mount(path):
    return "%s:/demo:ro" % Path(path).as_posix()


def pinned_image(key):
    """Read PINNED_IMAGES[key] from tests/_lib/tools.py without importing it (it needs pytest)."""
    text = (REPO_ROOT / "tests" / "_lib" / "tools.py").read_text(encoding="utf-8")
    match = re.search(r"""["']%s["']\s*:\s*["']([^"']+)["']""" % re.escape(key), text)
    if not match or match.group(1).endswith(":" + "latest"):
        raise DemoError("no pinned image %r in tests/_lib/tools.py" % key)
    return match.group(1)


def build_forecaster_image(docker, tag=DEFAULT_IMAGE):
    res = docker.run(["build", "--label", LABEL, "-t", tag, str(FORECASTER_CONTEXT)], timeout=1800)
    if res.returncode != 0:
        raise DemoError("docker build of the forecaster image failed:\n%s" % (res.stdout + res.stderr)[-3000:])
    return tag


def replay_in_image(docker, image, profile, origin_indices, horizon_seconds=HORIZON_SECONDS):
    """Run the rolling-origin replay inside `image` (no network, read-only root, repo folder mounted read-only)."""
    request = {"values": profile["values"], "step_seconds": profile["step_seconds"],
               "horizon_seconds": horizon_seconds, "origin_indices": list(origin_indices)}
    args = ["run", "--rm", "-i", "--label", LABEL, "--network", "none", "--read-only", "--tmpfs", "/tmp",
            "-v", _mount(DEMO_DIR), "--entrypoint", "python", image, DRIVER]
    res = docker.run(args, input=json.dumps(request), timeout=1800)
    if res.returncode != 0:
        raise DemoError("the replay in the forecaster image failed (exit %s):\n%s"
                        % (res.returncode, (res.stdout + res.stderr)[-3000:]))
    lines = [ln for ln in res.stdout.splitlines() if ln.strip()]
    try:
        doc = json.loads(lines[-1])
        forecasts, runtime = doc["forecasts"], doc["runtime"]
    except (IndexError, ValueError, KeyError):
        raise DemoError("unreadable output of the replay driver:\n%s" % res.stdout[-2000:]) from None
    path = str(runtime.get("module_file") or "")
    if not path.startswith("/app/"):
        raise DemoError("the replay did not use the image copy of chronos_forecaster (module at %r)" % path)
    return forecasts, runtime


def _free_port():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _http(url, data=None, timeout=10):
    req = urllib.request.Request(url, data=data.encode("utf-8") if data is not None else None,
                                 method="POST" if data is not None else "GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.status, resp.read().decode("utf-8", errors="replace")


def _wait(fn, timeout, what, sleep=time.sleep, interval=1.0):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        try:
            got = fn()
            if got:
                return got
            last = got
        except (urllib.error.URLError, OSError, ValueError) as exc:
            last = exc
        sleep(interval)
    raise DemoError("timed out after %d s waiting for %s (last: %r)" % (timeout, what, last))


def backfill_lines(profile, now, sample_seconds=SAMPLE_SECONDS):
    """Prometheus text lines of chronosml_events_published_total whose rate() equals the profile.

    The profile ends 5 s before `now`. Samples every `sample_seconds`; the counter integrates the rate.
    """
    offsets, values = profile["offsets"], profile["values"]
    total_seconds = offsets[-1]
    end = int(now) - 5
    start = end - int(total_seconds)
    counter, lines, t = 0.0, [], 0.0
    while t <= total_seconds + 1e-9:
        counter += interpolate(offsets, values, t) * sample_seconds
        lines.append('chronosml_events_published_total{topic="transactions"} %.3f %d' % (counter, (start + int(t)) * 1000))
        t += sample_seconds
    return lines


def parse_live_metrics(text):
    """Extract the forecast, its horizon label and its timestamp from the forecaster /metrics text."""
    live = {"present": False, "value": None, "horizon_label": None, "timestamp": None, "raw_value": None}
    match = re.search(r"^%s\{([^}]*)\}\s+(\S+)\s*$" % FORECAST_METRIC, text, re.M)
    stamp = re.search(r"^%s\s+(\S+)\s*$" % TIMESTAMP_METRIC, text, re.M)
    if match:
        live["present"] = True
        live["raw_value"] = match.group(2)
        label = re.search(r'horizon="([^"]*)"', match.group(1))
        live["horizon_label"] = label.group(1) if label else None
        try:
            value = float(match.group(2))
            live["value"] = value if math.isfinite(value) else None
        except ValueError:
            live["value"] = None
    if stamp:
        try:
            ts = float(stamp.group(1))
            live["timestamp"] = ts if math.isfinite(ts) else None
        except ValueError:
            live["timestamp"] = None
    return live


def run_live(docker, image, profile, timeout=180, now=time.time, sleep=time.sleep):
    """Backfill a pinned VictoriaMetrics with the profile, start the forecaster image, read its metrics.

    Everything (network, containers) is removed at the end, also on failure.
    """
    vm_image = pinned_image("victoriametrics")
    tag = uuid.uuid4().hex[:10]
    net, vm_name, fc_name = "chronosml-demo-s3-%s" % tag, "chronosml-demo-s3-vm-%s" % tag, "chronosml-demo-s3-fc-%s" % tag
    vm_port, fc_port = _free_port(), _free_port()
    created = []

    def must(args, what, **kw):
        res = docker.run(args, **kw)
        if res.returncode != 0:
            raise DemoError("%s failed:\n%s" % (what, (res.stdout + res.stderr)[-2000:]))
        return res

    try:
        must(["network", "create", "--label", LABEL, net], "docker network create")
        created.append(("network", net))
        must(["run", "-d", "--label", LABEL, "--name", vm_name, "--network", net, "-p", "127.0.0.1:%d:8428" % vm_port,
              vm_image, "-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"],
             "start of VictoriaMetrics")
        created.append(("container", vm_name))
        base = "http://127.0.0.1:%d" % vm_port
        _wait(lambda: _http(base + "/health", timeout=3)[0] == 200, 120, "VictoriaMetrics", sleep)
        status, _ = _http(base + "/api/v1/import/prometheus", "\n".join(backfill_lines(profile, now())) + "\n", timeout=60)
        if status not in (200, 204):
            raise DemoError("VictoriaMetrics refused the backfill (HTTP %s)" % status)
        _http(base + "/internal/force_flush", "", timeout=30)

        must(["run", "-d", "--label", LABEL, "--name", fc_name, "--network", net, "--read-only", "--tmpfs", "/tmp",
              "-p", "127.0.0.1:%d:8002" % fc_port, "-e", "VM_URL=http://%s:8428" % vm_name,
              "-e", "FORECAST_REFRESH_SECONDS=2", image], "start of the forecaster")
        created.append(("container", fc_name))
        fc = "http://127.0.0.1:%d" % fc_port

        def published():
            live = parse_live_metrics(_http(fc + "/metrics", timeout=5)[1])
            return live if live["present"] and live["timestamp"] is not None else None

        live = _wait(published, timeout, "the first published forecast", sleep)
        live["age_seconds"] = now() - live["timestamp"]
        logs = docker.run(["logs", fc_name], timeout=120)
        match = re.search(r"model=(\w+)", (logs.stdout or "") + (logs.stderr or ""))
        live["model"] = match.group(1) if match else None
        live.update({"metric": FORECAST_METRIC, "timestamp_metric": TIMESTAMP_METRIC, "image": image,
                     "victoriametrics_image": vm_image})
        return live
    finally:
        for kind, name in reversed(created):
            docker.run(["rm", "-f", "-v", name] if kind == "container" else ["network", "rm", name], timeout=120)


# ------------------------------------------------------------------ output

def next_scenario_id(output_root, now=None):
    now = now or datetime.now(timezone.utc)
    prefix = "SC3-%s-" % now.strftime("%Y%m%d")
    highest = 0
    root = Path(output_root)
    if root.is_dir():
        for child in root.iterdir():
            if SCENARIO_ID_RE.match(child.name) and child.name.startswith(prefix):
                highest = max(highest, int(child.name[len(prefix):]))
    return "%s%02d" % (prefix, highest + 1)


def _fmt(value):
    return "n/a" if value is None else ("%g" % value)


def render_markdown(result):
    cfg = result["profile"]
    lines = [
        "# Scenario 3 forecast lead time: %s" % result["id"], "",
        "> %s" % SYNTHETIC_NOTE, "",
        "- Mode: %s" % ("replay + live forecaster" if result["live"] else "replay only"),
        "- Forecaster image: `%s` (module `%s`, python %s, statsmodels %s)" % (
            result["replay"]["image"], result["replay"]["runtime"].get("module_file"),
            result["replay"]["runtime"].get("python"), result["replay"]["runtime"].get("statsmodels")),
        "- Profile: base %g events/s, peak %g events/s (x%g), step %d s, warm-up %s s, noise %g %%, seed %d" % (
            cfg["base_rps"], cfg["peak_rps"], cfg["peak_factor"], cfg["step_seconds"], cfg["warmup_seconds"],
            cfg["noise_pct"], cfg["seed"]),
        "- Origins replayed: %d (models: %s)" % (len(result["forecasts"]), ", ".join(
            "%s x%d" % (m, n) for m, n in sorted(result["model_counts"].items())) or "none"),
        "- Ramp starts at offset %g s; offsets are seconds from the start of the series." % cfg["phases"]["ramp_start"],
        "", "## Lead times", "",
        "Lead = actual crossing - forecast crossing (seconds; positive: the forecast was early, negative: late).",
        "Resolution: one grid step (%d s)." % cfg["step_seconds"], "",
        "| Threshold (events/s) | Replicas | Actual crossing (s) | Forecast crossing (s) | Lead (s) | Status |",
        "|---|---|---|---|---|---|",
    ]
    for t in result["lead_times"]:
        lines.append("| %g | %d -> %d | %s | %s | %s | %s |" % (
            t["events_per_second"], t["replicas_before"], t["replicas_after"],
            _fmt(t["actual_cross_offset_seconds"]), _fmt(t["forecast_cross_offset_seconds"]),
            _fmt(t["lead_time_seconds"]), t["status"]))
    lines += ["", "## Live forecaster", ""]
    live = result["live"]
    if live:
        lines += ["- Metric: `%s{horizon=\"%s\"}` = %s" % (FORECAST_METRIC, live["horizon_label"], live["raw_value"]),
                  "- Timestamp (`%s`): %s, age at read %s s" % (TIMESTAMP_METRIC, live["timestamp"],
                                                              _fmt(live.get("age_seconds"))),
                  "- Model used by the service: %s" % live.get("model")]
    else:
        lines.append("Not run (use `--live`).")
    lines += ["", "## Expected-output check (`%s`)" % result["expected_file"], "",
              "Verdict of the check: **%s**" % ("ok" if result["check_passed"] else "failed"), "",
              "| Check | Result | Detail |", "|---|---|---|"]
    for c in result["checks"]:
        lines.append("| %s | %s | %s |" % (c["name"], "ok" if c["ok"] else "FAILED", c["detail"]))
    lines += ["", "## Environment", ""]
    for key, value in result["environment"].items():
        lines.append("- %s: %s" % (key, value))
    lines += ["", "Copy values into `docs/evidence/scenario-3-predictive-scaling.md` by hand, only from a real run.", ""]
    return "\n".join(lines)


def _environment(docker, image, start):
    def out(args):
        try:
            res = docker.run(args, timeout=60)
            return res.stdout.strip() if res.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    sha = None
    try:
        res = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
        sha = res.stdout.strip() if res.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "os": platform.platform(),
            "python": platform.python_version(), "docker_server": out(["version", "--format", "{{.Server.Version}}"]),
            "image_id": out(["image", "inspect", "--format", "{{.Id}}", image]), "git_sha": sha}


def run(cfg, docker=None, now=None):
    """Build, replay, compute and check. Returns the result document."""
    docker = docker or Docker()
    start = now or datetime.now(timezone.utc)
    profile = build_profile(cfg["base_rps"], cfg["peak_factor"], cfg["warmup_seconds"], cfg["base_seconds"],
                            cfg["ramp_seconds"], cfg["hold_seconds"], cfg["down_seconds"], cfg["step_seconds"],
                            cfg["noise_pct"], cfg["seed"])
    count = len(profile["values"])
    first = cfg["min_history"] - 1
    if first < 1 or first >= count:
        raise DemoError("--min-history must be between 2 and the number of samples (%d)" % count)
    expected = json.loads(Path(cfg["expected"]).read_text(encoding="utf-8"))
    image = cfg["image"] or build_forecaster_image(docker)
    origins = list(range(first, count))
    forecasts, runtime = replay_in_image(docker, image, profile, origins)
    offsets = profile["offsets"]
    for f in forecasts:
        f["origin_offset_seconds"] = offsets[f["index"]]
        f["target_offset_seconds"] = offsets[f["index"]] + HORIZON_SECONDS
    leads = compute_lead_times(offsets, profile["values"], [f["origin_offset_seconds"] for f in forecasts],
                               [f["value"] for f in forecasts], thresholds(cfg["events_per_replica"], cfg["max_replicas"]))
    live = run_live(docker, image, profile, timeout=cfg["live_timeout"]) if cfg["live"] else None
    counts = {}
    for f in forecasts:
        counts[f["model"] or "failed"] = counts.get(f["model"] or "failed", 0) + 1
    result = {
        "schema": "chronosml-scenario3-forecast-lead/1",
        "synthetic_data": True, "note": SYNTHETIC_NOTE,
        "horizon_seconds": HORIZON_SECONDS,
        "events_per_replica": float(cfg["events_per_replica"]), "max_replicas": int(cfg["max_replicas"]),
        "profile": {**{k: profile[k] for k in ("base_rps", "peak_rps", "peak_factor", "step_seconds", "phases",
                                                "noise_pct", "seed", "aligned_with")},
                    "warmup_seconds": cfg["warmup_seconds"]},
        "series": {"offsets_seconds": offsets, "values_events_per_second": profile["values"]},
        "replay": {"image": image, "runtime": runtime, "min_history_points": cfg["min_history"],
                   "origin_indices": origins},
        "forecasts": forecasts, "model_counts": counts,
        "lead_times": leads, "live": live,
        "expected_file": str(Path(cfg["expected"]).name),
        "environment": _environment(docker, image, start),
    }
    result["checks"] = check_expected(result, expected, live_required=bool(cfg["live"]))
    result["check_passed"] = all(c["ok"] for c in result["checks"])
    return result


def write_outputs(result, out_dir):
    out_dir.mkdir(parents=True, exist_ok=False)
    try:
        text = json.dumps(result, indent=2, allow_nan=False) + "\n"
    except ValueError as exc:
        raise DemoError("the result holds a non-finite number: %s" % exc) from None
    (out_dir / "forecast-lead.json").write_text(text, encoding="utf-8")
    (out_dir / "forecast-lead.md").write_text(render_markdown(result), encoding="utf-8")


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--live", action="store_true", help="also backfill a pinned VictoriaMetrics and read the real forecaster")
    p.add_argument("--image", default=None, help="forecaster image (default: build application/forecaster as %s)" % DEFAULT_IMAGE)
    p.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    p.add_argument("--expected", default=str(DEFAULT_EXPECTED))
    p.add_argument("--id", default=None, help="scenario id SC3-YYYYMMDD-NN (default: next free number of today)")
    p.add_argument("--base-rps", type=float, default=50.0)
    p.add_argument("--peak-factor", type=float, default=10.0)
    p.add_argument("--warmup-seconds", type=int, default=1800)
    p.add_argument("--base-seconds", type=int, default=120)
    p.add_argument("--ramp-seconds", type=int, default=30)
    p.add_argument("--hold-seconds", type=int, default=180)
    p.add_argument("--down-seconds", type=int, default=60)
    p.add_argument("--step-seconds", type=int, default=30)
    p.add_argument("--noise-pct", type=float, default=2.0)
    p.add_argument("--seed", type=int, default=91)
    p.add_argument("--min-history", type=int, default=10, help="samples before the first forecast origin")
    p.add_argument("--events-per-replica", type=float, default=EVENTS_PER_REPLICA)
    p.add_argument("--max-replicas", type=int, default=MAX_REPLICAS)
    p.add_argument("--live-timeout", type=int, default=180)
    return p.parse_args(argv)


def main(argv=None, docker=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    cfg = {k: getattr(args, k.replace("-", "_")) for k in (
        "live", "image", "expected", "base_rps", "peak_factor", "warmup_seconds", "base_seconds", "ramp_seconds",
        "hold_seconds", "down_seconds", "step_seconds", "noise_pct", "seed", "min_history", "events_per_replica",
        "max_replicas", "live_timeout")}
    try:
        root = Path(args.output_dir).resolve()
        evidence = (REPO_ROOT / "docs").resolve()
        if root == evidence or evidence in root.parents:
            raise DemoError("generated output must not go under docs/ (docs/evidence keeps its templates); use reports/")
        scenario_id = args.id or next_scenario_id(root)
        if not SCENARIO_ID_RE.match(scenario_id):
            raise DemoError("--id must look like SC3-YYYYMMDD-NN, got %r" % scenario_id)
        result = run(cfg, docker)
        result["id"] = scenario_id
        write_outputs(result, root / scenario_id)
    except (DemoError, OSError, subprocess.TimeoutExpired) as exc:
        print("scenario3_forecast: %s" % exc, file=sys.stderr)
        return 2
    print("scenario 3 forecast lead written to %s" % (root / scenario_id))
    for t in result["lead_times"]:
        print("threshold %g events/s: lead %s s (%s)" % (t["events_per_second"], _fmt(t["lead_time_seconds"]), t["status"]))
    for c in result["checks"]:
        if not c["ok"]:
            print("expected-output check FAILED: %s (%s)" % (c["name"], c["detail"]), file=sys.stderr)
    return 0 if result["check_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
