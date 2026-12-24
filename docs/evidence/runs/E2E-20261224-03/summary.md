# GitOps deployment from the main branch

- Test ID: E2E-20261224-03
- Start (UTC): 2026-12-24T18:26:58Z
- End (UTC): 2026-12-24T18:47:09Z
- Environment: Kind cluster created by Terraform, ArgoCD reading `main` on GitHub (commit 6fd268b)

## Precondition

The CI of `main` is green: it built, scanned, signed and published the five images with the tag `d8303c1`, then wrote this tag in `gitops/envs`.

## Trigger

1. `terraform apply` creates the cluster and the add-ons.
2. `seal-secrets.ps1` encrypts the 7 secrets with the key of this cluster.
3. The root application is applied once. ArgoCD creates everything else from `main`.
4. `upload-dataset.ps1` sends the SYNTHETIC dataset, then the retraining flow trains, checks, signs and promotes model version 1.

## Expected result

All applications are Synced and Healthy on the GitHub revision, with the signed CI images and secrets decrypted from sealed files.

## Observed result

- The 10 ArgoCD applications were Synced and Healthy 19 minutes after the bootstrap ([applications.txt](logs/applications.txt)). Most of this time was the download of the images.
- The five ChronosML images carry the tag of the CI, and Cosign verifies their signatures against the CI workflow of `main` ([image-signatures.txt](logs/image-signatures.txt)).
- The cluster decrypted the 7 sealed secrets ([sealedsecrets.txt](logs/sealedsecrets.txt)).
- 6789 decisions were stored in about 2 minutes, all from distinct events ([decisions.txt](logs/decisions.txt)).
- Pods, images and restarts: [pods.txt](logs/pods.txt).
- The web console answers, without alert or browser error: [console-status.json](logs/console-status.json), [live page](screenshots/console-live.png), [platform page](screenshots/console-platform.png).

## Verdict

PASS

## Limits of this run

- The sealed files were applied once with `kubectl`, because they were not in `main` yet. ArgoCD takes them over when they are merged.
- The first `terraform apply` failed twice: a stale Helm repository list on the machine, then an etcd timeout while the disk was busy. Running it again completed the installation.
- Kubernetes controllers, MLflow, Prefect and Grafana restarted during the image downloads. All were stable at the end.

## Hardware

- CPU: 24 logical CPUs (Intel). RAM: 15.7 GiB, of which 7.6 GiB for Docker
- OS: Windows 11 Home. Kind cluster of 2 nodes (kindest/node v1.30.8)
