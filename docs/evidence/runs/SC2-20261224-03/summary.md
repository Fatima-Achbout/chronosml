# Scenario 2 on Kubernetes: drift, retraining and progressive rollout of the model

- Test ID: SC2-20261224-03
- Start (UTC): 2026-12-24T13:09:32Z
- End (UTC): 2026-12-24T14:43:00Z
- Environment: Kind cluster, SYNTHETIC data

## Precondition

The pods of the inference API serve the model version 1.

## Trigger

A window of 3000 transactions with a new seasonal, legitimate profile is compared with the 20000 reference rows.

## Expected result

Drift is detected, a candidate is trained, evaluated, approved and signed, then it replaces the old model progressively and can be rolled back.

## Observed result

- Drift detected: 33.3 percent of the columns, for a limit of 30 percent, no data quality alert. The whole flow, up to the promotion, took less than one minute.
- Candidate against champion on the same test set: PR-AUC 0.9939 against 0.9846, recall 0.9278 against 0.7216, precision 0.9890 against 1.0000.
- Every gate passed and the registry moved from version 1 to version 2. The running pods kept version 1: a promotion alone does not change production.
- A Git commit set `MODEL_URI` to `models:/chronosml-fraud/2`. The canary was Healthy after 3 min 47 s, with version 1 and version 2 serving together during the analysis. Error ratio 0 in the 4 measurements, p99 between 4.4 and 4.8 ms.
- k6 sent 7201 requests at 20 per second during the change: 0 failed, p99 5.03 ms.
- A second Git commit restored version 1. The same canary ran in the other direction and was Healthy 4 min 12 s after the push. 3 of 7201 requests failed (0.04 percent): two refused connections and one timeout while the old pods stopped.
- Correction: a stopping pod now keeps answering for 5 seconds (`preStopSleepSeconds` of the chart). The release to version 2 was repeated with this change: 8401 requests, 0 failed, p99 4.23 ms.

## Limits of this run

- With the default `models:/chronosml-fraud@champion`, no canary starts, and any new pod loads the new champion at once. The version must be written in Git to get a progressive rollout and a rollback.
- The stable and canary pods share one ConfigMap. A stable pod that restarts during the canary would load the new version.
- The analysis judges errors and latency, not the quality of the predictions. The quality is judged before, by the evaluation.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| drift check and retraining log | logs/pipeline.log | present |
| drift result (EvidentlyAI) | logs/drift-summary.json | present |
| candidate against champion on the same test set | logs/evaluation.json | present |
| approval decision | logs/approval.json | present |
| lineage of the promoted model | logs/lineage.json | present |
| pods and registry before and after the retraining | logs/deployment-status.txt | present |
| canary to version 2, state every few seconds | logs/rollout-timeline.txt | present |
| automatic analysis of the canary | logs/analysisrun.yaml | present |
| load during the canary | logs/k6.log | present |
| rollback to version 1, state every few seconds | logs/rollback-timeline.txt | present |
| rollback commit, analysis and load | logs/rollback.txt | present |
| second release to version 2, with the correction | logs/second-release-timeline.txt | present |
| load during the second release | logs/second-release-k6.log | present |
| drift and predictions per model version | screenshots/grafana-ml-lifecycle.png | present |
| platform dashboard during the canary | screenshots/grafana-platform.png | present |

## Reproduction commands

The runner and its port-forwards are described in the run SC1-20261224-02.

```bash
docker exec runner python -m mlops.flows.drift_flow --reference-path /work/data/ref.csv --current-path /work/data/current.csv --retrain-data-path /work/data/retrain.csv --output-dir /work/reports/drift --cosign-mode key --cosign-key /work/keys/cosign.key --cosign-public-key /work/keys/cosign.pub --approval-policy /work/keys/policy-key.yaml
# gitops/envs/local/values-inference-api.yaml: MODEL_URI: models:/chronosml-fraud/2
git commit -am "release: model 2" && git push
kubectl argo rollouts get rollout inference-api -n chronosml-app --watch
git revert HEAD && git push
```

## Verdict

PASS
