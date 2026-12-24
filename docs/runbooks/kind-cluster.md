# Runbook: local Kind cluster

Local Kubernetes cluster for ChronosML (ADR-0001, proposed: Kind, 1 control-plane + 1 worker). Creation is a manual step. Nothing in this repository creates the cluster automatically, and no value below has been measured yet.

Files:

- `infrastructure/kind/kind-config.yaml`: cluster `chronosml`, node image `kindest/node:v1.30.8` (Kubernetes 1.30.x).
- `infrastructure/k8s/namespaces/namespaces.yaml`: namespaces `chronosml-app`, `chronosml-data`, `chronosml-mlops`, `chronosml-obs` (CONTRACT section 8 rule 8) and `chronosml-test` (ADR-0011, proposed). All carry `app.kubernetes.io/part-of=chronosml`. Pod Security `enforce=restricted` on `chronosml-app` and `chronosml-test`, `baseline` on the others. `chronosml-test` also has `chronosml.io/environment=test`.
- `infrastructure/scripts/kind.ps1`: helper for create, delete and status.

## Prerequisites

- Docker Desktop (or another Docker engine) running.
- Docker Desktop memory of at least 12 GB on a 16 GB laptop. This is an assumption to validate (see Evidence); the rest is left for the host OS.
- `kind` installed (for example `winget install Kubernetes.kind`, or see https://kind.sigs.k8s.io/docs/user/quick-start/#installation).
- `kubectl` installed, within one minor version of 1.30.
- Windows PowerShell 5.1 or newer to run `kind.ps1`.
- Stop the Compose stack before creating the cluster to free memory (`docker compose down`).

## Resource requirements

| Item | Budget | Source |
|---|---|---|
| ChronosML workloads (4 inference replicas) | about 8.6 GiB memory limits | CONTRACT section 8 |
| Kind nodes, kubelet and system pods | to be measured | Evidence section |
| ArgoCD | CPU limit 1150m, memory limit 1344 MiB | `infrastructure/terraform/values/argocd.yaml` |
| Argo Rollouts | CPU limit 150m, memory limit 192 MiB | `infrastructure/terraform/values/argo-rollouts.yaml` |
| KEDA | CPU limit 600m, memory limit 448 MiB | `infrastructure/terraform/values/keda.yaml` |
| Sealed Secrets | CPU limit 100m, memory limit 128 MiB | `infrastructure/terraform/values/sealed-secrets.yaml` |
| Chaos Mesh (off by default) | CPU limit 700m, memory limit 640 MiB | `infrastructure/terraform/values/chaos-mesh.yaml` |
| Add-ons total | CPU limit 2700m, memory limit 2752 MiB | Sum of the five rows above |
| vmalert (ADR-0012, proposed) | memory limit 128 MiB | ADR-0012 |
| Docker Desktop allocation | at least 12 GB (assumption to validate) | This runbook |

Add-on limits are the sum of every `resources.limits` block in the values file, including components that are disabled by default (ArgoCD dex and notifications are disabled and have no entry; Argo Rollouts dashboard and Chaos Mesh dashboard are counted although off). The total is a worst case, not a measurement. Add-ons are installed by `infrastructure/terraform/addons.tf` with the `enable_argocd`, `enable_argo_rollouts`, `enable_keda`, `enable_sealed_secrets` and `enable_chaos_mesh` variables (Chaos Mesh defaults to false). Chaos Mesh only acts on namespaces annotated `chaos-mesh.org/inject=enabled`; annotate `chronosml-test` manually after installing it (`kubectl annotate ns chronosml-test chaos-mesh.org/inject=enabled`).

Deploy components progressively and disable heavy UIs outside demos (project.txt section 3).

## Create

From the repository root:

```powershell
.\infrastructure\scripts\kind.ps1 -Action create -DryRun   # print the commands only
.\infrastructure\scripts\kind.ps1 -Action create
```

The script runs:

```bash
kind create cluster --config infrastructure/kind/kind-config.yaml
kubectl --context kind-chronosml apply -f infrastructure/k8s/namespaces/namespaces.yaml
```

## Verify

```powershell
.\infrastructure\scripts\kind.ps1 -Action status
```

Expected: cluster `chronosml` listed, 2 nodes in `Ready` state, 5 namespaces with the label `app.kubernetes.io/part-of=chronosml`. Also check the labels:

```bash
kubectl --context kind-chronosml get ns -L pod-security.kubernetes.io/enforce,chronosml.io/environment
kubectl --context kind-chronosml version
```

## Delete

```powershell
.\infrastructure\scripts\kind.ps1 -Action delete
```

This removes the cluster and everything deployed in it. The Compose volumes are not affected.

## Troubleshooting

- `kind` or `kubectl` not found: install it and reopen the terminal so PATH is refreshed.
- `Cannot connect to the Docker daemon`: start Docker Desktop and retry.
- Cluster creation hangs or nodes stay `NotReady`: raise Docker Desktop memory, delete the cluster and recreate it.
- Pods killed with `OOMKilled`: lower the number of simultaneous components or inference replicas.
- Image pull failure for `kindest/node`: check network access and that the tag exists on Docker Hub.
- `terraform destroy` waits several minutes on KEDA: a ScaledObject still has a finalizer and its operator is gone. In another terminal, run `kubectl patch scaledobject inference-api -n chronosml-app --type=merge -p '{"metadata":{"finalizers":null}}'`. Deleting the ArgoCD applications before the destroy avoids it.
- `cluster already exists`: run `-Action delete` first.
- `terraform apply` fails with `no cached repo found`: a Helm repository of your own configuration has no cache any more. Run `helm repo update`, or set `HELM_REPOSITORY_CONFIG` and `HELM_REPOSITORY_CACHE` to empty temporary paths for this command.
- Argo Rollouts, KEDA or `kube-scheduler` restart during the first minutes: the images are being downloaded and the API server answers slowly. On a machine with 7.6 GiB for Docker everything was stable after about 10 minutes.
- Wrong cluster targeted: the script always passes `--context kind-chronosml`.
- A pod is rejected in `chronosml-app` or `chronosml-test`: these namespaces enforce Pod Security `restricted` (non-root, no privilege escalation, dropped capabilities, seccomp RuntimeDefault).

## Evidence

To be filled manually after a real run. Do not fill with estimates.

| Item | Value |
|---|---|
| Date and time (UTC) | `<placeholder>` |
| Host (CPU, RAM) and Docker Desktop memory | `<placeholder>` |
| Node count (`kubectl get nodes`) | `<placeholder>` |
| `kubectl version` output | `<placeholder>` |
| Namespaces output | `<placeholder>` |
| Idle memory used by the cluster | `<placeholder>` |
