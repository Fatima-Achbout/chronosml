#!/usr/bin/env python3
"""ChronosML configuration scan policy (config-scan gate, CONTRACT section 9, ADR-0013).

Called by security/ci/config-scan.sh after it rendered the Helm charts and ran 'trivy config'.
Needs only the standard library and PyYAML. Reads files and writes nothing but the report.

Checks (rule ids in brackets, each violation names rule, file, resource and a specific message):

  Rendered Kubernetes manifests (*.rendered.yaml in --rendered)
    every pod:    [k8s-privileged] [k8s-host-path] [k8s-host-namespace] [k8s-limits] [k8s-image-pin]
    custom pods:  [k8s-non-root] [k8s-read-only-root] [k8s-privilege-escalation] [k8s-capabilities]
                  (custom = producer, inference-api, forecaster, console, mlflow or an image named chronosml-*)
    secret rules: [k8s-secret-literal] [k8s-secret-ref] [k8s-secret-object] [k8s-secret-url]
  Compose files (--compose; the first file is the base file, the others are overrides)
                  [compose-port-binding] [compose-secret-literal] [compose-secret-url] [compose-privileged]
                  [compose-host-mount] [compose-image-pin] and, base file only, [compose-limits]
                  [compose-hardening]
  k6 scripts (--k6)
                  [k6-target] [k6-external-url] [k6-credential]
  Chaos Mesh manifests (--chaos)
                  [chaos-namespace] [chaos-duration] [chaos-kind]
  Trivy misconfigurations (--trivy-report, HIGH and CRITICAL only; rule id = Trivy id, e.g. KSV014)

Exceptions: security/exceptions.json entries with tool 'config-scan' and the fields tool, rule_id, path,
justification, owner, expires (YYYY-MM-DD), optional resource. An entry covers findings with the same rule
id (or Trivy AVD id) and path (and resource when given). An invalid or expired entry blocks, even when it
matches nothing. Entries of other tools are not judged here.

Exit codes: 0 passed, 1 blocked, 2 an input is missing or unreadable (fail closed).
"""
import argparse
import datetime
import json
import re
import sys
from pathlib import Path

import yaml

TOOL = "config-scan"
EXIT_OK, EXIT_BLOCK, EXIT_INPUT = 0, 1, 2

TEST_NAMESPACE = "chronosml-test"  # ADR-0011 (proposed): the only namespace chaos may target
CUSTOM_UID = 10001
CUSTOM_WORKLOADS = ("producer", "inference-api", "forecaster", "console", "mlflow")
MAX_CHAOS_SECONDS = 600
REQUIRED_FIELDS = ("tool", "rule_id", "path", "justification", "owner", "expires")
OPTIONAL_FIELDS = ("resource",)
BLOCKING_SEVERITIES = ("HIGH", "CRITICAL")

POD_KINDS = ("Pod", "Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "ReplicationController", "Job",
             "CronJob", "Rollout")
SECRET_TOKENS = ("PASSWORD", "PASSWD", "PWD", "SECRET", "TOKEN", "KEY", "CREDENTIAL", "CREDENTIALS",
                 "PASSPHRASE", "APIKEY")
CHAOS_KINDS = ("NetworkChaos", "PodChaos", "StressChaos", "IOChaos", "HTTPChaos", "DNSChaos", "TimeChaos",
               "KernelChaos", "Schedule")
ONE_SHOT = (("PodChaos", "pod-kill"), ("PodChaos", "container-kill"))
DURATION_UNITS = {"ns": 1e-9, "us": 1e-6, "\u00b5s": 1e-6, "ms": 1e-3, "s": 1.0, "m": 60.0, "h": 3600.0}
URL_USERINFO = re.compile(r"://[^/\s:@$]+:([^/\s@]+)@")


class InputError(Exception):
    """An input file is missing or unreadable (exit 2)."""


def violation(rule, path, resource, message):
    return {"rule": rule, "path": norm_path(path), "resource": resource or "", "message": message}


def norm_path(path):
    text = str(path).replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    return text


def is_secret_name(name):
    return any(token in SECRET_TOKENS for token in re.split(r"[^A-Z0-9]+", str(name).upper()))


def interpolated_names(text):
    """Names of the ${VAR...} and $VAR interpolations of a Compose value ('$$' is an escaped dollar)."""
    text = str(text).replace("$$", "")
    return [a or b for a, b in re.findall(r"\$\{([A-Za-z_][A-Za-z0-9_]*)|\$([A-Za-z_][A-Za-z0-9_]*)", text)]


class _Loader(yaml.SafeLoader):
    """SafeLoader that accepts Compose merge tags such as !override and !reset (the value is kept)."""


def _unknown_tag(loader, tag_suffix, node):
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    return loader.construct_scalar(node)


_Loader.add_multi_constructor("!", _unknown_tag)


def load_yaml_docs(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return [doc for doc in yaml.load_all(handle, Loader=_Loader) if doc is not None]
    except (OSError, UnicodeDecodeError, yaml.YAMLError) as exc:
        raise InputError("cannot read YAML %s: %s" % (norm_path(path), " ".join(str(exc).split())))


# ------------------------------------------------------------------ secret inventory (security/SECRETS.md)
def parse_inventory(text):
    """Return (secret object names, {secret: keys}, inventoried variable names) from SECRETS.md."""
    objects, keys, variables = set(), {}, set()
    for secret, key in re.findall(r"Secret `([^`]+)`, key `([^`]+)`", text):
        objects.add(secret)
        keys.setdefault(secret, set()).add(key)
    in_table = False
    for line in text.splitlines():
        if line.startswith("| Secret |"):
            in_table = True
            continue
        if in_table:
            if not line.startswith("|"):
                in_table = False
                continue
            first_cell = line.split("|")[1] if line.count("|") >= 2 else ""
            variables.update(re.findall(r"`([A-Z][A-Z0-9_]+)`", first_cell))
    if not objects or not variables:
        raise InputError("security/SECRETS.md has no parsable secret inventory")
    return objects, keys, variables


# ------------------------------------------------------------------ Kubernetes
def pod_spec(doc):
    kind = doc.get("kind")
    spec = doc.get("spec") or {}
    if kind == "Pod":
        return spec
    if kind == "CronJob":
        return (((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec")
    if kind in POD_KINDS:
        return (spec.get("template") or {}).get("spec")
    return None


def image_problem(image):
    """None when the reference carries a tag or digest and is not 'latest'; otherwise a message."""
    image = str(image)
    if "@sha256:" in image:
        return None
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return "image '%s' has no tag or digest (Kubernetes would pull 'latest')" % image
    tag = last.split(":", 1)[1]
    if not tag or tag.lower() == "latest":
        return "image '%s' uses the 'latest' tag (pin a tag or digest)" % image
    return None


def is_custom(workload, container):
    image = str(container.get("image", ""))
    repo = image.split("@", 1)[0].rsplit(":", 1)[0] if ":" in image.rsplit("/", 1)[-1] else image
    base = repo.rsplit("/", 1)[-1]
    return (workload in CUSTOM_WORKLOADS or base.startswith("chronosml-") or repo.startswith("chronosml/"))


def check_manifest(doc, path, inventory, found):
    objects, keys, _ = inventory
    kind, meta = doc.get("kind"), doc.get("metadata") or {}
    workload = str(meta.get("name", "?"))
    label = "%s/%s" % (kind, workload)

    if kind == "Secret":
        if doc.get("data") or doc.get("stringData"):
            found.append(violation("k8s-secret-object", path, label,
                                   "chart renders a Secret object with data (secrets must come from Sealed Secrets, never from a chart)"))
        return
    if kind == "ConfigMap":
        for key, value in (doc.get("data") or {}).items():
            if is_secret_name(key) and str(value).strip() != "":
                found.append(violation("k8s-secret-literal", path, label,
                                       "ConfigMap key %s has a literal secret value (use secretKeyRef or envFrom of an inventoried Secret)" % key))
            if URL_USERINFO.search(str(value)):
                found.append(violation("k8s-secret-url", path, label,
                                       "ConfigMap key %s contains a URL with a literal password" % key))
        return

    pod = pod_spec(doc)
    if pod is None:
        return
    pod_sc = pod.get("securityContext") or {}
    if pod.get("hostNetwork"):
        found.append(violation("k8s-host-namespace", path, label, "hostNetwork is true"))
    if pod.get("hostPID"):
        found.append(violation("k8s-host-namespace", path, label, "hostPID is true"))
    if pod.get("hostIPC"):
        found.append(violation("k8s-host-namespace", path, label, "hostIPC is true"))
    for volume in pod.get("volumes") or []:
        if "hostPath" in volume:
            found.append(violation("k8s-host-path", path, label, "hostPath volume '%s' (%s) is forbidden" % (
                volume.get("name"), (volume["hostPath"] or {}).get("path"))))

    for container in (pod.get("containers") or []) + (pod.get("initContainers") or []):
        where = "%s container %s" % (label, container.get("name"))
        sc = container.get("securityContext") or {}
        if sc.get("privileged"):
            found.append(violation("k8s-privileged", path, where, "privileged container (securityContext.privileged is true)"))
        limits = (container.get("resources") or {}).get("limits") or {}
        for resource in ("cpu", "memory"):
            if not limits.get(resource):
                found.append(violation("k8s-limits", path, where, "no %s limit (resources.limits.%s is missing)" % (
                    "CPU" if resource == "cpu" else "memory", resource)))
        problem = image_problem(container.get("image", ""))
        if problem:
            found.append(violation("k8s-image-pin", path, where, problem))

        for env in container.get("env") or []:
            name = str(env.get("name", ""))
            ref = (env.get("valueFrom") or {}).get("secretKeyRef")
            if ref:
                secret, key = ref.get("name"), ref.get("key")
                if secret not in objects or key not in keys.get(secret, ()):
                    found.append(violation("k8s-secret-ref", path, where,
                                           "env %s reads key '%s' of Secret '%s', which is not inventoried in security/SECRETS.md" % (name, key, secret)))
            elif "valueFrom" not in env:
                value = str(env.get("value", ""))
                if is_secret_name(name) and value.strip() != "":
                    found.append(violation("k8s-secret-literal", path, where,
                                           "env %s is a secret-like variable with a literal value (use secretKeyRef of an inventoried Secret)" % name))
                if URL_USERINFO.search(value):
                    found.append(violation("k8s-secret-url", path, where, "env %s contains a URL with a literal password" % name))
        for source in container.get("envFrom") or []:
            secret = (source.get("secretRef") or {}).get("name")
            if "secretRef" in source and secret not in objects:
                found.append(violation("k8s-secret-ref", path, where,
                                       "envFrom Secret '%s' is not inventoried in security/SECRETS.md" % secret))
        for argument in (container.get("args") or []) + (container.get("command") or []):
            if URL_USERINFO.search(str(argument)) and "$(" not in str(argument):
                found.append(violation("k8s-secret-url", path, where, "argument contains a URL with a literal password"))

        if not is_custom(workload, container):
            continue
        run_as_user = sc.get("runAsUser", pod_sc.get("runAsUser"))
        non_root = sc.get("runAsNonRoot", pod_sc.get("runAsNonRoot"))
        if non_root is not True or run_as_user != CUSTOM_UID:
            found.append(violation("k8s-non-root", path, where,
                                   "custom service must run as non-root: runAsNonRoot true and runAsUser %d (found runAsNonRoot=%s, runAsUser=%s)" % (
                                       CUSTOM_UID, non_root, run_as_user)))
        if sc.get("readOnlyRootFilesystem") is not True:
            found.append(violation("k8s-read-only-root", path, where, "custom service must set readOnlyRootFilesystem true"))
        if sc.get("allowPrivilegeEscalation") is not False:
            found.append(violation("k8s-privilege-escalation", path, where, "custom service must set allowPrivilegeEscalation false"))
        dropped = [str(c).upper() for c in ((sc.get("capabilities") or {}).get("drop") or [])]
        if "ALL" not in dropped:
            found.append(violation("k8s-capabilities", path, where, "custom service must drop ALL capabilities"))


def check_rendered(directory, inventory, found):
    root = Path(directory)
    files = sorted(root.rglob("*.rendered.yaml")) if root.is_dir() else []
    if not files:
        raise InputError("no rendered manifest (*.rendered.yaml) under %s" % directory)
    checked = 0
    for file in files:
        rel = file.relative_to(root).as_posix()
        for doc in load_yaml_docs(file):
            if isinstance(doc, dict) and doc.get("kind"):
                checked += 1
                check_manifest(doc, rel, inventory, found)
    return len(files), checked


# ------------------------------------------------------------------ Compose
def port_problem(entry):
    """None when the published port is bound to loopback; else a message."""
    if isinstance(entry, dict):
        ip = str(entry.get("host_ip") or "")
        if entry.get("published") in (None, "") and not ip:
            return None  # not published on the host
        shown = "%s:%s" % (ip or "0.0.0.0", entry.get("published"))
    else:
        text = re.sub(r"\$\{[^}:-]+:?-([^}]*)\}", r"\1", str(entry))
        text = text.split("/", 1)[0]
        if text.startswith("["):
            ip, _, rest = text[1:].partition("]")
            ip, rest = ip, rest.lstrip(":")
            parts = [ip] + rest.split(":")
        else:
            parts = text.split(":")
        ip = parts[0] if len(parts) == 3 else ""
        shown = str(entry)
    if ip in ("127.0.0.1", "::1") or ip.startswith("127."):
        return None
    return "host port %s is not bound to 127.0.0.1 (found %s)" % (shown, ip or "no host address, so all interfaces")


def compose_env(service):
    env = service.get("environment") or {}
    if isinstance(env, dict):
        return list(env.items())
    pairs = []
    for item in env:
        name, sep, value = str(item).partition("=")
        pairs.append((name, value if sep else None))
    return pairs


def compose_tag_problem(image):
    image = str(image)
    if "@sha256:" in image:
        return None
    last = image.rsplit("/", 1)[-1]
    if ":" not in last:
        return "image '%s' has no tag or digest" % image
    tag = last.split(":", 1)[1]
    match = re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*(?::?-([^}]*))?\}", tag)
    if match:
        tag = match.group(1)
        if not tag:
            return "image '%s' has a tag variable without a pinned default" % image
    if tag.lower() == "latest":
        return "image '%s' uses the 'latest' tag (pin a tag or digest)" % image
    return None


def check_compose_file(file, base, inventory, found):
    _, _, variables = inventory
    path = norm_path(file)
    docs = load_yaml_docs(file)
    if len(docs) != 1 or not isinstance(docs[0], dict) or not isinstance(docs[0].get("services"), dict):
        raise InputError("%s is not a Compose file with a 'services' mapping" % path)
    services = docs[0]["services"]
    for name, svc in services.items():
        svc = svc or {}
        where = "service %s" % name
        for entry in svc.get("ports") or []:
            problem = port_problem(entry)
            if problem:
                found.append(violation("compose-port-binding", path, where, problem))
        if svc.get("privileged"):
            found.append(violation("compose-privileged", path, where, "privileged: true"))
        if svc.get("network_mode") == "host":
            found.append(violation("compose-privileged", path, where, "network_mode: host"))
        if svc.get("pid") == "host":
            found.append(violation("compose-privileged", path, where, "pid: host"))
        for volume in svc.get("volumes") or []:
            source = volume.get("source") if isinstance(volume, dict) else str(volume).split(":", 1)[0]
            source = str(source or "")
            if source == "/" or "docker.sock" in source:
                found.append(violation("compose-host-mount", path, where, "mounts the host path '%s'" % source))
        if "image" in svc:
            problem = compose_tag_problem(svc["image"])
            if problem:
                found.append(violation("compose-image-pin", path, where, problem))
        for key, value in compose_env(svc):
            if value is None or str(value) == "":
                continue
            names = interpolated_names(value) or []
            if is_secret_name(key):
                if not names:
                    found.append(violation("compose-secret-literal", path, where,
                                           "environment %s is a secret-like variable with a literal value (use ${VAR} of an inventoried secret)" % key))
                else:
                    missing = [n for n in names if n not in variables]
                    if missing:
                        found.append(violation("compose-secret-literal", path, where,
                                               "environment %s uses %s, not inventoried in security/SECRETS.md" % (key, ", ".join(missing))))
            if URL_USERINFO.search(str(value)) and not interpolated_names(URL_USERINFO.search(str(value)).group(1)):
                found.append(violation("compose-secret-url", path, where, "environment %s contains a URL with a literal password" % key))
        command = svc.get("command")
        for part in (command if isinstance(command, list) else [command]):
            match = URL_USERINFO.search(str(part or ""))
            if match and not interpolated_names(match.group(1)):
                found.append(violation("compose-secret-url", path, where, "command contains a URL with a literal password"))
        if not base:
            continue
        limits = ((svc.get("deploy") or {}).get("resources") or {}).get("limits") or {}
        for resource in ("cpus", "memory"):
            if not limits.get(resource):
                found.append(violation("compose-limits", path, where, "no %s limit (deploy.resources.limits.%s)" % (
                    "CPU" if resource == "cpus" else "memory", resource)))
        if str(svc.get("image", "")).startswith("chronosml/"):
            problems = []
            if str(svc.get("user")) != str(CUSTOM_UID):
                problems.append("user must be %d" % CUSTOM_UID)
            if svc.get("read_only") is not True:
                problems.append("read_only must be true")
            if "ALL" not in [str(c).upper() for c in svc.get("cap_drop") or []]:
                problems.append("cap_drop must contain ALL")
            if "no-new-privileges:true" not in [str(o).replace(" ", "") for o in svc.get("security_opt") or []]:
                problems.append("security_opt must contain no-new-privileges:true")
            if problems:
                found.append(violation("compose-hardening", path, where, "custom service is not hardened: " + "; ".join(problems)))
    return len(services)


# ------------------------------------------------------------------ k6
def strip_js_comments(text):
    """Remove // and /* */ comments, keeping string and template literals intact."""
    out, i, n, quote = [], 0, len(text), None
    while i < n:
        ch = text[i]
        if quote:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"`":
            quote = ch
            out.append(ch)
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def host_allowed(host):
    host = host.lower().strip("[]")
    if host in ("localhost", "::1", "host.docker.internal") or host.startswith("127."):
        return True
    if "." not in host and ":" not in host and host and not host.startswith("$"):
        return True  # one-label name: a Compose service or a same-namespace Kubernetes Service
    return host.endswith((".svc", ".svc.cluster.local", ".cluster.local"))


CREDENTIAL_PATTERNS = (
    (re.compile(r"""(?i)\b(pass(?:word|wd)?|pwd|secret|token|api[_-]?key|apikey|access[_-]?key|authorization|credentials?)['"]?\s*[:=]\s*(['"`])(?!\s*\2)([^'"`]+)\2"""),
     "hard-coded credential in '%s'"),
    (re.compile(r"""(?i)__ENV\.\w*(?:pass(?:word|wd)?|secret|token|key|credential)\w*\s*\|\|\s*(['"`])(?!\s*\1)[^'"`]+\1"""),
     "credential variable with a literal default in '%s'"),
    (re.compile(r"""(?i)\b(?:basic|bearer)\s+[A-Za-z0-9+/=._-]{8,}"""), "authorization header value in '%s'"),
    (re.compile(r"""://[^/\s:@'"`$]+:[^/\s@'"`$]+@"""), "URL with embedded credentials in '%s'"),
)


def check_k6(directory, found):
    root = Path(directory)
    files = sorted(root.glob("*.js")) if root.is_dir() else []
    if not files:
        raise InputError("no k6 script (*.js) under %s" % directory)
    env_target = False
    for file in files:
        path = norm_path(file)
        code = strip_js_comments(file.read_text(encoding="utf-8"))
        for match in re.finditer(r"""\b(?:https?|wss?|grpcs?)://(?:[^/\s'"`@]*@)?(\[[0-9A-Fa-f:]+\]|[^/\s:'"`?#]+)""", code):
            if not host_allowed(match.group(1)):
                found.append(violation("k6-external-url", path, "",
                                       "hard-coded URL host '%s' is not localhost or cluster-local (take the target from an environment variable)" % match.group(1)))
        for match in re.finditer(r"""__ENV\.(\w*(?:URL|HOST|TARGET)\w*)(\s*\|\|\s*(['"`])([^'"`]*)\3)?""", code):
            name, default = match.group(1), match.group(4)
            if default is None:
                found.append(violation("k6-target", path, "", "target variable %s has no default (default to localhost or a cluster-local host)" % name))
                continue
            host = re.match(r"""(?:[a-z]+://)?(\[[0-9A-Fa-f:]+\]|[^/:?#]+)""", default)
            if host and host_allowed(host.group(1)):
                env_target = True
            else:
                found.append(violation("k6-target", path, "", "target variable %s defaults to '%s', not localhost or cluster-local" % (name, default)))
        for pattern, message in CREDENTIAL_PATTERNS:
            for match in pattern.finditer(code):
                found.append(violation("k6-credential", path, "", message % match.group(0)[:60]))
    if not env_target:
        found.append(violation("k6-target", norm_path(root), "", "no k6 script takes its target from an environment variable with a localhost or cluster-local default"))
    return len(files)


# ------------------------------------------------------------------ Chaos Mesh
def go_seconds(text):
    text = str(text)
    if not re.fullmatch(r"(\d+(\.\d+)?(ns|us|\u00b5s|ms|s|m|h))+", text):
        return None
    return sum(float(n) * DURATION_UNITS[u] for n, u in re.findall(r"(\d+(?:\.\d+)?)(ns|us|\u00b5s|ms|s|m|h)", text))


def check_chaos_doc(doc, path, max_seconds, found):
    kind = doc.get("kind")
    label = "%s/%s" % (kind, (doc.get("metadata") or {}).get("name", "?"))
    if kind not in CHAOS_KINDS:
        found.append(violation("chaos-kind", path, label, "Chaos Mesh kind %s is not covered by the scan (allowed: %s)" % (kind, ", ".join(CHAOS_KINDS))))
        return
    namespace = (doc.get("metadata") or {}).get("namespace")
    if namespace != TEST_NAMESPACE:
        found.append(violation("chaos-namespace", path, label, "metadata.namespace is %r; chaos manifests must live in '%s' (ADR-0011)" % (namespace, TEST_NAMESPACE)))
    spec = doc.get("spec") or {}
    inner, inner_kind = spec, kind
    if kind == "Schedule":
        inner_kind = str(spec.get("type", ""))
        inner = spec.get(inner_kind[:1].lower() + inner_kind[1:]) or {}
        if inner_kind not in CHAOS_KINDS or inner_kind == "Schedule":
            found.append(violation("chaos-kind", path, label, "Schedule type %r is not covered by the scan" % inner_kind))
            return
    selectors = []
    if isinstance(inner.get("selector"), dict):
        selectors.append(("spec.selector", inner["selector"]))
    if isinstance(inner.get("target"), dict) and isinstance(inner["target"].get("selector"), dict):
        selectors.append(("spec.target.selector", inner["target"]["selector"]))
    if not selectors:
        found.append(violation("chaos-namespace", path, label, "no selector: the target namespace is not limited to '%s'" % TEST_NAMESPACE))
    for where, selector in selectors:
        namespaces = selector.get("namespaces")
        pods = selector.get("pods")
        if not namespaces and not pods:
            found.append(violation("chaos-namespace", path, label, "%s has no namespaces: the target is not limited to '%s'" % (where, TEST_NAMESPACE)))
        targets = list(namespaces or []) + list((pods or {}).keys() if isinstance(pods, dict) else [])
        for target in targets:
            if target != TEST_NAMESPACE:
                found.append(violation("chaos-namespace", path, label,
                                       "%s targets namespace '%s'; chaos experiments may only target '%s' (ADR-0011)" % (where, target, TEST_NAMESPACE)))
    action = inner.get("action")
    if (inner_kind, action) in ONE_SHOT:
        return
    duration = inner.get("duration")
    seconds = go_seconds(duration) if duration is not None else None
    if duration is None:
        found.append(violation("chaos-duration", path, label, "no duration: the experiment is not bounded (limit %ds)" % max_seconds))
    elif seconds is None or seconds <= 0:
        found.append(violation("chaos-duration", path, label, "duration %r is not a positive Go duration such as 5m" % duration))
    elif seconds > max_seconds:
        found.append(violation("chaos-duration", path, label, "duration %s exceeds the %ds limit" % (duration, max_seconds)))


def check_chaos(directory, max_seconds, found):
    root = Path(directory)
    files = sorted(list(root.glob("*.yaml")) + list(root.glob("*.yml"))) if root.is_dir() else []
    if not files:
        raise InputError("no Chaos Mesh manifest under %s" % directory)
    count = 0
    for file in files:
        for doc in load_yaml_docs(file):
            if isinstance(doc, dict) and str(doc.get("apiVersion", "")).startswith("chaos-mesh.org/"):
                count += 1
                check_chaos_doc(doc, norm_path(file), max_seconds, found)
    return count


# ------------------------------------------------------------------ Trivy
EMPTY_ENV_LINE = re.compile(r"""^\s*(?:ENV|ARG)\s+[A-Za-z_][A-Za-z0-9_]*\s*=?\s*(?:""|'')?\s*$""", re.I)
TRIVY_CONTAINER = re.compile(r"Container '([^']+)' of (\w+) '([^']+)'")


def empty_secret_env(item):
    """True for DS031 on an ENV/ARG line with an empty value: nothing is exposed (Dockerfile policy allows it)."""
    if item.get("ID") != "DS031":
        return False
    lines = ((item.get("CauseMetadata") or {}).get("Code") or {}).get("Lines") or []
    causes = [str(line.get("Content", "")) for line in lines if line.get("IsCause")]
    return bool(causes) and all(EMPTY_ENV_LINE.match(content) for content in causes)


def trivy_findings(report_file, root):
    """Return (findings, ignored): HIGH/CRITICAL misconfigurations and the false positives not counted."""
    try:
        data = json.loads(Path(report_file).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InputError("cannot read Trivy report %s: %s" % (norm_path(report_file), exc))
    if not isinstance(data, dict):
        raise InputError("Trivy report %s is not a JSON object" % norm_path(report_file))
    prefix = norm_path(root).rstrip("/") + "/" if root else ""
    findings, ignored = [], []
    for result in data.get("Results") or []:
        target = norm_path(result.get("Target", ""))
        if prefix and target.startswith(prefix):
            target = target[len(prefix):]
        for item in result.get("Misconfigurations") or []:
            severity = str(item.get("Severity", "")).upper()
            if severity not in BLOCKING_SEVERITIES or item.get("Status", "FAIL") != "FAIL":
                continue
            # Trivy 0.77 changed the spelling of these two existing policy IDs.
            # Preserve the same resource, expiry and empty-value checks.
            aliases = {"KSV-0014": "KSV014", "DS-0031": "DS031"}
            if item.get("ID") in aliases:
                item = dict(item, ID=aliases[item["ID"]])
            meta = item.get("CauseMetadata") or {}
            message = " ".join(str(item.get("Message") or item.get("Title", "")).split())
            line = meta.get("StartLine")
            container = TRIVY_CONTAINER.search(message)
            resource = ("%s/%s container %s" % (container.group(2), container.group(3), container.group(1))
                        if container else str(meta.get("Resource") or ""))
            finding = violation(str(item.get("ID", "?")), target, resource,
                                "trivy config %s: %s%s" % (severity, message, " (line %s)" % line if line else ""))
            finding["alias"] = str(item.get("AVDID", ""))
            (ignored if empty_secret_env(item) else findings).append(finding)
    return findings, ignored


# ------------------------------------------------------------------ exceptions
def validate_exceptions(data, today):
    """Return (valid entries, problems). Only entries with tool == 'config-scan' are judged."""
    if not isinstance(data, dict) or not isinstance(data.get("exceptions"), list):
        return [], ["exceptions file must be an object with an 'exceptions' list"]
    valid, problems = [], []
    for index, entry in enumerate(data["exceptions"]):
        label = "exceptions[%d]" % index
        if not isinstance(entry, dict):
            problems.append("%s: entry must be an object" % label)
            continue
        tool = str(entry.get("tool", "")).strip()
        if not tool:
            problems.append("%s: missing 'tool'" % label)
            continue
        if tool != TOOL:
            continue
        label = "%s (%s)" % (label, str(entry.get("rule_id", "")).strip() or "no rule_id")
        missing = [f for f in REQUIRED_FIELDS if not isinstance(entry.get(f), str) or not entry[f].strip()]
        if missing:
            problems.append("%s: missing or empty field(s): %s" % (label, ", ".join(missing)))
            continue
        extra = sorted(set(entry) - set(REQUIRED_FIELDS) - set(OPTIONAL_FIELDS))
        if extra:
            problems.append("%s: unknown field(s): %s" % (label, ", ".join(extra)))
            continue
        text = entry["expires"].strip()
        try:
            expires = datetime.date.fromisoformat(text)
        except ValueError:
            expires = None
        if expires is None or len(text) != 10:
            problems.append("%s: 'expires' must be YYYY-MM-DD, got %r" % (label, entry["expires"]))
            continue
        if expires < today:
            problems.append("%s: expired on %s (today is %s); renew it after review or remove it" % (label, text, today.isoformat()))
            continue
        valid.append({"rule_id": entry["rule_id"].strip(), "path": norm_path(entry["path"].strip()),
                      "resource": str(entry.get("resource", "")).strip(), "expires": text,
                      "owner": entry["owner"].strip(), "justification": " ".join(entry["justification"].split())})
    return valid, problems


def covering(finding, entries):
    for entry in entries:
        if entry["path"] != finding["path"]:
            continue
        if entry["rule_id"] not in (finding["rule"], finding.get("alias", "")):
            continue
        if entry["resource"] and entry["resource"] not in finding["resource"]:
            continue
        return entry
    return None


def describe(item):
    where = item["path"] + (" (%s)" % item["resource"] if item["resource"] else "")
    return "[%s] %s: %s" % (item["rule"], where, item["message"])


def evaluate(found, entries, entry_problems, counts, ignored=()):
    blocking, excepted = [], []
    for item in found:
        entry = covering(item, entries)
        (excepted if entry else blocking).append((item, entry) if entry else item)
    lines = ["Config scan gate (synthetic demo repository: no real bank system, no real data)"]
    lines.append("scanned: %s" % ", ".join("%d %s" % (v, k) for k, v in counts.items()))
    if blocking:
        lines += ["", "BLOCKING:"] + ["  - " + describe(item) for item in blocking]
    if excepted:
        lines += ["", "COVERED BY A VALID EXCEPTION (security/exceptions.json, review before the expiry date):"]
        for item, entry in excepted:
            lines.append("  - %s" % describe(item))
            lines.append("    owner %s, expires %s, justification: %s" % (entry["owner"], entry["expires"], entry["justification"]))
    if ignored:
        lines += ["", "NOT COUNTED (DS031 on an ENV with an empty value: nothing is exposed):"]
        lines += ["  - " + describe(item) for item in ignored]
    if entry_problems:
        lines += ["", "INVALID OR EXPIRED EXCEPTIONS (block):"] + ["  - " + p for p in entry_problems]
    lines += ["", "counts: blocking findings: %d, excepted: %d, invalid exceptions: %d" % (len(blocking), len(excepted), len(entry_problems))]
    if blocking or entry_problems:
        lines.append("RESULT: BLOCKED (rules: security/config/README.md; exceptions: security/exceptions.json)")
        return EXIT_BLOCK, lines, blocking, excepted
    lines.append("RESULT: PASSED (0 blocking findings)")
    return EXIT_OK, lines, blocking, excepted


def write_report(report_dir, lines, blocking, excepted, entry_problems, code, ignored=()):
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "result.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    payload = {
        "result": "PASSED" if code == EXIT_OK else "BLOCKED",
        "blocking": blocking,
        "excepted": [dict(item, exception=entry) for item, entry in excepted],
        "not_counted": list(ignored),
        "invalid_exceptions": entry_problems,
    }
    (directory / "findings.json").write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def parse_duration_limit(text):
    seconds = go_seconds(text)
    if seconds is None or seconds <= 0:
        raise argparse.ArgumentTypeError("not a Go duration such as 10m: %r" % text)
    return seconds


def main(argv=None):
    parser = argparse.ArgumentParser(description="ChronosML configuration scan policy")
    parser.add_argument("--rendered", required=True, help="directory with the rendered manifests (*.rendered.yaml)")
    parser.add_argument("--compose", nargs="+", required=True, help="Compose files; the first is the base file")
    parser.add_argument("--k6", required=True, help="directory with the k6 scripts")
    parser.add_argument("--chaos", required=True, help="directory with the Chaos Mesh manifests")
    parser.add_argument("--secrets", default="security/SECRETS.md")
    parser.add_argument("--exceptions", default="security/exceptions.json")
    parser.add_argument("--trivy-report", nargs="*", default=[], help="JSON reports of 'trivy config'")
    parser.add_argument("--trivy-root", default="", help="directory scanned by Trivy (stripped from targets)")
    parser.add_argument("--report-dir", default="reports/config-scan")
    parser.add_argument("--max-chaos-duration", type=parse_duration_limit, default=MAX_CHAOS_SECONDS,
                        help="longest allowed chaos duration, Go syntax (default 10m)")
    parser.add_argument("--today", help="override today's date (YYYY-MM-DD), for tests")
    args = parser.parse_args(argv)

    try:
        today = datetime.date.fromisoformat(args.today) if args.today else datetime.datetime.now(datetime.timezone.utc).date()
    except ValueError:
        print("BLOCKED: --today must be YYYY-MM-DD")
        return EXIT_INPUT
    found, counts = [], {}
    try:
        try:
            inventory = parse_inventory(Path(args.secrets).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError) as exc:
            raise InputError("cannot read %s: %s" % (norm_path(args.secrets), exc))
        try:
            exceptions = json.loads(Path(args.exceptions).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise InputError("cannot read exceptions file %s: %s" % (norm_path(args.exceptions), exc))
        files, objects = check_rendered(args.rendered, inventory, found)
        counts["rendered files (%d Kubernetes objects)" % objects] = files
        services = 0
        for index, file in enumerate(args.compose):
            services += check_compose_file(file, index == 0, inventory, found)
        counts["Compose services"] = services
        counts["k6 scripts"] = check_k6(args.k6, found)
        counts["chaos manifests"] = check_chaos(args.chaos, args.max_chaos_duration, found)
        trivy, ignored = [], []
        for report in args.trivy_report:
            found_here, ignored_here = trivy_findings(report, args.trivy_root)
            trivy += found_here
            ignored += ignored_here
        counts["trivy HIGH/CRITICAL misconfigurations"] = len(trivy)
        found += trivy
    except InputError as exc:
        print("BLOCKED: %s" % exc)
        return EXIT_INPUT

    entries, entry_problems = validate_exceptions(exceptions, today)
    code, lines, blocking, excepted = evaluate(found, entries, entry_problems, counts, ignored)
    try:
        write_report(args.report_dir, lines, blocking, excepted, entry_problems, code, ignored)
    except OSError as exc:
        print("BLOCKED: cannot write the report under %s: %s" % (args.report_dir, exc))
        return EXIT_INPUT
    print("\n".join(lines))
    print("report: %s/result.txt, %s/findings.json" % (norm_path(args.report_dir), norm_path(args.report_dir)))
    return code


if __name__ == "__main__":
    sys.exit(main())
