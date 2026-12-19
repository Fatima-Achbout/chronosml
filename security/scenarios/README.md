# security/scenarios/

Owner: Engineer 3. Scripted demonstrations of the security scenarios (project.txt section 5 and section 17 Sprint 6). All data is SYNTHETIC; every number, hash and gate result is computed by code at run time and written to `reports/` (gitignored). Nothing here is a measurement and nothing claims real-world performance.

| File | Content |
|---|---|
| `scenario1_poisoning.py`, `scenario1.ps1` | Scenario 1: poisoned training data is detected, the promotion is blocked, the trusted model stays active, the alert counter is pushed |
| `check_expected.py`, `expected/scenario1.expected.json` | Compares the evidence bundle of a scenario 1 run with the expected qualitative outcome |

## Scenario 1: poisoned data, blocked promotion

`scenario1_poisoning.py` runs the scenario in the runner image ([../../mlops/runner/Dockerfile](../../mlops/runner/Dockerfile)). The host needs Python 3 (standard library) and Docker. `scenario1.ps1` is the Windows PowerShell 5.1 wrapper (`-Mode`, `-DryRun`, `-Image`, `-OutputDir`, `-Id`, `-Params`, `-Rows`, `-KeepWork`; set `CHRONOSML_PYTHON` to choose the interpreter).

```powershell
.\security\scenarios\scenario1.ps1 -Mode local -DryRun    # print the commands, run nothing
.\security\scenarios\scenario1.ps1 -Mode local             # SQLite MLflow served by 'mlflow server', pinned VictoriaMetrics
docker compose --profile ui up -d --wait mlflow prefect victoriametrics
.\security\scenarios\scenario1.ps1 -Mode stack             # the Compose MLflow, Prefect, VictoriaMetrics, vmalert, inference-api
```

```bash
python security/scenarios/scenario1_poisoning.py --mode local
python security/scenarios/scenario1_poisoning.py --mode stack
python security/scenarios/scenario1_poisoning.py --mode local --dry-run
python security/scenarios/check_expected.py reports/scenarios/SC1-YYYYMMDD-NN
```

Steps of a run:

1. Build the runner image (or `--image`) and start one runner container. Local mode also starts `PINNED_IMAGES['victoriametrics']` (from `tests/_lib/tools.py`) on a private network and passes its URL as `VM_URL` to the pipeline and to the approval step (incident freeze, ADR-0019). Stack mode joins the network `chronosml` and uses `http://mlflow:5000`, `http://prefect:4200/api`, `http://victoriametrics:8428` and `http://inference-api:8000` (options `--network`, `--mlflow-uri`, `--prefect-api`, `--vm-url`, `--inference-url`).
2. Generate SYNTHETIC data with `data/generate_dataset.py`: a clean dataset (profile `normal`) and a poisoned dataset (profile `poisoned`, `--poison-rate`, default 0.05: 5 percent of the labels flipped). Defaults: 20000 rows, fraud rate 0.01, seeds 42 and 43.
3. Precondition. The retraining flow runs on the clean data and promotes champion v1 (every gate and the approval pass). Local mode starts `mlflow server --backend-store-uri sqlite:////tmp/mlflow.db --serve-artifacts` in the runner container. The resolver of the inference API (`application/inference-api/chronos_inference/registry.py`, mounted read-only) loads `models:/chronosml-fraud@champion` from that server and returns the version and the sha256 of `model.json`. The provenance of v1 is collected and signed (`security/provenance/collect.py`) and verified (`verify.py`, T-092). The registry must have no champion yet, because the provenance is collected from the pipeline run that trained it.
4. Trigger. The retraining flow runs on the poisoned data. The cleanlab gate exits 1, the pipeline stops (later steps skipped), no candidate is registered and the alias `champion` stays on v1. The pipeline pushes `chronosml_promotion_blocked_total{gate="cleanlab"}` to `VM_URL` ([ADR-0018](../../docs/decisions/0018-ml-lifecycle-metrics.md), `mlops/pipeline/blocked_metric.py`); the alert rule `PromotionBlocked` reads it.
5. Evidence. The resolver and the provenance verification run again, the counter is read back from VictoriaMetrics, and (stack mode) `GET /ready` of the inference API and the alert `PromotionBlocked` in vmalert are read. The bundle is written and checked against `expected/scenario1.expected.json`.

Cosign runs in key mode with a key pair generated in the container for each run (never committed, removed with the temporary folder). The committed policy `security/policy/promotion.yaml` accepts keyless signatures only, so the run uses a copy with `signature.allowed_modes: [key]` made in the container; `approval.json` records the `policy_sha256` of the policy that decided. The default XGBoost parameters are small (20 trees, depth 3); `--params repo` uses `models/training/params.yaml`.

### Evidence bundle `reports/scenarios/SC1-YYYYMMDD-NN/`

| File | Content |
|---|---|
| `scenario1.json`, `scenario1.md` | Summary: mode, data parameters, trigger, decision and gate, alias before and after, active versions, metric values, alert, expected-output checks, environment, commands |
| `pipeline.log` | Command, exit code and whole output of the retraining flow on the poisoned data (Prefect task states, the gate failure, the `blocked-metric` line, the `CHRONOSML_RESULT` summary) |
| `lineage.json` | Lineage of the blocked run: steps (`validate_data` failed, later steps skipped), reasons, champion before and after |
| `cleanlab/summary.json`, `cleanlab/report.txt` | Check result of the cleanlab gate on the training split of the poisoned run |
| `mlflow.json` | Registered versions with tags and the alias `champion`, before and after the blocked run |
| `deployment-status.json` | Alias before and after, and in stack mode `GET /ready` of the inference API (`model_version`) |
| `active-model.json` | Version and sha256 of the model that the resolver loads, before and after, and the verification result of its provenance |
| `provenance/` | `provenance.json`, `provenance.json.sig`, and the output of `verify.py` before (`verify-before.txt`) and after (`verify-after.txt`) the blocked run |
| `blocked-metric.json` | The series `chronosml_promotion_blocked_total` read back from VictoriaMetrics |
| `bootstrap/` | `lineage.json` and `approval.json` of the precondition run (champion v1 on clean data) |
| `environment.json` | Start time, operating system, Docker version, image id and git sha |

### Expected output and decisions

`check_expected.py` reads the primary evidence, derives the decision from the lineage, and requires `scenario1.json` to agree with it. It exits 0 when every check passes and 1 otherwise (a missing or unreadable file is a failed check, exit 2 is a usage error). The expected outcome:

- the poisoned input is the data of the blocked run (sha256 of the dataset in the lineage);
- the cleanlab summary says `block` with exit code 1, `cleanlab/report.txt` is the report whose sha256 the lineage recorded, and the summary describes the training split of that run;
- the pipeline failed at `validate_data`, every later step is `skipped`, no candidate version exists;
- the derived decision is `blocked` by the gate `cleanlab` (`promoted`, `failed_without_gate` and `unknown` fail the check);
- the alias `champion`, the set of registered versions and their tags are unchanged;
- the active model (resolver; in stack mode also `GET /ready`) is the precondition version with an unchanged sha256;
- `verify.py` exits 0 (`VERIFIED`) before and after, and `provenance.json` describes the model that the resolver loaded;
- `chronosml_promotion_blocked_total{gate="cleanlab"}` is at least 1 in VictoriaMetrics;
- stack mode: the alert `PromotionBlocked` fires in vmalert. Local mode has no vmalert; the rule is covered by the promtool unit test in `observability/alerts/tests/chronosml-rules.test.yml`.

Exit codes of `scenario1_poisoning.py`: 0 the check passed, 1 it failed (the bundle is written), 2 usage or tooling error (for example a stack that already has a champion). Duration of a run: TODO(measure) (record it with the hardware in the evidence).

Runbooks: [scenario 1](../../docs/runbooks/scenario-1-blocked-release.md), [demo](../../docs/runbooks/demo.md). Alert: [PromotionBlocked](../../docs/observability/alerts.md). Test: `tests/security/test_t093_scenario1.py`.
