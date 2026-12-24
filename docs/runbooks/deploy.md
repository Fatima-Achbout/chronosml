# Runbook: deploy

## Purpose

Bring up ChronosML in one of two ways: locally with Docker Compose (first increment, MVP path), or on a local Kind cluster with Terraform, Sealed Secrets and ArgoCD (GitOps path). This runbook is the entry point and links the detailed runbooks: [local-compose.md](local-compose.md), [kind-cluster.md](kind-cluster.md), [gitops-release.md](gitops-release.md) and [secrets.md](secrets.md).

## Prerequisites

Common:

- Run every command from the repository root.
- Never commit `.env` or any real secret value (NF-03).

Compose path:

- Docker with Compose v2 (`docker compose version`), 16 GB RAM recommended, at least 8 GB for Docker Desktop.
- `.env` created from the placeholder file (`Copy-Item .env.example .env` on PowerShell, `cp .env.example .env` on bash).

Kind and ArgoCD path:

- Docker Desktop with at least 12 GB memory (assumption to validate, see [kind-cluster.md](kind-cluster.md)).
- `kind`, `kubectl`, Terraform 1.6 or newer, `kubeseal`, the `argocd` CLI and the `kubectl argo rollouts` plugin.
- The Compose stack stopped (`docker compose down`) to free memory.
- A real `.env` for sealing secrets (not `.env.example`).
- The images published by a CI run on `main` (owner `fatima-achbout`, ADR-0008), including `chronosml-mlflow`.
- The application images (producer, inference-api, forecaster, console) are built from `application/` and the CI gates come from `security/`. A real run on Kind still needs the images pushed to a registry that the cluster can pull from (ADR-0008). For a quick runnable demo use Compose.

## Steps

### Path A: Docker Compose

1. Create `.env` as above.
2. Prepare the real stack once (SYNTHETIC dataset and a model artifact in the volume `chronosml_models`), then start the infrastructure and application services and wait for health:

   ```powershell
   .\infrastructure\scripts\compose.ps1 -Action init
   ```

   ```bash
   docker compose up -d --wait
   ```

   To test the platform alone with the E1 stubs instead (no `init` needed):

   ```bash
   docker compose -f docker-compose.yml -f infrastructure/stubs/compose.stubs.yml up -d --wait
   ```

3. Optional UIs for demos (Grafana, MLflow, Prefect): add `--profile ui`.
4. Helper script for the same actions (Windows PowerShell 5.1, add `-DryRun` to print the commands only):

   ```powershell
   .\infrastructure\scripts\compose.ps1 -Action up -Stubs -Ui
   ```

Details and troubleshooting: [local-compose.md](local-compose.md).

### Path B: Kind, Terraform and ArgoCD

1. Create the cluster and install the add-ons (ArgoCD, Argo Rollouts, KEDA, Sealed Secrets; Chaos Mesh is off by default). Use Terraform or `kind.ps1`, never both on the same cluster name:

   ```bash
   cd infrastructure/terraform
   terraform init
   terraform apply
   cd ../..
   ```

   Alternative without Terraform: `.\infrastructure\scripts\kind.ps1 -Action create` (this creates the cluster and namespaces only, add-ons are not installed by it). See [kind-cluster.md](kind-cluster.md) and `infrastructure/terraform/README.md`.

2. Seal the secrets and commit the files under `gitops/secrets/` (details in [secrets.md](secrets.md)):

   ```powershell
   .\infrastructure\scripts\seal-secrets.ps1 -EnvFile .env -KubeContext kind-chronosml
   git add gitops/secrets
   ```

3. Push the commit so that ArgoCD can read it from the repository, then bootstrap the project and the root application (app of apps, see `gitops/argocd/README.md`):

   ```bash
   kubectl apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml
   ```

4. Let ArgoCD sync the applications defined under `gitops/argocd/apps/`: `chronosml-data`, `chronosml-secrets`, `chronosml-obs`, `chronosml-obs-config`, `chronosml-mlops`, `chronosml-producer`, `chronosml-inference-api`, `chronosml-forecaster` and `chronosml-console`.
5. Upload the dataset that the producer replays. Its pod waits in `Init` until this is done:

   ```powershell
   .\infrastructure\scripts\upload-dataset.ps1 -KubeContext kind-chronosml
   ```

6. A release after the first deploy follows the CI flow of [gitops-release.md](gitops-release.md): CI updates `image.tag` in `gitops/envs/local/values-<service>.yaml` with `infrastructure/scripts/update_image_tag.py`, ArgoCD syncs, Argo Rollouts runs the canary (25, 50, 100 percent). Upgrade and rollback: [upgrade-rollback.md](upgrade-rollback.md).

## Verification

Compose:

```bash
docker compose ps
curl -fsS http://127.0.0.1:8000/health
curl -fsS http://127.0.0.1:8000/ready
```

All services `healthy`, and `/ready` answers 200 with `model_version`. With the stubs the model version is the stub value.

Kind and ArgoCD:

```bash
kubectl --context kind-chronosml get nodes
argocd app list
kubectl argo rollouts get rollout inference-api -n chronosml-app
kubectl get pods -A
```

Expected: 2 nodes `Ready`, every application `Synced` and `Healthy`, the rollout `Healthy`. Then follow [inspect.md](inspect.md) to check logs, dashboards, decisions and the active model.

## Abort or rollback

- Compose: `docker compose down` stops the services and keeps the data. `docker compose down -v` also deletes all data volumes (permanent, see [recover.md](recover.md)).
- Kind and ArgoCD, partial deploy: delete one application with `argocd app delete <name>` only if you understand that its resources are removed, or delete the whole cluster (`terraform destroy`, or `.\infrastructure\scripts\kind.ps1 -Action delete`). Compose volumes are not affected.
- A bad release after the first deploy: use [upgrade-rollback.md](upgrade-rollback.md).

## Evidence

Fill after a real run, never with estimates.

| Item | Value |
|---|---|
| Operator and date (UTC) | `<OPERATOR>`, `<TIMESTAMPS_UTC>` |
| Path used (Compose, stubs or E2 code, Kind) | `<PATH_USED>` |
| `docker compose ps` or `argocd app list` output | `<OUTPUT_REFERENCE>` |
| `/ready` output | `<READY_OUTPUT>` |
| Hardware (CPU, RAM, Docker memory) | `<HARDWARE>` |
