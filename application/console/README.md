# console

The web interface of ChronosML (port 8080, [ADR-0021](../../docs/decisions/0021-web-console.md)). It is in French and in English, with a light and a dark mode, and works on a phone.

| Section | Pages |
|---|---|
| Overview | Transactions, frauds flagged and caught, state of each part, frauds over time, latest frauds, a live 3D map of the services, traffic and scores |
| Fraud Detection | Live Transactions (score of each transaction, measured and forecast rate), Test Transaction (score, profile of the transaction, tests of the visit), Decision History (filters, search, detail, CSV) |
| Machine Learning | Model Performance (decisions against the truth, threshold simulator, distribution of the scores), Model Versions, Drift Monitoring (strength of the change by variable) |
| Infrastructure | Service Health (3D map and availability), Predictive Scaling (traffic, forecast, copies, waiting transactions), Alerts (current ones, and the history of every rule) |
| Demonstration Center | Data Poisoning, Data Drift, Traffic Spike: replays of three recorded runs of `docs/evidence/runs` |
| External Tools | Grafana, MLflow, Prefect, Argo CD: real screenshots, and how to open each one |

The page opens on the results. A replay runs nothing on the platform: it plays the measurements kept in the evidence, and says so on the page.

Two routes feed the charts: `/api/stats?period=` counts the decisions by moment, by outcome and by score, and `/api/history?period=` gives the availability of the services, the alerts raised and the drift over the period.

The console only reads. Its PostgreSQL connections are read-only and the page Test Transaction uses `POST /predict`, which stores nothing. It has no login: keep it on 127.0.0.1 or behind `kubectl port-forward`.

## Run

With Compose (profile `ui`), then open http://localhost:8080:

```bash
docker compose --profile ui up -d --build
```

On the cluster, then open the same address:

```bash
kubectl port-forward -n chronosml-app svc/console 8080:8080
```

## Settings

`POSTGRES_HOST`, `POSTGRES_PORT`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `VM_URL` and `INFERENCE_URL` are required. `FRAUD_THRESHOLD` (0.5) must equal the one of inference-api. `LINK_GRAFANA`, `LINK_MLFLOW`, `LINK_PREFECT` and `LINK_ARGOCD` are the addresses opened by the browser; a tool without an address has no button.

## Files

- `chronos_console/store.py`: queries on the decisions.
- `chronos_console/monitoring.py`: queries on VictoriaMetrics and calls to inference-api.
- `chronos_console/api.py`: routes, headers and errors.
- `chronos_console/static/`: the interface, plain JavaScript modules without a build step. `app.js` holds the menu and the router, `core.js` what the pages share, and each section has its module: `overview.js`, `fraud.js`, `learning.js`, `infrastructure.js`, `demos.js`, `tools.js`. `charts.js` draws the charts and every text is in `i18n.js`.
- `chronos_console/static/scene.js`: the 3D map of the services, drawn with [three.js](https://threejs.org) 0.170.0 (`three.js`, MIT). The font is Inter (`inter.woff2`, OFL). Both are served by the console, and their licences are in `licenses/`.
- `chronos_console/static/proofs.json` and `shot-*.webp`: measurements of runs SC1-20261224-02, SC2-20261224-03, SC3-20261224-06 and SC3-20261224-08, and screenshots of these runs and of SC2-20261224-01. Tests compare the figures with the evidence.
- `chronos_console/static/samples.json`: six transactions of the synthetic dataset. The frauds are clear cases, flagged by models trained on either dataset.

A new alert rule needs a title and an action in `i18n.js`, in both languages, and its severity in `infrastructure.js`. A test checks it.

## Online demonstration

`demo/` makes a static copy of the interface that needs no server: a recording of 100 minutes of the platform, replayed in a loop. Test transactions are scored in the browser by the recorded model.

```bash
python application/console/demo/build.py site
```

The folder `site` can be published on any static host, at the root of a domain or in a sub-folder.

## Limits

- The 3D map needs WebGL 2. Without it the page shows the same states in a list. With "reduce motion" it stays still.
- The threshold simulator counts in steps of 0.05, from the scores already stored. It changes nothing on the platform.
- VictoriaMetrics does not scrape PostgreSQL and Redpanda, so their availability is shown as "not measured".
- At a high rate the live chart shows all flagged transactions (300 at most) and an even sample of the others; the legend gives the proportion.
- Precision and recall need the known truth of a transaction. The demonstration data has it, real traffic would get it later.
- The 7-day view of a large table can exceed the 8-second limit. The page then asks for a shorter period.

## Tests

```bash
python -m pytest tests/app/test_t098_console.py tests/static/test_t098_console_platform.py
```
