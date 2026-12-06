-- ChronosML - extra PostgreSQL databases (CONTRACT section 7; E1 runtime).
-- Runs once, on an empty data directory, as POSTGRES_USER (docker-entrypoint-initdb.d).
-- The application database (POSTGRES_DB) is created by the image itself; 01-init.sql fills it.
-- CREATE DATABASE cannot run inside a function, so \gexec runs each statement only if missing.
SELECT format('CREATE DATABASE %I OWNER %I', 'mlflow', current_user)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'mlflow')\gexec

SELECT format('CREATE DATABASE %I OWNER %I', 'prefect', current_user)
WHERE NOT EXISTS (SELECT 1 FROM pg_database WHERE datname = 'prefect')\gexec
