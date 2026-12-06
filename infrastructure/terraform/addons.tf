# Platform add-ons installed with Helm (project.txt sections 4 and 11).
# Each add-on has a pinned chart version, its own namespace, an enable_* toggle
# for staged deployment and a values file with CPU/memory requests and limits.
provider "helm" {
  kubernetes {
    host                   = kind_cluster.chronosml.endpoint
    client_certificate     = kind_cluster.chronosml.client_certificate
    client_key             = kind_cluster.chronosml.client_key
    cluster_ca_certificate = kind_cluster.chronosml.cluster_ca_certificate
  }
}

resource "helm_release" "argocd" {
  count = var.enable_argocd ? 1 : 0

  name             = "argo-cd"
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-cd"
  version          = "7.7.11"
  namespace        = "argocd"
  create_namespace = true
  timeout          = 600
  values           = [file("${path.module}/values/argocd.yaml")]

  depends_on = [kubernetes_namespace.chronosml]
}

resource "helm_release" "argo_rollouts" {
  count = var.enable_argo_rollouts ? 1 : 0

  name             = "argo-rollouts"
  repository       = "https://argoproj.github.io/argo-helm"
  chart            = "argo-rollouts"
  version          = "2.38.0"
  namespace        = "argo-rollouts"
  create_namespace = true
  timeout          = 600
  values           = [file("${path.module}/values/argo-rollouts.yaml")]

  depends_on = [kubernetes_namespace.chronosml]
}

resource "helm_release" "keda" {
  count = var.enable_keda ? 1 : 0

  name             = "keda"
  repository       = "https://kedacore.github.io/charts"
  chart            = "keda"
  version          = "2.16.1"
  namespace        = "keda"
  create_namespace = true
  timeout          = 600
  values           = [file("${path.module}/values/keda.yaml")]

  depends_on = [kubernetes_namespace.chronosml]
}

# Sealed Secrets in kube-system (ADR-0002); kube-system already exists.
resource "helm_release" "sealed_secrets" {
  count = var.enable_sealed_secrets ? 1 : 0

  name       = "sealed-secrets"
  repository = "https://bitnami-labs.github.io/sealed-secrets"
  chart      = "sealed-secrets"
  version    = "2.17.1"
  namespace  = "kube-system"
  timeout    = 600
  values     = [file("${path.module}/values/sealed-secrets.yaml")]

  depends_on = [kubernetes_namespace.chronosml]
}

# Chaos Mesh is off by default (ADR-0011): test environment only.
resource "helm_release" "chaos_mesh" {
  count = var.enable_chaos_mesh ? 1 : 0

  name             = "chaos-mesh"
  repository       = "https://charts.chaos-mesh.org"
  chart            = "chaos-mesh"
  version          = "2.7.0"
  namespace        = "chaos-mesh"
  create_namespace = true
  timeout          = 600
  values           = [file("${path.module}/values/chaos-mesh.yaml")]

  depends_on = [kubernetes_namespace.chronosml]
}
