-- ChronosML decision table (CONTRACT.md v1.0, section 6).
-- Owner: Engineer 2. Data is SYNTHETIC (demonstration only).
-- Docker Compose mounts this file as /docker-entrypoint-initdb.d/01-init.sql
-- (runs once on an empty data directory). Kubernetes: chart chronosml-data,
-- value postgres.initSql (ArgoCD fileParameters).
-- Idempotent: every statement uses IF NOT EXISTS, so running it again is safe.
-- Writes must use INSERT ... ON CONFLICT (transaction_id) DO NOTHING.
-- Retention is open (ADR-0006): nothing is deleted.
CREATE TABLE IF NOT EXISTS decisions (
    transaction_id  UUID PRIMARY KEY,
    event_id        UUID             NOT NULL,
    features_ref    TEXT             NOT NULL,  -- e.g. 'kafka:transactions:2:18453' (topic:partition:offset)
    fraud_score     DOUBLE PRECISION NOT NULL CHECK (fraud_score BETWEEN 0 AND 1),
    decision        TEXT             NOT NULL CHECK (decision IN ('fraud','legit')),
    model_version   TEXT             NOT NULL,
    label           SMALLINT         CHECK (label IN (0,1)),  -- NULL if unavailable
    event_timestamp TIMESTAMPTZ      NOT NULL,
    created_at      TIMESTAMPTZ      NOT NULL DEFAULT now()   -- decision timestamp
);
CREATE INDEX IF NOT EXISTS idx_decisions_created_at ON decisions (created_at);
CREATE INDEX IF NOT EXISTS idx_decisions_model_version ON decisions (model_version);
