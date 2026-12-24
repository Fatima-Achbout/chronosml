"""Scenario 1 demo: poisoned training data is detected, the promotion is blocked, the trusted model stays active
(project.txt section 5 scenario 1, sections 17 Sprint 6 task 2 and 20).

All data is SYNTHETIC (data/generate_dataset.py). Nothing here is a measurement of a real system: every gate
result, hash and metric is computed by the code of the repository during the run and reported as computed.

What it does (the host needs Python 3 standard library and Docker; all ML and security code runs in the runner
image, mlops/runner/Dockerfile):
1. Builds the runner image (or uses --image) and starts one runner container. It generates the SYNTHETIC data:
   a clean dataset (profile normal) and a poisoned dataset (profile poisoned, 5 percent of the labels flipped).
2. Precondition: the retraining flow runs on the clean data and promotes champion v1 (every gate and the approval
   pass). The scenario then proves that v1 is the active model: the resolver of the inference API
   (application/inference-api, mounted read-only) loads models:/chronosml-fraud@champion from an MLflow server
   and returns its version and sha256; the provenance of v1 is collected and signed
   (security/provenance/collect.py) and verified (verify.py, T-092).
3. Trigger: the retraining flow runs on the poisoned data. The cleanlab gate blocks it (exit 1), the pipeline
   fails, later steps are skipped, no candidate is registered, the alias champion does not move, and the pipeline
   pushes chronosml_promotion_blocked_total{gate="cleanlab"} to VictoriaMetrics (ADR-0018, VM_URL).
4. Evidence: the resolver and the provenance are checked again, the metric is read back from VictoriaMetrics, and
   the bundle reports/scenarios/SC1-YYYYMMDD-NN/ is written and checked with security/scenarios/check_expected.py
   against security/scenarios/expected/scenario1.expected.json.

Modes
  local  sqlite MLflow, ephemeral Prefect, a pinned VictoriaMetrics container (PINNED_IMAGES['victoriametrics']
         of tests/_lib/tools.py) whose URL is passed to the pipeline and the approval step as VM_URL, and an
         'mlflow server --backend-store-uri sqlite:////tmp/mlflow.db --serve-artifacts' started in the runner
         container; the resolver reads that server.
  stack  the Compose services MLflow, Prefect, VictoriaMetrics and vmalert on the Docker network chronosml. The
         registry must have no champion yet (the scenario needs a champion that has provenance). The scenario also
         reads GET /ready of the Compose inference-api and waits for the alert PromotionBlocked in vmalert.

Exit codes: 0 the expected-output check passed, 1 it failed (the bundle is still written), 2 usage or tooling error.

    python security/scenarios/scenario1_poisoning.py --mode local
    python security/scenarios/scenario1_poisoning.py --mode stack
    python security/scenarios/scenario1_poisoning.py --mode local --dry-run     # print the commands, run nothing
"""
import argparse
import json
import platform
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
import uuid
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = Path(__file__).resolve()
SCENARIO_DIR = SCRIPT.parent
REPO_ROOT = SCRIPT.parents[2]
DEFAULT_OUTPUT = REPO_ROOT / "reports" / "scenarios"
DEFAULT_EXPECTED = SCENARIO_DIR / "expected" / "scenario1.expected.json"
DEFAULT_IMAGE = "chronosml-demo/runner:local"
RUNNER_DOCKERFILE = "mlops/runner/Dockerfile"
RESOLVER_SOURCE = REPO_ROOT / "application" / "inference-api" / "chronos_inference"
LABEL = "chronosml-demo=scenario1"
SCENARIO_ID_RE = re.compile(r"^SC1-[0-9]{8}-[0-9]{2}$")
RUN_ID_RE = re.compile(r"^[A-Za-z0-9-]{8,64}$")
RESULT_PREFIX = "CHRONOSML_RESULT "
SNAPSHOT_PREFIX = "SNAPSHOT "
RESOLVED_PREFIX = "RESOLVED "
HTTPJSON_PREFIX = "HTTPJSON "
SHA_PREFIX = "SHA256 "
MODES = ("local", "stack")
MODEL_NAME = "chronosml-fraud"
MODEL_URI = "models:/chronosml-fraud@champion"
ALIAS = "champion"
METRIC = "chronosml_promotion_blocked_total"
ALERT = "PromotionBlocked"
LOCAL_SERVER_PORT = 5000
SYNTHETIC_NOTE = ("SYNTHETIC demo data. The results are computed by the code of this repository during the run, on this "
                  "machine only. They are not real-world performance or a security guarantee.")

# Paths inside the runner container.
WORK = "/work"
KEY = WORK + "/keys/cosign.key"
PUB = WORK + "/keys/cosign.pub"
POLICY = WORK + "/keys/policy-key.yaml"
PARAMS = WORK + "/params.yaml"
DATA = WORK + "/data"
REPORTS = "/app/reports"
RESOLVER_MOUNT = "/resolver"
PROV_ROOT = REPORTS + "/provenance/champion"

# The demo XGBoost parameters: a small model is enough for the SYNTHETIC data and keeps the run short.
DEMO_PARAMS = ("objective: binary:logistic\nmax_depth: 3\neta: 0.3\nn_estimators: 20\nscale_pos_weight: auto\n"
               "eval_metric: aucpr\ntree_method: hist\nnthread: 1\n")

POLICY_SCRIPT = (
    "import yaml\n"
    "p = yaml.safe_load(open('/app/security/policy/promotion.yaml', encoding='utf-8'))\n"
    "p['signature']['allowed_modes'] = ['key']\n"
    "open('%s', 'w', encoding='utf-8').write(yaml.safe_dump(p))\n" % POLICY)

HEALTH_SCRIPT = "import sys, urllib.request; urllib.request.urlopen(sys.argv[1], timeout=3)"

SHA_SCRIPT = "import hashlib, sys; print('SHA256 ' + hashlib.sha256(open(sys.argv[1], 'rb').read()).hexdigest())"

HTTPJSON_SCRIPT = """
import json, sys, urllib.error, urllib.request
try:
    with urllib.request.urlopen(sys.argv[1], timeout=10) as response:
        status, body = response.status, response.read().decode('utf-8', 'replace')
except urllib.error.HTTPError as exc:
    status, body = exc.code, exc.read().decode('utf-8', 'replace')
try:
    document = json.loads(body)
except ValueError:
    document = None
print('HTTPJSON ' + json.dumps({'http_status': status, 'body': document}))
"""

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

# The resolver of the inference API (application/inference-api/chronos_inference/registry.py), mounted read-only.
# The model loader and predictor are replaced by stubs: only the resolution and the verified download of the
# artifact (sha256 of model.json, metadata, allowed files) are checked, not the scoring.
RESOLVER_SCRIPT = """
import json, sys
sys.path.insert(0, '%s')
from chronos_inference import registry as r

uri = r.parse_model_uri('%s')
client = r.RegistryClient(sys.argv[1])
try:
    found = client.resolve(uri)
    backend = r.load_from_registry(client, uri, loader=lambda data: object(),
                                   predictor=lambda model, rows: [0.0 for _ in rows])
finally:
    client.close()
print('RESOLVED ' + json.dumps({'version': str(backend.version), 'sha256': backend.sha256,
                                'resolved_version': found.version, 'registry': client.where, 'uri': '%s'}))
""" % (RESOLVER_MOUNT, MODEL_URI, MODEL_URI)

PROVENANCE_ROOT_SCRIPT = """
import shutil, sys
from pathlib import Path
run = Path('%s/pipeline') / sys.argv[1]
root = Path('%s')
shutil.rmtree(root, ignore_errors=True)
(root / 'reports').mkdir(parents=True)
shutil.copytree(run / 'model', root / 'model')
for name in ('lineage.json', 'approval.json'):
    shutil.copy(run / name, root / name)
for gate in ('cleanlab', 'modelscan', 'cosign-sign', 'verify'):
    shutil.copytree(Path('%s') / gate, root / 'reports' / gate)
print('provenance root ready: ' + str(root))
""" % (REPORTS, PROV_ROOT, REPORTS)

INLINE_NAMES = {POLICY_SCRIPT: "policy-copy", MLFLOW_SNAPSHOT: "mlflow-snapshot", RESOLVER_SCRIPT: "resolver",
                HTTPJSON_SCRIPT: "http-json", PROVENANCE_ROOT_SCRIPT: "provenance-root", SHA_SCRIPT: "sha256",
                HEALTH_SCRIPT: "health"}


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
    """Load check_expected.py (same folder) under a private name; it is also the CLI that checks a bundle."""
    import importlib.util

    name = "chronosml_scenario1_check_expected"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, SCENARIO_DIR / "check_expected.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def next_scenario_id(output_root, now=None):
    now = now or datetime.now(timezone.utc)
    prefix = "SC1-%s-" % now.strftime("%Y%m%d")
    highest = 0
    root = Path(output_root)
    if root.is_dir():
        for child in root.iterdir():
            if SCENARIO_ID_RE.match(child.name) and child.name.startswith(prefix):
                highest = max(highest, int(child.name[len(prefix):]))
    return "%s%02d" % (prefix, highest + 1)


def _script_name(script):
    return INLINE_NAMES.get(script, "inline")


def _short(argv):
    """The argv for the record of commands: inline Python scripts are replaced by their name."""
    return [("<script %s>" % INLINE_NAMES[a]) if a in INLINE_NAMES else a for a in argv]


# ------------------------------------------------------------------ command builders

def build_command(image):
    """Build the runner image from the repository root (run it with cwd = repository root)."""
    return ["docker", "build", "--label", LABEL, "-f", RUNNER_DOCKERFILE, "-t", image, "."]


def runner_run_command(cfg, names, work, vm_url, git_sha):
    """Start the long-lived runner container. COSIGN_PASSWORD is inherited from the environment of the caller."""
    cmd = ["docker", "run", "-d", "--label", LABEL, "--name", names["runner"], "--network", names["network"],
           "--cap-drop", "ALL", "--security-opt", "no-new-privileges:true",
           "-e", "PREFECT_HOME=/tmp/prefect", "-e", "MLFLOW_TRACKING_URI=" + cfg["mlflow_uri"],
           "-e", "VM_URL=" + vm_url, "-e", "GIT_SHA=" + git_sha, "-e", "COSIGN_PASSWORD"]
    if cfg["mode"] == "local":
        cmd += ["-e", "MLFLOW_ARTIFACT_ROOT=/tmp/mlartifacts"]
    else:
        cmd += ["-e", "PREFECT_API_URL=" + cfg["prefect_api"]]
    cmd += ["-v", "%s:%s:rw" % (_posix(work), WORK), "-v", "%s:%s:rw" % (_posix(Path(work) / "reports"), REPORTS),
            "-v", "%s:%s/chronos_inference:ro" % (_posix(RESOLVER_SOURCE), RESOLVER_MOUNT),
            cfg["image"], "sleep", "infinity"]
    return cmd


def vm_run_command(names, image):
    return ["docker", "run", "-d", "--label", LABEL, "--name", names["vm"], "--network", names["network"], image,
            "-search.latencyOffset=0s", "-retentionPeriod=1d", "-storageDataPath=/tmp/vmdata"]


def exec_command(names, argv, env=None, detach=False):
    cmd = ["docker", "exec"] + (["-d"] if detach else [])
    for item in env or []:
        cmd += ["-e", item]
    return cmd + [names["runner"]] + list(argv)


def mlflow_server_argv():
    """'mlflow server' on the sqlite store of the local mode, with the artifact proxy the resolver reads."""
    return ["sh", "-c", "mlflow server --backend-store-uri sqlite:////tmp/mlflow.db --serve-artifacts "
                        "--artifacts-destination /tmp/mlartifacts --host 127.0.0.1 --port %d --workers 1 "
                        "> /tmp/mlflow-server.log 2>&1" % LOCAL_SERVER_PORT]


def generate_argv(cfg, out_name, seed, profile):
    argv = ["python", "data/generate_dataset.py", "--rows", str(cfg["rows"]), "--seed", str(seed), "--fraud-rate",
            str(cfg["fraud_rate"]), "--profile", profile, "--out", "%s/%s" % (DATA, out_name)]
    if profile == "poisoned":
        argv += ["--poison-rate", str(cfg["poison_rate"])]
    return argv


KEYS_ARGV = ["sh", "-c", "cd %s/keys && cosign generate-key-pair" % WORK]
POLICY_ARGV = ["python", "-c", POLICY_SCRIPT]
SNAPSHOT_ARGV = ["python", "-c", MLFLOW_SNAPSHOT]


def _flow_options(cfg):
    options = ["--cosign-mode", "key", "--cosign-key", KEY, "--cosign-public-key", PUB, "--approval-policy", POLICY]
    if cfg["params"] == "demo":
        options = ["--params-path", PARAMS] + options
    return options


def retrain_argv(cfg, data_file, data_version):
    return ["python", "-m", "mlops.flows.retrain_flow", "--data-path", "%s/%s" % (DATA, data_file),
            "--seed", str(cfg["seed"]), "--data-version", data_version] + _flow_options(cfg)


def sha_argv(path):
    return ["python", "-c", SHA_SCRIPT, path]


def resolver_argv(url):
    return ["python", "-c", RESOLVER_SCRIPT, url]


def http_json_argv(url):
    return ["python", "-c", HTTPJSON_SCRIPT, url]


def provenance_root_argv(run_id):
    return ["python", "-c", PROVENANCE_ROOT_SCRIPT, run_id]


def collect_argv(git_sha):
    return ["python", "security/provenance/collect.py", "--root", PROV_ROOT, "--git-sha", git_sha]


def verify_argv():
    return ["python", "security/provenance/verify.py", "--root", PROV_ROOT]


PROVENANCE_ENV = ["COSIGN_MODE=key", "COSIGN_KEY=" + KEY, "COSIGN_PUBLIC_KEY=" + PUB]


def vm_query_url(vm_url, query):
    return vm_url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": query})


# ------------------------------------------------------------------ dry run

def plan(cfg, names=None, work="<work dir>"):
    """The ordered commands of a run, with placeholders for the values known only at run time."""
    names = names or {"network": "<network>" if cfg["mode"] == "local" else cfg["network"],
                      "runner": "<runner container>", "vm": "<victoriametrics container>"}
    vm_url = "http://%s:8428" % names["vm"] if cfg["mode"] == "local" else cfg["vm_url"]
    resolver_url = "http://127.0.0.1:%d" % LOCAL_SERVER_PORT if cfg["mode"] == "local" else cfg["mlflow_uri"]
    lines = ["# scenario 1, mode %s: commands that a run executes (nothing is executed now)" % cfg["mode"]]
    if not cfg["image_given"]:
        lines.append("# from the repository root:")
        lines.append(command_line(build_command(cfg["image"])))
    if cfg["mode"] == "local":
        lines.append(command_line(["docker", "network", "create", "--label", LABEL, names["network"]]))
        lines.append(command_line(vm_run_command(names, pinned_image("victoriametrics"))))
    else:
        lines.append("# prerequisite: docker compose --profile ui up -d --wait mlflow prefect victoriametrics "
                     "(and the default services vmalert and inference-api)")
        lines.append(command_line(["docker", "network", "inspect", names["network"]]))
    lines.append("# COSIGN_PASSWORD is generated at run time and passed through the environment")
    lines.append(command_line(runner_run_command(cfg, names, work, vm_url, "<git sha>")))

    def step(argv, env=None, detach=False):
        if argv[:2] == ["python", "-c"]:
            argv = [argv[0], argv[1], "<script %s>" % _script_name(argv[2])] + argv[3:]
        lines.append(command_line(exec_command(names, argv, env, detach)))

    if cfg["mode"] == "local":
        lines.append("# MLflow server on the sqlite store of the runner container (the resolver reads it):")
        step(mlflow_server_argv(), detach=True)
    for argv in (KEYS_ARGV, POLICY_ARGV,
                 generate_argv(cfg, "clean.csv", cfg["seed"], "normal"),
                 generate_argv(cfg, "poisoned.csv", cfg["seed"] + 1, "poisoned")):
        step(argv)
    lines.append("# precondition: champion v1 from the clean data (every gate and the approval pass)")
    step(retrain_argv(cfg, "clean.csv", "scenario1-clean"))
    lines.append("# precondition: the resolver of the inference API loads the champion; provenance is collected and verified")
    step(resolver_argv(resolver_url))
    step(provenance_root_argv("<bootstrap run id>"))
    step(collect_argv("<git sha>"), PROVENANCE_ENV)
    step(verify_argv(), PROVENANCE_ENV)
    lines.append("# trigger: the poisoned data enters the retraining flow; the cleanlab gate blocks it (exit 1)")
    step(retrain_argv(cfg, "poisoned.csv", "scenario1-poisoned"))
    lines.append("# evidence: alias, resolver and provenance again, the blocked metric in VictoriaMetrics")
    step(["python", "-c", MLFLOW_SNAPSHOT])
    step(resolver_argv(resolver_url))
    step(verify_argv(), PROVENANCE_ENV)
    step(http_json_argv(vm_query_url(vm_url, METRIC)))
    if cfg["mode"] == "stack":
        step(http_json_argv(cfg["inference_url"].rstrip("/") + "/ready"))
        step(http_json_argv(vm_query_url(vm_url, 'ALERTS{alertname="%s",alertstate="firing"}' % ALERT)))
    lines.append("python security/scenarios/check_expected.py reports/scenarios/SC1-YYYYMMDD-NN")
    lines.append("# cleanup")
    lines.append(command_line(["docker", "rm", "-f", "-v", names["runner"]]))
    if cfg["mode"] == "local":
        lines.append(command_line(["docker", "rm", "-f", "-v", names["vm"]]))
        lines.append(command_line(["docker", "network", "rm", names["network"]]))
    return lines


# ------------------------------------------------------------------ execution

class Session:
    """The Docker resources of one run. close() removes all of them, also after a failure."""

    def __init__(self, cfg, docker, work, clock=time.monotonic, sleep=time.sleep):
        tag = uuid.uuid4().hex[:10]
        self.cfg, self.docker, self.work = cfg, docker, Path(work)
        self.names = {"runner": "chronosml-demo-s1-run-%s" % tag, "vm": "chronosml-demo-s1-vm-%s" % tag,
                      "network": "chronosml-demo-s1-%s" % tag if cfg["mode"] == "local" else cfg["network"]}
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

    def exec(self, argv, what, check=True, timeout=1800, env=None):
        return self.docker_run(exec_command(self.names, argv, env), what, check=check, timeout=timeout)

    def start(self, vm_url, git_sha):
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
        self.docker_run(runner_run_command(self.cfg, self.names, self.work, vm_url, git_sha),
                        "start of the runner container", env={"COSIGN_PASSWORD": self.password})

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
    """Run a flow CLI in the runner; return (CHRONOSML_RESULT summary, the command result). The flow ended Completed."""
    res = session.exec(argv, what, check=False, timeout=3600)
    summary = parse_prefixed_json(res, RESULT_PREFIX, what)
    if res.returncode != 0 or summary.get("state") != "Completed" or not isinstance(summary.get("lineage"), dict):
        raise DemoError("%s did not complete: state %s (exit %s)\n%s" % (
            what, summary.get("state"), res.returncode, str(summary.get("error", ""))[-2000:]))
    return summary, res


def resolve_active(session, url, what):
    """What the resolver of the inference API loads for models:/chronosml-fraud@champion."""
    res = session.exec(resolver_argv(url), what, check=False, timeout=300)
    if res.returncode != 0 or not _lines(res, RESOLVED_PREFIX):
        raise DemoError("the resolver of the inference API could not load %s (%s):\n%s" % (
            MODEL_URI, what, ((res.stdout or "") + (res.stderr or ""))[-3000:]))
    return parse_prefixed_json(res, RESOLVED_PREFIX, what)


def http_json(session, url, what, timeout=120):
    """{'http_status', 'body'} of a GET made from the runner container (the Docker network is reachable there)."""
    res = session.exec(http_json_argv(url), what, check=False, timeout=timeout)
    if not _lines(res, HTTPJSON_PREFIX):
        raise DemoError("no answer from %s (%s):\n%s" % (url, what, ((res.stdout or "") + (res.stderr or ""))[-1500:]))
    return parse_prefixed_json(res, HTTPJSON_PREFIX, what)


def parse_verify_output(res):
    """The verification record of security/provenance/verify.py from its exit code and output."""
    text = (res.stdout or "") + (res.stderr or "")
    broken = [m.group(1) for m in re.finditer(r"^BROKEN LINK (.+?): ", text, re.M)]
    result = re.search(r"^result: (\S+)", text, re.M)
    return {"exit_code": res.returncode, "result": result.group(1) if result else None, "broken_links": broken,
            "links_ok": len(re.findall(r"^ok   ", text, re.M))}


def verify_provenance(session, what):
    res = session.exec(verify_argv(), what, check=False, timeout=600, env=PROVENANCE_ENV)
    return parse_verify_output(res), ((res.stdout or "") + (res.stderr or ""))


def poll(session, fetch, done, timeout, interval=3.0):
    """Call fetch() until done(value); return (value, seconds waited). The last value is returned on timeout."""
    start = session.clock()
    while True:
        value = fetch()
        waited = session.clock() - start
        if done(value) or waited >= timeout:
            return value, waited
        session.sleep(interval)


def vm_result(answer):
    """The result list of an instant query answer ([] when the query failed or found nothing)."""
    body = answer.get("body") if isinstance(answer, dict) else None
    data = body.get("data") if isinstance(body, dict) else None
    result = data.get("result") if isinstance(data, dict) else None
    return result if answer.get("http_status") == 200 and isinstance(result, list) else []


# ------------------------------------------------------------------ evidence

def render_markdown(result):
    lines = [
        "# Scenario 1 run %s" % result["id"], "",
        "> %s" % SYNTHETIC_NOTE, "",
        "- Mode: %s" % result["mode"],
        "- Runner image: `%s`" % result["runner_image"],
        "- Decision: **%s** by the gate `%s` (champion alias %s -> %s)" % (
            result["decision"], result["blocking_gate"], result["alias_before"], result["alias_after"]),
        "- Reasons: %s" % ("; ".join(result["reasons"]) or "none"),
        "- Precondition: champion version %s trained on clean data (%d rows, fraud rate %g, seed %d)" % (
            result["precondition"]["champion_version"], result["data"]["rows"], result["data"]["fraud_rate"],
            result["data"]["seed"]),
        "- Trigger: profile `%s`, %g of the labels flipped, %d rows, seed %d" % (
            result["trigger"]["profile"], result["trigger"]["poison_rate"], result["data"]["rows"],
            result["trigger"]["seed"]),
        "- Active model before and after (resolver of the inference API): version %s -> %s, sha256 unchanged: %s" % (
            result["active_version_before"], result["active_version_after"], result["active_sha256_unchanged"]),
        "- Provenance verified before and after: %s" % result["provenance_verified"],
        "- Blocked metric `%s{gate=\"%s\"}` in VictoriaMetrics: %s" % (
            METRIC, result["blocking_gate"], result["blocked_metric_values"]),
        "- Alert `%s`: %s" % (ALERT, result["alert"]["firing"] if result["alert"]["checked"] else result["alert"]["reason"]),
        "", "## Expected-output check (`%s`)" % result["expected_file"], "",
        "Verdict of the check: **%s**" % ("ok" if result["check_passed"] else "failed"), "",
        "| Check | Result | Detail |", "|---|---|---|"]
    for c in result["checks"]:
        lines.append("| %s | %s | %s |" % (c["name"], "ok" if c["ok"] else "FAILED", str(c["detail"]).replace("|", "/")))
    lines += ["", "## Environment", ""]
    for key, value in result["environment"].items():
        lines.append("- %s: %s" % (key, value))
    lines += ["", "Copy values into `docs/evidence/scenario-1-poisoned-data.md` by hand, only from a real run.", ""]
    return "\n".join(lines)


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _copy(src, dst):
    src = Path(src)
    if src.is_file():
        dst = Path(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dst)
        return True
    return False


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


def _git_sha():
    try:
        res = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True, timeout=30)
        sha = res.stdout.strip() if res.returncode == 0 else ""
    except (OSError, subprocess.TimeoutExpired):
        sha = ""
    return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else "unknown"


def _environment(docker, image, start, git_sha):
    def out(args):
        try:
            res = docker.run(args, timeout=60)
            return res.stdout.strip() if res.returncode == 0 else None
        except (OSError, subprocess.TimeoutExpired):
            return None

    return {"start_utc": start.strftime("%Y-%m-%dT%H:%M:%SZ"), "os": platform.platform(),
            "python": platform.python_version(), "docker_server": out(["version", "--format", "{{.Server.Version}}"]),
            "image_id": out(["image", "inspect", "--format", "{{.Id}}", image]), "git_sha": git_sha}


def _pipeline_log(argv, res, started):
    """The text of pipeline.log: the command, the time and the whole output of the blocked run."""
    return "\n".join([
        "# Scenario 1 pipeline log (SYNTHETIC data). Started %s UTC." % started.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "# command: %s" % command_line(_short(argv)),
        "# exit code of the flow command: %s (0 means the flow ended Completed; the verdict is in the lineage)" % res.returncode,
        "# ---- stdout ----", (res.stdout or "").rstrip(), "# ---- stderr ----", (res.stderr or "").rstrip(), ""])


def run(cfg, docker=None, now=None, sleep=time.sleep):
    """Run the scenario, write the bundle and return the result document. See the module docstring."""
    docker = docker or Docker()
    start = now or datetime.now(timezone.utc)
    root = Path(cfg["output_dir"]).resolve()
    scenario_id = cfg["id"] or next_scenario_id(root, start)
    if not SCENARIO_ID_RE.match(scenario_id):
        raise DemoError("--id must look like SC1-YYYYMMDD-NN, got %r" % scenario_id)
    bundle = root / scenario_id
    if bundle.exists():
        raise DemoError("%s already exists; choose another --id" % bundle)
    checker = _checker()
    expected = _read_json(cfg["expected"])
    if not isinstance(expected, dict):
        raise DemoError("cannot read the expected-output file %s" % cfg["expected"])
    if not RESOLVER_SOURCE.is_dir():
        raise DemoError("the resolver of the inference API is missing: %s" % RESOLVER_SOURCE)

    image = cfg["image"]
    if not cfg["image_given"]:
        res = docker.run(build_command(image)[1:], timeout=3600, cwd=str(REPO_ROOT))
        if res.returncode != 0:
            raise DemoError("docker build of the runner image failed:\n%s" % ((res.stdout or "") + (res.stderr or ""))[-3000:])

    git_sha = _git_sha()
    work = Path(tempfile.mkdtemp(prefix="chronosml-sc1-"))
    session = Session(cfg, docker, work, sleep=sleep)
    vm_url = "http://%s:8428" % session.names["vm"] if cfg["mode"] == "local" else cfg["vm_url"]
    resolver_url = "http://127.0.0.1:%d" % LOCAL_SERVER_PORT if cfg["mode"] == "local" else cfg["mlflow_uri"]
    try:
        session.start(vm_url, git_sha)
        if cfg["mode"] == "local":
            session.wait_http(vm_url + "/health", "VictoriaMetrics")
            session.docker_run(exec_command(session.names, mlflow_server_argv(), detach=True), "start of the MLflow server")
            try:
                session.wait_http("http://127.0.0.1:%d/health" % LOCAL_SERVER_PORT, "the MLflow server")
            except DemoError:
                log = session.exec(["tail", "-30", "/tmp/mlflow-server.log"], "MLflow server log", check=False)
                raise DemoError("the MLflow server did not start:\n%s" % (log.stdout or "")) from None
        else:
            for url, what in ((cfg["mlflow_uri"].rstrip("/") + "/health", "MLflow"),
                              (cfg["prefect_api"].rstrip("/") + "/health", "Prefect"), (vm_url + "/health", "VictoriaMetrics")):
                session.wait_http(url, what, timeout=60)
        session.exec(KEYS_ARGV, "cosign key generation")
        session.exec(POLICY_ARGV, "policy copy")
        session.exec(generate_argv(cfg, "clean.csv", cfg["seed"], "normal"), "clean data")
        session.exec(generate_argv(cfg, "poisoned.csv", cfg["seed"] + 1, "poisoned"), "poisoned data")
        sha_res = session.exec(sha_argv(DATA + "/poisoned.csv"), "poisoned data hash")
        poisoned_sha = _lines(sha_res, SHA_PREFIX)[-1][len(SHA_PREFIX):].strip()

        # 1. precondition: champion v1 trained on clean data, active, with verified provenance
        state0 = snapshot_mlflow(session)
        if state0["champion"] is not None:
            raise DemoError("the registry already has a champion (version %s). The scenario needs a champion that it trains "
                            "itself, because the provenance is collected from that pipeline run. Use local mode or reset "
                            "the stack (infrastructure/scripts/demo.ps1 -Action reset)." % state0["champion"])
        boot, _ = run_flow(session, retrain_argv(cfg, "clean.csv", "scenario1-clean"), "the precondition retraining flow")
        boot_lineage = boot["lineage"]
        if boot_lineage["decision"] != "promote" or not boot_lineage.get("candidate_version"):
            raise DemoError("the precondition run did not produce a champion (decision %s): %s" % (
                boot_lineage["decision"], "; ".join(boot_lineage["reasons"])))
        precondition = str(boot_lineage["candidate_version"])
        if not RUN_ID_RE.match(boot_lineage["run_id"]):
            raise DemoError("unexpected run id %r" % boot_lineage["run_id"])
        session.exec(provenance_root_argv(boot_lineage["run_id"]), "provenance root of the champion")
        collected = session.exec(collect_argv(git_sha), "provenance collection", check=False, env=PROVENANCE_ENV)
        if collected.returncode != 0:
            raise DemoError("the provenance of the champion could not be collected (exit %s):\n%s" % (
                collected.returncode, ((collected.stdout or "") + (collected.stderr or ""))[-3000:]))
        verify_before, verify_before_text = verify_provenance(session, "provenance verification before")
        active_before = resolve_active(session, resolver_url, "the resolver before the blocked run")
        ready_before = http_json(session, cfg["inference_url"].rstrip("/") + "/ready", "inference /ready before") \
            if cfg["mode"] == "stack" else None
        before = snapshot_mlflow(session)
        if before["champion"] != precondition:
            raise DemoError("the alias champion is %r after the precondition run, expected %s" % (before["champion"], precondition))

        # 2. trigger: the poisoned data enters the retraining flow
        trigger_start = datetime.now(timezone.utc)
        poisoned_argv = retrain_argv(cfg, "poisoned.csv", "scenario1-poisoned")
        blocked, blocked_res = run_flow(session, poisoned_argv, "the retraining flow on the poisoned data")
        lineage = blocked["lineage"]
        if not RUN_ID_RE.match(lineage["run_id"]):
            raise DemoError("unexpected run id %r" % lineage["run_id"])

        # 3. evidence
        session.exec(["chmod", "-R", "a+rwX", WORK, REPORTS], "permissions", check=False, timeout=120)
        _copy(work / "reports" / "cleanlab" / "summary.json", bundle / "cleanlab" / "summary.json")
        _copy(work / "reports" / "cleanlab" / "report.txt", bundle / "cleanlab" / "report.txt")
        _copy(work / "reports" / "pipeline" / lineage["run_id"] / "lineage.json", bundle / "lineage.json")
        _copy(work / "reports" / "pipeline" / boot_lineage["run_id"] / "lineage.json", bundle / "bootstrap" / "lineage.json")
        _copy(work / "reports" / "pipeline" / boot_lineage["run_id"] / "approval.json", bundle / "bootstrap" / "approval.json")
        _copy(work / "reports" / "provenance" / "champion" / "provenance.json", bundle / "provenance" / "provenance.json")
        _copy(work / "reports" / "provenance" / "champion" / "provenance.json.sig", bundle / "provenance" / "provenance.json.sig")
        _write_text(bundle / "pipeline.log", _pipeline_log(poisoned_argv, blocked_res, trigger_start))

        after = snapshot_mlflow(session)
        active_after = resolve_active(session, resolver_url, "the resolver after the blocked run")
        verify_after, verify_after_text = verify_provenance(session, "provenance verification after")
        ready_after = http_json(session, cfg["inference_url"].rstrip("/") + "/ready", "inference /ready after") \
            if cfg["mode"] == "stack" else None
        query = METRIC
        answer, waited = poll(session, lambda: http_json(session, vm_query_url(vm_url, query), "blocked metric"),
                              lambda value: bool(vm_result(value)), cfg["metric_wait"])
        metric_result = vm_result(answer)
        if cfg["mode"] == "stack":
            alert_query = 'ALERTS{alertname="%s",alertstate="firing"}' % ALERT
            alert_answer, alert_waited = poll(session, lambda: http_json(session, vm_query_url(vm_url, alert_query), "alert"),
                                              lambda value: bool(vm_result(value)), cfg["alert_wait"], interval=5.0)
            alert = {"checked": True, "rule": ALERT, "query": alert_query, "firing": bool(vm_result(alert_answer)),
                     "waited_seconds": round(alert_waited, 1), "series": vm_result(alert_answer)}
        else:
            alert = {"checked": False, "rule": ALERT, "firing": None,
                     "reason": "local mode has no vmalert; the rule is covered by the promtool unit test "
                               "observability/alerts/tests/chronosml-rules.test.yml"}

        _write_text(bundle / "provenance" / "verify-before.txt", verify_before_text)
        _write_text(bundle / "provenance" / "verify-after.txt", verify_after_text)
        _write_json(bundle / "mlflow.json", {
            "schema": "chronosml-scenario1-mlflow/1", "model": MODEL_NAME, "alias": ALIAS,
            "tracking_uri": cfg["mlflow_uri"] if cfg["mode"] == "stack" else "sqlite:////tmp/mlflow.db (inside the runner container)",
            "before": {"champion": before["champion"], "versions": before["versions"]},
            "after": {"champion": after["champion"], "versions": after["versions"]}})
        _write_json(bundle / "deployment-status.json", {
            "schema": "chronosml-scenario1-deployment/1", "mode": cfg["mode"], "model_uri": MODEL_URI,
            "alias": {"before": before["champion"], "after": after["champion"]},
            "resolver_registry": active_after.get("registry"),
            "inference_ready": ready_after, "inference_ready_before": ready_before,
            "note": "local mode has no inference-api service: the resolver of the inference API is the deployment check"
                    if cfg["mode"] == "local" else "inference_ready is GET /ready of the Compose inference-api"})
        _write_json(bundle / "active-model.json", {
            "schema": "chronosml-scenario1-active-model/1", "model_uri": MODEL_URI, "precondition_version": precondition,
            "before": {"version": active_before["version"], "sha256": active_before["sha256"]},
            "after": {"version": active_after["version"], "sha256": active_after["sha256"]},
            "provenance": {"before": verify_before, "after": verify_after}})
        _write_json(bundle / "blocked-metric.json", {
            "schema": "chronosml-scenario1-metric/1", "metric": METRIC, "query": query,
            "waited_seconds": round(waited, 1), "result": metric_result})
        _write_json(bundle / "environment.json", _environment(docker, image, start, git_sha))

        decision, gate = checker.classify_decision(_read_json(bundle / "lineage.json"))
        values = sorted(float(item["value"][1]) for item in metric_result
                        if isinstance(item, dict) and item.get("metric", {}).get("gate") == gate and gate)
        result = {
            "schema": "chronosml-scenario1/1", "id": scenario_id, "synthetic_data": True, "note": SYNTHETIC_NOTE,
            "mode": cfg["mode"], "runner_image": image,
            "victoriametrics_image": pinned_image("victoriametrics") if cfg["mode"] == "local" else None,
            "data": {"rows": cfg["rows"], "fraud_rate": cfg["fraud_rate"], "seed": cfg["seed"], "params": cfg["params"]},
            "precondition": {"champion_version": precondition, "trained_on": "clean data (profile normal)",
                             "run_id": boot_lineage["run_id"], "data_version": boot_lineage.get("data_version")},
            "trigger": {"profile": "poisoned", "poison_rate": cfg["poison_rate"], "seed": cfg["seed"] + 1,
                        "dataset_sha256": poisoned_sha, "flow_run_id": blocked.get("flow_run_id"),
                        "flow_state": blocked.get("state")},
            "decision": decision, "blocking_gate": gate, "reasons": list(lineage.get("reasons") or []),
            "alias_before": before["champion"], "alias_after": after["champion"],
            "active_version_before": active_before["version"], "active_version_after": active_after["version"],
            "active_sha256_unchanged": active_before["sha256"] == active_after["sha256"],
            "provenance_verified": verify_before["exit_code"] == 0 and verify_after["exit_code"] == 0,
            "blocked_metric_values": values, "alert": alert,
            "expected_file": Path(cfg["expected"]).name,
            "environment": _read_json(bundle / "environment.json"),
            "commands": session.commands,
        }
        _write_json(bundle / "scenario1.json", result)
        _write_text(bundle / "scenario1.md", "written after the check\n")  # the check lists scenario1.md as required
        result["checks"] = checker.check_bundle(bundle, expected)
        result["check_passed"] = all(c["ok"] for c in result["checks"])
        _write_json(bundle / "scenario1.json", result)
        _write_text(bundle / "scenario1.md", render_markdown(result))
        result["bundle"] = str(bundle)
        return result
    finally:
        session.close()
        if cfg["keep_work"]:
            print("work folder kept: %s" % work, file=sys.stderr)
        else:
            shutil.rmtree(work, ignore_errors=True)


def parse_args(argv):
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--mode", choices=MODES, default="local", help="local: sqlite MLflow, ephemeral Prefect; stack: Compose services")
    p.add_argument("--dry-run", action="store_true", help="print the commands and run nothing")
    p.add_argument("--image", default=None, help="runner image (default: build mlops/runner as %s)" % DEFAULT_IMAGE)
    p.add_argument("--output-dir", default=str(DEFAULT_OUTPUT))
    p.add_argument("--expected", default=str(DEFAULT_EXPECTED))
    p.add_argument("--id", default=None, help="scenario id SC1-YYYYMMDD-NN (default: next free number of today)")
    p.add_argument("--rows", type=int, default=20000, help="rows of the clean and of the poisoned dataset")
    p.add_argument("--poison-rate", type=float, default=0.05, help="share of the labels flipped in the poisoned dataset")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--fraud-rate", type=float, default=0.01,
                   help="fraud share of the SYNTHETIC data; the test split needs enough positive rows")
    p.add_argument("--params", choices=("demo", "repo"), default="demo",
                   help="demo: small XGBoost model (20 trees, depth 3); repo: models/training/params.v2.yaml")
    p.add_argument("--network", default="chronosml", help="stack mode: the Compose network")
    p.add_argument("--mlflow-uri", default=None, help="stack mode: MLflow tracking URI (default http://mlflow:5000)")
    p.add_argument("--prefect-api", default="http://prefect:4200/api", help="stack mode: Prefect API URL")
    p.add_argument("--vm-url", default="http://victoriametrics:8428", help="stack mode: VictoriaMetrics URL (VM_URL of the pipeline)")
    p.add_argument("--inference-url", default="http://inference-api:8000", help="stack mode: inference API URL (GET /ready)")
    p.add_argument("--metric-wait", type=float, default=60.0, help="seconds to wait for the blocked metric in VictoriaMetrics")
    p.add_argument("--alert-wait", type=float, default=150.0, help="stack mode: seconds to wait for the alert in vmalert")
    p.add_argument("--keep-work", action="store_true", help="keep the temporary work folder (keys included) for debugging")
    return p.parse_args(argv)


def build_config(args):
    if args.rows < 5000:
        raise DemoError("--rows must be at least 5000 (the test split and the cleanlab folds need rows)")
    if not 0.0 < args.fraud_rate < 1.0:
        raise DemoError("--fraud-rate must be between 0 and 1")
    if not 0.0 < args.poison_rate < 0.5:
        raise DemoError("--poison-rate must be between 0 and 0.5")
    if args.seed < 0:
        raise DemoError("--seed must not be negative")
    cfg = {k: getattr(args, k) for k in ("mode", "output_dir", "expected", "id", "rows", "poison_rate", "seed", "fraud_rate",
                                         "params", "network", "prefect_api", "vm_url", "inference_url", "metric_wait",
                                         "alert_wait", "keep_work")}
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
            raise DemoError("--id must look like SC1-YYYYMMDD-NN, got %r" % cfg["id"])
        if args.dry_run:
            for line in plan(cfg):
                print(line)
            return 0
        result = run(cfg, docker)
    except (DemoError, OSError, subprocess.TimeoutExpired) as exc:
        print("scenario1: %s" % exc, file=sys.stderr)
        return 2
    print("scenario 1 evidence written to %s" % result["bundle"])
    print("decision: %s by the gate %s (champion alias %s -> %s)" % (
        result["decision"], result["blocking_gate"], result["alias_before"], result["alias_after"]))
    for reason in result["reasons"]:
        print("reason: %s" % reason)
    for c in result["checks"]:
        if not c["ok"]:
            print("expected-output check FAILED: %s (%s)" % (c["name"], c["detail"]), file=sys.stderr)
    return 0 if result["check_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
