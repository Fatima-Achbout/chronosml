"""T-084: configuration scan gate (security/ci/config-scan.sh, security/config/check_config.py).

Host tests exercise the rule engine with small generated configurations, the exceptions file and the
documentation. Live tests run 'bash infrastructure/ci/run-gate.sh config-scan' in a Docker image built
from security/ci/images/config-scan (pinned Trivy, helm, bash, python3 and PyYAML) on a writable copy of
the repository files, so nothing is written inside the repository. The gate runs offline with
TRIVY_SKIP_CHECK_UPDATE=true (the checks bundled in the pinned Trivy binary).

Dates: the tests that require 'the exception has not expired' (the committed entries of
security/exceptions.json) depend on the current date and will start failing over time. Renew or remove
the exception after review. Trivy results are tied to the bundled checks of the pinned version.
"""
import datetime
import importlib.util
import json
import secrets
import shutil
import uuid

import pytest
import yaml

from tests._lib import dockerfile_policy, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

CI_DIR = REPO_ROOT / "security" / "ci"
CONFIG_DIR = REPO_ROOT / "security" / "config"
GATE = CI_DIR / "config-scan.sh"
POLICY = CONFIG_DIR / "check_config.py"
DOCKERFILE = CI_DIR / "images" / "config-scan" / "Dockerfile"
EXCEPTIONS = REPO_ROOT / "security" / "exceptions.json"
SECRETS_MD = REPO_ROOT / "security" / "SECRETS.md"
TODAY = datetime.date(2026, 12, 19)
RENDERED = "gitops/envs/local/values-app.rendered.yaml"


def _load_policy():
    spec = importlib.util.spec_from_file_location("chronosml_check_config", POLICY)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cc = _load_policy()


# ================================================================== host: files and documentation
def test_entrypoint_files_use_lf_and_fail_closed():
    for path in (GATE, POLICY, DOCKERFILE, CONFIG_DIR / "README.md"):
        assert b"\r" not in path.read_bytes(), path
    text = GATE.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    for needle in ("BLOCKED: ${tool} not installed", "BLOCKED: trivy config did not produce a report",
                   "helm template", "trivy config --severity HIGH,CRITICAL", "check_config.py", "reports/config-scan",
                   "gitops/envs", "exit 2"):
        assert needle in text, needle
    assert "*.sh text eol=lf" in (REPO_ROOT / "security" / ".gitattributes").read_text(encoding="utf-8")


def test_dockerfile_uses_the_pinned_trivy_and_helm_images():
    text = DOCKERFILE.read_text(encoding="utf-8")
    first = next(line for line in text.splitlines() if line.startswith("FROM "))
    assert first == "FROM " + PINNED_IMAGES["trivy"]
    assert "COPY --from=%s /usr/bin/helm" % PINNED_IMAGES["helm"] in text
    for package in ("bash=", "python3=", "py3-yaml="):
        assert package in text, "%s must be pinned" % package
    assert "USER 10001" in text
    assert (DOCKERFILE.parent / ".dockerignore").is_file()
    assert dockerfile_policy.check(DOCKERFILE) == []


def test_readme_documents_the_gate_and_the_date_dependence():
    ci = (CI_DIR / "README.md").read_text(encoding="utf-8")
    cfg = (CONFIG_DIR / "README.md").read_text(encoding="utf-8")
    for needle in ("config-scan.sh", "check_config.py", "images/config-scan/Dockerfile", "reports/config-scan",
                   "security/exceptions.json".replace("security/", "../"), "exit 2",
                   "depend on the current date", "start failing over time",
                   "renew or remove the exception after review", "has not expired"):
        assert needle in ci, needle
    for rule in ("k8s-privileged", "k8s-limits", "k8s-image-pin", "k8s-secret-literal", "compose-port-binding",
                 "k6-external-url", "k6-credential", "chaos-namespace", "chaos-duration", "chronosml-test",
                 "owner", "justification", "expires", "start failing over time"):
        assert rule in cfg, rule


def test_committed_exceptions_are_valid_and_not_expired():
    """Depends on the current date: fails once an entry passes its expiry date (renew or remove it after review)."""
    data = json.loads(EXCEPTIONS.read_text(encoding="utf-8"))
    entries, problems = cc.validate_exceptions(data, datetime.date.today())
    assert problems == [], problems
    assert len(entries) == len([e for e in data["exceptions"] if e.get("tool") == "config-scan"])
    for entry in entries:
        assert entry["justification"] and entry["owner"] and entry["expires"], entry
    for entry in data["exceptions"]:  # the gate prints these; show them in 'pytest -s' too
        print("committed exception:", json.dumps(entry, sort_keys=True))


# ================================================================== host: rule engine on generated configuration
def hardened_container(name="inference-api", image="ghcr.io/example/chronosml-inference-api:abc1234"):
    return {
        "name": name, "image": image,
        "resources": {"requests": {"cpu": "250m", "memory": "512Mi"}, "limits": {"cpu": "1", "memory": "768Mi"}},
        "securityContext": {"runAsNonRoot": True, "runAsUser": 10001, "readOnlyRootFilesystem": True,
                            "allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
        "envFrom": [{"configMapRef": {"name": name}}, {"secretRef": {"name": "chronosml-postgres"}}],
        "env": [{"name": "POSTGRES_PASSWORD",
                 "valueFrom": {"secretKeyRef": {"name": "chronosml-postgres", "key": "POSTGRES_PASSWORD"}}}],
    }


def workload(kind, name, container, volumes=None, **pod):
    spec = {"containers": [container], "volumes": volumes or [{"name": "tmp", "emptyDir": {}}]}
    spec.update(pod)
    return {"apiVersion": "apps/v1", "kind": kind, "metadata": {"name": name}, "spec": {"template": {"spec": spec}}}


def baseline_docs():
    postgres = {"name": "postgres", "image": "postgres:16-alpine",
                "resources": {"limits": {"cpu": "500m", "memory": "512Mi"}}}
    return [
        workload("Deployment", "inference-api", hardened_container()),
        workload("StatefulSet", "postgres", postgres),
        {"apiVersion": "v1", "kind": "ConfigMap", "metadata": {"name": "inference-api"}, "data": {"LOG_LEVEL": "INFO"}},
    ]


def make_config(tmp_path, docs=None):
    """A complete scan input: generated rendered manifests plus the real Compose, k6 and chaos files."""
    root = tmp_path / "cfg"
    stage = root / "stage"
    rendered = stage / RENDERED
    rendered.parent.mkdir(parents=True)
    rendered.write_text(yaml.safe_dump_all(docs if docs is not None else baseline_docs()), encoding="utf-8")
    shutil.copy2(REPO_ROOT / "docker-compose.yml", root / "docker-compose.yml")
    (root / "infrastructure" / "stubs").mkdir(parents=True)
    shutil.copy2(REPO_ROOT / "infrastructure" / "stubs" / "compose.stubs.yml", root / "infrastructure" / "stubs" / "compose.stubs.yml")
    shutil.copytree(REPO_ROOT / "tests" / "load" / "k6", root / "k6")
    shutil.copytree(REPO_ROOT / "infrastructure" / "chaos", root / "chaos")
    (root / "exceptions.json").write_text(json.dumps({"exceptions": []}), encoding="utf-8")
    return root


def scan(root, capsys, trivy=(), today=TODAY, extra=()):
    args = ["--rendered", str(root / "stage"),
            "--compose", str(root / "docker-compose.yml"), str(root / "infrastructure" / "stubs" / "compose.stubs.yml"),
            "--k6", str(root / "k6"), "--chaos", str(root / "chaos"),
            "--secrets", str(SECRETS_MD), "--exceptions", str(root / "exceptions.json"),
            "--report-dir", str(root / "report"), "--today", today.isoformat(), *extra]
    if trivy:
        args += ["--trivy-report", *map(str, trivy), "--trivy-root", str(root / "stage")]
    code = cc.main(args)
    return code, capsys.readouterr().out


def edit(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text, (path, old)
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_baseline_configuration_passes(tmp_path, capsys):
    root = make_config(tmp_path)
    code, out = scan(root, capsys)
    assert code == 0, out
    assert "RESULT: PASSED" in out
    assert (root / "report" / "result.txt").read_text(encoding="utf-8").strip().endswith("(0 blocking findings)")
    assert json.loads((root / "report" / "findings.json").read_text(encoding="utf-8"))["result"] == "PASSED"


def _privileged(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["privileged"] = True


def _no_limits(docs):
    del docs[0]["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]


def _latest(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["image"] = "ghcr.io/example/chronosml-inference-api:latest"


def _untagged(docs):
    docs[1]["spec"]["template"]["spec"]["containers"][0]["image"] = "postgres"


def _literal_env(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["env"] = [{"name": "POSTGRES_PASSWORD", "value": secrets.token_hex(6)}]


def _literal_configmap(docs):
    docs[2]["data"]["MINIO_ROOT_PASSWORD"] = secrets.token_hex(6)


def _unknown_secret(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["env"][0]["valueFrom"]["secretKeyRef"]["name"] = "my-own-secret"


def _unknown_envfrom(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["envFrom"][1]["secretRef"]["name"] = "my-own-secret"


def _host_path(docs):
    docs[0]["spec"]["template"]["spec"]["volumes"].append({"name": "h", "hostPath": {"path": "/var/run/docker.sock"}})


def _host_network(docs):
    docs[0]["spec"]["template"]["spec"]["hostNetwork"] = True


def _host_pid(docs):
    docs[1]["spec"]["template"]["spec"]["hostPID"] = True


def _root_user(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["runAsUser"] = 0


def _not_read_only(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["readOnlyRootFilesystem"] = False


def _escalation(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["allowPrivilegeEscalation"] = True


def _keep_caps(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["securityContext"]["capabilities"] = {"drop": ["NET_RAW"]}


def _secret_object(docs):
    docs.append({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "x"}, "data": {"a": "Yg=="}})


def _url_password(docs):
    docs[0]["spec"]["template"]["spec"]["containers"][0]["env"].append(
        {"name": "DATABASE_URL", "value": "postgresql://user:%s@db:5432/x" % secrets.token_hex(4)})


K8S_CASES = [
    ("privileged pod", _privileged, "[k8s-privileged]", "privileged container"),
    ("missing limits", _no_limits, "[k8s-limits]", "no CPU limit"),
    ("missing memory limit", _no_limits, "[k8s-limits]", "no memory limit"),
    ("latest tag", _latest, "[k8s-image-pin]", "'latest' tag"),
    ("untagged image", _untagged, "[k8s-image-pin]", "has no tag or digest"),
    ("literal secret env", _literal_env, "[k8s-secret-literal]", "env POSTGRES_PASSWORD is a secret-like variable with a literal value"),
    ("literal secret in ConfigMap", _literal_configmap, "[k8s-secret-literal]", "ConfigMap key MINIO_ROOT_PASSWORD"),
    ("secret not inventoried", _unknown_secret, "[k8s-secret-ref]", "'my-own-secret'"),
    ("envFrom not inventoried", _unknown_envfrom, "[k8s-secret-ref]", "envFrom Secret 'my-own-secret'"),
    ("hostPath", _host_path, "[k8s-host-path]", "hostPath volume"),
    ("hostNetwork", _host_network, "[k8s-host-namespace]", "hostNetwork"),
    ("hostPID on a third-party pod", _host_pid, "[k8s-host-namespace]", "hostPID"),
    ("root user", _root_user, "[k8s-non-root]", "runAsUser=0"),
    ("writable root filesystem", _not_read_only, "[k8s-read-only-root]", "readOnlyRootFilesystem"),
    ("privilege escalation", _escalation, "[k8s-privilege-escalation]", "allowPrivilegeEscalation false"),
    ("capabilities kept", _keep_caps, "[k8s-capabilities]", "drop ALL capabilities"),
    ("Secret object", _secret_object, "[k8s-secret-object]", "renders a Secret object"),
    ("URL with a password", _url_password, "[k8s-secret-url]", "URL with a literal password"),
]


@pytest.mark.parametrize("label,mutate,rule,message", K8S_CASES, ids=[c[0] for c in K8S_CASES])
def test_kubernetes_violations_are_blocked_with_a_specific_message(tmp_path, capsys, label, mutate, rule, message):
    docs = baseline_docs()
    mutate(docs)
    root = make_config(tmp_path, docs)
    code, out = scan(root, capsys)
    assert code == 1, out
    assert rule in out and message in out, out
    assert RENDERED in out
    assert "RESULT: BLOCKED" in out


def test_custom_only_rules_do_not_apply_to_third_party_pods(tmp_path, capsys):
    docs = baseline_docs()  # the postgres StatefulSet has no securityContext at all
    root = make_config(tmp_path, docs)
    code, out = scan(root, capsys)
    assert code == 0, out


def _port(old, new):
    return lambda root: edit(root / "docker-compose.yml", old, new)


COMPOSE_CASES = [
    ("0.0.0.0 port", _port('"127.0.0.1:9092:9092"', '"0.0.0.0:9092:9092"'), "[compose-port-binding]", "not bound to 127.0.0.1"),
    ("no address", _port('"127.0.0.1:5432:5432"', '"5432:5432"'), "[compose-port-binding]", "all interfaces"),
    ("container port only", _port('"127.0.0.1:5432:5432"', '"5432"'), "[compose-port-binding]", "all interfaces"),
    ("secret literal", _port("GF_SECURITY_ADMIN_PASSWORD: ${GRAFANA_ADMIN_PASSWORD:?GRAFANA_ADMIN_PASSWORD is required, copy .env.example to .env}",
                             "GF_SECURITY_ADMIN_PASSWORD: not-a-real-password"), "[compose-secret-literal]", "literal value"),
    ("secret not inventoried", _port("GF_SECURITY_ADMIN_PASSWORD: ${GRAFANA_ADMIN_PASSWORD:?GRAFANA_ADMIN_PASSWORD is required, copy .env.example to .env}",
                                     "GF_SECURITY_ADMIN_PASSWORD: ${SOMETHING_ELSE}"), "[compose-secret-literal]", "not inventoried"),
    ("latest image", _port("image: grafana/grafana:11.2.2", "image: grafana/grafana:latest"), "[compose-image-pin]", "'latest' tag"),
    ("untagged image", _port("image: grafana/grafana:11.2.2", "image: grafana/grafana"), "[compose-image-pin]", "no tag or digest"),
    ("privileged", _port("    image: grafana/grafana:11.2.2\n", "    image: grafana/grafana:11.2.2\n    privileged: true\n"),
     "[compose-privileged]", "privileged: true"),
    ("host network", _port("    image: grafana/grafana:11.2.2\n", "    image: grafana/grafana:11.2.2\n    network_mode: host\n"),
     "[compose-privileged]", "network_mode: host"),
    ("missing limits", _port("""        limits:
          cpus: "0.1"
          memory: 128M
""", "        limits: {}\n"), "[compose-limits]", "no CPU limit"),
    ("not hardened", _port("    <<: *hardened\n    image: chronosml/producer:${IMAGE_TAG:-dev}\n",
                           "    user: \"0\"\n    image: chronosml/producer:${IMAGE_TAG:-dev}\n"),
     "[compose-hardening]", "user must be 10001"),
]


@pytest.mark.parametrize("label,mutate,rule,message", COMPOSE_CASES, ids=[c[0] for c in COMPOSE_CASES])
def test_compose_violations_are_blocked_with_a_specific_message(tmp_path, capsys, label, mutate, rule, message):
    root = make_config(tmp_path)
    mutate(root)
    code, out = scan(root, capsys)
    assert code == 1, out
    assert rule in out and message in out, out
    assert "docker-compose.yml" in out


def test_compose_long_port_syntax_is_checked(tmp_path, capsys):
    root = make_config(tmp_path)
    edit(root / "docker-compose.yml", '      - "127.0.0.1:8428:8428"\n',
         '      - target: 8428\n        published: 8428\n        host_ip: 0.0.0.0\n')
    code, out = scan(root, capsys)
    assert code == 1 and "[compose-port-binding]" in out and "0.0.0.0:8428" in out, out
    edit(root / "docker-compose.yml", "host_ip: 0.0.0.0", "host_ip: 127.0.0.1")
    code, out = scan(root, capsys)
    assert code == 0, out


def _k6(text):
    def mutate(root):
        lib = root / "k6" / "lib.js"
        lib.write_text(lib.read_text(encoding="utf-8") + "\n" + text + "\n", encoding="utf-8")
    return mutate


K6_CASES = [
    ("external URL", _k6("const EXTERNAL = 'https://api.example.com/predict';"), "[k6-external-url]", "api.example.com"),
    ("external IP", _k6("const IP = 'http://203.0.113.9:8000';"), "[k6-external-url]", "203.0.113.9"),
    ("password literal", _k6("const PASSWORD = 'hunter2-not-real';"), "[k6-credential]", "hard-coded credential"),
    ("token object", _k6("const headers = { token: 'abcdef123456' };"), "[k6-credential]", "hard-coded credential"),
    ("bearer header", _k6("const h = { 'Authorization': 'Bearer abcdefghijklmnop' };"), "[k6-credential]", "hard-coded credential"),
    ("credential default", _k6("const P = __ENV.API_PASSWORD || 'letmein';"), "[k6-credential]", "literal default"),
    ("URL with credentials", _k6("const U = `http://user:pw12345@localhost:8000`;"), "[k6-credential]", "embedded credentials"),
    ("external default", lambda root: edit(root / "k6" / "lib.js", "'http://inference-api:8000'", "'https://prod.example.org'"),
     "[k6-target]", "defaults to 'https://prod.example.org'"),
    ("hard-coded target", lambda root: edit(root / "k6" / "lib.js", "__ENV.TARGET_URL || 'http://inference-api:8000'", "'http://inference-api:8000'"),
     "[k6-target]", "no k6 script takes its target from an environment variable"),
    ("no default", lambda root: edit(root / "k6" / "lib.js", "__ENV.TARGET_URL || 'http://inference-api:8000'", "__ENV.TARGET_URL"),
     "[k6-target]", "has no default"),
]


@pytest.mark.parametrize("label,mutate,rule,message", K6_CASES, ids=[c[0] for c in K6_CASES])
def test_k6_violations_are_blocked_with_a_specific_message(tmp_path, capsys, label, mutate, rule, message):
    root = make_config(tmp_path)
    mutate(root)
    code, out = scan(root, capsys)
    assert code == 1, out
    assert rule in out and message in out, out
    assert "k6" in out


def test_k6_comments_and_local_targets_are_allowed(tmp_path, capsys):
    root = make_config(tmp_path)
    (root / "k6" / "lib.js").write_text(
        (root / "k6" / "lib.js").read_text(encoding="utf-8")
        + "\n// docs: https://k6.io/docs and password = 'x' in a comment\n/* token: 'x' https://example.com */\n"
        "const LOCAL = 'http://localhost:8000'; const SVC = 'http://inference-api.chronosml-app.svc.cluster.local:8000';\n",
        encoding="utf-8")
    code, out = scan(root, capsys)
    assert code == 0, out


def _chaos(old, new, name="network-delay.yaml"):
    return lambda root: edit(root / "chaos" / name, old, new)


CHAOS_CASES = [
    ("selector targets chronosml-app", _chaos("      - chronosml-test\n    labelSelectors", "      - chronosml-app\n    labelSelectors"),
     "[chaos-namespace]", "targets namespace 'chronosml-app'"),
    ("metadata in chronosml-app", _chaos("  namespace: chronosml-test\nspec:", "  namespace: chronosml-app\nspec:"),
     "[chaos-namespace]", "metadata.namespace is 'chronosml-app'"),
    ("two namespaces", _chaos("      - chronosml-test\n    labelSelectors", "      - chronosml-test\n      - chronosml-data\n    labelSelectors"),
     "[chaos-namespace]", "targets namespace 'chronosml-data'"),
    ("no namespaces", _chaos("  selector:\n    namespaces:\n      - chronosml-test\n", "  selector:\n"),
     "[chaos-namespace]", "has no namespaces"),
    ("no duration", _chaos("  duration: 5m", "  mode2: x"), "[chaos-duration]", "no duration"),
    ("duration too long", _chaos("duration: 5m", "duration: 2h"), "[chaos-duration]", "exceeds the 600s limit"),
    ("duration not a duration", _chaos("duration: 5m", "duration: forever"), "[chaos-duration]", "not a positive Go duration"),
    ("pod-kill in chronosml-app", _chaos("      - chronosml-test\n", "      - chronosml-app\n", "pod-kill.yaml"),
     "[chaos-namespace]", "targets namespace 'chronosml-app'"),
    ("uncovered kind", _chaos("kind: PodChaos", "kind: Workflow", "pod-kill.yaml"), "[chaos-kind]", "kind Workflow"),
]


@pytest.mark.parametrize("label,mutate,rule,message", CHAOS_CASES, ids=[c[0] for c in CHAOS_CASES])
def test_chaos_violations_are_blocked_with_a_specific_message(tmp_path, capsys, label, mutate, rule, message):
    root = make_config(tmp_path)
    mutate(root)
    code, out = scan(root, capsys)
    assert code == 1, out
    assert rule in out and message in out, out


def test_pod_kill_is_one_shot_but_other_actions_need_a_duration(tmp_path, capsys):
    root = make_config(tmp_path)
    code, out = scan(root, capsys)
    assert code == 0, out  # the committed pod-kill has no duration
    edit(root / "chaos" / "pod-kill.yaml", "action: pod-kill", "action: pod-failure")
    code, out = scan(root, capsys)
    assert code == 1 and "[chaos-duration]" in out and "no duration" in out, out


def test_chaos_schedule_is_checked_through_its_inner_experiment(tmp_path, capsys):
    root = make_config(tmp_path)
    schedule = {"apiVersion": "chaos-mesh.org/v1alpha1", "kind": "Schedule",
                "metadata": {"name": "s", "namespace": "chronosml-test"},
                "spec": {"schedule": "@every 1h", "type": "NetworkChaos",
                         "networkChaos": {"action": "delay", "mode": "one", "duration": "30s",
                                          "selector": {"namespaces": ["chronosml-app"]}}}}
    (root / "chaos" / "schedule.yaml").write_text(yaml.safe_dump(schedule), encoding="utf-8")
    code, out = scan(root, capsys)
    assert code == 1 and "targets namespace 'chronosml-app'" in out, out


# ------------------------------------------------------------------ exceptions
def _privileged_root(tmp_path):
    docs = baseline_docs()
    _privileged(docs)
    return make_config(tmp_path, docs)


def _entry(**changes):
    entry = {"tool": "config-scan", "rule_id": "k8s-privileged", "path": RENDERED,
             "justification": "synthetic test exception", "owner": "test-suite", "expires": "2027-06-30"}
    entry.update(changes)
    return entry


def _write_exceptions(root, entries):
    (root / "exceptions.json").write_text(json.dumps({"exceptions": entries}), encoding="utf-8")


def test_valid_exception_covers_a_finding_and_is_printed(tmp_path, capsys):
    root = _privileged_root(tmp_path)
    _write_exceptions(root, [_entry()])
    code, out = scan(root, capsys)
    assert code == 0, out
    assert "COVERED BY A VALID EXCEPTION" in out
    assert "owner test-suite, expires 2027-06-30, justification: synthetic test exception" in out
    assert "[k8s-privileged]" in out


def test_exception_for_another_path_or_resource_does_not_cover(tmp_path, capsys):
    root = _privileged_root(tmp_path)
    _write_exceptions(root, [_entry(path="gitops/envs/local/other.rendered.yaml"), _entry(resource="Deployment/other")])
    code, out = scan(root, capsys)
    assert code == 1 and "BLOCKING" in out, out
    _write_exceptions(root, [_entry(resource="Deployment/inference-api")])
    code, out = scan(root, capsys)
    assert code == 0, out


def test_expired_exception_blocks_even_without_a_finding(tmp_path, capsys):
    root = make_config(tmp_path)
    _write_exceptions(root, [_entry(expires="2026-12-18")])
    code, out = scan(root, capsys)
    assert code == 1, out
    assert "INVALID OR EXPIRED EXCEPTIONS" in out and "expired on 2026-12-18" in out
    _write_exceptions(root, [_entry(expires="2026-12-19")])  # valid through the expiry day
    code, out = scan(root, capsys)
    assert code == 0, out


@pytest.mark.parametrize("change", [
    {"owner": ""}, {"justification": " "}, {"expires": "31/12/2027"}, {"expires": "2027-1-5"}, {"rule_id": ""},
    {"path": ""}, {"extra": "field"},
])
def test_invalid_exception_entries_block(tmp_path, capsys, change):
    root = make_config(tmp_path)
    _write_exceptions(root, [_entry(**change)])
    code, out = scan(root, capsys)
    assert code == 1 and "INVALID OR EXPIRED EXCEPTIONS" in out, out


def test_exception_missing_a_field_blocks_and_other_tools_are_ignored(tmp_path, capsys):
    root = make_config(tmp_path)
    entry = _entry()
    del entry["expires"]
    _write_exceptions(root, [entry, {"tool": "semgrep", "rule_id": "x"}])
    code, out = scan(root, capsys)
    assert code == 1 and "missing or empty field(s): expires" in out, out
    _write_exceptions(root, [{"tool": "semgrep", "rule_id": "x"}])
    code, _ = scan(root, capsys)
    assert code == 0


# ------------------------------------------------------------------ trivy report handling
def _trivy_report(path, root):
    def misconf(identifier, severity, message, start_line=7, content=None):
        item = {"ID": identifier, "AVDID": "AVD-%s" % identifier, "Severity": severity, "Status": "FAIL", "Message": message,
                "CauseMetadata": {"StartLine": start_line}}
        if content is not None:
            item["CauseMetadata"]["Code"] = {"Lines": [{"Number": start_line, "Content": content, "IsCause": True}]}
        return item
    report = {"Results": [
        {"Target": "%s/%s" % (root, RENDERED), "Misconfigurations": [
            misconf("KSV999", "HIGH", "Container 'inference-api' of Deployment 'inference-api' should do better"),
            misconf("KSV998", "MEDIUM", "medium findings never block"),
            misconf("KSV997", "CRITICAL", "Container 'inference-api' of Deployment 'inference-api' is critical")]},
        {"Target": "%s/application/x/Dockerfile" % root, "Misconfigurations": [
            misconf("DS031", "CRITICAL", 'Possible exposure of secret env "GPG_KEY" in ENV', 11, "ENV GPG_KEY="),
            misconf("DS031", "CRITICAL", 'Possible exposure of secret env "DB_PASSWORD" in ENV', 12, "ENV DB_PASSWORD=hunter2")]},
    ]}
    path.write_text(json.dumps(report), encoding="utf-8")
    return path


@pytest.mark.parametrize("secret_id", ["DS031", "DS-0031"])
def test_trivy_high_and_critical_block_and_can_be_excepted(tmp_path, capsys, secret_id):
    root = make_config(tmp_path)
    report = _trivy_report(tmp_path / "trivy.json", str(root / "stage").replace("\\", "/"))
    report.write_text(report.read_text(encoding="utf-8").replace("DS031", secret_id), encoding="utf-8")
    code, out = scan(root, capsys, trivy=[report])
    assert code == 1, out
    assert "[KSV999]" in out and "[KSV997]" in out and "[DS031]" in out
    assert "KSV998" not in out, "MEDIUM must not appear"
    assert 'secret env "DB_PASSWORD"' in out and "BLOCKING" in out
    assert "NOT COUNTED" in out and 'secret env "GPG_KEY"' in out.split("NOT COUNTED")[1]
    assert 'secret env "GPG_KEY"' not in out.split("NOT COUNTED")[0]
    _write_exceptions(root, [
        _entry(rule_id="KSV999", resource="Deployment/inference-api container inference-api"),
        _entry(rule_id="AVD-KSV997"),
        _entry(rule_id="DS031", path="application/x/Dockerfile")])
    code, out = scan(root, capsys, trivy=[report])
    assert code == 0, out
    assert out.count("owner test-suite") == 3


# ------------------------------------------------------------------ fail closed
def test_missing_inputs_exit_2(tmp_path, capsys):
    root = make_config(tmp_path)
    shutil.rmtree(root / "k6")
    code, out = scan(root, capsys)
    assert code == 2 and "BLOCKED" in out and "k6" in out
    root = make_config(tmp_path / "b")
    shutil.rmtree(root / "stage")
    code, out = scan(root, capsys)
    assert code == 2 and "no rendered manifest" in out
    root = make_config(tmp_path / "c")
    (root / "exceptions.json").unlink()
    code, out = scan(root, capsys)
    assert code == 2 and "exceptions file" in out
    root = make_config(tmp_path / "d")
    (root / "stage" / RENDERED).write_text("kind: [unterminated", encoding="utf-8")
    code, out = scan(root, capsys)
    assert code == 2 and "cannot read YAML" in out


def test_secret_inventory_is_parsed_from_secrets_md():
    objects, keys, variables = cc.parse_inventory(SECRETS_MD.read_text(encoding="utf-8"))
    assert {"chronosml-postgres", "chronosml-minio", "chronosml-grafana"} <= objects
    assert "POSTGRES_PASSWORD" in keys["chronosml-postgres"] and "admin-password" in keys["chronosml-grafana"]
    assert {"POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY", "GRAFANA_ADMIN_PASSWORD"} <= variables
    with pytest.raises(cc.InputError):
        cc.parse_inventory("no table here")


# ================================================================== live: the gate in a Docker image
COPY_DIRS = ("application", "gitops", "infrastructure", "mlops", "models", "security", "tests/load", "tests/fixtures/db")
COPY_FILES = ("docker-compose.yml", ".env.example")
REPORT = "reports/config-scan"


@pytest.fixture(scope="module")
def gate_image():
    require_docker()
    return images.build_image(DOCKERFILE.parent, "config-scan-gate")


@pytest.fixture(scope="module")
def base_copy(tmp_path_factory):
    """Writable copy of the files the gate reads; each live case copies it again before changing it."""
    base = tmp_path_factory.mktemp("t084-base") / "work"
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache", ".terraform", "reports", ".git")
    for rel in COPY_DIRS:
        shutil.copytree(REPO_ROOT / rel, base / rel, ignore=ignore)
    for rel in COPY_FILES:
        shutil.copy2(REPO_ROOT / rel, base / rel)
    shutil.copy2(REPO_ROOT / "infrastructure" / "ci" / "run-gate.sh", base / "infrastructure" / "ci" / "run-gate.sh")
    return base


def case_copy(base, tmp_path):
    work = tmp_path / "work"
    shutil.copytree(base, work)
    return work


def docker_gate(image, work, command=None, env=None):
    """Run the gate (or `command`, a bash -c string) in the image; return (exit code, output)."""
    name = "chronosml-test-%s" % uuid.uuid4().hex[:12]
    cmd = ["docker", "run", "--rm", "--name", name, "--label", images.TEST_LABEL, "--network", "none",
           "-e", "TRIVY_SKIP_CHECK_UPDATE=true", "-v", "%s:/work:rw" % work.as_posix(), "-w", "/work"]
    for key, value in (env or {}).items():
        cmd += ["-e", "%s=%s" % (key, value)]
    cmd += ["--entrypoint", "bash", image]
    cmd += ["-c", command] if command else ["infrastructure/ci/run-gate.sh", "config-scan"]
    try:
        res = run(cmd, timeout=1200)
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def findings(work):
    return json.loads((work / REPORT / "findings.json").read_text(encoding="utf-8"))


def edit_yaml(path, change):
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


@pytest.mark.live
def test_repository_passes_the_gate_and_prints_its_exceptions(tmp_path, gate_image, base_copy):
    work = case_copy(base_copy, tmp_path)
    code, out = docker_gate(gate_image, work)
    print(out)  # the covered findings and their exceptions are visible with 'pytest -s'
    assert code == 0, out[-6000:]
    assert "RESULT: PASSED" in out
    result = (work / REPORT / "result.txt").read_text(encoding="utf-8")
    assert result.strip().splitlines()[-1].startswith("RESULT: PASSED")
    assert (work / "reports" / "config-scan" / "report.txt").is_file()
    committed = [e for e in json.loads(EXCEPTIONS.read_text(encoding="utf-8"))["exceptions"] if e["tool"] == "config-scan"]
    for entry in committed:
        assert entry["rule_id"] in out and entry["owner"] in out and entry["expires"] in out and entry["justification"] in out, entry
    assert len(findings(work)["excepted"]) == len(committed)
    report = json.loads((work / REPORT / "trivy-config.json").read_text(encoding="utf-8"))
    targets = {r["Target"] for r in report["Results"]}
    values = sorted(p.relative_to(REPO_ROOT).as_posix() for p in (REPO_ROOT / "gitops" / "envs").rglob("values-*.yaml"))
    assert len(values) >= 7
    for path in values:
        assert path.replace(".yaml", ".rendered.yaml") in targets, path
    for folder in ("application", "infrastructure", "models", "mlops", "security"):
        for dockerfile in dockerfile_policy.find_dockerfiles(REPO_ROOT / folder):
            assert dockerfile.relative_to(REPO_ROOT).as_posix() in targets, dockerfile


def _live_privileged(work):
    edit_yaml(work / "gitops/envs/local/values-inference-api.yaml", lambda d: d.update(securityContext={"privileged": True}))


def _live_privileged_deployment(work):
    """The test environment renders a Deployment (the local one a Rollout, a kind Trivy does not know)."""
    edit_yaml(work / "gitops/envs/test/values-inference-api.yaml", lambda d: d.update(securityContext={"privileged": True}))


def _live_no_memory_limit(work):
    # The chart itself rejects an empty 'resources', so only the memory limit is removed.
    edit_yaml(work / "gitops/envs/local/values-inference-api.yaml", lambda d: d["resources"]["limits"].pop("memory"))


def _live_latest(work):
    edit(work / "docker-compose.yml", "image: grafana/grafana:11.2.2", "image: grafana/grafana:latest")


def _live_literal_env(work):
    value = secrets.token_hex(6)  # generated now, never committed
    edit_yaml(work / "gitops/envs/local/values-inference-api.yaml", lambda d: d["env"].update(POSTGRES_PASSWORD=value))


def _live_port(work):
    edit(work / "docker-compose.yml", '"127.0.0.1:9092:9092"', '"0.0.0.0:9092:9092"')


def _live_k6_url(work):
    lib = work / "tests/load/k6/lib.js"
    lib.write_text(lib.read_text(encoding="utf-8") + "\nexport const EXTERNAL = 'https://api.example.com/predict';\n", encoding="utf-8")


def _live_k6_password(work):
    lib = work / "tests/load/k6/lib.js"
    lib.write_text(lib.read_text(encoding="utf-8") + "\nexport const PASSWORD = 'hunter2-not-real';\n", encoding="utf-8")


def _live_chaos(work):
    edit(work / "infrastructure/chaos/network-delay.yaml", "      - chronosml-test\n    labelSelectors", "      - chronosml-app\n    labelSelectors")


LIVE_CASES = [
    ("privileged pod", _live_privileged, "[k8s-privileged]", "privileged container"),
    ("missing limits", _live_no_memory_limit, "[k8s-limits]", "no memory limit"),
    ("latest tag", _live_latest, "[compose-image-pin]", "grafana/grafana:latest' uses the 'latest' tag"),
    ("literal secret env", _live_literal_env, "[k8s-secret-literal]", "ConfigMap key POSTGRES_PASSWORD"),
    ("0.0.0.0 Compose port", _live_port, "[compose-port-binding]", "0.0.0.0:9092:9092"),
    ("k6 external URL", _live_k6_url, "[k6-external-url]", "api.example.com"),
    ("k6 password", _live_k6_password, "[k6-credential]", "hard-coded credential"),
    ("chaos targets chronosml-app", _live_chaos, "[chaos-namespace]", "targets namespace 'chronosml-app'"),
]


@pytest.mark.live
@pytest.mark.parametrize("label,mutate,rule,message", LIVE_CASES, ids=[c[0] for c in LIVE_CASES])
def test_gate_blocks_each_violation_with_a_specific_message(tmp_path, gate_image, base_copy, label, mutate, rule, message):
    work = case_copy(base_copy, tmp_path)
    mutate(work)
    code, out = docker_gate(gate_image, work)
    assert code == 1, out[-6000:]
    assert rule in out and message in out, out[-6000:]
    assert "RESULT: BLOCKED" in out
    assert any(item["rule"] == rule.strip("[]") for item in findings(work)["blocking"])
    assert "BLOCKED" in (work / REPORT / "result.txt").read_text(encoding="utf-8")


@pytest.mark.live
def test_trivy_findings_are_covered_by_exceptions_and_expired_ones_block(tmp_path, gate_image, base_copy):
    work = case_copy(base_copy, tmp_path)
    _live_privileged_deployment(work)
    code, out = docker_gate(gate_image, work)
    assert code == 1, out[-6000:]
    blocking = findings(work)["blocking"]
    assert {"k8s-privileged"} <= {item["rule"] for item in blocking}
    assert any(not item["rule"].startswith(("k8s-", "compose-", "k6-", "chaos-")) for item in blocking), \
        "Trivy should also flag the privileged container (KSV017)"

    committed = json.loads(EXCEPTIONS.read_text(encoding="utf-8"))["exceptions"]
    new = [{"tool": "config-scan", "rule_id": item["rule"], "path": item["path"], "resource": item["resource"],
            "owner": "test-suite", "justification": "generated by T-084 for a synthetic privileged pod",
            "expires": "2999-12-31"} for item in blocking]
    (work / "security" / "exceptions.json").write_text(json.dumps({"exceptions": committed + new}), encoding="utf-8")
    code, out = docker_gate(gate_image, work)
    assert code == 0, out[-6000:]
    assert "COVERED BY A VALID EXCEPTION" in out and "owner test-suite, expires 2999-12-31" in out

    for entry in new:
        entry["expires"] = "2000-01-01"
    (work / "security" / "exceptions.json").write_text(json.dumps({"exceptions": committed + new}), encoding="utf-8")
    code, out = docker_gate(gate_image, work)
    assert code == 1, out[-6000:]
    assert "INVALID OR EXPIRED EXCEPTIONS" in out and "expired on 2000-01-01" in out


@pytest.mark.live
def test_gate_fails_closed_without_tools_or_inputs(tmp_path, gate_image, base_copy):
    work = case_copy(base_copy, tmp_path / "a")
    code, out = docker_gate(gate_image, work, command='PATH=/usr/bin:/bin exec bash infrastructure/ci/run-gate.sh config-scan')
    assert code == 2 and "BLOCKED: helm not installed" in out, out
    code, out = docker_gate(gate_image, work, command=(
        "mkdir -p /tmp/only-helm && ln -s /usr/local/bin/helm /tmp/only-helm/helm && "
        "PATH=/tmp/only-helm:/usr/bin:/bin exec bash infrastructure/ci/run-gate.sh config-scan"))
    assert code == 2 and "BLOCKED: trivy not installed" in out, out
    shutil.rmtree(work / "tests" / "load" / "k6")
    code, out = docker_gate(gate_image, work)
    assert code == 2 and "BLOCKED: required directory tests/load/k6 not found" in out, out
    work = case_copy(base_copy, tmp_path / "b")
    (work / "gitops" / "envs" / "local" / "values-obs.yaml").write_text("namespace: chronosml-obs\nunknownKey: [\n", encoding="utf-8")
    code, out = docker_gate(gate_image, work)
    assert code == 2 and "BLOCKED: helm template failed for gitops/envs/local/values-obs.yaml" in out, out
    work = case_copy(base_copy, tmp_path / "c")
    (work / "security" / "exceptions.json").write_text("{not json", encoding="utf-8")
    code, out = docker_gate(gate_image, work)
    assert code == 2 and "BLOCKED: cannot read exceptions file" in out, out
