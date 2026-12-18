"""T-067: Cosign sign and verify gates (CONTRACT section 9 jobs 7 and 8, ADR-0010).

Host tests check the entrypoints, the Dockerfile and the documentation. Live tests run
'bash infrastructure/ci/run-gate.sh cosign-sign|verify ...' in a Docker image built from
security/ci/images/cosign (the pinned bash image plus the pinned cosign binary), on a writable
temporary copy of the gate files. Images are pushed to a throw-away PINNED_IMAGES['registry']
container on a unique network. Only key mode is tested (keyless needs GitHub OIDC); the key pairs
and their password are generated at test time in tmp_path and never committed.
"""
import os
import re
import secrets
import shutil
import uuid

import pytest

from tests._lib import images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, docker_run, require_docker, run

CI_DIR = REPO_ROOT / "security" / "ci"
SIGN_SH = CI_DIR / "cosign-sign.sh"
VERIFY_SH = CI_DIR / "verify.sh"
DOCKERFILE = CI_DIR / "images" / "cosign" / "Dockerfile"
SIGNING_MD = REPO_ROOT / "security" / "cosign" / "SIGNING.md"
ADR = REPO_ROOT / "docs" / "decisions" / "0010-cosign-mode.md"
MODEL_FIXTURE = REPO_ROOT / "tests" / "fixtures" / "model"
EXTRA = "--allow-insecure-registry --allow-http-registry"  # test only: the local registry speaks plain http
REPO_NAME = "chronosml-t067"


# ------------------------------------------------------------------ host tests
def test_entrypoints_use_lf_and_fail_closed():
    for path in (SIGN_SH, VERIFY_SH, DOCKERFILE):
        assert b"\r" not in path.read_bytes(), path
    for path in (SIGN_SH, VERIFY_SH):
        text = path.read_text(encoding="utf-8")
        assert text.startswith("#!/usr/bin/env bash\n")
        assert "set -euo pipefail" in text
        for needle in ("BLOCKED: cosign not installed", "COSIGN_MODE", "PUSH_IMAGE", "CHRONOSML_COSIGN_EXTRA_ARGS",
                       "@sha256:", "--model", "exit 2"):
            assert needle in text, (path.name, needle)
    sign = SIGN_SH.read_text(encoding="utf-8")
    assert "NOTHING TO SIGN: no pushed image digests" in sign
    assert "--tlog-upload=false" in sign and "COSIGN_PASSWORD" in sign
    verify = VERIFY_SH.read_text(encoding="utf-8")
    assert "https://token.actions.githubusercontent.com" in verify
    assert "--certificate-identity-regexp" in verify and "--certificate-oidc-issuer" in verify
    assert "CHRONOSML_SIGNER_IDENTITY_REGEXP" in verify and "COSIGN_PUBLIC_KEY" in verify
    assert r"\.github/workflows/ci\.yml@refs/heads/main" in verify
    assert "*.sh text eol=lf" in (REPO_ROOT / "security" / ".gitattributes").read_text(encoding="utf-8")


def test_dockerfile_uses_pinned_bash_and_cosign():
    text = DOCKERFILE.read_text(encoding="utf-8")
    first = next(l for l in text.splitlines() if l.startswith("FROM "))
    assert first == "FROM " + PINNED_IMAGES["bash"]
    assert f"COPY --from={PINNED_IMAGES['cosign']} " in text
    assert "USER 10001" in text
    assert (DOCKERFILE.parent / ".dockerignore").is_file()


def test_signing_doc_states_what_is_signed():
    text = SIGNING_MD.read_text(encoding="utf-8")
    for needle in ("producer", "inference-api", "forecaster", "ghcr.io", "digest", "model.json", "model.json.sig",
                   "provenance.json", "T-092", "datasets", "md5", "DVC", "MLflow", "T-085", "T-077",
                   "keyless", "COSIGN_MODE", "COSIGN_KEY", "COSIGN_PASSWORD", "never committed", "verify",
                   "not signed", "token.actions.githubusercontent.com", "ADR-0010"):
        assert needle.lower() in text.lower(), needle


def test_adr_0010_records_the_decision_consistently():
    text = ADR.read_text(encoding="utf-8")
    status = re.search(r"^## Status\s*\n+\s*(\w+)", text, re.M).group(1)
    index = (REPO_ROOT / "docs" / "decisions" / "README.md").read_text(encoding="utf-8")
    row = next(l for l in index.splitlines() if "0010-cosign-mode.md" in l)
    assert f"| {status} |" in row
    handover = (REPO_ROOT / "docs" / "handover.md").read_text(encoding="utf-8")
    open_items = handover.split("## Open items", 1)[1]
    has_row = re.search(r"^\| ADR-0010 \|", open_items, re.M) is not None
    assert has_row == (status == "Proposed")
    for needle in ("keyless", "key mode", "COSIGN_MODE", "SIGNING.md"):
        assert needle in text, needle


def test_ci_readme_documents_the_gates():
    text = (CI_DIR / "README.md").read_text(encoding="utf-8")
    for needle in ("cosign-sign.sh", "verify.sh", "images/cosign/Dockerfile", "PUSH_IMAGE", "COSIGN_MODE",
                   "CHRONOSML_COSIGN_EXTRA_ARGS", "SIGNING.md"):
        assert needle in text, needle


# ------------------------------------------------------------------ live helpers
def _open_dir(path):
    """Make a directory writable by the container user 10001 (no-op where chmod is not meaningful)."""
    os.chmod(path, 0o777)
    return path


def _workdir(tmp_path):
    """Writable copy of the gate files plus a copy of the model fixture at work/model."""
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    _open_dir(work)
    for rel in ("security/ci/cosign-sign.sh", "security/ci/verify.sh", "infrastructure/ci/run-gate.sh"):
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)
    model = work / "model"
    shutil.copytree(MODEL_FIXTURE, model)
    for path in [work, *work.rglob("*")]:
        os.chmod(path, 0o777 if path.is_dir() else 0o666)
    return work


def _gate(image, work, gate, args, env=None, network=None, keys=()):
    """Run the gate through run-gate.sh in `image`; return (exit_code, output).

    keys: list of (host_dir, container_dir) mounted read-only.
    """
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "--rm", "--name", name, "--label", images.TEST_LABEL,
           "-v", f"{work.as_posix()}:/work:rw", "-w", "/work"]
    for host, target in keys:
        cmd += ["-v", f"{host.as_posix()}:{target}:ro"]
    cmd += ["--network", network or "none"]
    for key, value in (env or {}).items():
        cmd += ["-e", f"{key}={value}"]
    cmd += ["--entrypoint", "bash", image, "infrastructure/ci/run-gate.sh", gate, *[str(a) for a in args]]
    try:
        res = run(cmd, timeout=600)
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def _generate_keys(image, directory, password):
    """cosign generate-key-pair in `directory` (cosign.key, cosign.pub)."""
    directory.mkdir(parents=True)
    _open_dir(directory)
    res = run(["docker", "run", "--rm", "--label", images.TEST_LABEL, "-e", f"COSIGN_PASSWORD={password}",
               "-v", f"{directory.as_posix()}:/keys:rw", "-w", "/keys", "--entrypoint", "cosign", image,
               "generate-key-pair"], timeout=300)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    assert (directory / "cosign.key").is_file() and (directory / "cosign.pub").is_file()
    return directory


def _push_image(registry_port, context, marker):
    """Build a tiny image FROM the pinned bash image, push it as <repo>:ci; return its digest."""
    context.mkdir(parents=True, exist_ok=True)
    (context / "Dockerfile").write_text(
        f"FROM {PINNED_IMAGES['bash']}\nRUN echo {marker} > /marker\nUSER 10001\n", encoding="utf-8")
    (context / ".dockerignore").write_text(".git\n", encoding="utf-8")
    local = images.build_image(context, f"t067-{marker}")
    remote = f"localhost:{registry_port}/{REPO_NAME}:ci"
    try:
        res = run(["docker", "tag", local, remote], timeout=120)
        assert res.returncode == 0, res.stderr
        res = run(["docker", "push", remote], timeout=600)
        out = (res.stdout or "") + (res.stderr or "")
        assert res.returncode == 0, out
        match = re.search(r"digest: (sha256:[0-9a-f]{64})", out)
        assert match, out
        return match.group(1)
    finally:
        run(["docker", "rmi", remote, local], timeout=120)


@pytest.fixture(scope="module")
def cosign_image():
    require_docker()
    return images.build_image(DOCKERFILE.parent, "cosign-gate")


@pytest.fixture(scope="module")
def registry():
    """Throw-away registry on a unique network; yields (network, container name, host port)."""
    require_docker()
    port = images.free_port()
    cname = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    with images.network() as net:
        with images.container(PINNED_IMAGES["registry"], network=net, ports={5000: port}, name=cname):
            images.wait_http(f"http://127.0.0.1:{port}/v2/", timeout=60)
            yield net, cname, port


@pytest.fixture(scope="module")
def keys(cosign_image, tmp_path_factory):
    base = tmp_path_factory.mktemp("keys")
    password = secrets.token_hex(16)  # generated now, never committed
    main = _generate_keys(cosign_image, base / "main", password)
    other = _generate_keys(cosign_image, base / "other", password)
    return {"password": password, "main": main, "other": other}


def _key_env(keys, which="main"):
    return {"COSIGN_MODE": "key", "COSIGN_KEY": "/keys/cosign.key", "COSIGN_PUBLIC_KEY": "/keys/cosign.pub",
            "COSIGN_PASSWORD": keys["password"], "CHRONOSML_COSIGN_EXTRA_ARGS": EXTRA}


# ------------------------------------------------------------------ live tests
@pytest.mark.live
def test_sign_by_digest_then_verify_and_moved_tag_fails(tmp_path, cosign_image, registry, keys):
    net, cname, port = registry
    work = _workdir(tmp_path)
    env = _key_env(keys)
    mounts = [(keys["main"], "/keys")]

    digest = _push_image(port, tmp_path / "ctx1", "one")
    ref = f"{cname}:5000/{REPO_NAME}@{digest}"

    code, out = _gate(cosign_image, work, "cosign-sign", [ref], env, net, mounts)
    assert code == 0, out
    assert f"SIGNED image {ref}" in out
    code, out = _gate(cosign_image, work, "verify", [ref], env, net, mounts)
    assert code == 0, out
    assert f"VERIFIED image {ref}" in out
    assert (work / "reports" / "verify" / "report.txt").is_file()

    # a different image pushed to the same tag has a new digest and no signature
    new_digest = _push_image(port, tmp_path / "ctx2", "two")
    assert new_digest != digest
    new_ref = f"{cname}:5000/{REPO_NAME}@{new_digest}"
    code, out = _gate(cosign_image, work, "verify", [new_ref], env, net, mounts)
    assert code != 0, out
    assert "BLOCKED" in out
    # one unsigned input among signed ones still blocks
    code, out = _gate(cosign_image, work, "verify", [ref, new_ref], env, net, mounts)
    assert code == 1, out

    # wrong public key
    wrong = dict(env, COSIGN_PUBLIC_KEY="/keys/cosign.pub")
    code, out = _gate(cosign_image, work, "verify", [ref], wrong, net, [(keys["other"], "/keys")])
    assert code != 0, out


@pytest.mark.live
def test_tag_only_references_are_rejected(tmp_path, cosign_image, keys):
    work = _workdir(tmp_path)
    env = _key_env(keys)
    for gate in ("cosign-sign", "verify"):
        for ref in ("registry:5000/chronosml-t067:ci", "ghcr.io/o/chronosml-producer", "x@sha256:abc"):
            code, out = _gate(cosign_image, work, gate, [ref], env, None, [(keys["main"], "/keys")])
            assert code == 2, (gate, ref, out)
            assert "BLOCKED" in out


@pytest.mark.live
def test_model_sign_verify_tamper_and_wrong_key(tmp_path, cosign_image, keys):
    work = _workdir(tmp_path)
    env = _key_env(keys)
    mounts = [(keys["main"], "/keys")]
    model = work / "model"
    assert not (model / "model.json.sig").exists()

    code, out = _gate(cosign_image, work, "verify", ["--model", "/work/model"], env, None, mounts)
    assert code == 1, out  # unsigned model blocks
    assert "not signed" in out

    code, out = _gate(cosign_image, work, "cosign-sign", ["--model", "/work/model"], env, None, mounts)
    assert code == 0, out
    assert (model / "model.json.sig").stat().st_size > 0
    assert not (model / "model.json.bundle").exists()  # key mode writes the signature only

    code, out = _gate(cosign_image, work, "verify", ["--model", "/work/model"], env, None, mounts)
    assert code == 0, out
    assert "VERIFIED model" in out

    code, out = _gate(cosign_image, work, "verify", ["--model", "/work/model"], env, None, [(keys["other"], "/keys")])
    assert code != 0, out

    blob = model / "model.json"
    data = bytearray(blob.read_bytes())
    data[len(data) // 2] ^= 0x01  # one flipped byte
    blob.write_bytes(bytes(data))
    code, out = _gate(cosign_image, work, "verify", ["--model", "/work/model"], env, None, mounts)
    assert code != 0, out
    assert "BLOCKED" in out


@pytest.mark.live
def test_empty_input_depends_on_push_image(tmp_path, cosign_image, keys):
    work = _workdir(tmp_path)
    mounts = [(keys["main"], "/keys")]
    for gate, message in (("cosign-sign", "NOTHING TO SIGN: no pushed image digests"),
                          ("verify", "NOTHING TO VERIFY")):
        env = _key_env(keys)
        code, out = _gate(cosign_image, work, gate, [], dict(env, PUSH_IMAGE="true"), None, mounts)
        assert code == 1, (gate, out)
        code, out = _gate(cosign_image, work, gate, [], dict(env, PUSH_IMAGE="false"), None, mounts)
        assert code == 0, (gate, out)
        assert message in out
        code, out = _gate(cosign_image, work, gate, [], env, None, mounts)
        assert code == 2, (gate, out)
        code, out = _gate(cosign_image, work, gate, [], dict(env, PUSH_IMAGE="maybe"), None, mounts)
        assert code == 2, (gate, out)


@pytest.mark.live
def test_missing_cosign_binary_exits_2(tmp_path):
    require_docker()
    work = _workdir(tmp_path)
    ref = "ghcr.io/o/chronosml-producer@sha256:" + "a" * 64
    for gate in ("cosign-sign", "verify"):
        for args in ([ref], []):
            res = docker_run("bash", ["bash", "infrastructure/ci/run-gate.sh", gate, *args],
                             mounts=[(work, "/work", "rw")], workdir="/work", entrypoint="", network="none")
            assert res.returncode == 2, (gate, args, res.stdout + res.stderr)
            assert "BLOCKED: cosign not installed" in res.stdout


@pytest.mark.live
def test_key_mode_without_key_or_password_exits_2(tmp_path, cosign_image, keys):
    work = _workdir(tmp_path)
    ref = "ghcr.io/o/chronosml-producer@sha256:" + "b" * 64
    mounts = [(keys["main"], "/keys")]
    code, out = _gate(cosign_image, work, "cosign-sign", [ref], {"COSIGN_MODE": "key"}, None, mounts)
    assert code == 2, out
    code, out = _gate(cosign_image, work, "cosign-sign", [ref],
                      {"COSIGN_MODE": "key", "COSIGN_KEY": "/keys/cosign.key"}, None, mounts)
    assert code == 2, out
    code, out = _gate(cosign_image, work, "verify", [ref], {"COSIGN_MODE": "key"}, None, mounts)
    assert code == 2, out
    code, out = _gate(cosign_image, work, "verify", [ref], {"COSIGN_MODE": "bogus"}, None, mounts)
    assert code == 2, out
