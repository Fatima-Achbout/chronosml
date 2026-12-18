import importlib.metadata
import re

import pytest

from tests._lib.images import build_image, container
from tests._lib.imports import load_module
from tests._lib.tools import PINNED_IMAGES, require_docker, run

OWNERS = {
    "application": "Engineer 2",
    "data": "Engineer 2",
    "models": "Engineer 2",
    "mlops": "Engineer 2",
    "security": "Engineer 3",
}


@pytest.mark.parametrize("folder", OWNERS)
def test_folder_readme_exists_and_names_owner(repo_root, folder):
    path = repo_root / folder / "README.md"
    assert path.is_file()
    text = path.read_text(encoding="utf-8")
    assert OWNERS[folder] in text
    assert "synthetic" in text.lower()


def _ignored(repo_root, rel):
    res = run(["git", "-C", str(repo_root), "check-ignore", "-q", rel], timeout=60)
    assert res.returncode in (0, 1), res.stderr
    return res.returncode == 0


def test_gitignore_rules(repo_root):
    assert _ignored(repo_root, "reports/x")
    assert _ignored(repo_root, "data/creditcard.csv")
    assert _ignored(repo_root, "mlruns/1/x")
    assert _ignored(repo_root, ".dvc/cache/ab")
    assert _ignored(repo_root, ".dvc/tmp/x")
    assert not _ignored(repo_root, "tests/fixtures/data/creditcard_sample.csv")


def test_new_pinned_images():
    expected = ["python", "postgres", "redpanda", "minio", "mc",
                "semgrep", "trivy", "cosign", "registry"]
    for key in expected:
        image = PINNED_IMAGES[key]
        assert re.search(r":[A-Za-z0-9][\w.\-]*$", image), key
        assert not image.endswith(":latest"), key
    assert PINNED_IMAGES["python"] == "python:3.12-slim-bookworm"
    assert re.fullmatch(r"registry:2\.\d+\.\d+", PINNED_IMAGES["registry"])
    compose = (__import__("tests._lib.paths", fromlist=["REPO_ROOT"]).REPO_ROOT
               / "docker-compose.yml").read_text(encoding="utf-8")
    for key in ["postgres", "redpanda", "minio", "mc"]:
        assert f"image: {PINNED_IMAGES[key]}" in compose, key


def _labelled_containers():
    res = run(["docker", "ps", "-a", "-q", "--filter", "label=chronosml-test=1"], timeout=60)
    assert res.returncode == 0, res.stderr
    return res.stdout.split()


@pytest.mark.live
def test_build_image_and_container_run_as_uid_10001(tmp_path):
    require_docker()
    ctx = tmp_path / "ctx"
    ctx.mkdir()
    (ctx / "Dockerfile").write_text(
        f"FROM {PINNED_IMAGES['python']}\nUSER 10001\n", encoding="utf-8")
    before = set(_labelled_containers())
    tag = build_image(ctx, "t046-uid")
    assert tag == "chronosml-test/t046-uid:local"
    with container(tag, ["python", "-c", "import os; print(os.getuid())"]) as c:
        assert c.wait(120) == 0
        assert c.logs().strip() == "10001"
    assert set(_labelled_containers()) == before


def test_build_image_failure_reports_log_tail(tmp_path):
    require_docker()
    ctx = tmp_path / "ctx"
    ctx.mkdir()
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY missing-file /x\n", encoding="utf-8")
    with pytest.raises(pytest.fail.Exception) as info:
        build_image(ctx, "t046-bad", timeout=300)
    assert "missing-file" in str(info.value)


def test_load_module_from_hyphenated_folder(tmp_path):
    folder = tmp_path / "inference-api"
    folder.mkdir()
    (folder / "core.py").write_text("VALUE = 7\n", encoding="utf-8")
    other = tmp_path / "other-api"
    other.mkdir()
    (other / "core.py").write_text("VALUE = 8\n", encoding="utf-8")
    first = load_module(folder / "core.py", "t046_inference_core")
    second = load_module(other / "core.py", "t046_other_core")
    assert first.VALUE == 7
    assert second.VALUE == 8


def test_requirements_app_pins_match_installed(repo_root):
    lines = (repo_root / "tests" / "requirements-app.txt").read_text(encoding="utf-8").splitlines()
    assert "-r requirements-dev.txt" in lines
    pins = dict(l.split("==") for l in lines if "==" in l)
    assert set(pins) == {"fastapi", "uvicorn", "pydantic", "httpx", "numpy",
                         "psycopg", "scikit-learn"}
    for name, version in pins.items():
        assert importlib.metadata.version(name) == version, name
