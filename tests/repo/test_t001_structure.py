import pytest

from tests._lib.tools import PINNED_IMAGES, require_docker, run

READMES = [
    "infrastructure/README.md",
    "gitops/README.md",
    "observability/README.md",
    ".github/workflows/README.md",
]
FOLDER_OWNERS = {
    "application": "Engineer 2",
    "data": "Engineer 2",
    "models": "Engineer 2",
    "mlops": "Engineer 2",
    "security": "Engineer 3",
}


@pytest.mark.parametrize("rel", READMES)
def test_readme_exists_and_names_owner(repo_root, rel):
    path = repo_root / rel
    assert path.is_file(), rel
    assert "Engineer 1" in path.read_text(encoding="utf-8")


@pytest.mark.parametrize("folder", FOLDER_OWNERS)
def test_e2_e3_folders_have_owner_readme(repo_root, folder):
    path = repo_root / folder / "README.md"
    assert path.is_file(), f"{folder}/README.md"
    text = path.read_text(encoding="utf-8")
    assert FOLDER_OWNERS[folder] in text, folder
    if folder == "security":
        assert "CONTRACT.md" in text and "section 10" in text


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