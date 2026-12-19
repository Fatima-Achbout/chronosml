# mlops/demo/

Owner: Engineer 2. Demo scripts and expected outputs. All data is SYNTHETIC; every number is computed by code at run time and written to `reports/` (gitignored). Nothing here is a measurement.

| File | Content |
|---|---|
| `scenario2.py`, `scenario2.ps1` | Scenario 2: drift detection, retraining, evaluation and gated promotion |
| `check_expected.py`, `expected/scenario2.expected.json` | Compares the evidence bundle of a scenario 2 run with the expected qualitative outcomes |
| `scenario3_forecast.py`, `replay_in_image.py`, `expected/scenario3.expected.json` | Scenario 3: forecast lead time |

## Scenario 2: drift, retraining, evaluation and gated promotion

`scenario2.py` runs the whole cycle of project.txt section 5 scenario 2 in the runner image ([../runner/Dockerfile](../runner/Dockerfile)). The host needs Python 3 (standard library) and Docker. `scenario2.ps1` is the Windows PowerShell 5.1 wrapper (`-Mode`, `-DryRun`, `-Image`, `-OutputDir`, `-Id`, `-Params`, `-KeepWork`; set `CHRONOSML_PYTHON` to choose the interpreter).

```powershell
.\mlops\demo\scenario2.ps1 -Mode local -DryRun    # print the commands, run nothing
.\mlops\demo\scenario2.ps1 -Mode local             # SQLite MLflow, ephemeral Prefect, pinned VictoriaMetrics
docker compose --profile ui up -d --wait mlflow prefect victoriametrics
.\mlops\demo\scenario2.ps1 -Mode stack             # the Compose MLflow, Prefect and VictoriaMetrics
```

```bash
python mlops/demo/scenario2.py --mode local        # same on any host with Python 3 and Docker
python mlops/demo/scenario2.py --mode stack        # Compose stack, profile ui
python mlops/demo/scenario2.py --mode local --dry-run
python mlops/demo/check_expected.py reports/scenarios/SC2-YYYYMMDD-NN
```

Steps of a run:

1. Build the runner image (or `--image`) and start one runner container. Local mode also starts `PINNED_IMAGES['victoriametrics']` (from `tests/_lib/tools.py`) on a private network and passes its URL as `VM_URL` to the approval step (incident freeze, ADR-0019). Stack mode joins the network `chronosml` and uses `http://mlflow:5000`, `http://prefect:4200/api` and `http://victoriametrics:8428` (options `--network`, `--mlflow-uri`, `--prefect-api`, `--vm-url`).
2. Generate SYNTHETIC data in the container with `data/generate_dataset.py`: the reference dataset (`--rows`, normal profile), a recent normal window (`--recent-rows`), a seasonal window (profile `seasonal`, a new legitimate profile, ADR-0017; `--seasonal-rows`) and the current window (`--current-rows`, seasonal). The retraining data is the recent window plus the seasonal window. It is disjoint from the reference, so the champion is not scored on rows it was trained on. The fraud share is `--fraud-rate` (default 0.03): the test split needs enough positive rows, and the drift monitor raises a data-quality alert above 0.05.
3. Ensure a champion exists. With no alias `champion` in the registry, the retraining flow runs on the reference data (bootstrap run); in local mode that is always the case.
4. Run the drift flow `chronosml-drift-check` on reference versus current window. On drift without a data-quality alert it runs the retraining flow `chronosml-retrain`: the candidate and the champion are scored on the same test set against `mlops/promotion/criteria.yaml`, then the data check, ModelScan, signing, verification and approval run. The alias moves only when criteria and approval pass.
5. Run `models/evaluation/report.py` for champion versus candidate on the test set of the retraining run.
6. Write the bundle and check it against `expected/scenario2.expected.json`.

Cosign runs in key mode with a key pair generated in the container for each run (never committed, removed with the temporary folder). The committed policy `security/policy/promotion.yaml` accepts keyless signatures only, so the run uses a copy with `signature.allowed_modes: [key]` made in the container; `approval.json` records the `policy_sha256` of the policy that decided. The default XGBoost parameters are small (20 trees, depth 3) to keep the run short; `--params repo` uses `models/training/params.yaml`.

### Evidence bundle `reports/scenarios/SC2-YYYYMMDD-NN/`

| File | Content |
|---|---|
| `scenario2.json`, `scenario2.md` | Summary: mode, data parameters, drift result, decision with reasons, alias before and after, metric comparison, rollout commands, expected-output checks, environment, commands |
| `drift/` | `summary.json`, `report.html`, `report.json` (EvidentlyAI), `flow_run.json` (drift flow run id, whether the retraining ran) |
| `prefect.json` | Flow run ids, names and states, and the task runs of the bootstrap, drift and retraining flow runs |
| `metric-comparison.csv` | `pr_auc`, `recall`, `precision` of the champion and the candidate on the same test set; the criteria checks are in `evaluation.json` and `scenario2.md` |
| `mlflow.json` | Registered model versions with tags and the alias `champion`, before and after the drift flow |
| `lineage.json`, `evaluation.json`, `approval.json` | Files of the retraining run (`approval.json` only when the pipeline reached the approval); `bootstrap/lineage.json` when a bootstrap ran |
| `model-evaluation/` | `report.json`, `report.md` of `models/evaluation/report.py` |
| `gates/` | Reports of the cleanlab, modelscan, cosign-sign and verify gates of the last run |
| `rollout-command.txt` | How the inference API gets onto the new champion: Compose `docker compose up -d --force-recreate inference-api`, Kubernetes the Argo Rollouts procedure of [the scenario 2 runbook](../../docs/runbooks/scenario-2-progressive-model-rollout.md) |

### Expected output and decisions

`check_expected.py` reads the primary evidence, derives the decision from the lineage, and requires `scenario2.json` to agree with it. It exits 0 when every check passes and 1 otherwise (a missing file is a failed check). The expected qualitative outcomes: drift detected, no data-quality alert, the candidate trained and evaluated (and registered unless the criteria rejected it), a decision in {`promoted`, `rejected_by_criteria`} with reasons, the alias changes only when the decision is `promoted`, a promotion needs passed criteria and an approval, one test set for both models, the flow runs `COMPLETED`.

- `promoted`: criteria and approval passed, the alias moved. Roll the inference API onto the new champion (see `rollout-command.txt`).
- `rejected_by_criteria`: the candidate does not satisfy the criteria, the champion stays. The pipeline evaluates before it registers, so this candidate has no MLflow version.
- `blocked_by_gate` (a data, model, signature or approval gate said no) and `no_retraining` (no drift, or a data-quality alert) are not expected in this demo and fail the check.

Exit codes of `scenario2.py`: 0 the check passed, 1 it failed (the bundle is written), 2 usage or tooling error. Duration of a run: TODO(measure) (record it with the hardware in the evidence).

Runbooks: [scenario 2](../../docs/runbooks/scenario-2-progressive-model-rollout.md), [demo](../../docs/runbooks/demo.md). Test: `tests/ml/test_t090_scenario2.py`.

## Scenario 3: forecast lead time

`scenario3_forecast.py` builds the demo traffic profile (baseline, ramp, spike x10; the shape of `tests/load/k6/spike.js`, ADR-0005), replays it with a rolling origin through the forecaster core inside the forecaster image, and computes for each replica threshold (100 events/s per replica, CONTRACT section 4) when the forecast first crosses it versus when the actual load does. Lead time is in seconds, actual minus forecast, negative when the forecast is late.

```bash
python mlops/demo/scenario3_forecast.py                # replay only
python mlops/demo/scenario3_forecast.py --live         # also: pinned VictoriaMetrics backfill + the real forecaster
python mlops/demo/scenario3_forecast.py --image <tag>  # reuse a built forecaster image
```

- Host needs Python 3 (standard library) and Docker. The forecast code runs only in the image (`replay_in_image.py` is mounted read-only; the container has no network and a read-only root). The result records the module path inside the image.
- `--live` backfills `PINNED_IMAGES['victoriametrics']` (from `tests/_lib/tools.py`) with the profile, starts the forecaster image and reads `chronosml_forecast_requests_per_second{horizon="5m"}` and `chronosml_forecast_timestamp_seconds`.
- Output: `reports/scenarios/SC3-YYYYMMDD-NN/forecast-lead.json` (series, every forecast, lead times, check) and `forecast-lead.md`.
- `expected/scenario3.expected.json` lists what a run must show: forecast present, finite, non-negative, label `5m`, timestamp at most 120 s old (live), and a computed lead time for every threshold. Exit code 0: check passed; 1: failed; 2: tooling error.
- Lead times resolve to one grid step (default 30 s). With the profile ramp of 30 s a lead of 0 is a possible and honest result.

Runbook: [docs/runbooks/scenario-3-predictive-scaling.md](../../docs/runbooks/scenario-3-predictive-scaling.md). Test: `tests/ml/test_t091_scenario3.py`.
