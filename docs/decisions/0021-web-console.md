# ADR 0021: Web console

## Status

Proposed

## Decider

All (contract PR required)

## Contract reference

CONTRACT.md sections 1, 3 and 8

## Context

The platform had no interface of its own. Grafana shows measurements, MLflow shows models and the decisions stay in PostgreSQL. Following one transaction, or explaining the platform to someone, needed three tools and SQL.

## Options considered

- Add more Grafana dashboards: no transaction form, no page for one decision, and a second language for the queries.
- Streamlit or a similar tool: quick to write, but a heavy image and little control over the interface.
- A React application: a build chain, a package lock and many dependencies to scan for five pages.
- A small FastAPI service that serves plain HTML, CSS and JavaScript.

## Decision

Proposed: the service `console` (`application/console/`, port 8080, 0.25 CPU / 256 MiB). It uses the same base image and libraries as inference-api. Its only JavaScript dependency is three.js, for the 3D map of the services: one file served by the console itself, without a build step or a CDN.

- It only reads: PostgreSQL connections are read-only, and it has no route that changes the platform.
- `Test a transaction` sends the request to `POST /predict` of inference-api, which does not store it.
- It has no login. It listens on 127.0.0.1 in Compose and is a ClusterIP service in Kubernetes, opened with `kubectl port-forward`.
- New variables: `INFERENCE_URL`, and the optional `LINK_GRAFANA`, `LINK_MLFLOW`, `LINK_PREFECT` and `LINK_ARGOCD`. The others are those of CONTRACT section 3.

## Consequences

- The console is a fifth image to build, scan and sign in CI.
- It uses the PostgreSQL user of the application. A database role limited to `SELECT` would be a stronger protection than a read-only session.
- three.js is copied in the repository, so a new version is a manual change of one file.
- It must not be published on a network without a login in front of it.
- In Compose it belongs to profile `ui` and VictoriaMetrics does not scrape it, so stopping it never raises an alert.

## How to change

Open a PR on docs/CONTRACT.md sections 1, 3 and 8 (version bump and changelog), approved by all three engineers. Then set this ADR to Accepted.
