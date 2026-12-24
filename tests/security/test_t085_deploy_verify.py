"""T-085: signatures and secret references are verified before deploy, rollback and scale-out.

security/deploy/verify_release.py resolves every image repository:tag of gitops/envs/<env>/values-*.yaml
to a digest through the registry API and verifies the signature with security/ci/verify.sh.

Host tests use fake resolvers and verifiers. Static tests render the inference-api chart with helm in the
pinned Docker image. Live tests (marked) push images to a throw-away PINNED_IMAGES['registry'], sign some of
them in cosign key mode with keys generated in tmp_path, and run the verification with the real registry
resolver and the real verify.sh inside the pinned cosign image. No key or password is committed.
"""
import copy
import importlib.util
import os
import re
import secrets
import shutil
import uuid

import pytest
import yaml

from tests._lib import helm, images
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run
from tests._lib.yamlutil import load_all

SCRIPT = REPO_ROOT / "security" / "deploy" / "verify_release.py"
COSIGN_DOCKERFILE = REPO_ROOT / "security" / "ci" / "images" / "cosign" / "Dockerfile"
CHART = "infrastructure/helm/chronosml-service"
VALUES = "gitops/envs/local/values-inference-api.yaml"
EXTRA = "--allow-insecure-registry --allow-http-registry"  # test only: the local registry speaks plain http
REPO_NAME = "chronosml-t085"
TAG_NEW, TAG_OLD, TAG_UNSIGNED = "a1b2c3d", "c0ffee1", "badc0de"
DIGEST = "sha256:" + "a" * 64


def _load_module():
    spec = importlib.util.spec_from_file_location("verify_release_t085", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


vr = _load_module()


def _run_main(argv, resolver=None, verifier=None):
    lines = []
    code = vr.main(argv, resolver=resolver, verifier=verifier, out=lines.append)
    return code, "\n".join(lines)


def _write_values(directory, repository, tag, extra=None, name="inference-api"):
    directory.mkdir(parents=True, exist_ok=True)
    doc = {"name": name, "port": 8000, "image": {"repository": repository, "tag": tag},
           "envFromSecrets": ["chronosml-postgres", "chronosml-minio"],
           "env": {"LOG_LEVEL": "INFO"}}
    doc.update(extra or {})
    path = directory / f"values-{name}.yaml"
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return directory


def _fake_resolver(repo, tag):
    return DIGEST


def _fake_verifier_ok(ref):
    return 0, "VERIFIED"


# ------------------------------------------------------------------ host tests
def test_script_is_documented_and_fails_closed_on_missing_input(tmp_path):
    text = SCRIPT.read_text(encoding="utf-8")
    assert b"\r" not in SCRIPT.read_bytes()
    for needle in ("security/ci/verify.sh", "--rollback-to", "Exit codes: 0", "KEDA", "min 1 / max 4"):
        assert needle in text, needle
    code, out = _run_main(["--values-dir", str(tmp_path / "missing")])
    assert code == 2 and "ERROR" in out
    empty = tmp_path / "empty"
    empty.mkdir()
    code, _ = _run_main(["--values-dir", str(empty)])
    assert code == 2
    code, _ = _run_main(["--bogus-option"])
    assert code == 2
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW)
    code, _ = _run_main(["--values-dir", str(values), "--rollback-to", "nosuch=" + TAG_OLD],
                        _fake_resolver, _fake_verifier_ok)
    assert code == 2
    code, _ = _run_main(["--values-dir", str(values), "--rollback-to", "malformed"], _fake_resolver, _fake_verifier_ok)
    assert code == 2


def test_verified_when_every_image_verifies(tmp_path):
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW)
    seen = []

    def verifier(ref):
        seen.append(ref)
        return 0, ""

    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, verifier)
    assert code == 0, out
    assert seen == [f"localhost:5000/x@{DIGEST}"]
    assert "verify_release: VERIFIED" in out


@pytest.mark.parametrize("tag, word", [("latest", "latest"), ("", "empty"), ("main", "immutable"),
                                       ("0000000", "placeholder")])
def test_mutable_invalid_or_placeholder_tags_block_without_lookup(tmp_path, tag, word):
    values = _write_values(tmp_path / "v", "localhost:5000/x", tag)

    def no_lookup(repo, tag):
        raise AssertionError("a blocked tag must not be looked up")

    code, out = _run_main(["--values-dir", str(values)], no_lookup, _fake_verifier_ok)
    assert code == 1, out
    assert "BLOCKED" in out and word in out


def test_owner_placeholder_blocks(tmp_path):
    values = _write_values(tmp_path / "v", "ghcr.io/CHANGE_ME_OWNER/chronosml-producer", TAG_NEW)
    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, _fake_verifier_ok)
    assert code == 1 and "CHANGE_ME_OWNER" in out


def test_verifier_exit_codes_map_to_blocked_and_error(tmp_path):
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW)
    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, lambda ref: (1, "BLOCKED"))
    assert code == 1 and "no valid signature" in out
    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, lambda ref: (2, "BLOCKED: cosign not installed"))
    assert code == 2 and "could not run" in out


def test_missing_tag_blocks_and_unreachable_registry_is_an_error(tmp_path):
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW)

    def not_found(repo, tag):
        raise vr.NotFound("gone")

    def unreachable(repo, tag):
        raise vr.ToolError("registry down")

    assert _run_main(["--values-dir", str(values)], not_found, _fake_verifier_ok)[0] == 1
    assert _run_main(["--values-dir", str(values)], unreachable, _fake_verifier_ok)[0] == 2


def test_literal_secret_values_block(tmp_path):
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW,
                           extra={"env": {"LOG_LEVEL": "INFO", "POSTGRES_PASSWORD": "hunter2"}})
    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, _fake_verifier_ok)
    assert code == 1 and "literal secret value at env.POSTGRES_PASSWORD" in out
    assert "hunter2" not in out
    ok = _write_values(tmp_path / "ok", "localhost:5000/x", TAG_NEW,
                       extra={"env": {"POSTGRES_PASSWORD_FILE": "/run/secrets/pg"}, "existingSecret": "chronosml-pg"})
    assert _run_main(["--values-dir", str(ok)], _fake_resolver, _fake_verifier_ok)[0] == 0


def test_keda_bounds_in_values_are_enforced(tmp_path):
    for key, bad in (("minReplicas", 2), ("maxReplicas", 8)):
        values = _write_values(tmp_path / key, "localhost:5000/x", TAG_NEW, extra={"keda": {"enabled": True, key: bad}})
        code, out = _run_main(["--values-dir", str(values)], _fake_resolver, _fake_verifier_ok)
        assert code == 1 and f"keda.{key}" in out, out
    good = _write_values(tmp_path / "good", "localhost:5000/x", TAG_NEW,
                         extra={"keda": {"enabled": True, "minReplicas": 1, "maxReplicas": 4}})
    assert _run_main(["--values-dir", str(good)], _fake_resolver, _fake_verifier_ok)[0] == 0


def test_committed_values_pass_and_a_placeholder_tag_is_blocked(tmp_path):
    """The CI wrote a real tag in every values file; one image back on the placeholder 0000000 blocks the release."""
    code, out = _run_main(["--env", "local"], _fake_resolver, _fake_verifier_ok)
    assert code == 0, out
    values = tmp_path / "values"
    shutil.copytree(REPO_ROOT / "gitops" / "envs" / "local", values)
    mlops = values / "values-mlops.yaml"
    text, count = re.subn(r"tag: '[0-9a-f]{7}'", "tag: '0000000'", mlops.read_text(encoding="utf-8"))
    assert count == 1
    mlops.write_text(text, encoding="utf-8")
    code, out = _run_main(["--values-dir", str(values)], _fake_resolver, _fake_verifier_ok)
    assert code == 1, out
    assert "placeholder" in out.lower()
    assert "literal secret" not in out and "keda." not in out


def _manifest_docs():
    return [
        {"apiVersion": "apps/v1", "kind": "Deployment", "metadata": {"name": "api"},
         "spec": {"template": {"spec": {"containers": [{
             "name": "api", "image": "localhost:5000/x:a1b2c3d",
             "envFrom": [{"configMapRef": {"name": "api"}}, {"secretRef": {"name": "chronosml-postgres"}}],
             "env": [{"name": "LOG_LEVEL", "value": "INFO"}]}]}}}},
        {"apiVersion": "keda.sh/v1alpha1", "kind": "ScaledObject", "metadata": {"name": "api"},
         "spec": {"minReplicaCount": 1, "maxReplicaCount": 4}},
    ]


def test_rendered_checks_catch_each_violation():
    findings, images_found, sigs = vr.check_rendered(_manifest_docs())
    assert findings == [] and images_found == {("localhost:5000/x", "a1b2c3d", None)} and len(sigs) == 1

    docs = _manifest_docs()
    docs[1]["spec"]["maxReplicaCount"] = 6
    assert any("maxReplicaCount" in f for f in vr.check_rendered(docs)[0])

    docs = _manifest_docs()
    docs.append(copy.deepcopy(docs[0]))
    docs[2]["metadata"]["name"] = "api-canary"
    docs[2]["spec"]["template"]["spec"]["containers"][0]["image"] = "localhost:5000/x:c0ffee1"
    assert any("uses 2 images" in f for f in vr.check_rendered(docs)[0])

    docs = _manifest_docs()
    docs.append(copy.deepcopy(docs[0]))
    docs[2]["metadata"]["name"] = "api-canary"
    docs[2]["spec"]["template"]["spec"]["containers"][0]["envFrom"][1]["secretRef"]["name"] = "other"
    assert any("secret references of" in f for f in vr.check_rendered(docs)[0])

    docs = _manifest_docs()
    docs[0]["spec"]["template"]["spec"]["containers"][0]["env"].append({"name": "DB_PASSWORD", "value": "x1"})
    assert any("literal value for DB_PASSWORD" in f for f in vr.check_rendered(docs)[0])

    docs = _manifest_docs()
    docs[0]["spec"]["template"]["spec"]["containers"][0]["env"].append(
        {"name": "DB_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "pg", "key": "password"}}})
    assert vr.check_rendered(docs)[0] == []

    docs = _manifest_docs()
    docs.append({"apiVersion": "v1", "kind": "Secret", "metadata": {"name": "s"}, "data": {"a": "Yg=="}})
    assert any("Secret/s" in f for f in vr.check_rendered(docs)[0])

    docs = _manifest_docs()
    docs[0]["spec"]["template"]["spec"]["containers"].append({"name": "api", "image": "localhost:5000/x:a1b2c3d"})
    assert any("more than once" in f for f in vr.check_rendered(docs)[0])


def test_stable_and_canary_secret_references_must_match():
    _, _, stable = vr.check_rendered(_manifest_docs())
    _, _, canary = vr.check_rendered(_manifest_docs())
    assert vr.compare_secret_refs(stable, canary, "x") == []
    changed = _manifest_docs()
    changed[0]["spec"]["template"]["spec"]["containers"][0]["envFrom"].pop()
    _, _, canary = vr.check_rendered(changed)
    out = vr.compare_secret_refs(stable, canary, "x")
    assert out and "chronosml-postgres" in out[0]


def test_baseline_rendered_flag_blocks_a_differing_canary(tmp_path):
    values = _write_values(tmp_path / "v", "localhost:5000/x", TAG_NEW)
    stable, canary = tmp_path / "stable.yaml", tmp_path / "canary.yaml"
    stable.write_text(yaml.safe_dump_all(_manifest_docs()), encoding="utf-8")
    docs = _manifest_docs()
    docs[0]["spec"]["template"]["spec"]["containers"][0]["envFrom"][1]["secretRef"]["name"] = "chronosml-other"
    canary.write_text(yaml.safe_dump_all(docs), encoding="utf-8")
    args = ["--values-dir", str(values), "--baseline-rendered", str(stable)]
    assert _run_main(args + ["--rendered", str(stable)], _fake_resolver, _fake_verifier_ok)[0] == 0
    code, out = _run_main(args + ["--rendered", str(canary)], _fake_resolver, _fake_verifier_ok)
    assert code == 1 and "stable and the canary" in out


def test_registry_url_scheme_and_host_rules():
    url, _, path = vr.registry_url("localhost:5000/chronosml-x", "a1b2c3d", ())
    assert url == "http://localhost:5000/v2/chronosml-x/manifests/a1b2c3d" and path == "chronosml-x"
    assert vr.registry_url("ghcr.io/o/chronosml-x", "a1b2c3d", ())[0].startswith("https://ghcr.io/v2/o/chronosml-x/")
    assert vr.registry_url("reg.example:5000/x", "a1b2c3d", ("reg.example:5000",))[0].startswith("http://")
    with pytest.raises(vr.ToolError):
        vr.registry_url("chronosml-x", "a1b2c3d", ())


def test_documentation_names_the_command_and_residual_risk():
    signing = (REPO_ROOT / "security" / "cosign" / "SIGNING.md").read_text(encoding="utf-8")
    for needle in ("security/deploy/verify_release.py", "admission controller", "Kyverno", "policy-controller", "T-085"):
        assert needle in signing, needle
    for name in ("upgrade-rollback.md", "scale.md"):
        text = (REPO_ROOT / "docs" / "runbooks" / name).read_text(encoding="utf-8")
        assert "E3 verification" in text, name
        assert "verify_release.py" in text, name
    rollback = (REPO_ROOT / "docs" / "runbooks" / "upgrade-rollback.md").read_text(encoding="utf-8")
    assert "--rollback-to" in rollback


# ------------------------------------------------------------------ static tests (helm in Docker)
def _render(rollout, tag, extra=None):
    values = {"image.tag": tag, "rollout.enabled": str(rollout).lower(), "keda.enabled": "true"}
    values.update(extra or {})
    return load_all_text(helm.template(CHART, "inference-api", "chronosml-app", [VALUES], set_values=values))


def load_all_text(text):
    return [d for d in yaml.safe_load_all(text) if d]


def test_rendered_chart_with_keda_keeps_one_image_and_the_same_secret_references():
    require_docker()
    rollout = _render(True, TAG_NEW)
    deployment = _render(False, TAG_NEW)
    kinds = {d["kind"] for d in rollout} | {d["kind"] for d in deployment}
    assert {"Rollout", "Deployment", "ScaledObject"} <= kinds
    scaled = next(d for d in rollout if d["kind"] == "ScaledObject")
    assert (scaled["spec"]["minReplicaCount"], scaled["spec"]["maxReplicaCount"]) == (1, 4)

    # all pod templates of both renders together: one image per role, same secret references
    findings, found_images, sigs = vr.check_rendered(rollout + deployment, "inference-api")
    assert findings == [], findings
    assert len(sigs) == 2
    assert len({repr(refs) for _roles, refs in sigs.values()}) == 1
    (roles, refs), = [sigs[k] for k in sigs if k.startswith("Rollout/")]
    assert list(roles) == ["inference-api"]
    assert {r for r in refs if ":envFrom:" in r} == {
        "inference-api:envFrom:chronosml-postgres", "inference-api:envFrom:chronosml-minio"}
    assert len(found_images) == 1

    # stable (old tag) against canary (new tag): the secret references do not change
    _, _, stable = vr.check_rendered(_render(True, TAG_OLD))
    _, _, canary = vr.check_rendered(_render(True, TAG_NEW))
    assert vr.compare_secret_refs(stable, canary, "stable vs canary") == []
    assert all(len(roles) == 1 for roles, _ in canary.values())


def test_helm_render_has_no_literal_secrets_or_secret_objects():
    require_docker()
    docs = _render(True, TAG_NEW)
    assert not any(d["kind"] == "Secret" for d in docs)
    text = yaml.safe_dump_all(docs)
    assert not re.search(r"-----BEGIN|AKIA[0-9A-Z]{16}", text)
    assert [d for d in load_all(REPO_ROOT / VALUES)]  # the committed values are valid YAML


# ------------------------------------------------------------------ live helpers
def _open_dir(path):
    os.chmod(path, 0o777)
    return path


def _workdir(tmp_path):
    """Writable copy of the gate files for the cosign container."""
    work = tmp_path / "work"
    work.mkdir(parents=True, exist_ok=True)
    for rel in ("security/ci/cosign-sign.sh", "security/ci/verify.sh", "infrastructure/ci/run-gate.sh"):
        target = work / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(REPO_ROOT / rel, target)
    for path in [work, *work.rglob("*")]:
        os.chmod(path, 0o777 if path.is_dir() else 0o666)
    return work


def _docker_cosign(image, work, args, env, network, keys_dir):
    name = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    cmd = ["docker", "run", "--rm", "--name", name, "--label", images.TEST_LABEL,
           "-v", f"{work.as_posix()}:/work:rw", "-w", "/work",
           "-v", f"{keys_dir.as_posix()}:/keys:ro", "--network", network]
    for key, value in env.items():
        cmd += ["-e", f"{key}={value}"]
    cmd += ["--entrypoint", "bash", image, *args]
    try:
        res = run(cmd, timeout=600)
    finally:
        run(["docker", "rm", "-f", "-v", name], timeout=120)
    return res.returncode, (res.stdout or "") + (res.stderr or "")


def _push(registry_port, context, marker, tags):
    context.mkdir(parents=True, exist_ok=True)
    (context / "Dockerfile").write_text(
        f"FROM {PINNED_IMAGES['bash']}\nRUN echo {marker} > /marker\nUSER 10001\n", encoding="utf-8")
    (context / ".dockerignore").write_text(".git\n", encoding="utf-8")
    local = images.build_image(context, f"t085-{marker}")
    digest = None
    remotes = [f"localhost:{registry_port}/{REPO_NAME}:{tag}" for tag in tags]
    try:
        for remote in remotes:
            res = run(["docker", "tag", local, remote], timeout=120)
            assert res.returncode == 0, res.stderr
            res = run(["docker", "push", remote], timeout=600)
            out = (res.stdout or "") + (res.stderr or "")
            assert res.returncode == 0, out
            match = re.search(r"digest: (sha256:[0-9a-f]{64})", out)
            assert match, out
            digest = match.group(1)
        return digest
    finally:
        run(["docker", "rmi", *remotes, local], timeout=120)


@pytest.fixture(scope="module")
def cosign_image():
    require_docker()
    return images.build_image(COSIGN_DOCKERFILE.parent, "cosign-gate")


@pytest.fixture(scope="module")
def registry():
    require_docker()
    port = images.free_port()
    cname = f"chronosml-test-{uuid.uuid4().hex[:12]}"
    with images.network() as net:
        with images.container(PINNED_IMAGES["registry"], network=net, ports={5000: port}, name=cname):
            images.wait_http(f"http://127.0.0.1:{port}/v2/", timeout=60)
            yield net, cname, port


@pytest.fixture(scope="module")
def keys(cosign_image, tmp_path_factory):
    directory = tmp_path_factory.mktemp("keys") / "main"
    directory.mkdir(parents=True)
    _open_dir(directory)
    password = secrets.token_hex(16)  # generated now, never committed
    res = run(["docker", "run", "--rm", "--label", images.TEST_LABEL, "-e", f"COSIGN_PASSWORD={password}",
               "-v", f"{directory.as_posix()}:/keys:rw", "-w", "/keys", "--entrypoint", "cosign", cosign_image,
               "generate-key-pair"], timeout=300)
    assert res.returncode == 0, (res.stdout or "") + (res.stderr or "")
    return {"dir": directory, "password": password}


@pytest.fixture(scope="module")
def env(keys):
    return {"COSIGN_MODE": "key", "COSIGN_KEY": "/keys/cosign.key", "COSIGN_PUBLIC_KEY": "/keys/cosign.pub",
            "COSIGN_PASSWORD": keys["password"], "CHRONOSML_COSIGN_EXTRA_ARGS": EXTRA}


@pytest.fixture(scope="module")
def releases(tmp_path_factory, cosign_image, registry, keys, env):
    """Push three images: two signed (new tagged also 'latest', old) and one unsigned."""
    net, cname, port = registry
    base = tmp_path_factory.mktemp("t085")
    work = _workdir(base)
    digests = {
        TAG_NEW: _push(port, base / "ctx-new", "new", [TAG_NEW, "latest"]),
        TAG_OLD: _push(port, base / "ctx-old", "old", [TAG_OLD]),
        TAG_UNSIGNED: _push(port, base / "ctx-unsigned", "unsigned", [TAG_UNSIGNED]),
    }
    assert len(set(digests.values())) == 3
    for tag in (TAG_NEW, TAG_OLD):
        ref = f"{cname}:5000/{REPO_NAME}@{digests[tag]}"
        code, out = _docker_cosign(cosign_image, work, ["infrastructure/ci/run-gate.sh", "cosign-sign", ref],
                                   env, net, keys["dir"])
        assert code == 0, out
    return {"digests": digests, "work": work}


@pytest.fixture
def verifier(cosign_image, registry, keys, env, releases):
    """The real verify.sh in the cosign image; refs are rewritten to the registry's network name."""
    net, cname, port = registry

    def verify(ref):
        mapped = ref.replace(f"localhost:{port}/", f"{cname}:5000/")
        return _docker_cosign(cosign_image, releases["work"], ["security/ci/verify.sh", mapped], env, net, keys["dir"])

    return verify


def _live(tmp_path, registry, tag, verifier, extra_args=()):
    values = _write_values(tmp_path / "values", f"localhost:{registry[2]}/{REPO_NAME}", tag)
    return _run_main(["--values-dir", str(values), "--insecure-registry", f"localhost:{registry[2]}", *extra_args],
                     verifier=verifier)


# ------------------------------------------------------------------ live tests
@pytest.mark.live
def test_signed_image_passes(tmp_path, registry, releases, verifier):
    code, out = _live(tmp_path, registry, TAG_NEW, verifier)
    assert code == 0, out
    assert f"VERIFIED localhost:{registry[2]}/{REPO_NAME}:{TAG_NEW} -> localhost:{registry[2]}/{REPO_NAME}@{releases['digests'][TAG_NEW]}" in out


@pytest.mark.live
def test_unsigned_image_blocks(tmp_path, registry, releases, verifier):
    code, out = _live(tmp_path, registry, TAG_UNSIGNED, verifier)
    assert code == 1, out
    assert "no valid signature" in out and "verify_release: BLOCKED" in out


@pytest.mark.live
def test_latest_tag_blocks_even_when_the_image_behind_it_is_signed(tmp_path, registry, releases, verifier):
    code, out = _live(tmp_path, registry, "latest", verifier)
    assert code == 1, out
    assert "mutable tag 'latest'" in out
    assert "VERIFIED" not in out


@pytest.mark.live
def test_rollback_to_an_older_signed_tag_passes_and_to_an_unsigned_tag_blocks(tmp_path, registry, releases, verifier):
    code, out = _live(tmp_path, registry, TAG_NEW, verifier, ["--rollback-to", f"inference-api={TAG_OLD}"])
    assert code == 0, out
    assert f"rollback target: inference-api -> localhost:{registry[2]}/{REPO_NAME}:{TAG_OLD}" in out
    assert releases["digests"][TAG_OLD] in out and releases["digests"][TAG_NEW] not in out

    code, out = _live(tmp_path, registry, TAG_NEW, verifier, ["--rollback-to", f"inference-api={TAG_UNSIGNED}"])
    assert code == 1, out
    assert "no valid signature" in out

    code, out = _live(tmp_path, registry, TAG_NEW, verifier, ["--rollback-to", "inference-api=deadbee"])
    assert code == 1, out  # a tag that is not in the registry cannot be verified
    assert "not found" in out


@pytest.mark.live
def test_unreachable_registry_is_an_error(tmp_path, verifier):
    port = images.free_port()  # nothing listens there
    values = _write_values(tmp_path / "values", f"localhost:{port}/{REPO_NAME}", TAG_NEW)
    code, out = _run_main(["--values-dir", str(values)], verifier=verifier)
    assert code == 2, out
    assert "cannot reach the registry" in out
