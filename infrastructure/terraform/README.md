# Terraform: local Kind cluster and namespaces

Creates the same environment as `infrastructure/kind/kind-config.yaml` and
`infrastructure/k8s/namespaces/namespaces.yaml` (ADR-0001, ADR-0009):
the Kind cluster `chronosml` (1 control-plane + 1 worker, `kindest/node:v1.30.8`)
and the five `chronosml-*` namespaces with their labels.

Use either this module or `infrastructure/scripts/kind.ps1`, not both on the same cluster name.

## Prerequisites

Terraform >= 1.6, Docker running, and Kind-compatible resources (see `docs/runbooks/kind-cluster.md`).

## Commands

Run from `infrastructure/terraform/`:

```bash
terraform init
terraform plan
terraform apply      # manual step: creates the cluster
terraform destroy    # removes the cluster and namespaces
```

Variables (`variables.tf`): `cluster_name`, `node_image`, `kubeconfig_path`.
Override with `-var node_image=kindest/node:v1.30.8`.

Outputs: `kubeconfig_path`, `cluster_endpoint`.

## State

State is local only (no remote backend). `*.tfstate*`, `.terraform/` and `crash.log`
are ignored by the `.gitignore` in this folder and must never be committed.
State can contain cluster credentials.

## Static checks

`python -m pytest tests/static/test_t017_terraform.py` runs `terraform fmt -check`,
`init -backend=false` and `validate` in a pinned container. It never creates a cluster.
