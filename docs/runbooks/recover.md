# Runbook: recover

## Purpose

Recover ChronosML from the common failures: a crashing pod, a damaged data volume (Redpanda, PostgreSQL, MinIO), a consumer lag backlog, invalid events in the dead-letter topic, sealed secrets that cannot be decrypted, a lost cluster, and a dirty Compose environment. Release problems are handled by [upgrade-rollback.md](upgrade-rollback.md). To find out what is wrong first, use [inspect.md](inspect.md).

## Prerequisites

- Read [inspect.md](inspect.md) and capture the current state (logs, `docker compose ps`, `kubectl get pods -A`) before changing anything. Logs and volumes are the evidence.
- Compose: Docker Compose v2, `.env` present. Kubernetes: `kubectl` pointing at `kind-chronosml`, `argocd` CLI.
- Steps that touch the decisions table, the producer or the model use the Engineer 2 code (`application/db/init.sql`, `application/producer`, `models/`). Sealing and signing policy come from Engineer 3 (`security/`, see `security/cosign/SIGNING.md`). Backups and restores are manual and have not been rehearsed.
- Decide who may delete data. A volume deletion cannot be undone. The Compose volumes are `chronosml_postgres-data`, `chronosml_redpanda-data` and `chronosml_minio-data` (plus VictoriaMetrics and Grafana volumes).

## Steps

### 1. Pod or container crash

Compose:

```bash
docker compose ps
docker compose logs --tail 200 <service>
docker compose restart <service>
```

Kubernetes:

```bash
kubectl get pods -A
kubectl describe pod <pod> -n <namespace>
kubectl logs <pod> -n <namespace> --previous
```

Read the reason before restarting: `OOMKilled` means a memory limit is too low or too many components run (see [kind-cluster.md](kind-cluster.md), Troubleshooting). A pod rejected at admission in `chronosml-app` violates Pod Security `restricted`. A pod in `CrashLoopBackOff` right after a release is a release problem: the canary aborts on its own, see [upgrade-rollback.md](upgrade-rollback.md). To restart a Deployment or StatefulSet on purpose:

```bash
kubectl rollout restart deployment/<name> -n <namespace>
kubectl rollout restart statefulset/<name> -n chronosml-data
```

### 2. Redpanda data volume

Symptoms: `redpanda` unhealthy, topics missing, consumers cannot join. Check first:

```bash
docker compose exec redpanda rpk cluster health
docker compose exec redpanda rpk topic list
```

Kubernetes: `kubectl exec -n chronosml-data redpanda-0 -- rpk cluster health`.

- A restart is enough when the volume is intact: events already in the topics are kept.
- If the volume is lost or corrupted, the topics and all unconsumed events are lost. Decisions already written to PostgreSQL are not affected. Recreate the empty topics. Compose: `docker compose up -d redpanda-init` (the one-shot service `redpanda-init` creates `transactions` and `transactions.dlq`). Kubernetes: ArgoCD runs the hook Job `redpanda-init-topics` after a sync (`argocd app sync chronosml-data`).
- Warning, to delete the Compose volume (permanent): `docker compose stop redpanda`, `docker compose rm -f redpanda`, `docker volume rm chronosml_redpanda-data`, then `docker compose up -d --wait`.

### 3. PostgreSQL data volume

Symptoms: `/ready` answers 503 with `"postgres":"fail"`, `pg_isready` fails, `postgres` unhealthy.

```bash
docker compose logs --tail 200 postgres
docker compose exec postgres sh -c 'pg_isready -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
```

Kubernetes: `kubectl logs -n chronosml-data statefulset/postgres --tail 200` and `kubectl get pvc -n chronosml-data`.

- The init scripts run only on an empty data directory. A changed script needs a new volume.
- The decisions table is the audit trail (NF-05) and the retention policy is open (CONTRACT section 6), so nothing is deleted by design. Deleting the volume destroys the audit trail. Take a dump before any destructive step, if the database still starts:

  ```bash
  docker compose exec postgres sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB"' > chronosml-backup.sql
  ```

  Store the dump outside the repository (it is simulated data, but keep it out of Git).
- If the volume cannot be repaired: stop the service, remove the volume `chronosml_postgres-data` (Compose) or the PVC of `postgres-0` and the pod (Kubernetes), start it again so the init scripts recreate the empty tables, then restore the dump with `psql` if you have one. Without a dump, the history is gone.

### 4. MinIO data volume

MinIO holds datasets, models and MLflow artifacts (E2 content).

```bash
docker compose exec minio curl -fsS http://localhost:9000/minio/health/live
docker compose logs --tail 200 minio
```

Kubernetes: `kubectl logs -n chronosml-data statefulset/minio --tail 200`.

- A restart keeps the data when the volume is intact.
- If the volume is lost, buckets and objects are lost, including model artifacts. The buckets are recreated empty (Compose: `docker compose up -d minio-init`, Kubernetes: the hook Job `minio-init-buckets` on an ArgoCD sync). Content must be restored by Engineer 2 (model artifacts from MLflow history or retraining with `models/training/train.py` or the retraining flow in `mlops/flows/`, datasets from the versioned source: `mlops/dvc/README.md`, or regenerated with `data/generate_dataset.py`; on Compose `compose.ps1 -Action init` seeds the model volume again). Do not change the MLflow alias yourself ([upgrade-rollback.md](upgrade-rollback.md), section "Model rollback"). This restore path is owned by Engineer 2 and has not been rehearsed.
- Credentials are kept inside the MinIO data volume as well as in the secret ([secrets.md](secrets.md), Rotate).

### 5. Consumer lag backlog

Symptoms: alert `ConsumerLagHigh`, the dashboard with uid `chronosml-autoscaling` shows growing lag. Inspect the consumer group (`KAFKA_CONSUMER_GROUP` is `inference-api`):

```bash
docker compose exec redpanda rpk group describe inference-api
```

Kubernetes: `kubectl exec -n chronosml-data redpanda-0 -- rpk group describe inference-api`.

1. Check that `inference-api` runs and is ready (`/ready`). A dependency down (PostgreSQL, Redpanda) stops consumption: fix it first (sections 2 and 3).
2. On Kubernetes, check that KEDA reacts ([scale.md](scale.md)): the lag trigger should add replicas up to 4. At the maximum, the backlog drains at the pace of 4 replicas.
3. If the producer outruns the capacity, lower `PRODUCER_RATE_EPS` (CONTRACT section 3) and restart the producer, or stop it: `docker compose stop producer`.
4. Do not reset or delete consumer offsets to "clear" a backlog. Events skipped that way are never scored or stored.
5. The lag returns below the alert threshold (1000) when the backlog is consumed. Time to drain is a measurement: record it, do not estimate it.

### 6. Dead-letter queue inspection

Invalid events are routed to `transactions.dlq` (alert `DeadLetterEventsIncreasing`). Read a few without changing offsets of the main group:

```bash
docker compose exec redpanda rpk topic consume transactions.dlq -n 5
```

Kubernetes: `kubectl exec -n chronosml-data redpanda-0 -- rpk topic consume transactions.dlq -n 5`.

Check the `source` field: `poisoned-test` and `drift-injection` are expected during the demonstration scenarios. Anything else points at a producer or schema bug owned by E2 (`application/producer`, `application/schemas`). The events stay in the topic. Replaying them is an E2 decision, not an operations step.

### 7. Sealed secret that cannot be decrypted

Symptom: `kubectl get sealedsecrets -A` reports a failed sync, or pods stay in `CreateContainerConfigError` because a `Secret` is missing. The sealing key belongs to the cluster, so after a new cluster the old sealed files are useless.

1. Confirm the controller runs: `kubectl get pods -n kube-system -l app.kubernetes.io/name=sealed-secrets`.
2. Re-seal against the current cluster from your local `.env` (never the example file):

   ```powershell
   .\infrastructure\scripts\seal-secrets.ps1 -EnvFile .env -KubeContext kind-chronosml
   git add gitops/secrets
   ```

3. Commit, push, let ArgoCD sync `chronosml-secrets`, then restart the workloads that read the secret (see [secrets.md](secrets.md), Rotate).
4. A leaked value is a different procedure: [secrets.md](secrets.md), section "If a secret leaked".

### 8. Recreate the cluster from Terraform and GitOps

Use when the Kind cluster is lost or beyond repair. All state in the cluster is lost, including the data volumes, so apply sections 2 to 4 for what must be restored. Git holds the desired state, so the platform itself is rebuilt from it.

1. Remove what is left of the old cluster (it deletes everything inside): `terraform destroy` in `infrastructure/terraform`, or `.\infrastructure\scripts\kind.ps1 -Action delete`.
2. Create the cluster and add-ons again:

   ```bash
   cd infrastructure/terraform
   terraform init
   terraform apply
   cd ../..
   ```

3. Re-seal and commit the secrets (section 7), push.
4. Bootstrap ArgoCD again and wait for the applications to sync:

   ```bash
   kubectl apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml
   argocd app list
   ```

5. Check with [inspect.md](inspect.md). The image tags in `gitops/envs/local/` are deployed again as committed, so the cluster returns to the last released versions. Model artifacts and decisions must be restored separately (sections 3 and 4).

The full sequence is in [deploy.md](deploy.md) and [upgrade-rollback.md](upgrade-rollback.md), section "Clean deploy".

### 9. Compose reset

Warning: permanent. Use it only when a clean state is wanted or a volume is beyond repair. It deletes PostgreSQL, Redpanda, MinIO, VictoriaMetrics and Grafana data.

```bash
docker compose down -v --remove-orphans
docker compose up -d --wait
```

Helper script, refuses to run without `-Force`:

```powershell
.\infrastructure\scripts\compose.ps1 -Action reset -Force
```

Details: [local-compose.md](local-compose.md). Back up first (section 3) if the decisions matter.

## Verification

- The affected component is `healthy` (`docker compose ps`) or `Running` and `Ready` (`kubectl get pods -A`).
- `/ready` answers 200 and `model_version` is the expected one ([inspect.md](inspect.md), section 7).
- `rpk topic list` shows `transactions` and `transactions.dlq`.
- The decisions query of [inspect.md](inspect.md) returns rows, and the count grows while the producer runs.
- Consumer lag falls, and no alert listed in [inspect.md](inspect.md) fires without a known reason.
- On Kubernetes, `argocd app list` shows every application `Synced` and `Healthy`.

## Abort or rollback

- Before any deletion, stop and ask: the steps with a warning cannot be undone. The only safe copy is a dump taken earlier.
- A restart that makes things worse: restore from the last dump or Git state, do not retry in a loop.
- A wrong Git change made during recovery: revert the commit and let ArgoCD sync, or use [upgrade-rollback.md](upgrade-rollback.md).
- If the problem is outside Engineer 1's area (model, schema, producer, security checks), hand over to Engineer 2 or Engineer 3 with the captured logs.

## Evidence

Fill after a real recovery. Do not fill with estimates.

| Item | Value |
|---|---|
| Operator and time (UTC) | `<OPERATOR>`, `<TIMESTAMPS_UTC>` |
| Failure observed (alert, symptom) | `<SYMPTOM>` |
| Logs and status captured before the action | `<LOG_REFERENCE>` |
| Section applied and commands run | `<COMMANDS_RUN>` |
| Backup taken (location outside Git) | `<BACKUP_LOCATION>` |
| Data lost, if any | `<DATA_LOST>` |
| Time to recover (measured) | `<MEASURED_DURATION>` |
