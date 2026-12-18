#!/usr/bin/env python3
"""E3 verification of the gitops secrets (ADR-0002, NF-03). Policy: security/sealed-secrets/POLICY.md.

Checks every manifest under gitops/:
  - secret material only as kind SealedSecret (no kind Secret, no data/stringData, no spec.template plaintext);
  - spec.encryptedData is non-empty and each value looks like ciphertext (base64, length >= 64,
    not the base64 of any .env.example value);
  - metadata.namespace is a CONTRACT namespace (or chronosml-test, ADR-0011) and matches the folder
    gitops/secrets/<namespace>/;
  - every Secret name referenced by the charts (existingSecret, envFromSecrets, secretKeyRef in
    infrastructure/helm and gitops values) is in the inventory.
When gitops/secrets/ holds no sealed manifest yet (only README or templates), the expected files are
reported as "PENDING: seal with the cluster key" and do not fail.

Exit codes: 0 pass (pending items allowed), 1 plaintext or policy violation, 2 unusable input (fail closed).
Only PyYAML and the standard library are used. Values are never printed.
"""
import argparse
import base64
import binascii
import re
import sys
from pathlib import Path

import yaml

ALLOWED_NAMESPACES = ("chronosml-app", "chronosml-data", "chronosml-mlops", "chronosml-obs", "chronosml-test")
# Secret name -> (namespaces, keys). Derived from security/SECRETS.md and docs/runbooks/secrets.md.
INVENTORY = {
    "chronosml-postgres": (("chronosml-data", "chronosml-app", "chronosml-mlops"), ("POSTGRES_USER", "POSTGRES_PASSWORD")),
    "chronosml-minio": (("chronosml-data", "chronosml-app", "chronosml-mlops"),
                        ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY")),
    "chronosml-grafana": (("chronosml-obs",), ("admin-password",)),
}
MIN_CIPHERTEXT_LEN = 64
B64_RE = re.compile(r"^[A-Za-z0-9+/]+={0,2}$")
YAML_EXT = {".yaml", ".yml"}
SECRET_REF_RE = re.compile(r"secretKeyRef:\s*\n\s*name:\s*([^\s{}]+)\s*\n")
PENDING = "PENDING: seal with the cluster key"


def expected_files():
    return sorted("%s/%s.sealed.yaml" % (ns, name) for name, (nss, _) in INVENTORY.items() for ns in nss)


def env_values(path):
    values = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#") and "=" in line:
            v = line.split("=", 1)[1].strip()
            if v:
                values.add(v)
    return values


def load_docs(path):
    return [d for d in yaml.safe_load_all(path.read_text(encoding="utf-8")) if d is not None]


def check_ciphertext(key, value, placeholders):
    """Return a list of problems for one encryptedData value (the value is never echoed)."""
    if not isinstance(value, str) or not value.strip():
        return ["encryptedData key '%s' is empty or not a string" % key]
    v = value.strip()
    problems = []
    for p in placeholders:
        if v == base64.b64encode(p.encode()).decode():
            problems.append("encryptedData key '%s' is the base64 of a .env.example value, not ciphertext" % key)
            break
        try:
            if base64.b64decode(v, validate=True).decode("utf-8", "strict") == p:
                problems.append("encryptedData key '%s' is the base64 of a .env.example value, not ciphertext" % key)
                break
        except (binascii.Error, UnicodeDecodeError, ValueError):
            pass
    if not B64_RE.match(v):
        problems.append("encryptedData key '%s' is not base64" % key)
    if len(v) < MIN_CIPHERTEXT_LEN:
        problems.append("encryptedData key '%s' is too short for ciphertext (%d < %d)" % (key, len(v), MIN_CIPHERTEXT_LEN))
    return problems


def check_doc(rel, doc, placeholders, folder_ns):
    problems = []
    if not isinstance(doc, dict):
        return problems
    kind = doc.get("kind")
    meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
    if kind == "Secret":
        what = "data/stringData" if (doc.get("data") or doc.get("stringData")) else "no data"
        problems.append("%s: plaintext Kubernetes Secret '%s' (%s); secret material must be a SealedSecret"
                        % (rel, meta.get("name"), what))
        return problems
    if kind != "SealedSecret":
        return problems
    name, ns = meta.get("name"), meta.get("namespace")
    if ns not in ALLOWED_NAMESPACES:
        problems.append("%s: wrong namespace %r; allowed: %s" % (rel, ns, ", ".join(ALLOWED_NAMESPACES)))
    elif folder_ns and folder_ns != ns:
        problems.append("%s: namespace %r does not match its folder gitops/secrets/%s/" % (rel, ns, folder_ns))
    if name not in INVENTORY:
        problems.append("%s: SealedSecret name %r is not in the inventory (%s)" % (rel, name, ", ".join(sorted(INVENTORY))))
    elif ns in ALLOWED_NAMESPACES and ns not in INVENTORY[name][0] and ns != "chronosml-test":
        problems.append("%s: %s is not expected in namespace %s" % (rel, name, ns))
    spec = doc.get("spec") if isinstance(doc.get("spec"), dict) else {}
    enc = spec.get("encryptedData")
    if not isinstance(enc, dict) or not enc:
        problems.append("%s: spec.encryptedData is missing or empty" % rel)
    else:
        for key, value in enc.items():
            problems += ["%s: %s" % (rel, p) for p in check_ciphertext(key, value, placeholders)]
        if name in INVENTORY:
            missing = [k for k in INVENTORY[name][1] if k not in enc]
            if missing:
                problems.append("%s: encryptedData lacks key(s) %s" % (rel, ", ".join(missing)))
    tpl = spec.get("template")
    if isinstance(tpl, dict) and (tpl.get("data") or tpl.get("stringData")):
        problems.append("%s: plaintext in spec.template (data/stringData)" % rel)
    return problems


def chart_references(root):
    """Return {secret name: [files]} for every Secret name referenced by charts and gitops values."""
    refs = {}

    def add(name, rel):
        if isinstance(name, str) and name and "{{" not in name:
            refs.setdefault(name, []).append(rel)

    def walk(node, rel):
        if isinstance(node, dict):
            for k, v in node.items():
                if k == "existingSecret":
                    add(v, rel)
                elif k == "envFromSecrets" and isinstance(v, list):
                    for item in v:
                        add(item, rel)
                elif k == "secretKeyRef" and isinstance(v, dict):
                    add(v.get("name"), rel)
                else:
                    walk(v, rel)
        elif isinstance(node, list):
            for item in node:
                walk(item, rel)

    problems = []
    for base in (root / "infrastructure" / "helm", root / "gitops"):
        if not base.is_dir():
            continue
        for p in sorted(base.rglob("*")):
            if not p.is_file():
                continue
            rel = p.relative_to(root).as_posix()
            if p.suffix in YAML_EXT and "templates" not in p.relative_to(base).parts:
                try:
                    for d in load_docs(p):
                        walk(d, rel)
                except yaml.YAMLError as exc:
                    problems.append("%s: cannot parse YAML (%s)" % (rel, str(exc).splitlines()[0]))
            elif p.suffix in YAML_EXT | {".tpl"}:
                for m in SECRET_REF_RE.finditer(p.read_text(encoding="utf-8")):
                    add(m.group(1), rel)
    return refs, problems


def run(root, out=sys.stdout, err=sys.stderr):
    gitops = root / "gitops"
    env_example = root / ".env.example"
    if not gitops.is_dir():
        err.write("ERROR: %s not found\n" % gitops)
        return 2
    if not env_example.is_file():
        err.write("ERROR: %s not found (needed to detect placeholder values)\n" % env_example)
        return 2
    placeholders = env_values(env_example)
    problems, sealed_seen = [], set()
    for p in sorted(gitops.rglob("*")):
        if not p.is_file() or p.suffix not in YAML_EXT:
            continue
        rel = p.relative_to(root).as_posix()
        parts = p.relative_to(gitops).parts
        folder_ns = parts[1] if parts[0] == "secrets" and len(parts) == 3 else None
        try:
            docs = load_docs(p)
        except yaml.YAMLError as exc:
            problems.append("%s: cannot parse YAML (%s)" % (rel, str(exc).splitlines()[0]))
            continue
        for doc in docs:
            problems += check_doc(rel, doc, placeholders, folder_ns)
            if isinstance(doc, dict) and doc.get("kind") == "SealedSecret":
                meta = doc.get("metadata") if isinstance(doc.get("metadata"), dict) else {}
                sealed_seen.add("%s/%s" % (meta.get("namespace"), meta.get("name")))
    refs, ref_problems = chart_references(root)
    problems += ref_problems
    for name, files in sorted(refs.items()):
        if name not in INVENTORY:
            problems.append("chart reference to Secret %r (in %s) is missing from the inventory (%s)"
                            % (name, ", ".join(sorted(set(files))), ", ".join(sorted(INVENTORY))))
    pending = [f for f in expected_files() if f.replace(".sealed.yaml", "") not in sealed_seen]
    if pending and sealed_seen:
        for f in pending:
            problems.append("gitops/secrets/%s is missing while other sealed manifests exist" % f)
        pending = []
    for f in pending:
        out.write("%s: gitops/secrets/%s\n" % (PENDING, f))
    if problems:
        for pr in problems:
            err.write("FAIL: %s\n" % pr)
        err.write("FAIL: %d violation(s)\n" % len(problems))
        return 1
    out.write("OK: %d sealed manifest(s) verified, %d pending, %d chart reference(s) in the inventory\n"
              % (len(sealed_seen), len(pending), len(refs)))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--root", default=str(Path(__file__).resolve().parents[2]), help="repository root")
    args = ap.parse_args(argv)
    return run(Path(args.root))


if __name__ == "__main__":
    sys.exit(main())
