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
