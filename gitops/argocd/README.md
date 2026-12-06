# gitops/argocd/

ArgoCD configuration for ChronosML (Engineer 1).

| File | Content |
|---|---|
| `project.yaml` | AppProject `chronosml`: one source repo, the five `chronosml-*` namespaces plus `argocd` (needed by the root app), no cluster-scoped resources (namespaces are created by Terraform). |
| `root.yaml` | App-of-apps `chronosml-root`, which syncs `gitops/argocd/apps`. |
| `apps/secrets.yaml` | `gitops/secrets` (SealedSecrets), sync-wave -1. |
| `apps/data.yaml` | Chart `chronosml-data`, sync-wave 0. `postgres.initSql` comes from `application/db/init.sql` (Engineer 2 deliverable) through helm `fileParameters`. |
| `apps/producer.yaml`, `apps/inference-api.yaml`, `apps/forecaster.yaml` | Chart `chronosml-service` with the values files of `gitops/envs/local/`, namespace `chronosml-app`, sync-wave 2. |

All Applications use project `chronosml`, `targetRevision: main`, automated sync with prune and self-heal, `CreateNamespace=false` and `revisionHistoryLimit: 10` (rollback history).

## Placeholder

The repository URL is `https://github.com/CHANGE_ME_OWNER/chronosml.git` until the owner is known (ADR-0008). Replace it in this folder with a single search and replace.

## Bootstrap

Prerequisites: the cluster from `infrastructure/terraform` with ArgoCD installed, the namespaces created, and the SealedSecrets generated and committed (`docs/runbooks/secrets.md`).

```bash
kubectl apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml
```

The root application then creates the other Applications. Sync order: secrets (-1), data (0), services (2).

## Verification

Only static checks run in CI (`tests/static/test_t024_argocd.py`). Live synchronization has not been verified by automated tests and is a manual step.

Manual check on a running cluster:

```bash
kubectl -n argocd get applications
```

Expected: all Applications `Synced` and `Healthy`. Evidence (date, ArgoCD version, output): _to be recorded_.
