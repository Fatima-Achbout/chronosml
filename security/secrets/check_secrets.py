#!/usr/bin/env python3
"""ChronosML secret scanning gate (NF-03, T-062). Standard library only.

Usage:
  check_secrets.py [--root DIR]      scan the git-tracked files of DIR (default: current directory)
  check_secrets.py --image REF       inspect a local Docker image (Config.Env and 'docker history')

Repository checks (rule ids in the report):
  private-key      private key block in any text file
  aws-key-id       AWS access key id pattern
  high-entropy     high-entropy literal assigned to a secret-named key
  k8s-secret       Kubernetes kind Secret with data/stringData (SealedSecret is allowed)
Values that have the kubeseal ciphertext format, inside encryptedData of a SealedSecret under
gitops/secrets/, are not reported. Everything else in these files is scanned like any other file.
  env-file         tracked .env file other than .env.example
  contract-value   value of a CONTRACT secret variable that differs from the .env.example
                   placeholder, in Compose files, Helm charts, gitops and Dockerfiles
Image checks: image-env (Config.Env), image-history (docker history), plus private-key and aws-key-id
in the history text.

The files come from 'git ls-files'. When DIR is not the top of a git work tree or git is not
available, the files are walked instead (a copy that holds only tracked files is scanned in full).

Exit codes: 0 clean, 1 at least one finding, 2 error (unreadable root, no docker, bad usage).
The report names the file, line, rule and key. It never prints a secret value.
"""
import argparse
import base64
import binascii
import math
import os
import re
import subprocess
import sys

CONTRACT_SECRET_VARS = (
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "GRAFANA_ADMIN_PASSWORD",
)
ENV_EXAMPLE = ".env.example"
MAX_BYTES = 2 * 1024 * 1024
SKIP_DIRS = {".git", ".terraform", "node_modules", "__pycache__", "reports", ".venv", ".agent-loop"}
SKIP_EXT = {".pdf", ".png", ".jpg", ".jpeg", ".gif", ".zip", ".gz", ".tar", ".tgz", ".ico", ".whl", ".pyc"}

# Patterns are assembled from fragments so that this file never contains a literal match.
PEM_RE = re.compile("-{5}BEGIN [A-Z0-9 ]*" + "PRIV" + "ATE KEY" + "-{5}")
AWS_KEY_RE = re.compile(r"(?<![A-Za-z0-9])(?:AK" + "IA|AS" + r"IA)[0-9A-Z]{16}(?![A-Za-z0-9])")
SECRET_KEY_RE = re.compile(
    r"""(?ix)
    (?P<key>[A-Za-z0-9_.-]*(?:secret|passw(?:or)?d|passwd|token|api[_-]?key|private[_-]?key|access[_-]?key)[A-Za-z0-9_.-]*)
    ["']?\s*[:=]\s*["']?(?P<value>[^\s"',;#]+)"""
)
KIND_SECRET_RE = re.compile(r"^kind:\s*Secret\s*(?:#.*)?$", re.MULTILINE)
DATA_RE = re.compile(r"^(?:data|stringData):[ \t]*(?:\n[ \t]+\S|\{[ \t]*[^\s}])", re.MULTILINE)
JSON_KIND_SECRET_RE = re.compile(r'"kind"\s*:\s*"Secret"')
JSON_DATA_RE = re.compile(r'"(?:data|stringData)"\s*:\s*\{\s*"')

SEALED_FILE_RE = re.compile(r"^gitops/secrets/[^/]+/[^/]+\.sealed\.ya?ml$")
KIND_RE = re.compile(r"^kind:\s*(\S+)", re.MULTILINE)
SEALED_ENTRY_RE = re.compile(r"^(\s+[A-Za-z0-9_.-]+:\s+)([A-Za-z0-9+/]+={0,2})\s*$")

ENTROPY_MIN = 3.5
LENGTH_MIN = 20

IMAGE_NAME_RE = re.compile(
    r"(?i)(?:secret|passw(?:or)?d|passwd|token|api[_-]?key|access[_-]?key|private[_-]?key|credential|^POSTGRES_USER$)"
)
IMAGE_NAME_SKIP_RE = re.compile(r"(?i)(?:_FILE|_PATH|_DIR|_URL|_URI)$")
HISTORY_ASSIGN_RE = re.compile(r"(?<![A-Za-z0-9_])([A-Za-z_][A-Za-z0-9_]*)=([^\s;&|\"']+|\"[^\"]*\"|'[^']*')")


class ScanError(Exception):
    """Raised for conditions that map to exit code 2."""


class Finding:
    def __init__(self, path, line, rule, message):
        self.path, self.line, self.rule, self.message = path, line, rule, message

    def render(self):
        where = self.path if not self.line else f"{self.path}:{self.line}"
        return f"FINDING {where}: [{self.rule}] {self.message}"


# ------------------------------------------------------------------ helpers
def entropy(text):
    if not text:
        return 0.0
    counts = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    total = len(text)
    return -sum(n / total * math.log2(n / total) for n in counts.values())


def looks_like_phrase(value):
    """True for words joined by - _ . (for example a documented sentinel), which random tokens are not."""
    if re.search(r"(?i)not-a-real|sentinel|placeholder|example|dummy", value):
        return True
    words = [p for p in re.split(r"[-_.]", value) if len(p) >= 3 and p.isalpha()]
    return len(words) >= 3


def strip_quotes(value):
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_placeholders(root):
    """Return {VAR: placeholder} for the CONTRACT secret variables, read from .env.example."""
    values = {}
    path = os.path.join(root, ENV_EXAMPLE)
    try:
        with open(path, encoding="utf-8") as handle:
            for raw in handle:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                if key.strip() in CONTRACT_SECRET_VARS:
                    values[key.strip()] = strip_quotes(value)
    except OSError:
        pass
    return values


def is_reference(value):
    """True for values resolved elsewhere: interpolation, Helm templates, empty."""
    return value == "" or value.startswith(("$", "{{", "<", "%", "@"))


def is_sealed_ciphertext(value):
    """kubeseal format: 2-byte length of the RSA block (2048 or 4096 bit key), RSA block, AES-GCM data with its tag."""
    try:
        raw = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    size = int.from_bytes(raw[:2], "big")
    return size in (256, 512) and len(raw) >= 2 + size + 16


def mask_sealed_values(rel, text):
    """Text of a SealedSecret file without its ciphertext; line numbers are kept. Other files are unchanged."""
    kinds = KIND_RE.findall(text)
    if not SEALED_FILE_RE.match(rel) or not kinds or set(kinds) != {"SealedSecret"}:
        return text
    out, block = [], None
    for line in text.split("\n"):
        indent = len(line) - len(line.lstrip())
        if block is not None and line.strip() and indent <= block:
            block = None
        if block is not None:
            entry = SEALED_ENTRY_RE.match(line)
            if entry and is_sealed_ciphertext(entry.group(2)):
                line = entry.group(1)
        elif line.strip() == "encryptedData:":
            block = indent
        out.append(line)
    return "\n".join(out)


def git_files(root):
    """Tracked files via git, or None when git cannot be used for this root."""
    try:
        top = subprocess.run(
            ["git", "-C", root, "rev-parse", "--show-toplevel"],
            capture_output=True, text=True, timeout=60, encoding="utf-8", errors="replace",
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if top.returncode != 0 or not top.stdout.strip():
        return None
    try:
        if not os.path.samefile(top.stdout.strip(), root):
            return None
        res = subprocess.run(
            ["git", "-C", root, "ls-files", "-z"],
            capture_output=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if res.returncode != 0:
        return None
    names = [n.decode("utf-8", "replace") for n in res.stdout.split(b"\0") if n]
    return sorted(n for n in names if os.path.isfile(os.path.join(root, n)))


def walk_files(root):
    found = []
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            rel = os.path.relpath(os.path.join(base, name), root).replace(os.sep, "/")
            found.append(rel)
    return sorted(found)


def list_files(root):
    if not os.path.isdir(root) or not os.access(root, os.R_OK | os.X_OK):
        raise ScanError(f"root {root} is not a readable directory")
    tracked = git_files(root)
    return tracked if tracked is not None else walk_files(root)


def read_text(root, rel):
    path = os.path.join(root, rel)
    if os.path.splitext(rel)[1].lower() in SKIP_EXT:
        return None
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return None
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError:
        return None
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError:
        return None


# ------------------------------------------------------------------ rules
def check_env_file(rel):
    base = rel.rsplit("/", 1)[-1]
    if base == ENV_EXAMPLE:
        return []
    if base == ".env" or base.startswith(".env.") or base.endswith(".env"):
        return [Finding(rel, 0, "env-file", f"tracked env file {base}: only {ENV_EXAMPLE} may be committed")]
    return []


def check_patterns(rel, lines):
    found = []
    for number, line in enumerate(lines, 1):
        if PEM_RE.search(line):
            found.append(Finding(rel, number, "private-key", "private key block"))
        if AWS_KEY_RE.search(line):
            found.append(Finding(rel, number, "aws-key-id", "AWS access key id pattern"))
        for match in SECRET_KEY_RE.finditer(line):
            value = strip_quotes(match.group("value"))
            if is_reference(value) or len(value) < LENGTH_MIN or "://" in value or value.startswith("/"):
                continue
            if not (re.search(r"[A-Za-z]", value) and re.search(r"[0-9]", value)):
                continue
            if "{{" in value or "${" in value or "$(" in value or "(" in value or ")" in value:
                continue  # template, interpolation or a code expression, not a literal
            if looks_like_phrase(value):
                continue
            if entropy(value) >= ENTROPY_MIN:
                found.append(
                    Finding(rel, number, "high-entropy",
                            f"high-entropy literal ({len(value)} characters) assigned to secret-named key {match.group('key')}")
                )
    return found


def check_k8s_secret(rel, text):
    found = []
    ext = os.path.splitext(rel)[1].lower()
    if ext in (".yaml", ".yml", ".tpl"):
        for chunk in re.split(r"^---[ \t]*$", text, flags=re.MULTILINE):
            kind = KIND_SECRET_RE.search(chunk)
            if kind and DATA_RE.search(chunk):
                line = text[: text.find(chunk) + kind.start()].count("\n") + 1 if chunk in text else 0
                found.append(Finding(rel, line, "k8s-secret", "Kubernetes Secret with data/stringData (use a SealedSecret)"))
    elif ext == ".json" and JSON_KIND_SECRET_RE.search(text) and JSON_DATA_RE.search(text):
        found.append(Finding(rel, 0, "k8s-secret", "Kubernetes Secret with data/stringData (use a SealedSecret)"))
    return found


def in_contract_scope(rel):
    parts = rel.split("/")
    base = parts[-1]
    if base.startswith("Dockerfile") or base.endswith(".Dockerfile"):
        return True
    if parts[0] == "gitops" or rel.startswith("infrastructure/helm/"):
        return True
    return "compose" in base.lower() and base.lower().endswith((".yml", ".yaml"))


def _check_value(rel, number, var, raw, placeholders, found):
    value = strip_quotes(re.sub(r"\s+#.*$", "", raw).strip())
    default = None
    match = re.fullmatch(r"\$\{[A-Za-z_][A-Za-z0-9_]*(:?-)(.*)\}", value)
    if match:
        default = strip_quotes(match.group(2))
        value = default
    elif is_reference(value):
        return
    if value == "" or value == placeholders.get(var):
        return
    found.append(
        Finding(rel, number, "contract-value",
                f"value of {var} differs from the {ENV_EXAMPLE} placeholder"
                + (" (default inside an interpolation)" if default is not None else "")
                + ": credentials must come from the environment or a Secret")
    )


def check_contract_values(rel, lines, placeholders):
    found = []
    names = "|".join(CONTRACT_SECRET_VARS)
    assign = re.compile(r"""(?:^|[\s"'\-,\[])(?P<var>%s)["']?\s*[:=]\s*(?P<value>.*)$""" % names)
    docker = re.compile(r"""^\s*(?:ENV|ARG)\s+(?P<var>%s)(?:\s*=\s*|\s+)(?P<value>.*)$""" % names, re.IGNORECASE)
    name_only = re.compile(r"""^\s*-?\s*name:\s*["']?(?P<var>%s)["']?\s*$""" % names)
    for index, line in enumerate(lines):
        number = index + 1
        if line.lstrip().startswith("#"):
            continue
        match = docker.match(line) if os.path.basename(rel).startswith("Dockerfile") or rel.endswith(".Dockerfile") else None
        if match and match.group("var") in CONTRACT_SECRET_VARS:
            _check_value(rel, number, match.group("var"), match.group("value"), placeholders, found)
            continue
        match = name_only.match(line)
        if match:
            for offset, follow in enumerate(lines[index + 1:index + 4]):
                value = re.match(r"^\s*value:\s*(?P<value>.*)$", follow)
                if value:
                    _check_value(rel, index + 2 + offset, match.group("var"), value.group("value"), placeholders, found)
                    break
                if re.match(r"^\s*-?\s*name:", follow):
                    break
            continue
        match = assign.search(line)
        if match:
            _check_value(rel, number, match.group("var"), match.group("value"), placeholders, found)
    return found


def scan_repository(root):
    files = list_files(root)
    placeholders = read_placeholders(root)
    findings = []
    for rel in files:
        findings.extend(check_env_file(rel))
        text = read_text(root, rel)
        if text is None:
            continue
        text = mask_sealed_values(rel, text)
        lines = text.splitlines()
        findings.extend(check_patterns(rel, lines))
        findings.extend(check_k8s_secret(rel, text))
        if in_contract_scope(rel):
            findings.extend(check_contract_values(rel, lines, placeholders))
    return findings, len(files)


# ------------------------------------------------------------------ image mode
def _docker(args):
    try:
        res = subprocess.run(
            ["docker", *args], capture_output=True, text=True, timeout=300, encoding="utf-8", errors="replace"
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ScanError(f"cannot run docker: {exc}")
    if res.returncode != 0:
        raise ScanError(f"docker {' '.join(args[:2])} failed: {(res.stderr or res.stdout).strip()[-500:]}")
    return res.stdout


def secret_named(name):
    return bool(IMAGE_NAME_RE.search(name)) and not IMAGE_NAME_SKIP_RE.search(name) or name in CONTRACT_SECRET_VARS


def scan_image(ref):
    import json

    inspect = _docker(["image", "inspect", "--format", "{{json .Config.Env}}", ref])
    try:
        env = json.loads(inspect.strip() or "null") or []
    except ValueError:
        raise ScanError(f"unreadable Config.Env for {ref}")
    history = _docker(["history", "--no-trunc", "--format", "{{.CreatedBy}}", ref])
    findings = []
    for entry in env:
        name, _, value = entry.partition("=")
        if secret_named(name) and value != "":
            findings.append(Finding(ref, 0, "image-env", f"Config.Env sets secret-named variable {name} to a non-empty value"))
    for number, line in enumerate(history.splitlines(), 1):
        for match in HISTORY_ASSIGN_RE.finditer(line):
            name, value = match.group(1), strip_quotes(match.group(2))
            if secret_named(name) and not is_reference(value) and value != "":
                findings.append(Finding(ref, number, "image-history", f"docker history layer sets secret-named variable {name} to a value"))
        if PEM_RE.search(line):
            findings.append(Finding(ref, number, "private-key", "private key block in a docker history layer"))
        if AWS_KEY_RE.search(line):
            findings.append(Finding(ref, number, "aws-key-id", "AWS access key id pattern in a docker history layer"))
    return findings, len(env)


# ------------------------------------------------------------------ main
def main(argv=None):
    parser = argparse.ArgumentParser(description="ChronosML secret scanning gate")
    parser.add_argument("--root", default=".", help="repository root (default: current directory)")
    parser.add_argument("--image", metavar="REF", help="inspect a local Docker image instead of the repository")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code not in (0, None) else 0
    try:
        if args.image:
            findings, count = scan_image(args.image)
            target, unit = f"image {args.image}", "environment variables"
        else:
            root = os.path.abspath(args.root)
            findings, count = scan_repository(root)
            target, unit = f"repository {root}", "files"
    except ScanError as exc:
        print(f"ERROR: {exc}")
        return 2
    for finding in findings:
        print(finding.render())
    if findings:
        print(f"secrets gate: BLOCKED, {len(findings)} finding(s) in {target} ({count} {unit} examined)")
        return 1
    print(f"secrets gate: PASS, no findings in {target} ({count} {unit} examined)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
