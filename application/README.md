# application/

Owner: Engineer 2 (ML / MLOps / AIOps). See section 10 of [docs/CONTRACT.md](../docs/CONTRACT.md).

## Purpose

The fraud application: transaction producer, inference API and forecaster, plus the shared event schemas and the database schema. All data used here is synthetic (simulated transactions, no real banking data). Until the real services land, the Engineer 1 stubs in `infrastructure/stubs/` stand in for them.

## Planned layout

Each service has its own folder and Dockerfile (CONTRACT section 8, rule 1) with a unique Python package name:

| Path | Python package | Content |
|---|---|---|
| `application/producer/` | `chronos_producer` | Transaction producer |
| `application/inference-api/` | `chronos_inference` | FastAPI inference service |
| `application/forecaster/` | `chronos_forecaster` | Load forecaster |
| `application/console/` | `chronos_console` | Web interface: live view, decisions, transaction test, model, platform |
| `application/schemas/` | | Versioned event and API schemas |
| `application/db/` | | `init.sql` and migrations |
| `application/perf/` | | Latency and throughput measurement scripts |

Each service folder holds a `Dockerfile` (`python:3.12-slim-bookworm`, `USER 10001`), a `.dockerignore`, a `requirements.txt` with `==` pins and its own README.

## Status

Every folder of the table is filled. The README of each service explains how to run and test it.
