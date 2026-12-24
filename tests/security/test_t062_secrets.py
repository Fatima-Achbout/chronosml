"""T-062: credentials out of source and images, secret inventory and secret scanning gate (NF-03).

Host tests run security/secrets/check_secrets.py on the repository and on temporary git
repositories with injected violations. Every fake secret is generated at runtime, so this file
never contains a literal that looks like a secret. Live tests inspect the built producer and
inference-api images and run the gate through infrastructure/ci/run-gate.sh in the pinned python
image on a copy of the tracked files (no git in that image: the walk fallback is used).
"""
import base64
import os
import re
import secrets
import shutil
import subprocess
import sys
import uuid

import pytest

from tests._lib import gates, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import require_docker, run

SCANNER = REPO_ROOT / "security" / "secrets" / "check_secrets.py"
GATE_SH = REPO_ROOT / "security" / "ci" / "secrets.sh"
SECRETS_MD = REPO_ROOT / "security" / "SECRETS.md"
SERVICES = ("producer", "inference-api")
PLACEHOLDER = "change-me-" + "dev-only"
PEM_HEADER = "-----BEGIN RSA " + "PRIV" + "ATE KEY-----"
CONTRACT_SECRET_VARS = ("POSTGRES_USER", "POSTGRES_PASSWORD", "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY",
                        "GRAFANA_ADMIN_PASSWORD")


def fake_secret():
    return secrets.token_urlsafe(24).replace("-", "x").replace("_", "y") + "7"


def fake_aws_key_id():
    return "AK" + "IA" + "".join(secrets.choice("ABCDEFGHIJKLMNOPQRSTUVWXYZ234567") for _ in range(16))


def scan(root, *extra):
    res = subprocess.run([sys.executable, str(SCANNER), "--root", str(root), *extra], capture_output=True,
                         text=True, timeout=300, encoding="utf-8", errors="replace")
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def git(root, *args):
    res = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120,
                         encoding="utf-8", errors="replace")
    return res


def make_repo(tmp_path, files, track=True):
    """Temporary git repository with .env.example and `files` ({path: text}); files are staged."""
    root = tmp_path / ("repo-" + uuid.uuid4().hex[:8])
    root.mkdir()
    assert git(root, "init", "-q").returncode == 0
    base = {".env.example": "".join(f"{k}={PLACEHOLDER}\n" for k in CONTRACT_SECRET_VARS if k != "POSTGRES_USER")
            + "POSTGRES_USER=chronos\n"}
    base.update(files)
    for rel, text in base.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    if track:
        assert git(root, "add", "-A", "-f").returncode == 0
    return root


# ------------------------------------------------------------------ host tests: repository
def test_repository_passes():
    code, out = scan(REPO_ROOT)
    assert code == 0, out
    assert "PASS" in out


def test_env_is_ignored_and_untracked():
    assert git(REPO_ROOT, "check-ignore", "-q", ".env").returncode == 0, ".env must be ignored by .gitignore"
    tracked = git(REPO_ROOT, "ls-files", "--", ".env", "**/.env", "*.env")
    assert tracked.returncode == 0
    assert tracked.stdout.strip() == "", tracked.stdout
    assert git(REPO_ROOT, "ls-files", "--error-unmatch", ".env.example").returncode == 0


# ------------------------------------------------------------------ host tests: injected violations
def _violations():
    token, aws_secret = fake_secret(), fake_secret()
    key_id = fake_aws_key_id()
    literal = fake_secret()
    return {
        "private-key": ({"deploy/id.txt": f"{PEM_HEADER}\nabc\n"}, "private-key", "deploy/id.txt", None),
        "aws-key-id": ({"app/config.txt": f"key = {key_id}\n"}, "aws-key-id", "app/config.txt", key_id),
        "high-entropy": ({"app/settings.yaml": f"api_token: {token}\n"}, "high-entropy", "app/settings.yaml", token),
        "k8s-secret": ({"k8s/s.yaml": "apiVersion: v1\nkind: Secret\nmetadata:\n  name: x\nstringData:\n  k: v\n"},
                       "k8s-secret", "k8s/s.yaml", None),
        "k8s-secret-data": ({"k8s/d.yaml": "kind: Secret\nmetadata:\n  name: x\ndata:\n  k: dg==\n"},
                            "k8s-secret", "k8s/d.yaml", None),
        "env-file": ({".env": "A=1\n"}, "env-file", ".env", None),
        "env-file-nested": ({"deploy/prod.env": "A=1\n"}, "env-file", "deploy/prod.env", None),
        "compose-literal": ({"docker-compose.yml": f"services:\n  db:\n    environment:\n      POSTGRES_PASSWORD: {literal}\n"},
                            "contract-value", "docker-compose.yml", literal),
        "compose-default": ({"docker-compose.yml": "services:\n  db:\n    environment:\n"
                             f"      AWS_SECRET_ACCESS_KEY: ${{AWS_SECRET_ACCESS_KEY:-{aws_secret}}}\n"},
                            "contract-value", "docker-compose.yml", aws_secret),
        "compose-list": ({"compose.extra.yml": f"services:\n  db:\n    environment:\n      - POSTGRES_USER={literal}\n"},
                         "contract-value", "compose.extra.yml", literal),
        "helm-values": ({"infrastructure/helm/x/values.yaml": f"env:\n  GRAFANA_ADMIN_PASSWORD: \"{literal}\"\n"},
                        "contract-value", "infrastructure/helm/x/values.yaml", literal),
        "gitops-env-pair": ({"gitops/envs/local/values-x.yaml": f"env:\n  - name: AWS_ACCESS_KEY_ID\n    value: {literal}\n"},
                            "contract-value", "gitops/envs/local/values-x.yaml", literal),
        "dockerfile-env": ({"svc/Dockerfile": f"FROM scratch\nENV POSTGRES_PASSWORD={literal}\n"},
                           "contract-value", "svc/Dockerfile", literal),
        "dockerfile-arg": ({"svc/Dockerfile": f"FROM scratch\nARG AWS_SECRET_ACCESS_KEY {literal}\n"},
                           "contract-value", "svc/Dockerfile", literal),
    }


@pytest.mark.parametrize("case", sorted(_violations()))
def test_injected_violation_fails_with_a_specific_message(tmp_path, case):
    files, rule, path, value = _violations()[case]
    root = make_repo(tmp_path, files)
    code, out = scan(root)
    assert code == 1, out
    findings = [l for l in out.splitlines() if l.startswith("FINDING")]
    assert any(f"[{rule}]" in l and path in l for l in findings), out
    assert "BLOCKED" in out
    if value:
        assert value not in out, "the report must never print a secret value"


def test_clean_repository_with_allowed_constructs_passes(tmp_path):
    files = {
        "docker-compose.yml": ("services:\n  db:\n    environment:\n"
                               "      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:?POSTGRES_PASSWORD is required}\n"
                               f"      AWS_SECRET_ACCESS_KEY: {PLACEHOLDER}\n"
                               "      POSTGRES_USER: ${POSTGRES_USER:-chronos}\n"),
        "infrastructure/helm/x/templates/pod.yaml": ("env:\n  - name: POSTGRES_PASSWORD\n    valueFrom:\n"
                                                     "      secretKeyRef:\n        name: {{ .Values.s }}\n"
                                                     "        key: POSTGRES_PASSWORD\n"),
        "gitops/secrets/ns/x.sealed.yaml": "kind: SealedSecret\nspec:\n  encryptedData:\n    k: AgBy3i4OJSWK\n",
        "svc/Dockerfile": "FROM scratch\nENV LOG_LEVEL=INFO\n",
        "app/code.py": "password = os.environ['X']\ntoken = secrets.token_hex(8)\n",
    }
    code, out = scan(make_repo(tmp_path, files))
    assert code == 0, out


def _sealed(value, kind="SealedSecret", extra=""):
    return (f"---\napiVersion: bitnami.com/v1alpha1\nkind: {kind}\nmetadata:\n  name: x\nspec:\n  encryptedData:\n"
            f"    POSTGRES_PASSWORD: {value}\n  template:\n    metadata:\n      name: x\n{extra}")


def test_only_real_ciphertext_of_a_sealed_secret_is_skipped(tmp_path):
    cipher = base64.b64encode((512).to_bytes(2, "big") + os.urandom(512 + 40)).decode()
    literal = fake_secret()
    path = "gitops/secrets/ns/x.sealed.yaml"
    assert scan(make_repo(tmp_path, {path: _sealed(cipher)}))[0] == 0
    blocked = {
        "plaintext": {path: _sealed(literal)},
        "encoded plaintext": {path: _sealed(base64.b64encode((literal * 30).encode()).decode())},
        "outside encryptedData": {path: _sealed(cipher, extra=f"      POSTGRES_PASSWORD: {literal}\n")},
        "other kind": {path: _sealed(cipher, kind="ConfigMap")},
        "other folder": {"gitops/envs/local/x.sealed.yaml": _sealed(cipher)},
    }
    for name, files in blocked.items():
        code, out = scan(make_repo(tmp_path, files))
        assert code == 1 and "POSTGRES_PASSWORD" in out and literal not in out, (name, out)


def test_only_tracked_files_are_scanned_in_a_git_repository(tmp_path):
    root = make_repo(tmp_path, {"ok.txt": "fine\n"})
    (root / "untracked.txt").write_text(f"{PEM_HEADER}\n", encoding="utf-8")
    code, out = scan(root)
    assert code == 0, out
    assert git(root, "add", "-f", "untracked.txt").returncode == 0
    code, out = scan(root)
    assert code == 1 and "untracked.txt" in out


def test_walk_fallback_outside_a_git_work_tree(tmp_path):
    clean = tmp_path / "plain-clean"
    clean.mkdir()
    (clean / "a.txt").write_text("fine\n", encoding="utf-8")
    code, out = scan(clean)
    assert code == 0, out

    dirty = tmp_path / "plain-dirty"
    (dirty / "sub").mkdir(parents=True)
    key = fake_aws_key_id()
    (dirty / "sub" / "a.txt").write_text(f"x = {key}\n", encoding="utf-8")
    code, out = scan(dirty)
    assert code == 1, out
    assert "sub/a.txt" in out and "aws-key-id" in out and key not in out


def test_unreadable_root_exits_2(tmp_path):
    code, out = scan(tmp_path / "does-not-exist")
    assert code == 2, out
    assert "ERROR" in out
    code, out = scan(SCANNER)  # a file, not a directory
    assert code == 2, out


def test_missing_image_exits_2():
    require_docker()
    code, out = scan(REPO_ROOT, "--image", "chronosml-test/does-not-exist:never")
    assert code == 2, out
    assert "ERROR" in out


# ------------------------------------------------------------------ host tests: gate wrapper and documentation
def test_gate_entrypoint_is_lf_and_fails_closed():
    raw = GATE_SH.read_bytes()
    assert b"\r" not in raw and b"\r" not in SCANNER.read_bytes()
    text = raw.decode("utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    for needle in ("security/secrets/check_secrets.py", "BLOCKED: python not installed", "exit 2", "--image", "T-069"):
        assert needle in text, needle


def test_secret_inventory_document():
    text = SECRETS_MD.read_text(encoding="utf-8")
    for needle in (*CONTRACT_SECRET_VARS, "COSIGN_PRIVATE_KEY", "COSIGN_PASSWORD", "GITHUB_TOKEN", "OIDC",
                   "chronosml-postgres", "chronosml-minio", "chronosml-grafana", "envFromSecrets", "secretKeyRef",
                   ".env.example", "SealedSecret", "Rotation", "Consumers", "check_secrets.py", "run-gate.sh secrets"):
        assert needle in text, needle
    for var in CONTRACT_SECRET_VARS:
        assert re.search(r"^\|\s*`" + var + r"`", text, re.MULTILINE), f"{var} needs its own inventory row"
    assert not re.search("-{5}BEGIN", text), "the document must not contain a key block"


def test_documentation_links_the_gate():
    ci = (REPO_ROOT / "security" / "ci" / "README.md").read_text(encoding="utf-8")
    for needle in ("## secrets (T-062)", "secrets.sh", "check_secrets.py", "--image", "T-069"):
        assert needle in ci, needle
    readme = (REPO_ROOT / "security" / "secrets" / "README.md").read_text(encoding="utf-8")
    for needle in ("private-key", "aws-key-id", "high-entropy", "k8s-secret", "env-file", "contract-value",
                   "image-env", "image-history", "exit 0", "walk"):
        assert needle in readme, needle


# ------------------------------------------------------------------ live tests
@pytest.mark.live
@pytest.mark.parametrize("service", SERVICES)
def test_built_images_pass_image_mode(service):
    require_docker()
    image = images.build_image(REPO_ROOT / "application" / service, service)
    code, out = scan(REPO_ROOT, "--image", image)
    assert code == 0, out
    assert "PASS" in out


@pytest.mark.live
def test_image_with_secret_env_or_arg_fails(tmp_path):
    require_docker()
    value = fake_secret()
    build = tmp_path / "ctx"
    build.mkdir()
    (build / "Dockerfile").write_text(
        "FROM python:3.12-slim-bookworm\nENV API_TOKEN=" + value + "\nUSER 10001\n", encoding="utf-8")
    (build / "Dockerfile.arg").write_text(
        "FROM python:3.12-slim-bookworm\nARG DB_PASSWORD=" + value + "\nRUN echo built\nUSER 10001\n", encoding="utf-8")
    built = []
    try:
        env_image = images.build_image(build, "t062-env")
        built.append(env_image)
        code, out = scan(REPO_ROOT, "--image", env_image)
        assert code == 1, out
        assert "[image-env]" in out and "API_TOKEN" in out and value not in out
        assert "[image-history]" in out

        arg_image = images.build_image(build, "t062-arg", dockerfile=build / "Dockerfile.arg")
        built.append(arg_image)
        code, out = scan(REPO_ROOT, "--image", arg_image)
        assert code == 1, out
        assert "[image-history]" in out and "DB_PASSWORD" in out and value not in out
    finally:
        for tag in built:
            run(["docker", "rmi", "-f", tag], timeout=120)


@pytest.mark.live
def test_gate_runs_through_run_gate_in_the_pinned_python_image(tmp_path):
    repo = images.repo_copy(tmp_path)
    code, out, report = gates.run_gate("secrets", "python", [], repo)
    assert code == 0, out
    assert "PASS" in out and "PASS" in report

    key = fake_aws_key_id()
    (repo / "injected.txt").write_text(f"k = {key}\n", encoding="utf-8")
    code, out, report = gates.run_gate("secrets", "python", [], repo)
    assert code == 1, out
    assert "[aws-key-id]" in out and "injected.txt" in out and key not in out
    assert "BLOCKED" in report


@pytest.mark.live
def test_gate_blocks_when_the_scanner_is_missing(tmp_path):
    repo = images.repo_copy(tmp_path)
    shutil.rmtree(repo / "security" / "secrets")
    code, out, _ = gates.run_gate("secrets", "python", [], repo)
    assert code == 2, out
    assert "BLOCKED" in out
