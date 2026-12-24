# Scenario 1 on Kubernetes: block a model built from poisoned data

- Test ID: SC1-20261224-02
- Start (UTC): 2026-12-24T12:36:49Z
- End (UTC): 2026-12-24T12:37:59Z
- Environment: Kind cluster, SYNTHETIC data

## Precondition

The champion version 1 was trained by the same flow, signed, and is served by the four inference pods, which load it from the MLflow of the cluster.

## Trigger

The retraining flow receives a training file in which 5 percent of the labels are flipped (20000 rows, seed 43).

## Expected result

The data check fails, nothing is deployed, an alert is emitted and the approved model keeps serving.

## Observed result

- Cleanlab blocked the data: issue fraction 0.013125 for a limit of 0.004.
- Decision `keep_champion`, no candidate registered.
- The four pods served version 1 with the same SHA-256 before and after, without a restart.
- The alert `PromotionBlocked` was firing in the cluster.
- The flow command itself ends with code 0: it completed its work, which was to refuse the candidate. The refusal is in the decision and in the failed step `validate_data`.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| pipeline log | logs/pipeline.log | present |
| check result (Cleanlab) | logs/check-result.txt | present |
| lineage of the blocked run | logs/lineage.json | present |
| pods, active model version and SHA-256 before and after | logs/deployment-status.txt | present |
| alert emitted | logs/alert.json | present |
| blocked promotion metric | logs/blocked-metric.json | present |

## Reproduction commands

The flow runs in the image `mlops/runner/Dockerfile` with a port-forward to MLflow and VictoriaMetrics. MLflow only accepts the host name `mlflow`.

```bash
kubectl -n chronosml-mlops port-forward svc/mlflow 5000:5000
kubectl -n chronosml-obs port-forward svc/victoriametrics 18428:8428
docker run -d --name runner --add-host mlflow:host-gateway -e MLFLOW_TRACKING_URI=http://mlflow:5000 -e VM_URL=http://host.docker.internal:18428 -e COSIGN_PASSWORD -v "$PWD/work":/work chronosml-demo/runner:local sleep infinity
docker exec runner python data/generate_dataset.py --rows 20000 --seed 43 --fraud-rate 0.01 --profile poisoned --poison-rate 0.05 --out /work/data/poisoned.csv
docker exec runner python -m mlops.flows.retrain_flow --data-path /work/data/poisoned.csv --seed 42 --data-version kind-poisoned --cosign-mode key --cosign-key /work/keys/cosign.key --cosign-public-key /work/keys/cosign.pub --approval-policy /work/keys/policy-key.yaml
```

`policy-key.yaml` is `security/policy/promotion.yaml` with `signature.allowed_modes` set to `[key]`, because keyless signing needs GitHub.

## Verdict

PASS
