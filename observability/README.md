# observability/

## Purpose

Metrics, dashboards and alerts (VictoriaMetrics, Grafana, alert rules).

## Owner

Engineer 1 (Platform/DevOps).

## Contributions

Engineer 2 and Engineer 3 contribute to this folder via pull request reviewed by Engineer 1 (docs/CONTRACT.md section 10).

## Files

| File | Content |
|---|---|
| `victoriametrics/scrape-compose.yml` | Prometheus-format scrape config for Docker Compose. Global interval 15 s (CONTRACT section 4). |

`docker-compose.yml` mounts `scrape-compose.yml` read-only into the `victoriametrics` service and starts it with `-promscrape.config`, `-retentionPeriod=15d` (ADR-0014) and `-storageDataPath` on the `vm-data` volume.

Scrape jobs (each target has a `service` label equal to the contract service name):

| Job | Target | Path |
|---|---|---|
| `producer` | `producer:8001` | `/metrics` |
| `inference-api` | `inference-api:8000` | `/metrics` |
| `forecaster` | `forecaster:8002` | `/metrics` |
| `redpanda` | `redpanda:9644` | `/public_metrics` |
| `minio` | `minio:9000` | `/minio/v2/metrics/cluster` (needs `MINIO_PROMETHEUS_AUTH_TYPE=public`, set on the `minio` service) |
| `victoriametrics` | `victoriametrics:8428` | `/metrics` |
| `grafana` | `grafana:3000` | `/metrics` (Grafana runs only with profile `ui`, so its target is down otherwise) |

Open item: PostgreSQL has no exporter in the contract, so it is not scraped.

Check the file with the pinned image: `-promscrape.config=<file> -dryRun` (see `tests/static/test_t027_scrape_config.py`). Inspect targets at http://localhost:8428/targets.
