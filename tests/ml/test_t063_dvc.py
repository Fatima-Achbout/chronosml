"""T-063: DVC dataset versioning with the MinIO remote (SYNTHETIC data only).

Host tests check the committed DVC files. The live test runs MinIO and the mlops/dvc image in a
unique Docker network with the .env.example placeholder credentials, versions the default dataset,
deletes it and restores it with 'dvc pull'.
"""
import configparser
import hashlib
import re
import shutil
import subprocess
import time

import pytest
import yaml

from tests._lib.images import TEST_LABEL, build_image, container, network
from tests._lib.imports import load_module
from tests._lib.paths import REPO_ROOT
from tests._lib.tools import PINNED_IMAGES, require_docker, run

DVC_DIR = REPO_ROOT / "mlops" / "dvc"
POINTER = REPO_ROOT / "data" / "creditcard.csv.dvc"
BUCKET = "data"
DATASET = "data/creditcard.csv"

gen = load_module(REPO_ROOT / "data" / "generate_dataset.py", "t063_generate")


def _md5(path):
    digest = hashlib.md5()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _pointer():
    return yaml.safe_load(POINTER.read_text(encoding="utf-8"))["outs"][0]


def _env_example():
    values = {}
    for line in (REPO_ROOT / ".env.example").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


def _dvc_config():
    parser = configparser.ConfigParser()
    parser.read(REPO_ROOT / ".dvc" / "config", encoding="utf-8")
    return parser


# ---------------------------------------------------------------- host tests

def test_dvc_config_has_no_credentials_and_points_at_bucket_data():
    parser = _dvc_config()
    assert parser.get("core", "remote") == "minio"
    section = "'remote \"minio\"'"
    assert parser.has_section(section), parser.sections()
    assert parser.get(section, "url") == "s3://data"
    assert parser.get(section, "endpointurl") == "http://localhost:9000"
    text = (REPO_ROOT / ".dvc" / "config").read_text(encoding="utf-8").lower()
    for word in ("access_key", "secret", "password", "session_token", "credentialpath", "profile"):
        assert word not in text, word
    env = _env_example()
    for value in (env["AWS_ACCESS_KEY_ID"], env["AWS_SECRET_ACCESS_KEY"]):
        assert value not in text
    assert not (REPO_ROOT / ".dvc" / "config.local").exists()


def test_dvc_git_files_present_and_local_state_ignored():
    ignore = (REPO_ROOT / ".dvc" / ".gitignore").read_text(encoding="utf-8").split()
    for entry in ("/config.local", "/tmp", "/cache"):
        assert entry in ignore, entry
    assert (REPO_ROOT / ".dvcignore").is_file()
    assert "/creditcard.csv" in (REPO_ROOT / "data" / ".gitignore").read_text(encoding="utf-8").split()


def test_pointer_md5_equals_fresh_default_dataset(tmp_path):
    out = _pointer()
    assert out["path"] == "creditcard.csv"
    assert out.get("hash", "md5") == "md5"
    fresh = tmp_path / "creditcard.csv"
    gen.generate(fresh)
    assert out["md5"] == _md5(fresh)
    assert out["size"] == fresh.stat().st_size


def test_dvc_image_pins_and_numpy_matches_host_pin():
    reqs = {}
    for line in (DVC_DIR / "requirements.txt").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            assert "==" in line, line
            name, _, version = line.partition("==")
            reqs[name.strip()] = version.strip()
    assert "dvc[s3]" in reqs
    host = dict(
        line.split("==") for line in (REPO_ROOT / "tests" / "requirements-app.txt").read_text().split()
        if "==" in line
    )
    assert reqs["numpy"] == host["numpy"]
    dockerfile = (DVC_DIR / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM python:3\.12-slim-bookworm$", dockerfile, re.M)
    assert re.search(r"^USER 10001$", dockerfile, re.M)
    assert "git" in dockerfile


def test_script_is_lf_and_fails_closed_on_missing_credentials():
    data = (DVC_DIR / "version_dataset.sh").read_bytes()
    assert b"\r" not in data and data.startswith(b"#!/usr/bin/env bash\n")
    text = data.decode("utf-8")
    assert "set -euo pipefail" in text
    for word in ("generate_dataset.py", "dvc add", "dvc push"):
        assert word in text
    for name in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY"):
        assert f'[ -n "${{{name}:-}}" ]' in text


def test_docs_describe_commands_and_data_version_flow():
    readme = (DVC_DIR / "README.md").read_text(encoding="utf-8")
    for word in ("dvc pull", "dvc push", "dvc add", "data_version", "metadata.json", "MLflow",
                 "dvc remote modify --local minio endpointurl http://minio:9000", "docker run",
                 "AWS_ACCESS_KEY_ID", "synthetic"):
        assert word in readme, word
    for doc in ("data/README.md", "data/DATASET.md", "mlops/README.md"):
        assert "dvc" in (REPO_ROOT / doc).read_text(encoding="utf-8").lower(), doc
    assert _pointer()["md5"] in (REPO_ROOT / "data" / "DATASET.md").read_text(encoding="utf-8")


# ---------------------------------------------------------------- live test

def _mc(net, minio_name, creds, args, timeout=60):
    url = f"http://{creds['AWS_ACCESS_KEY_ID']}:{creds['AWS_SECRET_ACCESS_KEY']}@{minio_name}:9000"
    return run(["docker", "run", "--rm", "--label", TEST_LABEL, "--network", net,
                "-e", f"MC_HOST_local={url}", PINNED_IMAGES["mc"], *args], timeout=timeout)


def _dvc_sh(image, net, repo, creds, script, timeout=600):
    cmd = ["docker", "run", "--rm", "--label", TEST_LABEL, "--network", net,
           "-e", f"AWS_ACCESS_KEY_ID={creds['AWS_ACCESS_KEY_ID']}",
           "-e", f"AWS_SECRET_ACCESS_KEY={creds['AWS_SECRET_ACCESS_KEY']}",
           "-v", f"{repo.as_posix()}:/repo:rw", "--entrypoint", "bash", image, "-c", script]
    return run(cmd, timeout=timeout)


def _out(res):
    return (res.stdout or "") + (res.stderr or "")


@pytest.mark.live
def test_version_push_delete_pull_restores_identical_dataset(tmp_path):
    require_docker()
    creds = _env_example()
    image = build_image(DVC_DIR, "dvc")

    repo = tmp_path / "repo"
    (repo / ".dvc").mkdir(parents=True)
    (repo / "data").mkdir()
    shutil.copy2(REPO_ROOT / ".dvc" / "config", repo / ".dvc" / "config")
    shutil.copy2(REPO_ROOT / ".dvc" / ".gitignore", repo / ".dvc" / ".gitignore")
    shutil.copy2(REPO_ROOT / ".dvcignore", repo / ".dvcignore")
    shutil.copy2(REPO_ROOT / "data" / "generate_dataset.py", repo / "data" / "generate_dataset.py")
    res = run(["git", "init", "-q", str(repo)], timeout=60)
    assert res.returncode == 0, _out(res)
    for path in [repo, *repo.rglob("*")]:
        path.chmod(0o777)  # the image runs as uid 10001

    try:
        with network() as net:
            minio_env = {"MINIO_ROOT_USER": creds["AWS_ACCESS_KEY_ID"],
                         "MINIO_ROOT_PASSWORD": creds["AWS_SECRET_ACCESS_KEY"]}
            with container(PINNED_IMAGES["minio"], ["server", "/data"], env=minio_env, network=net) as minio:
                deadline = time.monotonic() + 90
                while True:
                    res = _mc(net, minio.name, creds, ["mb", "--ignore-existing", f"local/{BUCKET}"])
                    if res.returncode == 0:
                        break
                    assert time.monotonic() < deadline, f"MinIO not ready:\n{_out(res)}\n{minio.logs()[-2000:]}"
                    time.sleep(2)

                endpoint = f"http://{minio.name}:9000"
                setup = f"dvc remote modify --local minio endpointurl {endpoint} && "
                res = _dvc_sh(image, net, repo, creds, setup + "bash /app/version_dataset.sh")
                assert res.returncode == 0, _out(res)

                # The pointer produced in the tmp repository equals the committed one.
                produced = yaml.safe_load((repo / "data" / "creditcard.csv.dvc").read_text(encoding="utf-8"))
                assert produced["outs"][0]["md5"] == _pointer()["md5"]
                assert f"data_version (DVC md5): {_pointer()['md5']}" in res.stdout

                md5 = _pointer()["md5"]
                listing = _mc(net, minio.name, creds, ["ls", "--recursive", f"local/{BUCKET}"])
                assert listing.returncode == 0, _out(listing)
                assert md5[2:] in listing.stdout, listing.stdout

                dataset = repo / DATASET
                before = _sha256(dataset)

                res = _dvc_sh(image, net, repo, creds, "rm -f data/creditcard.csv && rm -rf .dvc/cache")
                assert res.returncode == 0, _out(res)
                assert not dataset.exists()

                res = _dvc_sh(image, net, repo, creds, "dvc pull")
                assert res.returncode == 0, _out(res)
                assert dataset.is_file()
                assert _sha256(dataset) == before

                res = _dvc_sh(image, net, repo, creds, "dvc status")
                assert res.returncode == 0, _out(res)
                assert "up to date" in res.stdout.lower(), _out(res)
    finally:
        # Files written by uid 10001 may not be deletable by the host user.
        subprocess.run(["docker", "run", "--rm", "--label", TEST_LABEL, "-v", f"{repo.as_posix()}:/repo:rw",
                        "--entrypoint", "chmod", image, "-R", "a+rwX", "/repo"],
                       capture_output=True, timeout=120)
