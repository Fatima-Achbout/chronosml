# Local Kind cluster mirroring infrastructure/kind/kind-config.yaml
# (ADR-0001, ADR-0009): 1 control-plane + 1 worker, same pinned node image.
resource "kind_cluster" "chronosml" {
  name            = var.cluster_name
  node_image      = var.node_image
  kubeconfig_path = var.kubeconfig_path
  wait_for_ready  = true

  kind_config {
    kind        = "Cluster"
    api_version = "kind.x-k8s.io/v1alpha4"

    node {
      role  = "control-plane"
      image = var.node_image
    }

    node {
      role  = "worker"
      image = var.node_image
    }
  }
}

provider "kubernetes" {
  host                   = kind_cluster.chronosml.endpoint
  client_certificate     = kind_cluster.chronosml.client_certificate
  client_key             = kind_cluster.chronosml.client_key
  cluster_ca_certificate = kind_cluster.chronosml.cluster_ca_certificate
}
