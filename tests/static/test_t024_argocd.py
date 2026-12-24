"""T-024: ArgoCD AppProject and app-of-apps (static checks only; live sync is a manual step)."""
import pytest

from tests._lib.k8s import kubeconform
from tests._lib.paths import REPO_ROOT
from tests._lib.yamlutil import load_all

ARGOCD = REPO_ROOT / "gitops" / "argocd"
APPS_DIR = ARGOCD / "apps"
PROJECT_FILE = ARGOCD / "project.yaml"
ROOT_FILE = ARGOCD / "root.yaml"
REPO_URL = "https://github.com/Fatima-Achbout/chronosml.git"
INIT_SQL = "application/db/init.sql"
LOCAL_SERVER = "https://kubernetes.default.svc"
CHRONOSML_NAMESPACES = {"chronosml-app", "chronosml-data", "chronosml-mlops", "chronosml-obs", "chronosml-test"}


def app_files():
    return sorted(APPS_DIR.glob("*.yaml"))


def all_app_files():
    return [ROOT_FILE] + app_files()


def load_app(path):
    docs = load_all(path)
    assert len(docs) == 1, path
    assert docs[0]["kind"] == "Application", path
    return docs[0]


def load_project():
    docs = load_all(PROJECT_FILE)
    assert len(docs) == 1 and docs[0]["kind"] == "AppProject"
    return docs[0]


def resolve(app_path, rel):
    """Resolve a path of an Application source (relative to source.path) to a repo-relative posix path."""
    import posixpath
    return posixpath.normpath(posixpath.join(app_path, rel))


def test_expected_applications_exist():
    names = {load_app(p)["metadata"]["name"] for p in app_files()}
    assert names == {
        "chronosml-secrets", "chronosml-data", "chronosml-producer",
        "chronosml-inference-api", "chronosml-forecaster", "chronosml-obs", "chronosml-obs-config",
        "chronosml-mlops", "chronosml-console",
    }
    assert load_app(ROOT_FILE)["metadata"]["name"] == "chronosml-root"


def test_kubeconform_with_crds():
    files = [PROJECT_FILE] + all_app_files()
    res = kubeconform([f.relative_to(REPO_ROOT) for f in files], crds=True)
    assert res.returncode == 0, res.stdout + res.stderr
    assert "Invalid: 0" in res.stdout and "Errors: 0" in res.stdout, res.stdout
    assert f"Valid: {len(files)}" in res.stdout, res.stdout


def test_project_definition():
    proj = load_project()
    assert proj["metadata"] == {"name": "chronosml", "namespace": "argocd"}
    spec = proj["spec"]
    assert spec["sourceRepos"] == [REPO_URL]
    # Only the RBAC kinds rendered by chronosml-obs (T-030); never a wildcard.
    assert spec["clusterResourceWhitelist"] == [
        {"group": "rbac.authorization.k8s.io", "kind": "ClusterRole"},
        {"group": "rbac.authorization.k8s.io", "kind": "ClusterRoleBinding"},
    ]
    assert {d["server"] for d in spec["destinations"]} == {LOCAL_SERVER}
    namespaces = {d["namespace"] for d in spec["destinations"]}
    assert CHRONOSML_NAMESPACES <= namespaces
    assert namespaces - CHRONOSML_NAMESPACES == {"argocd"}  # argocd only for the root app-of-apps


@pytest.mark.parametrize("path", all_app_files(), ids=lambda p: p.name)
def test_application_policy(path):
    app = load_app(path)
    spec = app["spec"]
    assert app["metadata"]["namespace"] == "argocd"
    assert spec["project"] == "chronosml"
    assert spec["source"]["repoURL"] == REPO_URL
    assert spec["source"]["targetRevision"] == "main"
    sync = spec["syncPolicy"]
    assert sync["automated"] == {"prune": True, "selfHeal": True}
    assert sync["syncOptions"] == ["CreateNamespace=false"]
    assert spec["revisionHistoryLimit"] == 10


@pytest.mark.parametrize("path", all_app_files(), ids=lambda p: p.name)
def test_destination_allowed_by_project(path):
    dest = load_app(path)["spec"]["destination"]
    allowed = {(d["server"], d["namespace"]) for d in load_project()["spec"]["destinations"]}
    assert (dest["server"], dest["namespace"]) in allowed


@pytest.mark.parametrize("path", all_app_files(), ids=lambda p: p.name)
def test_referenced_paths_exist(path):
    source = load_app(path)["spec"]["source"]
    src_path = source["path"]
    assert (REPO_ROOT / src_path).is_dir(), src_path
    helm = source.get("helm")
    if helm is None:
        return
    assert (REPO_ROOT / src_path / "Chart.yaml").is_file()
    assert helm["valueFiles"], "helm apps need a values file"
    for vf in helm["valueFiles"]:
        assert (REPO_ROOT / resolve(src_path, vf)).is_file(), vf
    for fp in helm.get("fileParameters", []):
        target = resolve(src_path, fp["path"])
        assert target == INIT_SQL or (REPO_ROOT / target).is_file(), target


def test_root_points_at_apps_folder():
    src = load_app(ROOT_FILE)["spec"]["source"]
    assert src["path"] == "gitops/argocd/apps"
    assert (REPO_ROOT / src["path"]).is_dir()


def test_chart_and_values_mapping():
    def by_name():
        return {load_app(p)["metadata"]["name"]: load_app(p)["spec"] for p in app_files()}
    apps = by_name()
    data = apps["chronosml-data"]["source"]
    assert data["path"] == "infrastructure/helm/chronosml-data"
    assert resolve(data["path"], data["helm"]["valueFiles"][0]) == "gitops/envs/local/values-data.yaml"
    assert data["helm"]["fileParameters"] == [{"name": "postgres.initSql", "path": "../../../" + INIT_SQL}]
    for svc in ("producer", "inference-api", "forecaster"):
        spec = apps["chronosml-" + svc]
        assert spec["source"]["path"] == "infrastructure/helm/chronosml-service"
        vf = resolve(spec["source"]["path"], spec["source"]["helm"]["valueFiles"][0])
        assert vf == f"gitops/envs/local/values-{svc}.yaml"
        assert spec["destination"]["namespace"] == "chronosml-app"
    mlops = apps["chronosml-mlops"]
    assert mlops["source"]["path"] == "infrastructure/helm/chronosml-mlops"
    assert resolve(mlops["source"]["path"], mlops["source"]["helm"]["valueFiles"][0]) == "gitops/envs/local/values-mlops.yaml"
    assert mlops["destination"]["namespace"] == "chronosml-mlops"
    sec = apps["chronosml-secrets"]["source"]
    assert sec["path"] == "gitops/secrets" and sec["directory"]["recurse"] is True


def test_sync_waves_order_secrets_data_app():
    def wave(name_file):
        app = load_app(APPS_DIR / name_file)
        return int(app["metadata"]["annotations"]["argocd.argoproj.io/sync-wave"])
    secrets, data = wave("secrets.yaml"), wave("data.yaml")
    apps = [wave(f) for f in ("producer.yaml", "inference-api.yaml", "forecaster.yaml")]
    assert (secrets, data) == (-1, 0)
    assert all(w == 2 for w in apps)
    assert secrets < data < min(apps)
    assert wave("obs.yaml") == wave("obs-config.yaml") == wave("mlops.yaml") == 1
    assert data < 1 < min(apps)


def test_readme_documents_bootstrap_and_manual_verification():
    text = (ARGOCD / "README.md").read_text(encoding="utf-8")
    assert "kubectl apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml" in text
    assert "manual" in text.lower()
