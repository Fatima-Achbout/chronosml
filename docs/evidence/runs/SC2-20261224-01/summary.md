# Scenario 2: drift detection and retraining

- Test ID: SC2-20261224-01
- Start (UTC): 2026-12-24T11:36:11Z
- End (UTC): 2026-12-24T11:36:48Z
- Environment: Docker Compose stack, SYNTHETIC data

## Precondition

The champion version 1 is registered and the stream is being processed.

## Trigger

A window of 3000 transactions with a seasonal, legitimate profile is compared with the 20000 reference rows.

## Expected result

Drift is detected, the retraining flow runs, and the candidate is promoted only when the criteria, the security checks and the signature pass.

## Observed result

- EvidentlyAI reported drift: 33.33 percent of the columns drifted, no data quality alert.
- Prefect completed the drift check and the retraining run.
- Candidate against champion on the same test set: PR-AUC 0.9653 against 0.9324, recall 0.9278 against 0.8969, precision 0.7692 against 0.7500.
- Cleanlab, ModelScan and the promotion policy passed, the model was signed and verified with Cosign (key mode), and the alias moved from version 1 to version 2.
- After the restart of the inference API, `/ready` answered model version 2 and new decisions carried version 2.

## Limits of this run

- The new model was loaded by recreating one Compose container. That is not a progressive deployment. The canary is shown by the run SC2-20261224-03 on Kubernetes.
- The model is trained on synthetic data while the stream of this stack replays the Kaggle file. Version 2 flagged 398 of 2534 events as fraud, far above the real rate. The metrics above are only valid on the synthetic test set.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine

## Evidence list

| Item | File | Present |
|---|---|---|
| drift result (EvidentlyAI) | logs/drift-summary.json | present |
| check of the expected points | logs/expected-output-check.md | present |
| Prefect runs | logs/prefect-runs.json | present |
| metric comparison | csv/metric-comparison.csv | present |
| MLflow versions and alias | logs/mlflow-versions.json | present |
| model served after the rollout | logs/ready-after-rollout.json | present |
| decisions stored per model version | logs/decisions-by-version.txt | present |
| artifact signature verification | logs/cosign-verify.txt | present |
| Prefect screen | screenshots/prefect-run.png | present |
| MLflow screen | screenshots/mlflow-version.png | present |

## Reproduction commands

```powershell
docker compose --profile ui up -d --wait
.\mlops\demo\scenario2.ps1 -Mode stack
docker compose up -d --force-recreate inference-api
```

Set `MODEL_URI=models:/chronosml-fraud@champion` in `.env` before the last command.

## Verdict

PASS
