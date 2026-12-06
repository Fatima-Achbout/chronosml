"""T-044: scenario 1 and 2 platform-side runbooks."""
import json
import re

import yaml

from tests._lib import paths

RUNBOOKS = paths.REPO_ROOT / "docs" / "runbooks"
S1 = "scenario-1-blocked-release.md"
S2 = "scenario-2-progressive-model-rollout.md"
FILES = [S1, S2]
HEADINGS = ["Purpose", "Prerequisites", "Steps", "Verification", "Abort or rollback", "Evidence"]
EXTRA = ["Precondition", "Trigger", "Expected"]
CHART = paths.REPO_ROOT / "infrastructure" / "helm" / "chronosml-service"
DASHBOARD = paths.REPO_ROOT / "observability" / "grafana" / "dashboards" / "chronosml-ml-lifecycle.json"


def _text(name):
    return (RUNBOOKS / name).read_text(encoding="utf-8")


def test_files_exist():
    for name in FILES:
        assert (RUNBOOKS / name).is_file(), name


def test_six_headings_in_order_and_scenario_sections():
    for name in FILES:
        text = _text(name)
        assert re.match(r"^# .+", text.splitlines()[0]), name
        headings = re.findall(r"^#{2,3} (.+?)\s*$", text, re.M)
        assert [h for h in headings if h in HEADINGS] == HEADINGS, name
        for extra in EXTRA:
            assert any(h.startswith(extra) for h in headings), (name, extra)


def test_scenario1_content():
    text = _text(S1)
    for job in ("cleanlab", "modelscan", "cosign-sign", "verify", "deploy"):
        assert "`%s`" % job in text, job
    assert re.search(r"`deploy`[^\n]*does not run", text)
    assert "chronosml_model_info" in text and "/ready" in text
    assert "model_version" in text
    assert "gitops/envs/local" in text
    assert "argocd app history" in text
    assert "scenario-1-poisoned-data.md" in text
    assert "E2 and E3 deliverable" in text or "E2 and E3" in text
    # the poisoned dataset is referenced, not created
    assert "does not create" in text


def test_scenario1_job_names_exist_in_workflow():
    wf = yaml.safe_load((paths.REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    for job in ("cleanlab", "modelscan", "cosign-sign", "verify", "deploy"):
        assert job in wf["jobs"], job


def test_scenario2_content():
    text = _text(S2)
    values = yaml.safe_load((CHART / "values.yaml").read_text(encoding="utf-8"))
    template_name = values["rollout"]["analysis"]["templateName"]
    assert (CHART / "templates" / "rollout.yaml").is_file()
    assert "kind: Rollout" in (CHART / "templates" / "rollout.yaml").read_text(encoding="utf-8")
    assert "kind: AnalysisTemplate" in (CHART / "templates" / "analysistemplate.yaml").read_text(encoding="utf-8")
    assert "Rollout" in text
    assert "`%s`" % template_name in text
    assert "chronosml-ml-lifecycle" in text
    assert "model_version" in text
    assert re.search(r"zero 5xx", text, re.I)
    assert "scenario-2-drift-retraining.md" in text
    assert "E2 deliverable" in text


def test_dashboard_uid_exists_and_has_model_version_panel():
    doc = json.loads(DASHBOARD.read_text(encoding="utf-8"))
    assert doc["uid"] == "chronosml-ml-lifecycle"
    assert "sum by (model_version)" in DASHBOARD.read_text(encoding="utf-8")


def test_all_links_resolve():
    for name in FILES:
        links = re.findall(r"\[([^\]]*)\]\(([^)\s]+)\)", _text(name))
        assert links, name
        for _label, target in links:
            if "://" in target or target.startswith("#"):
                continue
            assert (RUNBOOKS / target.split("#", 1)[0]).resolve().exists(), (name, target)


def test_backticked_repo_paths_exist():
    roots = ("docs/", "gitops/", "infrastructure/", "observability/", ".github/", "tests/")
    total = 0
    for name in FILES:
        prose = re.sub(r"^\s*```.*?^\s*```", "", _text(name), flags=re.M | re.S)
        for tok in re.findall(r"`([^`\n]+)`", prose):
            if tok.startswith(roots) and not re.search(r"[\s<>*{}|]", tok):
                total += 1
                assert (paths.REPO_ROOT / tok.rstrip("/")).exists(), (name, tok)
    assert total >= 5


def test_listed_in_index_with_owner():
    index = _text("README.md")
    for name in FILES:
        m = re.search(r"^\|\s*\[%s\]\(%s\)\s*\|(.+)\|(.+)\|\s*$" % (re.escape(name), re.escape(name)), index, re.M)
        assert m, name
        assert m.group(1).strip() and "Engineer 1" in m.group(2), name


def test_no_fabricated_results_or_secrets():
    for name in FILES:
        text = _text(name)
        assert ":latest" not in text, name
        assert not re.search(r"-----BEGIN|AKIA[0-9A-Z]{16}", text), name
        assert "| Verdict | NOT RUN |" in text, name
        assert not re.search(r"\|\s*Verdict\s*\|\s*PASS", text), name
