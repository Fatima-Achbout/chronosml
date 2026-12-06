-- STUB - replace with Engineer 2/3 deliverable (CONTRACT.md section 10)
-- Copy of the SQL in docs/CONTRACT.md section 6. E2 owns application/db/init.sql.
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
