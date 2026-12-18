"""T-068: Sealed Secrets policy and verification of the gitops secrets (ADR-0002, NF-03).

Runs security/sealed-secrets/check_sealed.py on the repository and on temporary trees with injected
violations. Fake ciphertext is generated at runtime; this file holds no secret-looking literal.
"""
import base64
import re
import secrets
import subprocess
import sys

import pytest
import yaml

from tests._lib.paths import REPO_ROOT

CHECK = REPO_ROOT / "security" / "sealed-secrets" / "check_sealed.py"
POLICY = REPO_ROOT / "security" / "sealed-secrets" / "POLICY.md"
PLACEHOLDER = "change-me-" + "dev-only"
NAMESPACES = ("chronosml-app", "chronosml-data", "chronosml-mlops", "chronosml-obs")
KEYS = {
    "chronosml-postgres": ("POSTGRES_USER", "POSTGRES_PASSWORD"),
    "chronosml-minio": ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"),
    "chronosml-grafana": ("admin-password",),
}
PAIRS = [("chronosml-data", "chronosml-postgres"), ("chronosml-data", "chronosml-minio"),
         ("chronosml-app", "chronosml-postgres"), ("chronosml-app", "chronosml-minio"),
         ("chronosml-mlops", "chronosml-postgres"), ("chronosml-mlops", "chronosml-minio"),
         ("chronosml-obs", "chronosml-grafana")]


def cipher():
    return base64.b64encode(secrets.token_bytes(300)).decode()


def sealed(name, ns, enc=None, template=None):
    spec = {"encryptedData": enc if enc is not None else {k: cipher() for k in KEYS[name]}}
    if template is not None:
        spec["template"] = template
    return {"apiVersion": "bitnami.com/v1alpha1", "kind": "SealedSecret",
            "metadata": {"name": name, "namespace": ns}, "spec": spec}


def write_yaml(path, doc):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")


def make_tree(tmp_path, with_sealed=False, secret_refs=("chronosml-postgres",)):
    root = tmp_path / "repo"
    (root / "gitops" / "secrets").mkdir(parents=True)
    (root / "gitops" / "secrets" / "README.md").write_text("instructions only\n", encoding="utf-8")
    (root / ".env.example").write_text("POSTGRES_PASSWORD=%s\nPOSTGRES_USER=chronos\n" % PLACEHOLDER, encoding="utf-8")
    write_yaml(root / "gitops" / "envs" / "local" / "values-app.yaml", {"envFromSecrets": list(secret_refs)})
    write_yaml(root / "infrastructure" / "helm" / "c" / "values.yaml", {"postgres": {"existingSecret": "chronosml-postgres"}})
    if with_sealed:
        for ns, name in PAIRS:
            write_yaml(root / "gitops" / "secrets" / ns / (name + ".sealed.yaml"), sealed(name, ns))
    return root


def check(root):
    p = subprocess.run([sys.executable, str(CHECK), "--root", str(root)], capture_output=True, text=True, timeout=60)
    return p.returncode, p.stdout, p.stderr


def test_repository_passes_with_explicit_pending_items():
    p = subprocess.run([sys.executable, str(CHECK)], capture_output=True, text=True, timeout=60, cwd=str(REPO_ROOT))
    assert p.returncode == 0, p.stdout + p.stderr
    sealed_files = list((REPO_ROOT / "gitops" / "secrets").rglob("*.sealed.yaml"))
    if not sealed_files:
        pending = [l for l in p.stdout.splitlines() if l.startswith("PENDING: seal with the cluster key")]
        assert len(pending) == 7, p.stdout
        for ns, name in PAIRS:
            assert "gitops/secrets/%s/%s.sealed.yaml" % (ns, name) in p.stdout


def test_inventory_matches_documents():
    secrets_md = (REPO_ROOT / "security" / "SECRETS.md").read_text(encoding="utf-8")
    policy = POLICY.read_text(encoding="utf-8")
    for name, keys in KEYS.items():
        assert "`%s`" % name in secrets_md, name
        assert name in policy, name
        for k in keys:
            assert k in policy, k
    for ns in NAMESPACES:
        assert ns in policy, ns
    for word in ("never committed", "backup", "rotation", "Residual risk", "Who may seal"):
        assert word.lower() in policy.lower(), word


def test_complete_valid_tree_passes(tmp_path):
    code, out, err = check(make_tree(tmp_path, with_sealed=True))
    assert code == 0, out + err
    assert "PENDING" not in out


def test_tree_with_only_instructions_is_pending_not_failing(tmp_path):
    code, out, err = check(make_tree(tmp_path))
    assert code == 0, out + err
    assert out.count("PENDING: seal with the cluster key") == 7


def test_partial_sealed_set_fails(tmp_path):
    root = make_tree(tmp_path)
    write_yaml(root / "gitops" / "secrets" / "chronosml-obs" / "chronosml-grafana.sealed.yaml",
               sealed("chronosml-grafana", "chronosml-obs"))
    code, out, err = check(root)
    assert code == 1
    assert "is missing while other sealed manifests exist" in err


def test_plain_secret_with_stringdata_fails(tmp_path):
    root = make_tree(tmp_path)
    value = secrets.token_urlsafe(12)
    write_yaml(root / "gitops" / "secrets" / "chronosml-data" / "bad.yaml",
               {"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "chronosml-postgres", "namespace": "chronosml-data"},
                "stringData": {"POSTGRES_PASSWORD": value}})
    code, out, err = check(root)
    assert code == 1
    assert "plaintext Kubernetes Secret" in err and "data/stringData" in err
    assert value not in out + err


def test_sealed_value_that_is_base64_of_placeholder_fails(tmp_path):
    root = make_tree(tmp_path)
    fake = base64.b64encode(PLACEHOLDER.encode()).decode()
    enc = {"POSTGRES_USER": cipher(), "POSTGRES_PASSWORD": fake}
    write_yaml(root / "gitops" / "secrets" / "chronosml-data" / "chronosml-postgres.sealed.yaml",
               sealed("chronosml-postgres", "chronosml-data", enc))
    code, out, err = check(root)
    assert code == 1
    assert "is the base64 of a .env.example value" in err
    assert "too short for ciphertext" in err


def test_short_or_non_base64_or_empty_ciphertext_fails(tmp_path):
    root = make_tree(tmp_path)
    enc = {"POSTGRES_USER": "abc", "POSTGRES_PASSWORD": "not base64 !" + "x" * 80}
    write_yaml(root / "gitops" / "secrets" / "chronosml-data" / "chronosml-postgres.sealed.yaml",
               sealed("chronosml-postgres", "chronosml-data", enc))
    write_yaml(root / "gitops" / "secrets" / "chronosml-obs" / "chronosml-grafana.sealed.yaml",
               sealed("chronosml-grafana", "chronosml-obs", {}))
    code, out, err = check(root)
    assert code == 1
    assert "too short for ciphertext" in err
    assert "is not base64" in err
    assert "spec.encryptedData is missing or empty" in err


def test_wrong_namespace_fails(tmp_path):
    root = make_tree(tmp_path)
    write_yaml(root / "gitops" / "secrets" / "default" / "chronosml-postgres.sealed.yaml",
               sealed("chronosml-postgres", "default"))
    code, out, err = check(root)
    assert code == 1
    assert "wrong namespace 'default'" in err


def test_namespace_must_match_folder(tmp_path):
    root = make_tree(tmp_path)
    write_yaml(root / "gitops" / "secrets" / "chronosml-app" / "chronosml-postgres.sealed.yaml",
               sealed("chronosml-postgres", "chronosml-data"))
    code, out, err = check(root)
    assert code == 1
    assert "does not match its folder" in err


def test_plaintext_in_spec_template_fails(tmp_path):
    root = make_tree(tmp_path)
    write_yaml(root / "gitops" / "secrets" / "chronosml-data" / "chronosml-postgres.sealed.yaml",
               sealed("chronosml-postgres", "chronosml-data", template={"stringData": {"x": "y"}}))
    code, out, err = check(root)
    assert code == 1
    assert "plaintext in spec.template" in err


def test_chart_reference_missing_from_inventory_fails(tmp_path):
    root = make_tree(tmp_path, secret_refs=("chronosml-postgres", "chronosml-unknown"))
    code, out, err = check(root)
    assert code == 1
    assert "chart reference to Secret 'chronosml-unknown'" in err and "missing from the inventory" in err


def test_secret_key_ref_in_template_is_checked(tmp_path):
    root = make_tree(tmp_path)
    tpl = root / "infrastructure" / "helm" / "c" / "templates" / "d.yaml"
    tpl.parent.mkdir(parents=True)
    tpl.write_text("env:\n  - valueFrom:\n      secretKeyRef:\n        name: chronosml-rogue\n        key: k\n", encoding="utf-8")
    code, out, err = check(root)
    assert code == 1
    assert "chronosml-rogue" in err


def test_missing_input_fails_closed(tmp_path):
    root = make_tree(tmp_path)
    (root / ".env.example").unlink()
    code, out, err = check(root)
    assert code == 2 and ".env.example" in err
    code, out, err = check(tmp_path / "nowhere")
    assert code == 2
