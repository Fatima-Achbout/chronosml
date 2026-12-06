# chronosml-data chart

Owner: Engineer 1. Deploys the data dependencies of ChronosML into the namespace `chronosml-data`: Redpanda, PostgreSQL and MinIO (CONTRACT sections 1, 5, 6, 7, 8). Static checks only: nothing here was run on a live cluster (see the manual step at the end).

## Content

| Object | Name | Ports | Notes |
|---|---|---|---|
| StatefulSet + Service | `redpanda` | 9092 (Kafka), 9644 (admin) | single node, PVC |
| StatefulSet + Service | `postgres` | 5432 | PVC, init scripts from ConfigMap `postgres-init` |
| StatefulSet + Service | `minio` | 9000 (S3), 9001 (console) | PVC |
| Job (hook) | `redpanda-init-topics` | | creates `transactions` and `transactions.dlq` (3 partitions, replication 1) |
| Job (hook) | `minio-init-buckets` | | creates buckets `mlflow` and `data` |

The hooks run on `post-install` and `post-upgrade`, wait for the service (up to `initJob.retries` x 5 s) and are idempotent ("already exists" is not an error). ArgoCD runs them as PostSync hooks.

## PostgreSQL initialisation

ConfigMap `postgres-init` is mounted on `/docker-entrypoint-initdb.d` and holds:

- `00-create-databases.sql`: creates the databases `mlflow` and `prefect` (value `postgres.extraDatabases`), same SQL as Compose.
- `01-init.sql`: built from the **required** value `postgres.initSql`. Rendering without it fails with an explicit message.

The scripts run once, on an empty data volume (image behaviour). Changing the DDL later does not alter an existing database.

The real DDL is Engineer 2's `application/db/init.sql`. ArgoCD passes it with Helm `fileParameters`:

```yaml
source:
  helm:
    fileParameters:
      - name: postgres.initSql
        path: application/db/init.sql
```

The tests use the stub `tests/fixtures/db/init.sql`:

```bash
helm template data infrastructure/helm/chronosml-data -n chronosml-data \
  -f gitops/envs/local/values-data.yaml \
  --set-file postgres.initSql=tests/fixtures/db/init.sql
```

## Secrets

The chart never renders a Secret. Two existing Secrets must exist in `chronosml-data` (sealed in Git by the Sealed Secrets work):

| Secret (value) | Keys |
|---|---|
| `chronosml-postgres` (`postgres.existingSecret`) | `POSTGRES_USER`, `POSTGRES_PASSWORD` |
| `chronosml-minio` (`minio.existingSecret`) | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` (used as MinIO root user and password, as in Compose) |

Assumption (E1): the key names reuse the CONTRACT section 3 variable names. Keep them in sync with the sealed secrets.

## Images, resources, probes

- Images are pinned and identical to `docker-compose.yml` (checked by the test). The hook Jobs reuse the Redpanda image and the Compose `minio-init` image.
- Limits equal the CONTRACT section 8 budget: redpanda 1 CPU / 1 GiB, postgres 0.5 CPU / 512 MiB, minio 0.5 CPU / 512 MiB. Requests are lower. The hook Jobs have small limits outside the budget, like the Compose init services.
- Probes follow `docs/conventions/runtime-conventions.md`: `rpk cluster health` (exec), `pg_isready` (exec), MinIO `/minio/health/live` and `/minio/health/ready` on 9000.
- Redpanda advertises `redpanda.chronosml-data.svc.cluster.local:9092` (value `redpanda.advertisedHost`) so clients in `chronosml-app` can connect.

## Persistence (assumption)

CONTRACT does not define volume sizes. Defaults (values comments): redpanda 5Gi, postgres 5Gi, minio 10Gi, default StorageClass (`persistence.storageClassName` to change). Adjust for longer demos.

## Security context and exceptions

All pods: `runAsNonRoot`, seccomp `RuntimeDefault`, no privilege escalation, all capabilities dropped, no ServiceAccount token.

| Workload | User | Exception |
|---|---|---|
| redpanda | uid 101 (image user `redpanda`) | root filesystem is writable (rpk writes its config at start) |
| postgres | uid 70 (official `postgres:16-alpine` user, not 10001) | root filesystem is writable (socket and run directories) |
| minio | uid 10001 | root filesystem is writable; the uid is not verified against the pinned community image |
| hook Jobs | 101 (topics), 10001 (buckets) | read-only root filesystem with `/tmp` emptyDir |

The uids and writable paths above come from the usual behaviour of these images and are not verified on a cluster.

## Manual verification on a cluster (not run here)

After `kind` cluster creation and the Secrets, sync through ArgoCD (or `helm upgrade --install`) and record the evidence in the PR:

1. `kubectl -n chronosml-data get pods,pvc` shows 3 Running pods, Bound PVCs.
2. `kubectl -n chronosml-data exec redpanda-0 -- rpk topic list` shows both topics with 3 partitions.
3. `kubectl -n chronosml-data logs job/minio-init-buckets` (or the Job events) shows buckets `mlflow` and `data`.
4. `kubectl -n chronosml-data exec postgres-0 -- psql -U <user> -d chronosml -c '\dt'` shows `decisions`; `\l` shows `mlflow` and `prefect`.

Evidence: _to be filled after the real run._
