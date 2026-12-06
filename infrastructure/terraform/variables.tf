variable "cluster_name" {
  description = "Kind cluster name (must match infrastructure/kind/kind-config.yaml)."
  type        = string
  default     = "chronosml"
}

variable "node_image" {
  description = "Pinned kindest/node image (must match infrastructure/kind/kind-config.yaml)."
  type        = string
  default     = "kindest/node:v1.30.8"
}

variable "kubeconfig_path" {
  description = "Where Terraform writes the kubeconfig of the cluster."
  type        = string
  default     = "./chronosml-kubeconfig"
}


variable "enable_argocd" {
  description = "Install ArgoCD (namespace argocd)."
  type        = bool
  default     = true
}

variable "enable_argo_rollouts" {
  description = "Install Argo Rollouts (namespace argo-rollouts)."
  type        = bool
  default     = true
}

variable "enable_keda" {
  description = "Install KEDA (namespace keda)."
  type        = bool
  default     = true
}

variable "enable_sealed_secrets" {
  description = "Install Sealed Secrets (namespace kube-system, ADR-0002)."
  type        = bool
  default     = true
}

variable "enable_chaos_mesh" {
  description = "Install Chaos Mesh (namespace chaos-mesh). Test environment only (ADR-0011)."
  type        = bool
  default     = false
}
