"""T-041: operational runbooks (index, deploy, inspect, scale, recover)."""
import json
import re

import yaml

from tests._lib import paths

RUNBOOKS = paths.REPO_ROOT / "docs" / "runbooks"
NEW = ["README.md", "deploy.md", "inspect.md", "scale.md", "recover.md"]
HEADINGS = ["Purpose", "Prerequisites", "Steps", "Verification", "Abort or rollback", "Evidence"]
ROOT_FILES = {"README.md", "docker-compose.yml", ".env.example", ".gitignore", "project.txt"}
DASHBOARDS = paths.REPO_ROOT / "observability" / "grafana" / "dashboards"
RULES = paths.REPO_ROOT / "observability" / "alerts" / "chronosml-rules.yml"


def _text(name):
    return (RUNBOOKS / name).read_text(encoding="utf-8")


def _prose(name):
    """Text without fenced code blocks."""
    return re.sub(r"^\s*```.*?^\s*```", "", _text(name), flags=re.M | re.S)


def _links(name):
    return re.findall(r"\[([^\]]*)\]\(([^)\s]+)\)", _text(name))


def _backtick_paths(name):
    out = []
    for n, line in enumerate(_prose(name).splitlines(), 1):
        for tok in re.findall(r"`([^`\n]+)`", line):
            if re.search(r"[\s<>$*:@{}\[\]()=,|\\]", tok) or tok.startswith(("/", "-", "http")):
                continue
            if "/" in tok or tok in ROOT_FILES:
                # Kubernetes annotation keys such as autoscaling.keda.sh/paused-replicas are not paths
                if re.match(r"^[a-z0-9-]+(\.[a-z0-9-]+)+/", tok):
                    continue
                out.append((tok, line))
    return out


def test_new_runbooks_exist():
    for name in NEW:
        assert (RUNBOOKS / name).is_file(), name


def test_index_lists_every_runbook_and_links_resolve():
    index_targets = set()
    for _label, target in _links("README.md"):
        if "://" in target:
            continue
        file_part = target.split("#", 1)[0]
        assert (RUNBOOKS / file_part).resolve().is_file(), target
        index_targets.add(file_part)
    on_disk = {p.name for p in RUNBOOKS.glob("*.md")}
    assert on_disk >= set(NEW) | {"upgrade-rollback.md"}
    missing = on_disk - index_targets
    assert not missing, "not listed in the index: %s" % sorted(missing)
    # each runbook has a row with a purpose and an owner (three non-empty cells)
    rows = {}
    for line in _text("README.md").splitlines():
        m = re.match(r"^\|\s*\[([^\]]+\.md)\]\([^)]+\)\s*\|(.+)\|(.+)\|\s*$", line)
        if m and "Purpose" not in line:
            rows[m.group(1)] = (m.group(2).strip(), m.group(3).strip())
    for name in on_disk:
        assert name in rows, "no purpose/owner row for " + name
        assert rows[name][0] and "Engineer" in rows[name][1], name


def test_all_links_in_new_runbooks_resolve():
    for name in NEW:
        for _label, target in _links(name):
            if "://" in target or target.startswith("#"):
                continue
            file_part = target.split("#", 1)[0]
            assert (RUNBOOKS / file_part).resolve().exists(), (name, target)


def test_new_runbooks_have_the_six_headings_in_order():
    for name in NEW:
        text = _text(name)
        headings = re.findall(r"^## (.+?)\s*$", text, re.M)
        assert [h for h in headings if h in HEADINGS] == HEADINGS, name
        assert re.match(r"^# .+", text.splitlines()[0]), name


def test_backticked_repo_paths_exist_and_missing_e2_e3_paths_are_marked():
    """A path that exists must resolve. A path that is still missing must be marked as an E2 or E3 deliverable."""
    total = 0
    for name in NEW:
        for tok, line in _backtick_paths(name):
            total += 1
            if (paths.REPO_ROOT / tok.rstrip("/")).exists():
                continue
            if tok.startswith("application/"):
                assert "E2 deliverable" in line, (name, tok)
            elif tok.startswith("security/"):
                assert "E3 deliverable" in line, (name, tok)
            else:
                raise AssertionError((name, tok))
    assert total > 20


def test_grafana_uids_exist():
    uids = {json.loads(p.read_text(encoding="utf-8"))["uid"] for p in DASHBOARDS.glob("*.json")}
    assert len(uids) == 3
    mentioned = set()
    for name in NEW:
        mentioned |= set(re.findall(r"\buid\s+`([^`]+)`", _text(name)))
    assert mentioned, "no dashboard uid mentioned"
    assert mentioned <= uids, sorted(mentioned - uids)
    # the inspect runbook names every provisioned dashboard
    inspect_uids = set(re.findall(r"\buid\s+`([^`]+)`", _text("inspect.md")))
    assert uids <= inspect_uids, sorted(uids - inspect_uids)


def _alert_names():
    doc = yaml.safe_load(RULES.read_text(encoding="utf-8"))
    return {r["alert"] for g in doc["groups"] for r in g["rules"] if "alert" in r}


def test_alert_names_exist_and_inspect_covers_all():
    known = _alert_names()
    assert "ConsumerLagHigh" in known
    mentioned = set()
    for name in NEW:
        text = _text(name)
        mentioned |= set(re.findall(r"\balerts?\s+`([A-Za-z0-9]+)`", text))
        mentioned |= set(re.findall(r"^\|\s*`([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+)`\s*\|", text, re.M))
    assert mentioned, "no alert mentioned"
    assert mentioned <= known, sorted(mentioned - known)
    in_inspect = set(re.findall(r"`([A-Za-z0-9]+)`", _text("inspect.md")))
    assert known <= in_inspect, sorted(known - in_inspect)


def test_deploy_covers_both_paths_and_links_detailed_runbooks():
    text = _text("deploy.md")
    for link in ("local-compose.md", "kind-cluster.md", "gitops-release.md", "secrets.md"):
        assert "(%s)" % link in text, link
    assert "docker compose up -d --wait" in text
    assert "terraform apply" in text
    assert "gitops/argocd/root.yaml" in text
    assert "argocd app list" in text


def test_inspect_covers_required_topics():
    text = _text("inspect.md")
    assert "select model_version, count(*) from decisions group by 1" in text
    for needle in ("/health", "/ready", "chronosml_model_info", "docker compose logs",
                   "kubectl argo rollouts get rollout inference-api -n chronosml-app",
                   "api/v1/alerts", "argocd app get", "model_version"):
        assert needle in text, needle


def test_scale_documents_bounds_triggers_and_override():
    text = _text("scale.md")
    assert "min 1, max 4" in text
    assert "keda.forecast.enabled" in text
    assert "gitops/envs/local/values-inference-api.yaml" in text
    assert "forecast" in text and "lag" in text
    assert "autoscaling.keda.sh/paused-replicas" in text
    assert "Revert the override" in text
    assert "(scenario-3-predictive-scaling.md)" in text


def test_scale_values_match_chart_defaults():
    chart = yaml.safe_load(
        (paths.REPO_ROOT / "infrastructure" / "helm" / "chronosml-service" / "values.yaml").read_text(encoding="utf-8")
    )
    assert (chart["keda"]["minReplicas"], chart["keda"]["maxReplicas"]) == (1, 4)
    assert chart["keda"]["forecast"]["staleAfterSeconds"] == 120
    assert chart["keda"]["lag"]["threshold"] == 100
    assert chart["keda"]["forecast"]["targetPerReplica"] == 100


def test_recover_covers_required_failures():
    text = _text("recover.md")
    for needle in ("Pod or container crash", "Redpanda data volume", "PostgreSQL data volume",
                   "MinIO data volume", "Consumer lag backlog", "Dead-letter queue",
                   "seal-secrets.ps1", "terraform apply", "docker compose down -v",
                   "transactions.dlq", "(upgrade-rollback.md)"):
        assert needle in text, needle
    assert "Warning" in text


def test_rollback_is_linked_from_deploy_and_index():
    assert "(upgrade-rollback.md)" in _text("deploy.md")
    assert "(upgrade-rollback.md)" in _text("README.md")


def test_no_secret_values_or_latest_tags():
    for name in NEW:
        text = _text(name)
        assert not re.search(r"-----BEGIN|AKIA[0-9A-Z]{16}", text), name
        assert not re.search(r"password\s*[:=]\s*(?!`?<)\S", text, re.I), name
        assert ":latest" not in text, name
