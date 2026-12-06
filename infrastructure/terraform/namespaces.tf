# Same namespaces and labels as infrastructure/k8s/namespaces/namespaces.yaml.
locals {
  namespaces = {
    "chronosml-app" = {
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
    "chronosml-data" = {
      "pod-security.kubernetes.io/enforce" = "baseline"
    }
    "chronosml-mlops" = {
      "pod-security.kubernetes.io/enforce" = "baseline"
    }
    "chronosml-obs" = {
      "pod-security.kubernetes.io/enforce" = "baseline"
    }
    "chronosml-test" = {
      "chronosml.io/environment"           = "test"
      "pod-security.kubernetes.io/enforce" = "restricted"
    }
  }
}

resource "kubernetes_namespace" "chronosml" {
  for_each = local.namespaces

  metadata {
    name = each.key
    labels = merge(
      { "app.kubernetes.io/part-of" = "chronosml" },
      each.value,
    )
  }
}
