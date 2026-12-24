"""Scenario 2 demo: drift detection, retraining, evaluation and gated promotion (project.txt section 5 scenario 2).

All data is SYNTHETIC (data/generate_dataset.py). Nothing here is a measurement of a real system: every metric,
drift score and gate result is computed by the code of the repository during the run and reported as computed,
whatever it is. The candidate may be promoted or rejected; both are valid outcomes of the scenario.

What it does (the host needs Python 3 standard library and Docker; all ML code runs in the runner image,
mlops/runner/Dockerfile):
1. Builds the runner image (or uses --image) and starts one runner container.
2. Generates the SYNTHETIC data in the container: the reference dataset (normal profile), a seasonal window
   (a new LEGITIMATE profile, ADR-0017) used as the current window, and the retraining data (reference + seasonal).
3. Ensures a champion exists: when the registry has none, runs the retraining flow on the reference data (bootstrap).
4. Runs the drift flow (chronosml-drift-check): EvidentlyAI drift report on reference versus current window. When
   drift is detected and there is no data-quality alert, the flow runs the retraining flow (chronosml-retrain): the
   candidate and the champion are scored on the same test set, then the data, model, signature and approval gates run.
   The alias champion moves only when the criteria and the approval pass.
5. Runs models/evaluation/report.py (champion versus candidate on the test set of the retraining run).
6. Writes the evidence bundle reports/scenarios/SC2-YYYYMMDD-NN/ and checks it with
   mlops/demo/check_expected.py against mlops/demo/expected/scenario2.expected.json.

Modes
  local  sqlite MLflow, ephemeral Prefect, and a pinned VictoriaMetrics container (PINNED_IMAGES['victoriametrics']
         of tests/_lib/tools.py) whose URL is passed to the approval step as VM_URL (incident freeze, ADR-0019).
  stack  the Compose services MLflow, Prefect and VictoriaMetrics (docker compose --profile ui up -d --wait ...),
         reached from the runner container on the Docker network chronosml.

Exit codes: 0 the expected-output check passed, 1 it failed (the bundle is still written), 2 usage or tooling error.

    python mlops/demo/scenario2.py --mode local
    python mlops/demo/scenario2.py --mode stack
    python mlops/demo/scenario2.py --mode local --dry-run     # print the commands, run nothing
"""
import argparse
import csv
import io
import json
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve()
DEMO_DIR = SCRIPT.parent
REPO_ROOT = SCRIPT.parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "reports" / "scenarios"
DEFAULT_EXPECTED = DEMO_DIR / "expected" / "scenario2.expected.json"
DEFAULT_IMAGE = "chronosml-demo/runner:local"
RUNNER_DOCKERFILE = "mlops/runner/Dockerfile"
LABEL = "chronosml-demo=scenario2"
SCENARIO_ID_RE = re.compile(r"^SC2-[0-9]{8}-[0-9]{2}$")
RESULT_PREFIX = "CHRONOSML_RESULT "
SNAPSHOT_PREFIX = "SNAPSHOT "
MODES = ("local", "stack")
MODEL_NAME = "chronosml-fraud"
ALIAS = "champion"
METRICS = ("pr_auc", "recall", "precision")
GATES = ("cleanlab", "modelscan", "cosign-sign", "verify")
SYNTHETIC_NOTE = ("SYNTHETIC demo data. The numbers are computed by the code of this repository during the run, on this "
                  "machine only. They are not real-world performance and not a guarantee.")

# Paths inside the runner container.
WORK = "/work"
KEY = WORK + "/keys/cosign.key"
PUB = WORK + "/keys/cosign.pub"
POLICY = WORK + "/keys/policy-key.yaml"
PARAMS = WORK + "/params.yaml"
DATA = WORK + "/data"
REPORTS = "/app/reports"

# The demo XGBoost parameters: a small model is enough for the SYNTHETIC data and keeps the run short.
DEMO_PARAMS = ("objective: binary:logistic\nmax_depth: 3\neta: 0.3\nn_estimators: 20\nscale_pos_weight: auto\n"
               "eval_metric: aucpr\ntree_method: hist\nnthread: 1\n")

POLICY_SCRIPT = (
    "import yaml\n"
    "p = yaml.safe_load(open('/app/security/policy/promotion.yaml', encoding='utf-8'))\n"
    "p['signature']['allowed_modes'] = ['key']\n"
    "open('%s', 'w', encoding='utf-8').write(yaml.safe_dump(p))\n" % POLICY)

HEALTH_SCRIPT = "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=3)"

MLFLOW_SNAPSHOT = """
import json, os
from mlflow import MlflowClient
client = MlflowClient(tracking_uri=os.environ['MLFLOW_TRACKING_URI'])
name = 'chronosml-fraud'
errors, versions, champion = [], {}, None
try:
    for mv in client.search_model_versions("name='%s'" % name):
        versions[str(mv.version)] = {'tags': dict(mv.tags), 'aliases': sorted(getattr(mv, 'aliases', []) or []),
                                     'run_id': mv.run_id, 'creation_timestamp_ms': mv.creation_timestamp}
except Exception as exc:
    errors.append('search_model_versions: %s' % exc)
try:
    champion = str(client.get_model_version_by_alias(name, 'champion').version)
except Exception as exc:
    text = str(exc).lower()
    if not ('alias' in text and 'not found' in text) and getattr(exc, 'error_code', None) != 'RESOURCE_DOES_NOT_EXIST':
        errors.append('champion lookup: %s' % exc)
print('SNAPSHOT ' + json.dumps({'versions': versions, 'champion': champion, 'errors': errors}))
"""

PREFECT_SNAPSHOT = """
import asyncio, json, sys
from prefect import get_client
ids = set(sys.argv[1:])

async def main():
    async with get_client() as client:
        flows = {str(f.id): f.name for f in await client.read_flows()}
        runs = [r for r in await client.read_flow_runs() if str(r.id) in ids]
        tasks = [t for t in await client.read_task_runs() if str(t.flow_run_id) in ids]
        print('SNAPSHOT ' + json.dumps({
            'flow_runs': [{'id': str(r.id), 'name': flows.get(str(r.flow_id)), 'state_type': r.state.type.value,
                           'state': r.state.name} for r in runs],
            'task_runs': [{'name': t.name, 'flow_run_id': str(t.flow_run_id), 'state_type': t.state.type.value,
                           'state': t.state.name, 'run_count': t.run_count} for t in tasks]}))

asyncio.run(main())
"""


class DemoError(Exception):
    """A tooling or input problem (exit code 2)."""


# ------------------------------------------------------------------ helpers

class Docker:
    """Thin wrapper around the docker CLI (injectable for tests). `env` entries are added to the environment."""

    def run(self, args, input=None, timeout=600, env=None, cwd=None):
        import os

        merged = None
        if env:
            merged = dict(os.environ)
            merged.update(env)
        return subprocess.run(["docker"] + list(args), capture_output=True, text=True, input=input,
                              encoding="utf-8", errors="replace", timeout=timeout, env=merged, cwd=cwd)


def quote(arg):
    """Readable quoting of one argument for the printed commands."""
    arg = str(arg)
    if arg and re.fullmatch(r"[A-Za-z0-9_@%+=:,./\\<>\-]+", arg):
        return arg
    return '"' + arg.replace('"', '\\"') + '"'


def command_line(argv):
    return " ".join(quote(a) for a in argv)


def _posix(path):
    return Path(path).as_posix()


def pinned_image(key):
    """Read PINNED_IMAGES[key] from tests/_lib/tools.py without importing it (it needs pytest)."""
    text = (REPO_ROOT / "tests" / "_lib" / "tools.py").read_text(encoding="utf-8")
    match = re.search(r"""["']%s["']\s*:\s*["']([^"']+)["']""" % re.escape(key), text)
    if not match or match.group(1).endswith(":" + "latest"):
        raise DemoError("no pinned image %r in tests/_lib/tools.py" % key)
    return match.group(1)


def _checker():
    """Import check_expected.py (same folder); it is also the CLI that checks a bundle."""
    if str(DEMO_DIR) not in sys.path:
        sys.path.insert(0, str(DEMO_DIR))
    import check_expected  # noqa: PLC0415 - sibling module, imported when needed

    return check_expected


def next_scenario_id(output_root, now=None):
    now = now or datetime.now(timezone.utc)
    prefix = "SC2-%s-" % now.strftime("%Y%m%d")
    highest = 0
    root = Path(output_root)
    if root.is_dir():
        for child in root.iterdir():
            if SCENARIO_ID_RE.match(child.name) and child.name.startswith(prefix):
                highest = max(highest, int(child.name[len(prefix):]))
    return "%s%02d" % (prefix, highest + 1)


# ------------------------------------------------------------------ command builders

def build_command(image):
    """Build the runner image from the repository root (run it with cwd = repository root)."""
    return ["docker", "build", "--label", LABEL, "-f", RUNNER_DOCKERFILE, "-t", image, "."]


def runner_run_command(cfg, names, work, vm_url):
    """Start the long-lived runner container. COSIGN_PASSWORD is inherited from the environment of the caller."""
    cmd = ["docker", "run", "-d", "--label", LABEL, "--name", names["runner"], "--network", names["network"],
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
           "-e", "PREFECT_HOME=/tmp/prefect", "-e", "MLFLOW_TRACKING_URI=" + cfg["mlflow_uri"],
           "-e", "VM_URL=" + vm_url, "-e", "COSIGN_PASSWORD"]
    if cfg["mode"] == "local":
        cmd += ["-e", "MLFLOW_ARTIFACT_ROOT=/tmp/mlartifacts"]
    else:
        cmd += ["-e", "PREFECT_API_URL=" + cfg["prefect_api"]]
    cmd += ["-v", "%s:%s:rw" % (_posix(work), WORK), "-v", "%s:%s:rw" % (_posix(Path(work) / "reports"), REPORTS),
            cfg["image"], "sleep", "infinity"]
    return cmd


def vm_run_command(names, image):
    return ["docker", "run", "-d", "--label", LABEL, "--name", names["vm"], "--network", names["network"], image,
            "-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"]


def exec_command(names, argv):
    return ["docker", "exec", names["runner"]] + list(argv)


def generate_argv(cfg, out_name, rows, seed, profile):
    return ["python", "data/generate_dataset.py", "--rows", str(rows), "--seed", str(seed), "--fraud-rate",
            str(cfg["fraud_rate"]), "--profile", profile, "--out", "%s/%s" % (DATA, out_name)]


COMBINE_ARGV = ["sh", "-c", "cp %(d)s/recent.csv %(d)s/retrain.csv && "
                            "tail -n +2 %(d)s/seasonal.csv >> %(d)s/retrain.csv" % {"d": DATA}]
KEYS_ARGV = ["sh", "-c", "cd %s/keys && cosign generate-key-pair" % WORK]
POLICY_ARGV = ["python", "-c", POLICY_SCRIPT]
SNAPSHOT_ARGV = ["python", "-c", MLFLOW_SNAPSHOT]


def _flow_options(cfg):
    options = ["--cosign-mode", "key", "--cosign-key", KEY, "--cosign-public-key", PUB, "--approval-policy", POLICY]
    if cfg["params"] == "demo":
        options = ["--params-path", PARAMS] + options
    return options


def retrain_argv(cfg, data_file, data_version=None):
    argv = ["python", "-m", "mlops.flows.retrain_flow", "--data-path", "%s/%s" % (DATA, data_file),
            "--seed", str(cfg["seed"])] + _flow_options(cfg)
    if data_version:
        argv += ["--data-version", data_version]
    return argv


def drift_flow_argv(cfg):
    return ["python", "-m", "mlops.flows.drift_flow", "--reference-path", DATA + "/clean.csv",
            "--current-path", DATA + "/current_seasonal.csv", "--retrain-data-path", DATA + "/retrain.csv",
            "--seed", str(cfg["seed"])] + _flow_options(cfg)


def prefect_snapshot_argv(run_ids):
    return ["python", "-c", PREFECT_SNAPSHOT] + list(run_ids)


def eval_report_argv(scenario_id, run_id, threshold, data_version):
    work = "%s/pipeline/%s" % (REPORTS, run_id)
    argv = ["python", "models/evaluation/report.py", "--model", work + "/champion", "--candidate", work + "/model",
            "--test", work + "/data/test.csv", "--threshold", "%g" % threshold, "--id", scenario_id,
            "--out-root", REPORTS + "/model-eval"]
    if data_version:
        argv += ["--data-version", data_version]
    return argv


def rollout_text(decision, before, after, candidate):
    """The text of rollout-command.txt: how the inference API gets onto the new champion."""
    lines = ["Rolling the inference API onto the champion of this run (SYNTHETIC demo)", ""]
    if decision == "promoted":
        lines.append("The alias %s moved from version %s to version %s: the inference API must load it." % (
            ALIAS, before, after))
    else:
        lines.append("The decision is %s: the alias %s stays on version %s%s. No rollout is needed; the commands "
                     "below are the ones to use after a promotion." % (
                         decision, ALIAS, after, "" if candidate is None else
                         " (candidate version %s is not the champion)" % candidate))
    lines += [
        "",
        "Compose (the service reads MODEL_URI=models:/%s@%s at start, CONTRACT section 7; set it in .env):" % (
            MODEL_NAME, ALIAS),
        "  " + _checker().COMPOSE_ROLLOUT,
        "  curl -s http://127.0.0.1:8000/ready    # model_version must be the new champion",
        "",
        "Kubernetes (Argo Rollouts canary, the Engineer 1 procedure of "
        "docs/runbooks/scenario-2-progressive-model-rollout.md, section Platform steps):",
        "  1. commit the new image tag or model version to gitops/envs/local/values-inference-api.yaml (the CI deploy job does it)",
        "  2. argocd app get chronosml-inference-api",
        "  3. kubectl argo rollouts get rollout inference-api -n chronosml-app --watch",
        "  4. kubectl get analysisrun -n chronosml-app",
        "Abort: kubectl argo rollouts abort inference-api -n chronosml-app. Rollback: docs/runbooks/upgrade-rollback.md.",
        ""]
    return "\n".join(lines)


# ------------------------------------------------------------------ dry run

def plan(cfg, names=None, work="<work dir>"):
    """The ordered commands of a run, with placeholders for the values known only at run time."""
    names = names or {"network": "<network>" if cfg["mode"] == "local" else cfg["network"],
                      "runner": "<runner container>", "vm": "<victoriametrics container>"}
    vm_url = "http://%s:8428" % names["vm"] if cfg["mode"] == "local" else cfg["vm_url"]
    lines = ["# scenario 2, mode %s: commands that a run executes (nothing is executed now)" % cfg["mode"]]
    if not cfg["image_given"]:
        lines.append("# from the repository root:")
        lines.append(command_line(build_command(cfg["image"])))
    if cfg["mode"] == "local":
        lines.append(command_line(["docker", "network", "create", "--label", LABEL, names["network"]]))
        lines.append(command_line(vm_run_command(names, pinned_image("victoriametrics"))))
    else:
        lines.append("# prerequisite: docker compose --profile ui up -d --wait mlflow prefect victoriametrics")
        lines.append(command_line(["docker", "network", "inspect", names["network"]]))
    lines.append("# COSIGN_PASSWORD is generated at run time and passed through the environment")
    lines.append(command_line(runner_run_command(cfg, names, work, vm_url)))
    steps = [
        KEYS_ARGV, POLICY_ARGV,
        generate_argv(cfg, "clean.csv", cfg["rows"], cfg["seed"], "normal"),
        generate_argv(cfg, "recent.csv", cfg["recent_rows"], cfg["seed"] + 1, "normal"),
        generate_argv(cfg, "seasonal.csv", cfg["seasonal_rows"], cfg["seed"] + 2, "seasonal"),
        generate_argv(cfg, "current_seasonal.csv", cfg["current_rows"], cfg["seed"] + 3, "seasonal"),
        COMBINE_ARGV,
        ["# bootstrap, only when the registry has no champion:"],
        retrain_argv(cfg, "clean.csv", "scenario2-bootstrap"),
        ["# drift check on the seasonal window, then the retraining flow when drift is detected:"],
        drift_flow_argv(cfg),
        prefect_snapshot_argv(["<flow run ids>"]),
        eval_report_argv("SC2-YYYYMMDD-NN", "<retraining run id>", 0.5, "sha256:<dataset sha256>"),
    ]
    for argv in steps:
        if argv[0].startswith("#"):
            lines.append(argv[0])
        elif argv[:2] == ["python", "-c"]:
            lines.append(command_line(exec_command(names, [argv[0], argv[1], "<script %s>" % _script_name(argv[2])]
                                                   + argv[3:])))
        else:
            lines.append(command_line(exec_command(names, argv)))
    lines.append(command_line(exec_command(names, ["python", "-c", "<script mlflow-snapshot>"]))
                 + "    # alias before and after")
    lines.append("python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN")
    lines.append("# if the candidate was promoted, roll the inference API onto the new champion:")
    lines.append("#   Compose:    " + _checker().COMPOSE_ROLLOUT)
    lines.append("#   Kubernetes: kubectl argo rollouts get rollout inference-api -n chronosml-app --watch "
                 "(procedure: docs/runbooks/scenario-2-progressive-model-rollout.md)")
    lines.append("# cleanup")
    lines.append(command_line(["docker", "rm", "-f", "-v", names["runner"]]))
    if cfg["mode"] == "local":
        lines.append(command_line(["docker", "rm", "-f", "-v", names["vm"]]))
        lines.append(command_line(["docker", "network", "rm", names["network"]]))
    return lines


def _script_name(script):
    return {POLICY_SCRIPT: "policy-copy", MLFLOW_SNAPSHOT: "mlflow-snapshot",
            PREFECT_SNAPSHOT: "prefect-snapshot"}.get(script, "inline")


# ------------------------------------------------------------------ execution

def _short(argv):
    """The argv for the record of commands: inline Python scripts are replaced by their name."""
    return [("<script %s>" % _script_name(a)) if a in (POLICY_SCRIPT, MLFLOW_SNAPSHOT, PREFECT_SNAPSHOT) else a
            for a in argv]


class Session:
    """The Docker resources of one run. close() removes all of them, also after a failure."""

    def __init__(self, cfg, docker, work, clock=time.monotonic, sleep=time.sleep):
        tag = uuid.uuid4().hex[:10]
        self.cfg, self.docker, self.work = cfg, docker, Path(work)
        self.names = {"runner": "chronosml-demo-s2-run-%s" % tag, "vm": "chronosml-demo-s2-vm-%s" % tag,
                      "network": "chronosml-demo-s2-%s" % tag if cfg["mode"] == "local" else cfg["network"]}
        self.password = secrets.token_hex(16)
        self.commands = []
        self.created = []
        self.clock, self.sleep = clock, sleep

    def docker_run(self, argv, what, check=True, input=None, timeout=600, cwd=None, env=None):
        """Run a command given as ['docker', ...]; record it; raise DemoError on failure when `check`."""
        self.commands.append(command_line(_short(argv)))
        res = self.docker.run(argv[1:], input=input, timeout=timeout, env=env, cwd=cwd)
        if check and res.returncode != 0:
            raise DemoError("%s failed (exit %s):\n%s" % (what, res.returncode, ((res.stdout or "") + (res.stderr or ""))[-3000:]))
        return res

    def exec(self, argv, what, check=True, timeout=1800):
        return self.docker_run(exec_command(self.names, argv), what, check=check, timeout=timeout)

    def start(self, vm_url):
        if self.cfg["mode"] == "local":
            self.docker_run(["docker", "network", "create", "--label", LABEL, self.names["network"]], "docker network create")
            self.created.append(("network", self.names["network"]))
            self.docker_run(vm_run_command(self.names, pinned_image("victoriametrics")), "start of VictoriaMetrics")
            self.created.append(("container", self.names["vm"]))
        else:
            res = self.docker_run(["docker", "network", "inspect", self.names["network"]], "network check", check=False)
            if res.returncode != 0:
                raise DemoError("the Docker network %s does not exist. Start the stack first: "
                                "docker compose --profile ui up -d --wait mlflow prefect victoriametrics"
                                % self.names["network"])
        for sub in ("data", "keys", "reports"):
            (self.work / sub).mkdir(parents=True, exist_ok=True)
        for folder in (self.work, self.work / "data", self.work / "keys", self.work / "reports"):
            folder.chmod(0o777)  # the image runs as uid 10001
        if self.cfg["params"] == "demo":
            (self.work / "params.yaml").write_text(DEMO_PARAMS, encoding="utf-8")
            (self.work / "params.yaml").chmod(0o644)
        self.created.append(("container", self.names["runner"]))
        self.docker_run(runner_run_command(self.cfg, self.names, self.work, vm_url), "start of the runner container",
                        env={"COSIGN_PASSWORD": self.password})

    def wait_http(self, url, what, timeout=180):
        deadline = self.clock() + timeout
        last = None
        while self.clock() < deadline:
            res = self.exec(["python", "-c", HEALTH_SCRIPT, url], what, check=False, timeout=60)
            if res.returncode == 0:
                return
            last = ((res.stdout or "") + (res.stderr or "")).strip().splitlines()[-1:]
            self.sleep(2)
        raise DemoError("timed out after %d s waiting for %s at %s (last: %s)" % (timeout, what, url, last))

    def close(self):
        """Remove the containers and the network, then the work folder."""
        if self.created or self.work.exists():
            try:  # files made by uid 10001 must be removable by the host user
                if ("container", self.names["runner"]) in self.created:
                    self.docker.run(["exec", self.names["runner"], "chmod", "-R", "a+rwX", WORK, REPORTS], timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for kind, name in reversed(self.created):
            try:
                self.docker.run(["rm", "-f", "-v", name] if kind == "container" else ["network", "rm", name], timeout=120)
            except (OSError, subprocess.TimeoutExpired):
                pass
        self.created = []


def _lines(res, prefix):
    return [ln for ln in ((res.stdout or "") + "\n" + (res.stderr or "")).splitlines() if ln.startswith(prefix)]


def parse_prefixed_json(res, prefix, what):
    """The JSON after the last line starting with `prefix` in the output of a command."""
    lines = _lines(res, prefix)
    if not lines:
        raise DemoError("no result line from %s (exit %s):\n%s" % (
            what, res.returncode, ((res.stdout or "") + (res.stderr or ""))[-3000:]))
    try:
        return json.loads(lines[-1][len(prefix):])
    except ValueError as exc:
        raise DemoError("unreadable result line from %s: %s" % (what, exc)) from None


def snapshot_mlflow(session):
    res = session.exec(SNAPSHOT_ARGV, "MLflow snapshot", timeout=300)
    data = parse_prefixed_json(res, SNAPSHOT_PREFIX, "the MLflow snapshot")
    if data.get("errors"):
        raise DemoError("cannot read the MLflow registry: %s" % "; ".join(data["errors"]))
    return data


def run_flow(session, argv, what):
    """Run a flow CLI in the runner and return its CHRONOSML_RESULT summary (the flow ended Completed)."""
    res = session.exec(argv, what, check=False, timeout=3600)
    summary = parse_prefixed_json(res, RESULT_PREFIX, what)
    if res.returncode != 0 or summary.get("state") != "Completed":
        raise DemoError("%s did not complete: state %s (exit %s)\n%s" % (
            what, summary.get("state"), res.returncode, str(summary.get("error", ""))[-2000:]))
    return summary


# ------------------------------------------------------------------ evidence

def metric_rows(evaluation):
    """[{metric, champion, candidate, delta}] from the promotion evaluation of the retraining run."""
    cand = (evaluation or {}).get("candidate_metrics") or {}
    champ = (evaluation or {}).get("champion_metrics") or {}
    rows = []
    for metric in METRICS:
        c, k = cand.get(metric), champ.get(metric)
        both = isinstance(c, (int, float)) and isinstance(k, (int, float))
        rows.append({"metric": metric, "champion": k, "candidate": c, "delta": (c - k) if both else None})
    return rows


def metric_csv(rows):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(["metric", "champion", "candidate", "delta"])
    for row in rows:
        writer.writerow([row["metric"]] + ["" if row[k] is None else repr(row[k]) for k in ("champion", "candidate", "delta")])
    return out.getvalue()


def _f(value):
    return "n/a" if value is None else ("%.4f" % value if isinstance(value, float) else str(value))


def render_markdown(result):
    lines = [
        "# Scenario 2 run %s" % result["id"], "",
        "> %s" % SYNTHETIC_NOTE, "",
        "- Mode: %s" % result["mode"],
        "- Runner image: `%s`" % result["runner_image"],
        "- Decision: **%s** (champion alias %s -> %s, candidate version %s)" % (
            result["decision"], result["alias_before"], result["alias_after"], result["candidate_version"]),
        "- Reasons: %s" % ("; ".join(result["reasons"]) or "none"),
        "- Drift detected: %s, data-quality alerts: %s, share of drifted columns: %s" % (
            result["drift_detected"], result["drift"]["data_quality_alerts"], _f(result["drift"].get("share_drifted_columns"))),
        "- Prefect flow runs: drift check `%s` (%s), retraining `%s` (%s)%s" % (
            result["drift"]["flow_run_id"], result["drift"]["state"], result["retrain"]["flow_run_id"],
            result["retrain"]["state"], "" if not result["bootstrap"]["ran"] else ", bootstrap `%s`" % result["bootstrap"]["flow_run_id"]),
        "- Data: reference %d rows (champion training and drift reference), retraining data %d recent normal rows + %d "
        "seasonal rows (disjoint from the reference), current window %d seasonal rows, fraud rate %g "
        "(SYNTHETIC; seeds %d, %d, %d, %d)" % (
            result["data"]["reference_rows"], result["data"]["recent_rows"], result["data"]["seasonal_rows"],
            result["data"]["current_rows"], result["data"]["fraud_rate"], result["data"]["seed"],
            result["data"]["seed"] + 1, result["data"]["seed"] + 2, result["data"]["seed"] + 3),
        "", "## Metric comparison (candidate and champion on the same test set)", "",
        "| Metric | Champion | Candidate | Delta |", "|---|---|---|---|"]
    for row in result["metric_comparison"]:
        lines.append("| %s | %s | %s | %s |" % (row["metric"], _f(row["champion"]), _f(row["candidate"]), _f(row["delta"])))
    lines += ["", "Criteria (`mlops/promotion/criteria.yaml`):", "", "| Check | Value | Threshold | Passed |", "|---|---|---|---|"]
    for check in result["criteria_checks"]:
        lines.append("| %s | %s | %s | %s |" % (check.get("name"), _f(check.get("value")), _f(check.get("threshold")), check.get("passed")))
    lines += ["", "## Rolling the inference API onto the new champion", "", "```", result["rollout"]["text"].rstrip(), "```",
              "", "## Expected-output check (`%s`)" % result["expected_file"], "",
              "Verdict of the check: **%s**" % ("ok" if result["check_passed"] else "failed"), "",
              "| Check | Result | Detail |", "|---|---|---|"]
    for c in result["checks"]:
        lines.append("| %s | %s | %s |" % (c["name"], "ok" if c["ok"] else "FAILED", str(c["detail"]).replace("|", "/")))
    lines += ["", "## Environment", ""]
    for key, value in result["environment"].items():
        lines.append("- %s: %s" % (key, value))
    lines += ["", "Copy values into `docs/evidence/scenario-2-drift-retraining.md` by hand, only from a real run.", ""]
    return "\n".join(lines)


def _copy(src, dst):
    src = Path(src)
    if src.is_file():
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return True
    return False


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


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


def run(cfg, docker=None, now=None, sleep=time.sleep):
    """Run the scenario, write the bundle and return the result document. See the module docstring."""
    docker = docker or Docker()
    start = now or datetime.now(timezone.utc)
    root = Path(cfg["output_dir"]).resolve()
    scenario_id = cfg["id"] or next_scenario_id(root, start)
    if not SCENARIO_ID_RE.match(scenario_id):
        raise DemoError("--id must look like SC2-YYYYMMDD-NN, got %r" % scenario_id)
    bundle = root / scenario_id
    if bundle.exists():
        raise DemoError("%s already exists; choose another --id" % bundle)
    checker = _checker()
    expected = _read_json(cfg["expected"])
    if not isinstance(expected, dict):
        raise DemoError("cannot read the expected-output file %s" % cfg["expected"])

    image = cfg["image"]
    if not cfg["image_given"]:
        res = docker.run(build_command(image)[1:], timeout=3600, cwd=str(REPO_ROOT))
        if res.returncode != 0:
            raise DemoError("docker build of the runner image failed:\n%s" % ((res.stdout or "") + (res.stderr or ""))[-3000:])

    work = Path(tempfile.mkdtemp(prefix="chronosml-sc2-"))
    session = Session(cfg, docker, work, sleep=sleep)
    vm_url = "http://%s:8428" % session.names["vm"] if cfg["mode"] == "local" else cfg["vm_url"]
    try:
        session.start(vm_url)
        if cfg["mode"] == "local":
            session.wait_http(vm_url + "/health", "VictoriaMetrics")
        else:
            for url, what in ((cfg["mlflow_uri"].rstrip("/") + "/health", "MLflow"),
                              (cfg["prefect_api"].rstrip("/") + "/health", "Prefect"), (vm_url + "/health", "VictoriaMetrics")):
                session.wait_http(url, what, timeout=60)
        session.exec(KEYS_ARGV, "cosign key generation")
        session.exec(POLICY_ARGV, "policy copy")
        session.exec(generate_argv(cfg, "clean.csv", cfg["rows"], cfg["seed"], "normal"), "reference data")
        session.exec(generate_argv(cfg, "recent.csv", cfg["recent_rows"], cfg["seed"] + 1, "normal"), "recent data")
        session.exec(generate_argv(cfg, "seasonal.csv", cfg["seasonal_rows"], cfg["seed"] + 2, "seasonal"), "seasonal data")
        session.exec(generate_argv(cfg, "current_seasonal.csv", cfg["current_rows"], cfg["seed"] + 3, "seasonal"), "current window")
        session.exec(COMBINE_ARGV, "retraining data")

        # 1. a champion must exist
        state0 = snapshot_mlflow(session)
        bootstrap = {"ran": False, "champion": state0["champion"], "flow_run_id": None, "state": None,
                     "candidate_version": None, "decision": None}
        run_ids = []
        if state0["champion"] is None:
            summary = run_flow(session, retrain_argv(cfg, "clean.csv", "scenario2-bootstrap"), "the bootstrap retraining flow")
            lineage = summary["lineage"]
            if lineage["decision"] != "promote":
                raise DemoError("the bootstrap run did not produce a champion (decision %s): %s" % (
                    lineage["decision"], "; ".join(lineage["reasons"])))
            bootstrap = {"ran": True, "champion": lineage["champion_after"], "flow_run_id": summary["flow_run_id"],
                         "state": summary["state"], "candidate_version": lineage["candidate_version"], "decision": lineage["decision"]}
            run_ids.append(summary["flow_run_id"])
            boot_lineage = lineage
        else:
            boot_lineage = None
        before = snapshot_mlflow(session)

        # 2. drift check on the seasonal window, retraining when warranted
        drift_summary = run_flow(session, drift_flow_argv(cfg), "the drift flow")
        run_ids.append(drift_summary["flow_run_id"])
        retrain_lineage = drift_summary.get("retrain_lineage")
        if retrain_lineage:
            run_ids.append(retrain_lineage["run_id"])
        after = snapshot_mlflow(session)
        prefect_res = session.exec(prefect_snapshot_argv(run_ids), "Prefect snapshot", timeout=300)
        prefect_doc = parse_prefixed_json(prefect_res, SNAPSHOT_PREFIX, "the Prefect snapshot")

        # 3. model evaluation report on the test set of the retraining run
        eval_info = {"ran": False, "ok": False, "error": None}
        pipeline_dir = work / "reports" / "pipeline" / retrain_lineage["run_id"] if retrain_lineage else None
        evaluation = _read_json(pipeline_dir / "evaluation.json") if pipeline_dir else None
        if retrain_lineage and isinstance(evaluation, dict) and (pipeline_dir / "champion").is_dir():
            threshold = float(((evaluation.get("criteria") or {}).get("threshold")) or 0.5)
            dataset_sha = (retrain_lineage.get("params") or {}).get("dataset_sha256")
            eval_info["ran"] = True
            res = session.exec(eval_report_argv(scenario_id, retrain_lineage["run_id"], threshold,
                                                "sha256:%s" % dataset_sha if dataset_sha else None),
                               "the model evaluation report", check=False, timeout=900)
            eval_info["ok"] = res.returncode == 0
            if res.returncode != 0:
                eval_info["error"] = ((res.stdout or "") + (res.stderr or ""))[-1500:]

        # 4. gather the bundle
        session.exec(["chmod", "-R", "a+rwX", WORK, REPORTS], "permissions", check=False, timeout=120)
        drift_id = drift_summary["flow_run_id"]
        drift_src = work / "reports" / "drift" / drift_id
        for name in ("summary.json", "report.html", "report.json", "flow_run.json"):
            _copy(drift_src / name, bundle / "drift" / name)
        if pipeline_dir:
            for name in ("lineage.json", "evaluation.json", "approval.json"):
                _copy(pipeline_dir / name, bundle / name)
        for name in ("report.json", "report.md"):
            _copy(work / "reports" / "model-eval" / scenario_id / name, bundle / "model-evaluation" / name)
        for gate in GATES:
            _copy(work / "reports" / gate / "report.txt", bundle / "gates" / ("%s.txt" % gate))
        if boot_lineage is not None:
            _write_json(bundle / "bootstrap" / "lineage.json", boot_lineage)

        lineage_doc = _read_json(bundle / "lineage.json")
        evaluation_doc = _read_json(bundle / "evaluation.json")
        decision = checker.classify_decision(lineage_doc, evaluation_doc)
        alias_before, alias_after = before["champion"], after["champion"]
        candidate = lineage_doc.get("candidate_version") if isinstance(lineage_doc, dict) else None
        rows = metric_rows(evaluation_doc)
        rollout = rollout_text(decision, alias_before, alias_after, candidate)
        drift_doc = _read_json(drift_src / "summary.json") or drift_summary.get("drift") or {}
        reasons = list(lineage_doc.get("reasons") or []) if isinstance(lineage_doc, dict) else [drift_summary.get("reason", "")]

        _write_text(bundle / "metric-comparison.csv", metric_csv(rows))
        _write_text(bundle / "rollout-command.txt", rollout)
        _write_json(bundle / "prefect.json", {
            "schema": "chronosml-scenario2-prefect/1", "mode": cfg["mode"],
            "flow_runs": sorted(prefect_doc.get("flow_runs", []), key=lambda r: r["id"]),
            "task_runs": sorted(prefect_doc.get("task_runs", []), key=lambda t: (t["flow_run_id"], t["name"])),
            "cli_results": [{"flow": drift_summary.get("flow"), "flow_run_id": drift_id, "state": drift_summary.get("state")}]})
        _write_json(bundle / "mlflow.json", {
            "schema": "chronosml-scenario2-mlflow/1", "model": MODEL_NAME, "alias": ALIAS,
            "tracking_uri": cfg["mlflow_uri"] if cfg["mode"] == "stack" else "sqlite:////tmp/mlflow.db (inside the runner container)",
            "before": {"champion": alias_before, "versions": before["versions"]},
            "after": {"champion": alias_after, "versions": after["versions"]},
            "candidate_version": candidate, "alias_changed": alias_before != alias_after})
        _write_json(bundle / "environment.json", _environment(docker, image, start))

        result = {
            "schema": "chronosml-scenario2/1", "id": scenario_id, "synthetic_data": True, "note": SYNTHETIC_NOTE,
            "mode": cfg["mode"], "runner_image": image,
            "victoriametrics_image": pinned_image("victoriametrics") if cfg["mode"] == "local" else None,
            "data": {"reference_rows": cfg["rows"], "recent_rows": cfg["recent_rows"], "seasonal_rows": cfg["seasonal_rows"],
                     "current_rows": cfg["current_rows"],
                     "fraud_rate": cfg["fraud_rate"], "seed": cfg["seed"], "params": cfg["params"]},
            "bootstrap": bootstrap,
            "drift": {"flow_run_id": drift_id, "state": drift_summary.get("state"),
                      "share_drifted_columns": drift_doc.get("share_drifted_columns"),
                      "data_quality_alerts": len(drift_doc.get("data_quality_alerts") or []),
                      "retrain_triggered": bool(drift_summary.get("retrain_triggered")), "reason": drift_summary.get("reason")},
            "drift_detected": drift_doc.get("drift_detected"),
            "retrain": {"flow_run_id": retrain_lineage["run_id"] if retrain_lineage else None,
                        "state": "Completed" if retrain_lineage else None},
            "candidate_version": candidate, "decision": decision, "reasons": reasons,
            "alias_before": alias_before, "alias_after": alias_after, "alias_changed": alias_before != alias_after,
            "metric_comparison": rows,
            "criteria_checks": (evaluation_doc or {}).get("checks") or [],
            "model_evaluation": eval_info,
            "rollout": {"required": decision == "promoted", "compose": checker.COMPOSE_ROLLOUT, "text": rollout},
            "expected_file": Path(cfg["expected"]).name,
            "environment": _read_json(bundle / "environment.json"),
            "commands": session.commands,
        }
        _write_json(bundle / "scenario2.json", result)
        _write_text(bundle / "scenario2.md", "written after the check\n")  # the check lists scenario2.md as required
        result["checks"] = checker.check_bundle(bundle, expected)
        result["check_passed"] = all(c["ok"] for c in result["checks"])
        _write_json(bundle / "scenario2.json", result)
        _write_text(bundle / "scenario2.md", render_markdown(result))
        result["bundle"] = str(bundle)
        return result
    finally:
        session.close()
        if cfg["keep_work"]:
            print("work folder kept: %s" % work, file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)


def _write_text(path, text):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


def _write_json(path, doc):
    try:
        text = json.dumps(doc, indent=2, sort_keys=True, allow_nan=False) + "\n"
    except ValueError as exc:
        raise DemoError("the evidence holds a non-finite number: %s" % exc) from None
    _write_text(path, text)


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--mode", choices=MODES, default="local", help="local: sqlite MLflow, ephemeral Prefect; stack: Compose services")
    p.add_argument("--dry-run", action="store_true", help="print the commands and run nothing")
    p.add_argument("--image", default=None, help="runner image (default: build mlops/runner as %s)" % DEFAULT_IMAGE)
    p.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    p.add_argument("--expected", default=str(DEFAULT_EXPECTED))
    p.add_argument("--id", default=None, help="scenario id SC2-YYYYMMDD-NN (default: next free number of today)")
    p.add_argument("--rows", type=int, default=20000, help="rows of the reference dataset (champion training, drift reference)")
    p.add_argument("--recent-rows", type=int, default=10000, help="recent normal rows of the retraining data")
    p.add_argument("--seasonal-rows", type=int, default=10000, help="seasonal rows of the retraining data")
    p.add_argument("--current-rows", type=int, default=3000, help="rows of the seasonal current window")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--fraud-rate", type=float, default=0.03,
                   help="fraud share of the SYNTHETIC data; the test split needs enough positives, and the drift monitor "
                        "raises a data-quality alert above 0.05 (mlops/drift/thresholds.yaml)")
    p.add_argument("--params", choices=("demo", "repo"), default="demo",
                   help="demo: small XGBoost model (20 trees, depth 3); repo: models/training/params.v2.yaml")
    p.add_argument("--network", default="chronosml", help="stack mode: the Compose network")
    p.add_argument("--mlflow-uri", default=None, help="stack mode: MLflow tracking URI (default http://mlflow:5000)")
    p.add_argument("--prefect-api", default="http://prefect:4200/api", help="stack mode: Prefect API URL")
    p.add_argument("--vm-url", default="http://victoriametrics:8428", help="stack mode: VictoriaMetrics URL (VM_URL of the approval)")
    p.add_argument("--keep-work", action="store_true", help="keep the temporary work folder (keys included) for debugging")
    return p.parse_args(argv)


def build_config(args):
    for name in ("rows", "recent_rows", "seasonal_rows", "current_rows"):
        if getattr(args, name) < 1000:
            raise DemoError("--%s must be at least 1000 (the drift windows and the test split need rows)" % name.replace("_", "-"))
    if not 0.0 < args.fraud_rate < 1.0:
        raise DemoError("--fraud-rate must be between 0 and 1")
    if args.seed < 0:
        raise DemoError("--seed must not be negative")
    cfg = {k: getattr(args, k) for k in ("mode", "output_dir", "expected", "id", "rows", "recent_rows", "seasonal_rows",
                                         "current_rows", "seed", "fraud_rate", "params", "network", "prefect_api",
                                         "vm_url", "keep_work")}
    cfg["image_given"] = bool(args.image)
    cfg["image"] = args.image or DEFAULT_IMAGE
    cfg["mlflow_uri"] = args.mlflow_uri or ("http://mlflow:5000" if args.mode == "stack" else "sqlite:////tmp/mlflow.db")
    return cfg


def main(argv=None, docker=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        cfg = build_config(args)
        root = Path(cfg["output_dir"]).resolve()
        docs = (REPO_ROOT / "docs").resolve()
        if root == docs or docs in root.parents:
            raise DemoError("generated output must not go under docs/ (docs/evidence keeps its templates); use reports/")
        if cfg["id"] and not SCENARIO_ID_RE.match(cfg["id"]):
            raise DemoError("--id must look like SC2-YYYYMMDD-NN, got %r" % cfg["id"])
        if args.dry_run:
            for line in plan(cfg):
                print(line)
            return 0
        result = run(cfg, docker)
    except (DemoError, OSError, subprocess.TimeoutExpired) as exc:
        print("scenario2: %s" % exc, file=sys.stderr)
        return 2
    print("scenario 2 evidence written to %s" % result["bundle"])
    print("decision: %s (champion alias %s -> %s, candidate version %s)" % (
        result["decision"], result["alias_before"], result["alias_after"], result["candidate_version"]))
    for reason in result["reasons"]:
        print("reason: %s" % reason)
    for c in result["checks"]:
        if not c["ok"]:
            print("expected-output check FAILED: %s (%s)" % (c["name"], c["detail"]), file=sys.stderr)
    if result["rollout"]["required"]:
        print("roll the inference API onto the new champion: %s" % result["rollout"]["compose"])
    return 0 if result["check_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
