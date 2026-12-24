# Scenario 1: block a model built from poisoned data

- Test ID: SC1-20261224-01
- Start (UTC): 2026-12-24T11:33:57Z
- End (UTC): 2026-12-24T11:35:21Z
- Environment: Docker Compose stack, SYNTHETIC data, commit 15764c0

## Precondition

A champion trained on clean data (version 1) is approved, signed and registered in MLflow. The inference API answers `/ready` with HTTP 200.

## Trigger

The retraining flow receives a training file in which 5 percent of the labels are flipped (20000 rows, seed 43).

## Expected result

The data check exceeds its threshold, the pipeline fails, nothing is deployed, an alert is emitted and the approved model keeps serving.

## Observed result

- Cleanlab blocked the data: issue fraction 0.013125 for a limit of 0.004, and 0.183499 in the fraud class for a limit of 0.01.
- Every later step was skipped. No new model version was registered.
- The champion alias stayed on version 1 with the same SHA-256, and its signature and provenance verified before and after.
- `chronosml_promotion_blocked_total{gate="cleanlab"}` reached VictoriaMetrics and the alert `PromotionBlocked` fired.
- The inference API stayed ready during the whole run.

## Limit of this run

The Compose inference API served the model of the local volume, not the MLflow champion. Both carry the version number 1, but their SHA-256 differ. This run therefore proves the block and the unchanged registry. The run SC1-20261224-02 on Kubernetes proves the same with an API that loads its model from MLflow.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine

## Evidence list

| Item | File | Present |
|---|---|---|
| pipeline log | logs/pipeline.log | present |
| check result (Cleanlab) | logs/check-result.txt | present |
| check of the 14 expected points | logs/expected-output-check.md | present |
| deployment status | logs/deployment-status.txt | present |
| active model version in the registry | logs/active-model-version.txt | present |
| signature and provenance of the approved model | logs/provenance-verify.txt | present |
| alert emitted (group with one firing alert) | screenshots/alert.png | present |
| dashboard during the run | screenshots/grafana-ml-lifecycle.png | present |

## Reproduction commands

```powershell
docker compose --profile ui up -d --wait
.\security\scenarios\scenario1.ps1 -Mode stack
```

The registry must not contain a champion before the run.

## Verdict

PASS
