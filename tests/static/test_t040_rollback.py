"""T-040: GitOps rollback script and upgrade/rollback runbook (static checks only).

The live rehearsal needs a cluster and ArgoCD and is documented as a manual step.
"""
import os
import re
import subprocess
import sys

from tests._lib.paths import REPO_ROOT

SCRIPT = REPO_ROOT / "infrastructure" / "scripts" / "gitops_rollback.py"
DOC = REPO_ROOT / "docs" / "runbooks" / "upgrade-rollback.md"
REL = "gitops/envs/local/values-inference-api.yaml"
TEMPLATE = """# values
name: inference-api

image:
  repository: ghcr.io/CHANGE_ME_OWNER/chronosml-inference-api
  tag: '%s'

env:
  LOG_LEVEL: INFO
"""
HEADINGS = ["Clean deploy", "Upgrade", "Automatic abort", "Manual rollback", "Rehearsal checklist"]


def _git(repo, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull)
    out = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.invalid",
         "-c", "commit.gpgsign=false"] + list(args),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True, env=env,
    )
    return out.stdout.decode()


def _run(repo, *args):
    env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
               GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.invalid",
               GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.invalid")
    return subprocess.run(
        [sys.executable, str(SCRIPT), "--repo-root", str(repo)] + list(args),
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(repo),
    )


def _make_repo(tmp_path):
    repo = tmp_path / "repo"
    path = repo / REL
    path.parent.mkdir(parents=True)
    _git(repo.parent, "init", str(repo))
    for tag in ("aaaaaaa", "bbbbbbb", "ccccccc"):
        path.write_text(TEMPLATE % tag, encoding="utf-8", newline="\n")
        _git(repo, "add", REL)
        _git(repo, "commit", "-m", "deploy: " + tag)
    return repo, path


def test_previous_commit_restores_bbbbbbb(tmp_path):
    repo, path = _make_repo(tmp_path)
    res = _run(repo, "--service", "inference-api", "--previous", "--commit")
    assert res.returncode == 0, res.stderr
    assert path.read_text(encoding="utf-8") == TEMPLATE % "bbbbbbb"
    assert _git(repo, "log", "-1", "--format=%s").strip() == "rollback: inference-api ccccccc -> bbbbbbb"
    assert _git(repo, "status", "--porcelain").strip() == ""
    assert len(_git(repo, "log", "--format=%H").split()) == 4


def test_previous_twice_goes_back_further_than_the_rollback_commit(tmp_path):
    repo, path = _make_repo(tmp_path)
    assert _run(repo, "--service", "inference-api", "--previous", "--commit").returncode == 0
    res = _run(repo, "--service", "inference-api", "--previous", "--commit")
    assert res.returncode == 0, res.stderr
    # history is a, b, c, b: the closest earlier tag different from b is c
    assert path.read_text(encoding="utf-8") == TEMPLATE % "ccccccc"


def test_to_tag_dry_run_prints_diff_and_keeps_tree(tmp_path):
    repo, path = _make_repo(tmp_path)
    res = _run(repo, "--service", "inference-api", "--to-tag", "aaaaaaa", "--dry-run")
    assert res.returncode == 0, res.stderr
    out = res.stdout.decode()
    assert "-  tag: 'ccccccc'" in out and "+  tag: 'aaaaaaa'" in out
    assert path.read_text(encoding="utf-8") == TEMPLATE % "ccccccc"
    assert _git(repo, "status", "--porcelain").strip() == ""
    assert len(_git(repo, "log", "--format=%H").split()) == 3


def test_dry_run_with_commit_does_not_commit(tmp_path):
    repo, path = _make_repo(tmp_path)
    res = _run(repo, "--service", "inference-api", "--previous", "--dry-run", "--commit")
    assert res.returncode == 0, res.stderr
    assert len(_git(repo, "log", "--format=%H").split()) == 3
    assert path.read_text(encoding="utf-8") == TEMPLATE % "ccccccc"


def test_unknown_service_fails(tmp_path):
    repo, _ = _make_repo(tmp_path)
    res = _run(repo, "--service", "does-not-exist", "--to-tag", "aaaaaaa")
    assert res.returncode != 0
    assert b"unknown service" in res.stderr
    res = _run(repo, "--service", "../x", "--to-tag", "aaaaaaa")
    assert res.returncode != 0


def test_latest_tag_fails(tmp_path):
    repo, path = _make_repo(tmp_path)
    res = _run(repo, "--service", "inference-api", "--to-tag", "latest")
    assert res.returncode != 0
    assert b"latest" in res.stderr
    assert path.read_text(encoding="utf-8") == TEMPLATE % "ccccccc"


def test_previous_without_history_fails(tmp_path):
    repo = tmp_path / "repo"
    path = repo / REL
    path.parent.mkdir(parents=True)
    _git(repo.parent, "init", str(repo))
    path.write_text(TEMPLATE % "aaaaaaa", encoding="utf-8", newline="\n")
    _git(repo, "add", REL)
    _git(repo, "commit", "-m", "deploy: aaaaaaa")
    res = _run(repo, "--service", "inference-api", "--previous")
    assert res.returncode != 0
    assert b"no previous" in res.stderr


def test_script_never_pushes():
    text = SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"""["']push["']""", text)


def _text():
    return DOC.read_text(encoding="utf-8")


def test_runbook_headings_exist():
    headings = re.findall(r"^## (.+?)\s*$", _text(), re.M)
    for h in HEADINGS:
        assert h in headings, h


def test_runbook_mentions_required_commands():
    text = _text()
    assert "kubectl argo rollouts get rollout inference-api -n chronosml-app --watch" in text
    assert "kubectl argo rollouts abort" in text and "kubectl argo rollouts undo" in text
    assert "champion" in text and "CONTRACT section 7" in text
    for placeholder in ("<TIMESTAMPS_UTC>", "<VERSIONS>", "<ARGOCD_HISTORY_REFERENCE>", "<ERROR_COUNT_DURING_CHANGE>"):
        assert placeholder in text, placeholder


def test_runbook_paths_exist():
    prose = re.sub(r"^```.*?^```", "", _text(), flags=re.M | re.S)
    found = []
    for tok in re.findall(r"`([^`\n]+)`", prose):
        if re.search(r"[\s<>$*:@{}\[\]()=,|]", tok) or tok.startswith(("/", "-", "http")):
            continue
        if "/" in tok:
            found.append(tok)
    assert "infrastructure/scripts/gitops_rollback.py" in found
    assert "infrastructure/scripts/update_image_tag.py" in found
    for tok in found:
        assert (REPO_ROOT / tok.rstrip("/")).exists(), tok
    for _label, target in re.findall(r"\[([^\]]+)\]\(([^)#]+)\)", _text()):
        if "://" not in target:
            assert (DOC.parent / target).resolve().exists(), target
    # paths inside fenced commands
    for tok in re.findall(r"infrastructure/scripts/[\w.-]+", _text()):
        assert (REPO_ROOT / tok).exists(), tok
