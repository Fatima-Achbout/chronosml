output "kubeconfig_path" {
  description = "Path of the kubeconfig written for the cluster."
  value       = kind_cluster.chronosml.kubeconfig_path
}

output "cluster_endpoint" {
  description = "Kubernetes API server endpoint of the Kind cluster."
  value       = kind_cluster.chronosml.endpoint
}
