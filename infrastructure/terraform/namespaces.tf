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

# Chaos Mesh only injects faults into namespaces carrying this annotation (ADR-0011).
# Only chronosml-test gets it.
locals {
  chaos_namespace         = "chronosml-test"
  chaos_inject_annotation = "chaos-mesh.org/inject"
}

resource "kubernetes_namespace" "chronosml" {
  for_each = local.namespaces

  metadata {
    name = each.key
    annotations = each.key == local.chaos_namespace ? {
      (local.chaos_inject_annotation) = "enabled"
    } : {}
    labels = merge(
      { "app.kubernetes.io/part-of" = "chronosml" },
      each.value,
    )
  }
}
