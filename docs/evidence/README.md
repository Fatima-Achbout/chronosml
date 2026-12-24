# Evidence pack conventions

Owner: Engineer 1 (monitoring and demo evidence, project.txt section 10 and docs/CONTRACT.md section 10).

Every demonstration scenario, load test and chaos experiment produces an evidence pack so an evaluator can replay it without undocumented manual steps. The templates in this folder are empty on purpose.

## Rule: nothing is filled in without a real run

- A template is copied into a run folder and filled in only from a real run.
- Every measurement field holds the literal placeholder `TODO(measure)` until a real value is measured.
- Never estimate, round up or invent a number. A missing measurement stays `TODO(measure)` and the verdict stays `NOT RUN` or becomes `FAIL`.
- Latency and scaling claims need hardware, load profile, duration, p50/p95/p99 and pass criteria (project.txt section 11). The targets (5 minutes ahead, below 20 ms, x10 peak) are demonstration objectives, not guarantees.

## Test IDs

Scheme: `<SC1|SC2|SC3|LOAD|CHAOS|E2E>-<YYYYMMDD>-<nn>`

- Prefix: `SC1`, `SC2`, `SC3` (scenarios 1 to 3), `LOAD` (load test), `CHAOS` (chaos experiment), `E2E` (end-to-end run).
- `YYYYMMDD`: UTC date of the run.
- `nn`: two-digit run counter for that prefix and date, starting at `01`.

Regex: `^(SC1|SC2|SC3|LOAD|CHAOS|E2E)-[0-9]{8}-[0-9]{2}$`

Examples: `SC1-20261206-01`, `LOAD-20261207-02`, `CHAOS-20261208-01`.

## Timestamps

All timestamps are ISO 8601 in UTC with a `Z` suffix, for example `2026-12-06T15:29:39Z`. Logs, exported CSV files and summaries use the same format. Screenshots include the Grafana time range in UTC.

## Evidence owner

Each evidence item names one owner, using the roles of project.txt section 5 and docs/CONTRACT.md section 10:

- `E1`: Engineer 1, Platform / DevOps (deployment status, dashboards, KEDA events, pod count, load and chaos runs).
- `E2`: Engineer 2, ML / MLOps / AIOps (drift report, Prefect run, MLflow, forecast).
- `E3`: Engineer 3, DevSecOps / SecMLOps (pipeline security checks, signatures).

E1 owns the pack as a whole and checks that each item is present.

## Storage layout

```
docs/evidence/runs/<test-id>/
  summary.md        filled-in copy of the template, verdict PASS, FAIL or NOT RUN
  logs/             raw logs
  screenshots/      dashboard screenshots (UTC time range visible)
  csv/              exported CSV (metrics, load tool output)
```

## Templates

| Template | Use for |
|---|---|
| [scenario-1-poisoned-data.md](scenario-1-poisoned-data.md) | Scenario 1, test ID prefix `SC1` |
| [scenario-2-drift-retraining.md](scenario-2-drift-retraining.md) | Scenario 2, test ID prefix `SC2` |
| [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md) | Scenario 3, test ID prefix `SC3` |
| [load-test-report.md](load-test-report.md) | Baseline and spike load tests, prefix `LOAD` |
| [chaos-experiment-report.md](chaos-experiment-report.md) | Chaos Mesh experiments, prefix `CHAOS` |

## Verdicts

`PASS`, `FAIL` or `NOT RUN`. Templates start at `NOT RUN`.

## Commit ids in the logs of 2026-12-24

These runs were made before the branch was published. The author e-mail and the message trailers of its commits were then changed, which changed the ids but not the files. The raw logs were not edited and keep the old ids:

| Id in the logs | Published commit |
|---|---|
| `15764c0` | `c24b989` |
| `352ce83` | `4b55861` |
| `9d26962` | `4875acc` |
| `31eba1a` | `5d04a48` |
