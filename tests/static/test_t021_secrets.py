"""T-021: plaintext-secret guard and seal-secrets.ps1 checks (NF-03).

Patterns are assembled at runtime so that this file never contains a literal that looks like a secret.
"""
import re
import shutil

import pytest
import yaml

from tests._lib.paths import REPO_ROOT
from tests._lib.pwsh import parse_ok, run_ps

SCRIPT = REPO_ROOT / "infrastructure" / "scripts" / "seal-secrets.ps1"
SECRETS_DIR = REPO_ROOT / "gitops" / "secrets"
SCAN_ROOTS = ["infrastructure", "gitops", "observability", ".github", "docker-compose.yml"]

PLACEHOLDER = "change-me-" + "dev-only"
PEM_RE = re.compile("-{5}BEGIN [A-Z ]*" + "PRIV" + "ATE KEY" + "-{5}")
AWS_KEY_ID_RE = re.compile("AK" + "IA" + "[0-9A-Z]{16}")
AWS_SECRET_RE = re.compile(
    "aws_secret" + r"_access_key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}(?![A-Za-z0-9/+=])", re.IGNORECASE
)
KIND_SECRET_RE = re.compile(r"^kind:\s*Secret\s*$", re.MULTILINE)
DATA_RE = re.compile(r"^\s*(data|stringData):", re.MULTILINE)

YAML_EXT = {".yaml", ".yml"}
# The placeholder scan covers deployable config and manifests only. Markdown docs are excluded on purpose
# (infrastructure/stubs/README.md documents the dev placeholder); YAML, JSON, Terraform, templates, scripts,
# env files and Dockerfiles are scanned in full.
PLACEHOLDER_EXT = YAML_EXT | {".json", ".tf", ".tpl", ".ps1", ".sh", ".env", ".tfvars", ".py", ".sql", ".txt"}
PLACEHOLDER_NAMES = {"Dockerfile"}
# Key-material patterns are scanned in every text file, Markdown included.
SKIP_DIRS = {".terraform", "node_modules", ".git", "__pycache__"}


def iter_files():
    for entry in SCAN_ROOTS:
        base = REPO_ROOT / entry
        if base.is_file():
            yield base
            continue
        for p in sorted(base.rglob("*")):
            # terraform.tfstate holds the cluster keys: test_t017 checks that Git ignores it
            if ".tfstate" in p.name:
                continue
            if p.is_file() and not (set(p.relative_to(REPO_ROOT).parts) & SKIP_DIRS):
                yield p


def read_text(p):
    try:
        return p.read_text(encoding="utf-8")
    except (UnicodeDecodeError, OSError):
        return None


def pattern_findings(path, text):
    found = []
    if PEM_RE.search(text):
        found.append("PEM private key header")
    if AWS_KEY_ID_RE.search(text):
        found.append("AWS access key id")
    if AWS_SECRET_RE.search(text):
        found.append("AWS secret access key")
    if PLACEHOLDER in text and (path.suffix in PLACEHOLDER_EXT or path.name in PLACEHOLDER_NAMES):
        found.append("dev placeholder value")
    return found


def secret_findings(path, text):
    """Plaintext Kubernetes Secret detection. SealedSecret is allowed."""
    found = []
    if path.suffix in YAML_EXT and "templates" not in path.parts:
        try:
            docs = list(yaml.safe_load_all(text))
        except yaml.YAMLError:
            docs = None
        if docs is not None:
            for doc in docs:
                if isinstance(doc, dict) and doc.get("kind") == "Secret" and (doc.get("data") or doc.get("stringData")):
                    found.append("Secret with data/stringData")
            return found
    if path.suffix in YAML_EXT | {".tpl"} and KIND_SECRET_RE.search(text) and DATA_RE.search(text):
        found.append("Secret with data/stringData (template)")
    return found


def scan_all():
    problems = []
    for p in iter_files():
        text = read_text(p)
        if text is None:
            continue
        rel = p.relative_to(REPO_ROOT).as_posix()
        for f in pattern_findings(p, text) + secret_findings(p, text):
            problems.append(rel + ": " + f)
    return problems


def test_no_plaintext_secrets_in_repo():
    assert scan_all() == []


def test_guard_detects_bad_samples(tmp_path):
    bad_secret = tmp_path / "s.yaml"
    bad_secret.write_text("apiVersion: v1\nkind: Secret\nmetadata:\n  name: x\nstringData:\n  k: v\n", encoding="utf-8")
    assert secret_findings(bad_secret, bad_secret.read_text())
    bad_tpl_dir = tmp_path / "templates"
    bad_tpl_dir.mkdir()
    bad_tpl = bad_tpl_dir / "s.yaml"
    bad_tpl.write_text("kind: Secret\ndata:\n  k: {{ .Values.x }}\n", encoding="utf-8")
    assert secret_findings(bad_tpl, bad_tpl.read_text())
    sealed = tmp_path / "ok.yaml"
    sealed.write_text("kind: SealedSecret\nspec:\n  encryptedData:\n    k: AgB\n", encoding="utf-8")
    assert secret_findings(sealed, sealed.read_text()) == []

    pem = tmp_path / "k.txt"
    pem.write_text("-----BEGIN RSA " + "PRIV" + "ATE KEY-----\nabc\n", encoding="utf-8")
    assert "PEM private key header" in pattern_findings(pem, pem.read_text())
    aws = tmp_path / "a.yaml"
    aws.write_text("id: AK" + "IA" + "A" * 16 + "\naws_secret" + "_access_key = " + "A" * 40 + "\n", encoding="utf-8")
    found = pattern_findings(aws, aws.read_text())
    assert "AWS access key id" in found and "AWS secret access key" in found
    ph = tmp_path / "p.yaml"
    ph.write_text("password: " + PLACEHOLDER + "\n", encoding="utf-8")
    assert "dev placeholder value" in pattern_findings(ph, ph.read_text())
    md = tmp_path / "p.md"
    md.write_text("POSTGRES_PASSWORD=" + PLACEHOLDER + "\n", encoding="utf-8")
    assert pattern_findings(md, md.read_text()) == []


def test_script_parses():
    assert parse_ok(SCRIPT) == []


def _env_values(path):
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            values[k.strip()] = v.strip()
    return values


def _listing():
    return sorted(p.relative_to(REPO_ROOT).as_posix() for p in SECRETS_DIR.rglob("*"))


def test_dry_run_lists_pairs_without_values(tmp_path):
    env = tmp_path / ".env.example"
    shutil.copyfile(REPO_ROOT / ".env.example", env)
    before = _listing()
    proc = run_ps(SCRIPT, ["-DryRun", "-EnvFile", str(env), "-AllowDevPlaceholders"])
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out
    for name in ("chronosml-postgres", "chronosml-minio"):
        for ns in ("chronosml-data", "chronosml-app", "chronosml-mlops"):
            assert ns + "/" + name in out
    assert "chronosml-obs/chronosml-grafana" in out
    values = _env_values(env)
    for key in ("POSTGRES_PASSWORD", "AWS_SECRET_ACCESS_KEY", "GRAFANA_ADMIN_PASSWORD"):
        assert values[key], key
        assert values[key] not in out, key
    assert _listing() == before


def test_refuses_example_without_allow_flag(tmp_path):
    env = tmp_path / ".env.example"
    shutil.copyfile(REPO_ROOT / ".env.example", env)
    before = _listing()
    proc = run_ps(SCRIPT, ["-DryRun", "-EnvFile", str(env)])
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert _listing() == before
