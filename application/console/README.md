# console

The web interface of ChronosML (port 8080, [ADR-0021](../../docs/decisions/0021-web-console.md)). It is in French and in English, with a light and a dark mode, and works on a phone.

| Page | What it shows |
|---|---|
| Home | The path of a transaction in 3D, in seven scenes that follow the scroll, with the measured figures |
| Live | Score of each transaction, measured rate, and the forecast for the next five minutes |
| Decisions | Every decision, with filters, search by ID, detail and CSV download |
| Test | Sends a transaction to the model and shows its score against the threshold |
| Model | Version in service, precision and recall by version, drift and data quality |
| Platform | 3D map and state of the services, current alerts with what to do, and measurements |

The console only reads. Its PostgreSQL connections are read-only and the `Test` page uses `POST /predict`, which stores nothing. It has no login: keep it on 127.0.0.1 or behind `kubectl port-forward`.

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
- `chronos_console/static/`: the interface, plain JavaScript without a build step. Every text is in `i18n.js`.
- `chronos_console/static/scene.js`: the 3D scenes, drawn with [three.js](https://threejs.org) 0.170.0 (`three.js`, MIT). The font is Inter (`inter.woff2`, OFL). Both are served by the console, and their licences are in `licenses/`.
- `chronos_console/static/measures.json`: scores of real decisions and the measurements of run SC3-20261224-08, shown on the home page.
- `chronos_console/static/samples.json`: six transactions of the synthetic dataset. The frauds are clear cases, flagged by models trained on either dataset.

A new alert rule needs a title and an action in `i18n.js`, in both languages. A test checks it.

## Online demonstration

`demo/` makes a static copy of the interface that needs no server: a recording of 100 minutes of the platform, replayed in a loop. Test transactions are scored in the browser by the recorded model.

```bash
python application/console/demo/build.py site
```

The folder `site` can be published on any static host, at the root of a domain.

## Limits

- The 3D scenes need WebGL 2. Without it the page shows the same text and figures. With "reduce motion" they stay still.
- At a high rate the live chart shows all flagged transactions (300 at most) and an even sample of the others; the legend gives the proportion.
- Precision and recall need the known truth of a transaction. The demonstration data has it, real traffic would get it later.
- The 7-day view of a large table can exceed the 8-second limit. The page then asks for a shorter period.

## Tests

```bash
python -m pytest tests/app/test_t098_console.py tests/static/test_t098_console_platform.py
```
