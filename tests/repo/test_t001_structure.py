import pytest

from tests._lib.tools import PINNED_IMAGES, require_docker, run

READMES = [
    "infrastructure/README.md",
    "gitops/README.md",
    "observability/README.md",
    ".github/workflows/README.md",
]
FORBIDDEN = ["application", "data", "models", "mlops", "security"]


@pytest.mark.parametrize("rel", READMES)
def test_readme_exists_and_names_owner(repo_root, rel):
    path = repo_root / rel
    assert path.is_file(), rel
    assert "Engineer 1" in path.read_text(encoding="utf-8")


def test_no_foreign_folders_created(repo_root):
    res = run(["git", "status", "--porcelain", "--untracked-files=all"], timeout=60)
    assert res.returncode == 0, res.stderr
    for line in res.stdout.splitlines():
        path = line[3:].strip().strip('"').split(" -> ")[-1]
        for name in FORBIDDEN:
            assert not path.startswith(name + "/"), f"forbidden path changed: {path}"


def test_no_skip_hook_turns_skip_into_failure(pytester, repo_root):
    # Reuse the real hook: copy tests/conftest.py into the pytester sandbox.
    pytester.makeconftest((repo_root / "tests" / "conftest.py").read_text(encoding="utf-8"))
    pytester.makepyfile(
        "import pytest\n"
        "def test_inner():\n"
        "    pytest.skip('x')\n"
    )
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider")
    result.assert_outcomes(failed=1)
    assert "skips are not allowed" in result.stdout.str()


def test_pinned_images_are_pinned():
    assert PINNED_IMAGES
    for key, image in PINNED_IMAGES.items():
        assert ":" in image, key
        assert not image.endswith(":latest"), key


def test_require_docker_passes():
    require_docker()