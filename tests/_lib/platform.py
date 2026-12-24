"""E1 platform constants shared by later tests (CONTRACT sections 1 and 8, ADR-0011, ADR-0012)."""

NS_APP = "chronosml-app"
NS_DATA = "chronosml-data"
NS_MLOPS = "chronosml-mlops"
NS_OBS = "chronosml-obs"

# Service -> Kubernetes namespace. vmalert is an E1 proposal (ADR-0012), not yet in CONTRACT section 1.
NAMESPACE_OF = {
    "producer": NS_APP,
    "inference-api": NS_APP,
    "forecaster": NS_APP,
    "redpanda": NS_DATA,
    "postgres": NS_DATA,
    "minio": NS_DATA,
    "mlflow": NS_MLOPS,
    "prefect": NS_MLOPS,
    "victoriametrics": NS_OBS,
    "grafana": NS_OBS,
    "vmalert": NS_OBS,
    "console": NS_APP,
}

# Dedicated chaos namespace (ADR-0011, proposed, not in CONTRACT section 8.8 yet).
TEST_NAMESPACE = "chronosml-test"

# Add-on -> namespace.
ADDON_NAMESPACES = {
    "argocd": "argocd",
    "argo-rollouts": "argo-rollouts",
    "keda": "keda",
    "sealed-secrets": "kube-system",
    "chaos-mesh": "chaos-mesh",
}

CUSTOM_SERVICES = ("producer", "inference-api", "forecaster")

# vmalert budget (cpu limit, memory limit MiB), ADR-0012.
VMALERT_BUDGET = (0.1, 128)

# Web interface (ADR-0021, proposed, not in CONTRACT sections 1 and 8 yet): budget and port.
CONSOLE_BUDGET = (0.25, 256)
CONSOLE_PORT = 8080
