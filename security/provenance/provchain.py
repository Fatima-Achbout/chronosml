"""Shared helpers of the provenance collector and verifier (T-092, NF-04, NF-05). SYNTHETIC data only.

Standard library only. Signing and signature verification go through the existing gates
security/ci/cosign-sign.sh and security/ci/verify.sh (they sign and verify '<dir>/model.json'), so a
provenance.json is signed as a blob: it is copied to a temporary directory as model.json, the gate runs
there, and the resulting signature files are copied back next to provenance.json as provenance.json.sig
(plus .pem and .bundle in keyless mode). The cosign mode and keys come from the environment of the gates
(COSIGN_MODE, COSIGN_KEY, COSIGN_PASSWORD, COSIGN_PUBLIC_KEY; see security/cosign/SIGNING.md).
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

SCHEMA_VERSION = 1
EXIT_OK = 0
EXIT_BROKEN = 1
EXIT_INPUT = 2

REPO_ROOT = Path(__file__).resolve().parents[2]
SIGN_SH = REPO_ROOT / "security" / "ci" / "cosign-sign.sh"
VERIFY_SH = REPO_ROOT / "security" / "ci" / "verify.sh"

GATES = ("cleanlab", "modelscan", "cosign-sign", "verify")
SHA256 = re.compile(r"^[0-9a-f]{64}$")
IMAGE_REF = re.compile(r"^[^@\s]+@sha256:[0-9a-f]{64}$")
SYNTHETIC_NOTE = "SYNTHETIC data only: no real-world performance or security claim."


class InputError(Exception):
    """Missing or invalid input, or a tool that cannot run: readable reason, exit code 2."""


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError as exc:
        raise InputError("cannot read %s: %s" % (path, exc)) from exc
    return digest.hexdigest()


def read_text(path, label):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise InputError("cannot read %s %s: %s" % (label, path, exc)) from exc


def read_json(path, label):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except OSError as exc:
        raise InputError("cannot read %s %s: %s" % (label, path, exc)) from exc
    except ValueError as exc:
        raise InputError("%s %s is not valid JSON: %s" % (label, path, exc)) from exc


def read_json_object(path, label):
    data = read_json(path, label)
    if not isinstance(data, dict):
        raise InputError("%s %s must hold a JSON object" % (label, path))
    return data


def rel_path(root, path):
    """Path of `path` relative to `root`, with '/' separators. InputError when it is outside root."""
    try:
        return Path(path).resolve().relative_to(Path(root).resolve()).as_posix()
    except ValueError as exc:
        raise InputError("%s is not inside the root directory %s" % (path, root)) from exc


def resolve_rel(root, rel):
    """Absolute path of a recorded relative path, or None when it is unsafe (absolute or with '..')."""
    if not isinstance(rel, str) or not rel or os.path.isabs(rel) or "\\" in rel or ".." in Path(rel).parts:
        return None
    return Path(root) / rel


def evaluate_gate(gate, text, summary):
    """Return 'passed' or 'failed' from the gate report text and, for cleanlab and modelscan, summary.json."""
    if gate == "cleanlab":
        ok = isinstance(summary, dict) and summary.get("decision") == "pass" and summary.get("exit_code") == 0
    elif gate == "modelscan":
        ok = isinstance(summary, dict) and summary.get("result") == "PASSED" and summary.get("exit_code") == 0
    elif gate == "cosign-sign":
        ok = ("cosign-sign: all inputs signed" in text and "BLOCKED" not in text
              and re.search(r"^SIGNED model .*model\.json\b", text, re.MULTILINE) is not None)
    elif gate == "verify":
        ok = ("verify: all inputs verified" in text and "BLOCKED" not in text
              and re.search(r"^VERIFIED model .*model\.json\b", text, re.MULTILINE) is not None)
    else:
        raise InputError("unknown gate %s" % gate)
    return "passed" if ok else "failed"


def image_status(verify_text, ref):
    """Verification result of an image reference in the text of the verify gate report."""
    lines = verify_text.splitlines()
    if "VERIFIED image %s" % ref in lines:
        return "verified"
    if "BLOCKED: no valid signature for image %s" % ref in lines:
        return "failed"
    return "not_reported"


def _run_gate(script, tmp):
    try:
        done = subprocess.run(["bash", str(script), "--model", str(tmp)], capture_output=True, text=True,
                              env=os.environ.copy(), timeout=600)
    except (OSError, subprocess.TimeoutExpired) as exc:
        return 2, "cannot run %s: %s" % (script, exc)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


def sign_blob(path):
    """Sign `path` with security/ci/cosign-sign.sh. Writes <path>.sig (and .pem, .bundle in keyless mode).

    Returns (exit code of the gate, its output).
    """
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="chronosml-prov-") as tmp:
        shutil.copyfile(path, Path(tmp) / "model.json")
        code, output = _run_gate(SIGN_SH, tmp)
        if code != 0:
            return code, output
        for suffix in (".sig", ".pem", ".bundle"):
            source = Path(tmp) / ("model.json" + suffix)
            if source.is_file():
                shutil.copyfile(source, path.with_name(path.name + suffix))
    return 0, output


def verify_blob(path):
    """Verify `path` against <path>.sig (and <path>.bundle in keyless mode) with security/ci/verify.sh.

    Returns (exit code of the gate, its output): 0 verified, 1 signature missing or invalid, 2 cannot run.
    """
    path = Path(path)
    with tempfile.TemporaryDirectory(prefix="chronosml-prov-") as tmp:
        shutil.copyfile(path, Path(tmp) / "model.json")
        for suffix in (".sig", ".bundle"):
            source = path.with_name(path.name + suffix)
            if source.is_file():
                shutil.copyfile(source, Path(tmp) / ("model.json" + suffix))
        return _run_gate(VERIFY_SH, tmp)


def signature_files(path, mode=None):
    """Signature files that must exist next to a signed blob: the .sig, and the .bundle in keyless mode."""
    mode = mode or os.environ.get("COSIGN_MODE", "keyless")
    suffixes = [".sig"] if mode == "key" else [".sig", ".bundle"]
    return [Path(path).with_name(Path(path).name + s) for s in suffixes]
