# Sealed secrets

This folder holds the `SealedSecret` manifests of the cluster, one folder per namespace: `gitops/secrets/<namespace>/<name>.sealed.yaml`.

Sealed files are generated per cluster. The sealing key belongs to the Sealed Secrets controller of one cluster, so a file sealed for one cluster cannot be decrypted by another. Generate the files for your cluster with `infrastructure/scripts/seal-secrets.ps1` and commit them. Only sealed (encrypted) files are committed. Never commit a Kubernetes `Secret` with `data` or `stringData`, and never commit `.env`.

The current files were sealed on 2026-12-24 for the local Kind cluster of [E2E-20261224-03](../../docs/evidence/runs/E2E-20261224-03/summary.md). On another cluster the controller cannot decrypt them: seal them again.

Procedure, inventory, rotation and leak response: [docs/runbooks/secrets.md](../../docs/runbooks/secrets.md).
