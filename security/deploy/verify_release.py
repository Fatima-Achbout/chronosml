#!/usr/bin/env python3
"""Deploy-time verification of a release (project.txt section 17 Sprint 5 task 2, T-085).

Run it before a deploy, a redeployment or a scale-out change, and before a rollback (the rollback
target must verify like any other release). From the repository root:

    python security/deploy/verify_release.py --env local
    python security/deploy/verify_release.py --env local --rollback-to inference-api=<TAG>

For every gitops/envs/<env>/values-*.yaml (and for rendered manifests when given) it checks:

1. Images. Every image repository:tag is resolved to a digest through the registry API, then the
   signature of <repository>@<digest> is verified with security/ci/verify.sh (COSIGN_MODE and the
   other verify.sh variables apply). A mutable or invalid tag ('latest', empty, a branch name) or a
   placeholder (tag 0000000, repository CHANGE_ME_OWNER) is blocked without any lookup.
2. Scale-out. Every pod template has one image per container role (container name), also across
   all pod templates of the render, so adding replicas never changes the image. KEDA bounds stay
   min 1 / max 4 (CONTRACT section 4), in the effective values and in rendered ScaledObjects.
3. Secrets. Secret references (envFrom secretRef, secretKeyRef, secret volumes, imagePullSecrets)
   are identical between all pod templates of a render and, with --baseline-rendered, between the
   stable render and the canary render. No literal secret values appear in values or manifests.

Options:
  --env ENV                 environment folder under gitops/envs (default local)
  --repo-root DIR           repository root (default: two levels above this file)
  --values-dir DIR          values folder (default <repo-root>/gitops/envs/<env>)
  --service NAME            only values-<NAME>.yaml (repeatable)
  --rollback-to SVC=TAG     verify TAG instead of the committed tag of SVC (repeatable)
  --rendered FILE           rendered manifests (helm template output) to check (repeatable)
  --baseline-rendered FILE  stable render to compare secret references with (repeatable)
  --render                  render the service chart with helm for each service values file
  --insecure-registry HOST  registry spoken to over plain http (localhost is always http)
  --report FILE             write a JSON report (outside the repository)

Environment: COSIGN_MODE, COSIGN_PUBLIC_KEY, CHRONOSML_SIGNER_IDENTITY_REGEXP, as in verify.sh.

Exit codes: 0 every check passed and every image verified; 1 blocked (a finding or a missing or
invalid signature); 2 error (bad input, registry or verifier unavailable): fail closed.
Needs PyYAML. Writes nothing unless --report is given.
"""
import argparse
import json
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

import yaml

TAG_RE = re.compile(r"[0-9a-f]{7,40}|v?\d+\.\d+\.\d+")
PLACEHOLDER_TAG = "0000000"
PLACEHOLDER_OWNER = "CHANGE_ME_OWNER"
DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}")
KEDA_MIN, KEDA_MAX = 1, 4
SERVICE_CHART = Path("infrastructure") / "helm" / "chronosml-service"
SECRET_KEY_RE = re.compile(
    r"(PASSWORD|PASSWD|SECRET|TOKEN|ACCESS_KEY|PRIVATE_KEY|API_KEY|CREDENTIAL)", re.I)
# keys that name a Kubernetes Secret or a key inside one (a reference, not a value)
REFERENCE_KEY_RE = re.compile(r"(existingsecret|secretname|secretref|secretkeyref|envfromsecrets|imagepullsecrets)", re.I)
LITERAL_RE = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----|AKIA[0-9A-Z]{16}")
POD_KINDS = {"Deployment", "StatefulSet", "DaemonSet", "ReplicaSet", "Job", "Rollout"}
MANIFEST_ACCEPT = ", ".join((
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.v2+json",
))


class ToolError(Exception):
    """The verification could not run (exit 2)."""


class NotFound(Exception):
    """The registry has no such tag (blocked)."""


# ------------------------------------------------------------------ values files
def deep_merge(base, over):
    """Return base overlaid with over (dicts merge, anything else replaces)."""
    if isinstance(base, dict) and isinstance(over, dict):
        out = dict(base)
        for key, value in over.items():
            out[key] = deep_merge(base.get(key), value) if key in base else value
        return out
    return over


def find_images(doc, prefix=""):
    """Yield (path, repository, tag) for every mapping 'image' that has a 'repository'.

    The top-level image has the path 'image'; a nested one, for example 'mlflow.image'.
    """
    if isinstance(doc, dict):
        for key, value in doc.items():
            here = f"{prefix}.{key}" if prefix else str(key)
            if key == "image" and isinstance(value, dict) and "repository" in value:
                yield here, value.get("repository"), value.get("tag")
            else:
                yield from find_images(value, here)
    elif isinstance(doc, list):
        for i, item in enumerate(doc):
            yield from find_images(item, f"{prefix}[{i}]")


def literal_secrets(doc, where=""):
    """Yield the paths of literal secret values in a values document."""
    if isinstance(doc, dict):
        for key, value in doc.items():
            here = f"{where}.{key}" if where else str(key)
            if isinstance(value, (dict, list)):
                yield from literal_secrets(value, here)
            elif isinstance(value, str):
                skip = REFERENCE_KEY_RE.search(str(key)) or str(key).endswith("_FILE")
                if LITERAL_RE.search(value) or (value.strip() and SECRET_KEY_RE.search(str(key)) and not skip):
                    yield here
            elif value is not None and not isinstance(value, bool) and SECRET_KEY_RE.search(str(key)) \
                    and not REFERENCE_KEY_RE.search(str(key)):
                yield here
    elif isinstance(doc, list):
        for i, item in enumerate(doc):
            yield from literal_secrets(item, f"{where}[{i}]")


def check_tag(repository, tag):
    """Return a reason string when the image reference is not deployable, else None."""
    if not isinstance(repository, str) or not repository.strip():
        return "image.repository is empty"
    if PLACEHOLDER_OWNER in repository:
        return f"repository '{repository}' still holds the placeholder {PLACEHOLDER_OWNER} (ADR-0008)"
    if not isinstance(tag, str) or not tag.strip():
        return f"image tag of {repository} is empty"
    if tag == "latest":
        return f"mutable tag 'latest' for {repository}: a tag must be an immutable release tag"
    if tag == PLACEHOLDER_TAG:
        return f"tag {PLACEHOLDER_TAG} of {repository} is the CI placeholder, not a release"
    if not TAG_RE.fullmatch(tag):
        return f"tag '{tag}' of {repository} is not an immutable release tag (7-40 hex characters or semver)"
    return None


def check_keda(values, where):
    keda = (values or {}).get("keda") or {}
    out = []
    for key, expected in (("minReplicas", KEDA_MIN), ("maxReplicas", KEDA_MAX)):
        got = keda.get(key)
        if got is not None and str(got) != str(expected):
            out.append(f"{where}: keda.{key} is {got}, CONTRACT section 4 fixes {expected}")
    return out


# ------------------------------------------------------------------ rendered manifests
def pod_templates(doc):
    """Return [(label, pod spec dict)] for one manifest document."""
    kind = doc.get("kind") if isinstance(doc, dict) else None
    name = ((doc or {}).get("metadata") or {}).get("name", "?") if isinstance(doc, dict) else "?"
    spec = (doc or {}).get("spec") or {} if isinstance(doc, dict) else {}
    label = f"{kind}/{name}"
    if kind in POD_KINDS:
        return [(label, (spec.get("template") or {}).get("spec") or {})]
    if kind == "CronJob":
        return [(label, (((spec.get("jobTemplate") or {}).get("spec") or {}).get("template") or {}).get("spec") or {})]
    if kind == "Pod":
        return [(label, spec)]
    return []


def split_image(image):
    """Return (repository, tag, digest) of an image reference string."""
    if "@" in image:
        repo, digest = image.split("@", 1)
        tag = None
        if ":" in repo.rsplit("/", 1)[-1]:
            repo, tag = repo.rsplit(":", 1)
        return repo, tag, digest
    last = image.rsplit("/", 1)[-1]
    if ":" in last:
        repo, tag = image.rsplit(":", 1)
        return repo, tag, None
    return image, None, None


def secret_refs(pod):
    """Return the sorted secret references of a pod spec as strings."""
    refs = set()
    for ps in pod.get("imagePullSecrets") or []:
        refs.add(f"imagePullSecret:{(ps or {}).get('name')}")
    for vol in pod.get("volumes") or []:
        if (vol or {}).get("secret"):
            refs.add(f"volume:{vol['secret'].get('secretName')}")
        for src in ((vol or {}).get("projected") or {}).get("sources") or []:
            if (src or {}).get("secret"):
                refs.add(f"projected:{src['secret'].get('name')}")
    for ctr in (pod.get("containers") or []) + (pod.get("initContainers") or []):
        cname = ctr.get("name")
        for src in ctr.get("envFrom") or []:
            if (src or {}).get("secretRef"):
                refs.add(f"{cname}:envFrom:{src['secretRef'].get('name')}")
        for env in ctr.get("env") or []:
            ref = (((env or {}).get("valueFrom") or {}).get("secretKeyRef")) or None
            if ref:
                refs.add(f"{cname}:env:{env.get('name')}:{ref.get('name')}:{ref.get('key')}")
    return sorted(refs)


def check_rendered(docs, where="rendered"):
    """Check rendered manifests. Return (findings, images, signature).

    images: set of (repository, tag, digest). signature: {template label: (images by role, secret refs)}.
    """
    findings, images, signature = [], set(), {}
    role_images = {}
    for doc in docs:
        if not isinstance(doc, dict):
            continue
        kind = doc.get("kind")
        meta_name = (doc.get("metadata") or {}).get("name", "?")
        if kind == "Secret":
            findings.append(f"{where}: {kind}/{meta_name} is rendered in a manifest; Secrets must be created out of band")
        if kind == "ConfigMap":
            for key, value in (doc.get("data") or {}).items():
                if SECRET_KEY_RE.search(str(key)) and not str(key).endswith("_FILE") and str(value).strip():
                    findings.append(f"{where}: ConfigMap/{meta_name} holds a literal value for secret-like key {key}")
                elif LITERAL_RE.search(str(value)):
                    findings.append(f"{where}: ConfigMap/{meta_name} key {key} holds key material")
        if kind == "ScaledObject":
            spec = doc.get("spec") or {}
            for key, expected in (("minReplicaCount", KEDA_MIN), ("maxReplicaCount", KEDA_MAX)):
                if str(spec.get(key)) != str(expected):
                    findings.append(f"{where}: ScaledObject/{meta_name} {key} is {spec.get(key)}, expected {expected}")
        for label, pod in pod_templates(doc):
            roles = {}
            for ctr in (pod.get("containers") or []) + (pod.get("initContainers") or []):
                cname, image = ctr.get("name"), ctr.get("image")
                if not cname or not image:
                    findings.append(f"{where}: {label} has a container without name or image")
                    continue
                if cname in roles:
                    findings.append(f"{where}: {label} lists container role '{cname}' more than once")
                roles[cname] = image
                role_images.setdefault(cname, set()).add(image)
                repo, tag, digest = split_image(image)
                images.add((repo, tag, digest))
                for env in ctr.get("env") or []:
                    if (env or {}).get("value") not in (None, "") and SECRET_KEY_RE.search(str(env.get("name"))) \
                            and not str(env.get("name")).endswith("_FILE"):
                        findings.append(f"{where}: {label} container {cname} sets a literal value for {env.get('name')}")
                    if LITERAL_RE.search(str((env or {}).get("value") or "")):
                        findings.append(f"{where}: {label} container {cname} env {env.get('name')} holds key material")
            signature[label] = (roles, secret_refs(pod))
    for cname, imgs in sorted(role_images.items()):
        if len(imgs) > 1:
            findings.append(f"{where}: container role '{cname}' uses {len(imgs)} images ({', '.join(sorted(imgs))}); "
                            "scale-out must never change the image")
    sigs = list(signature.items())
    for label, (roles, refs) in sigs[1:]:
        if refs != sigs[0][1][1]:
            findings.append(f"{where}: secret references of {label} differ from {sigs[0][0]}")
    return findings, images, signature


def compare_secret_refs(stable, canary, where):
    """Secret references of the stable render and the canary render must be identical."""
    s = {ref for _roles, refs in stable.values() for ref in refs}
    c = {ref for _roles, refs in canary.values() for ref in refs}
    if s != c:
        diff = sorted(s ^ c)
        return [f"{where}: secret references differ between the stable and the canary pod templates: {', '.join(diff)}"]
    return []


# ------------------------------------------------------------------ registry and signature
def registry_url(repository, tag, insecure):
    """Return (url, host, path) of the manifest endpoint of repository:tag."""
    head, _, rest = repository.partition("/")
    if not rest or not ("." in head or ":" in head or head == "localhost"):
        raise ToolError(f"repository '{repository}' has no registry host (use <host>/<path>)")
    host_only = head.split(":")[0]
    plain = host_only in ("localhost", "127.0.0.1") or head in insecure or host_only in insecure
    scheme = "http" if plain else "https"
    return f"{scheme}://{head}/v2/{rest}/manifests/{tag}", head, rest


def _open(request, timeout):
    try:
        return urllib.request.urlopen(request, timeout=timeout)  # noqa: S310 (scheme chosen above)
    except urllib.error.HTTPError as exc:
        return exc


def resolve_digest(repository, tag, insecure=(), timeout=30):
    """Resolve repository:tag to its manifest digest through the registry HTTP API."""
    url, _host, path = registry_url(repository, tag, insecure)
    headers = {"Accept": MANIFEST_ACCEPT}
    try:
        resp = _open(urllib.request.Request(url, method="HEAD", headers=headers), timeout)
        if resp.status == 401:
            challenge = resp.headers.get("WWW-Authenticate", "")
            realm = re.search(r'realm="([^"]+)"', challenge)
            if not challenge.lower().startswith("bearer") or not realm:
                raise ToolError(f"registry refused anonymous access to {repository} (HTTP 401)")
            service = re.search(r'service="([^"]+)"', challenge)
            query = f"scope=repository:{path}:pull" + (f"&service={service.group(1)}" if service else "")
            with urllib.request.urlopen(f"{realm.group(1)}?{query}", timeout=timeout) as tok:  # noqa: S310
                token = json.loads(tok.read().decode("utf-8")).get("token")
            if not token:
                raise ToolError(f"registry token request for {repository} returned no token")
            resp = _open(urllib.request.Request(url, method="HEAD", headers=dict(headers, Authorization=f"Bearer {token}")),
                         timeout)
        if resp.status == 404:
            raise NotFound(f"{repository}:{tag} not found in the registry")
        if resp.status != 200:
            raise ToolError(f"registry answered HTTP {resp.status} for {repository}:{tag}")
        digest = resp.headers.get("Docker-Content-Digest", "")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise ToolError(f"cannot reach the registry for {repository}:{tag}: {exc}") from exc
    if not DIGEST_RE.fullmatch(digest):
        raise ToolError(f"registry returned no valid digest for {repository}:{tag}")
    return digest


def bash_verifier(root):
    """Return verify(ref) -> (exit code, output) running security/ci/verify.sh with bash."""
    script = Path(root) / "security" / "ci" / "verify.sh"

    def verify(ref):
        if not script.is_file():
            raise ToolError(f"{script} not found")
        try:
            proc = subprocess.run(["bash", str(script), ref], capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=600, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ToolError(f"cannot run verify.sh: {exc}") from exc
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    return verify


def helm_render(root, values_file, name, namespace, tag=None):
    cmd = ["helm", "template", name, str(Path(root) / SERVICE_CHART), "--namespace", namespace,
           "--values", str(values_file)]
    if tag:
        cmd += ["--set-string", f"image.tag={tag}"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise ToolError(f"cannot run helm: {exc}") from exc
    if proc.returncode != 0:
        raise ToolError(f"helm template failed for {values_file}: {proc.stderr.strip()}")
    return proc.stdout


def load_docs(text, where):
    try:
        return [d for d in yaml.safe_load_all(text) if d]
    except yaml.YAMLError as exc:
        raise ToolError(f"{where} is not valid YAML: {exc}") from exc


def read_file(path):
    try:
        return Path(path).read_text(encoding="utf-8")
    except OSError as exc:
        raise ToolError(f"cannot read {path}: {exc}") from exc


# ------------------------------------------------------------------ orchestration
def verify_release(root, values_dir, services=(), rollback=None, rendered=(), baseline=(), render=False,
                   insecure=(), resolver=None, verifier=None, log=print):
    """Run every check. Return (exit code, report dict)."""
    rollback = dict(rollback or {})
    resolver = resolver or (lambda repo, tag: resolve_digest(repo, tag, insecure))
    verifier = verifier or bash_verifier(root)
    files = sorted(Path(values_dir).glob("values-*.yaml"))
    if services:
        files = [f for f in files if f.stem[len("values-"):] in services]
    if not files:
        raise ToolError(f"no values-*.yaml found in {values_dir}" + (f" for {sorted(services)}" if services else ""))
    known = {f.stem[len("values-"):] for f in files}
    for svc in rollback:
        if svc not in known:
            raise ToolError(f"--rollback-to names unknown service '{svc}' (known: {', '.join(sorted(known))})")

    findings, wanted, render_sigs = [], {}, {}
    chart_defaults = None
    for path in files:
        svc = path.stem[len("values-"):]
        values = yaml.safe_load(read_file(path)) or {}
        if not isinstance(values, dict):
            raise ToolError(f"{path} is not a YAML mapping")
        for loc in literal_secrets(values):
            findings.append(f"{path.name}: literal secret value at {loc}; use an existing Secret reference")
        is_service = "name" in values and "port" in values
        if is_service:
            if chart_defaults is None:
                chart_defaults = yaml.safe_load(read_file(Path(root) / SERVICE_CHART / "values.yaml")) or {}
            findings += check_keda(deep_merge(chart_defaults, values), path.name)
        found = list(find_images(values))
        if not found:
            log(f"note: {path.name} has no image reference")
        for loc, repo, tag in found:
            if svc in rollback and loc == "image":
                tag = rollback[svc]
                log(f"rollback target: {svc} -> {repo}:{tag}")
            reason = check_tag(repo, tag)
            if reason:
                findings.append(f"{path.name}: {reason}")
            else:
                wanted.setdefault((repo, tag), []).append(path.name)
        if render and is_service:
            text = helm_render(root, path, values["name"], values.get("namespace", "default"), rollback.get(svc))
            rendered_docs = load_docs(text, f"render of {path.name}")
            f, imgs, sigs = check_rendered(rendered_docs, f"render of {path.name}")
            findings += f
            render_sigs[path.name] = sigs
            for repo, tag, digest in imgs:
                if digest is None:
                    reason = check_tag(repo, tag)
                    if reason:
                        findings.append(f"render of {path.name}: {reason}")
                    else:
                        wanted.setdefault((repo, tag), []).append(f"render of {path.name}")

    rendered_sigs = {}
    for name in rendered:
        docs = load_docs(read_file(name), name)
        f, imgs, sigs = check_rendered(docs, name)
        findings += f
        rendered_sigs[name] = sigs
        for repo, tag, digest in imgs:
            if digest is not None:
                wanted.setdefault((repo, digest), []).append(name)
                continue
            reason = check_tag(repo, tag)
            if reason:
                findings.append(f"{name}: {reason}")
            else:
                wanted.setdefault((repo, tag), []).append(name)
    baselines = []
    for name in baseline:
        docs = load_docs(read_file(name), name)
        f, _imgs, sigs = check_rendered(docs, name)
        findings += f
        baselines.append((name, sigs))
    for cand, sigs in list(rendered_sigs.items()) + list(render_sigs.items()):
        for base_name, base_sigs in baselines:
            findings += compare_secret_refs(base_sigs, sigs, f"{base_name} vs {cand}")

    verified, errors = [], []
    for (repo, ref_tag), sources in sorted(wanted.items()):
        pretty = f"{repo}:{ref_tag}"
        try:
            digest = ref_tag if DIGEST_RE.fullmatch(ref_tag) else resolver(repo, ref_tag)
        except NotFound as exc:
            findings.append(f"{', '.join(sorted(set(sources)))}: {exc}")
            continue
        except ToolError as exc:
            errors.append(str(exc))
            continue
        ref = f"{repo}@{digest}"
        try:
            code, out = verifier(ref)
        except ToolError as exc:
            errors.append(str(exc))
            continue
        if code == 0:
            log(f"VERIFIED {pretty} -> {ref}")
            verified.append({"image": pretty, "digest": digest})
        elif code == 1:
            findings.append(f"{', '.join(sorted(set(sources)))}: no valid signature for {pretty} ({ref})")
        else:
            errors.append(f"signature verification of {ref} could not run (exit {code}): {out.strip()[-300:]}")

    for line in findings:
        log(f"BLOCKED: {line}")
    for line in errors:
        log(f"ERROR: {line}")
    if errors:
        code, verdict = 2, "ERROR"
    elif findings:
        code, verdict = 1, "BLOCKED"
    else:
        code, verdict = 0, "VERIFIED"
    log(f"verify_release: {verdict} ({len(verified)} image(s) verified, {len(findings)} finding(s), {len(errors)} error(s))")
    return code, {"verdict": verdict, "verified": verified, "findings": findings, "errors": errors}


def main(argv=None, resolver=None, verifier=None, out=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--env", default="local")
    parser.add_argument("--repo-root", default=str(Path(__file__).resolve().parents[2]))
    parser.add_argument("--values-dir")
    parser.add_argument("--service", action="append", default=[])
    parser.add_argument("--rollback-to", action="append", default=[], metavar="SERVICE=TAG")
    parser.add_argument("--rendered", action="append", default=[])
    parser.add_argument("--baseline-rendered", action="append", default=[])
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--insecure-registry", action="append", default=[])
    parser.add_argument("--report")
    log = out or (lambda line: print(line, flush=True))
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse exits 2 on bad usage: keep the contract
        return 2 if exc.code else 0
    try:
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", args.env):
            raise ToolError(f"invalid environment name '{args.env}'")
        rollback = {}
        for item in args.rollback_to:
            svc, sep, tag = item.partition("=")
            if not sep or not svc or not tag:
                raise ToolError(f"--rollback-to expects SERVICE=TAG, got '{item}'")
            rollback[svc] = tag
        root = Path(args.repo_root)
        values_dir = Path(args.values_dir) if args.values_dir else root / "gitops" / "envs" / args.env
        if not values_dir.is_dir():
            raise ToolError(f"values folder {values_dir} not found")
        code, report = verify_release(
            root, values_dir, services=set(args.service), rollback=rollback, rendered=args.rendered,
            baseline=args.baseline_rendered, render=args.render, insecure=tuple(args.insecure_registry),
            resolver=resolver, verifier=verifier, log=log)
    except ToolError as exc:
        log(f"ERROR: {exc}")
        log("verify_release: ERROR")
        return 2
    if args.report:
        try:
            Path(args.report).parent.mkdir(parents=True, exist_ok=True)
            Path(args.report).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        except OSError as exc:
            log(f"ERROR: cannot write the report: {exc}")
            return 2
    return code


if __name__ == "__main__":
    sys.exit(main())
