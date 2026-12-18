# application/db

Owner: Engineer 2. `init.sql` is the DDL of the `decisions` table, exactly as in [CONTRACT.md](../../docs/CONTRACT.md) section 6 (v1.0): one table and two indexes (`idx_decisions_created_at`, `idx_decisions_model_version`). The data is synthetic.

Every statement uses `IF NOT EXISTS`, so running the file again succeeds and changes nothing.

## Docker Compose

`docker-compose.yml` mounts the file read-only into the `postgres` service as `/docker-entrypoint-initdb.d/01-init.sql`. It runs after `00-create-databases.sql` (`infrastructure/compose/postgres-init/`), once, on an empty data volume. Changing the file does not alter an existing database. To apply it to a fresh database, run `docker compose down -v` first (this deletes all data volumes). The stub override `infrastructure/stubs/compose.stubs.yml` mounts `tests/fixtures/db/init.sql` instead.

## Kubernetes

The Helm chart `infrastructure/helm/chronosml-data` requires the value `postgres.initSql` and stores it as key `01-init.sql` in the ConfigMap `postgres-init`, mounted on `/docker-entrypoint-initdb.d`. The ArgoCD application `gitops/argocd/apps/data.yaml` fills the value from this file with Helm `fileParameters` (`path: ../../../application/db/init.sql`). The same once-on-empty-volume rule applies.

## Writes and retention

Writers must be idempotent, so redelivered events create no duplicates:

```sql
INSERT INTO decisions (transaction_id, event_id, features_ref, fraud_score, decision,
                       model_version, label, event_timestamp)
VALUES (...)
ON CONFLICT (transaction_id) DO NOTHING;
```

Retention is open ([ADR-0006](../../docs/decisions/0006-decision-table-retention.md)). Until it is decided, nothing is deleted.

## Test

`python -m pytest tests/app/test_t053_init_sql.py` compares the statements with CONTRACT section 6 and `tests/fixtures/db/init.sql`. The live tests start a pinned PostgreSQL container and check columns, indexes, constraints, `ON CONFLICT` and a second run of the file.
