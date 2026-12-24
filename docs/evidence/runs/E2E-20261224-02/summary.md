# GitOps deployment and progressive delivery on Kubernetes

- Test ID: E2E-20261224-02
- Start (UTC): 2026-12-24T12:08:17Z
- End (UTC): 2026-12-24T12:31:49Z
- Environment: Kind cluster created by Terraform, ArgoCD, Argo Rollouts, KEDA

## Precondition

The cluster and its add-ons come from `infrastructure/terraform`. The application images are the ones published by GitHub Actions (tag `0d8bb35`).

## Trigger

1. The root application is applied once; ArgoCD creates everything else from Git.
2. A commit changes the image tag of the inference API to `07a2f93`.

## Expected result

All applications become Synced and Healthy. A new version receives 25 percent, then 50 percent, then all of the pods, only if its error ratio and its latency are good. If the analysis fails, the old version keeps serving.

## Observed result

- The 8 ArgoCD applications were Synced and Healthy 13 minutes after the bootstrap. Most of this time was the download of the images; some controllers restarted during it because the machine was short of memory.
- First canary: the analysis ended in error, because its query filtered on a label that does not exist. Argo Rollouts aborted the update after 4 minutes and the old version kept serving. This is a real automatic rollback, caused by a defect of the analysis and not by the new version.
- The query was corrected (commit 4b55861).
- Second canary: Healthy after 3 min 41 s. Error ratio 0 in the 4 measurements, p99 between 4.1 and 4.3 ms.
- During the second canary k6 sent 8400 requests at 20 per second: 0 failed, p50 2.29 ms, p95 3.52 ms, p99 4.39 ms.

## Limits of this run

- ArgoCD read a local clone of the repository served inside the cluster, because the branch was not merged. The clone only differs by the repository address and the image tags.
- The secrets were created with `kubectl`, not with Sealed Secrets.
- A canary without traffic on `/predict` passes without being judged: there is nothing to measure. Keep a light load during a release.

## Hardware

- CPU: Intel64 Family 6 Model 183 Stepping 1, 24 logical CPUs
- RAM: 16868532224 bytes (15.7 GiB)
- OS: Windows 11 Home 10.0.26300
- Docker / Kind resources: Docker 29.9.2, 7.607 GiB for the Docker virtual machine, Kind cluster of 2 nodes (kindest/node v1.30.8)

## Evidence list

| Item | File | Present |
|---|---|---|
| ArgoCD applications, nodes and pods | logs/argocd-and-pods.txt | present |
| deployed images with their digests | logs/image-digests.txt | present |
| first canary, state every few seconds | logs/canary1-timeline.txt | present |
| first canary, failed analysis | logs/canary1-analysisrun.yaml | present |
| second canary, state every few seconds | logs/canary2-timeline.txt | present |
| second canary, successful analysis | logs/canary2-analysisrun.yaml | present |
| load during the second canary | logs/canary2-k6.log | present |
| replica sets after the second canary | logs/canary2-replicasets.txt | present |
| platform dashboard during both canaries | screenshots/grafana-platform.png | present |
| CPU and memory per pod and namespace | screenshots/grafana-resources.png | present |

## Reproduction commands

```bash
cd infrastructure/terraform && terraform init && terraform apply
kubectl apply -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml
kubectl get applications -n argocd
kubectl argo rollouts get rollout inference-api -n chronosml-app --watch
```

The complete procedure, with the secrets, is in `docs/runbooks/deploy.md`.

## Verdict

PASS
