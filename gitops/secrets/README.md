# Sealed secrets

This folder holds the `SealedSecret` manifests of the cluster, one folder per namespace: `gitops/secrets/<namespace>/<name>.sealed.yaml`.

Sealed files are generated per cluster. The sealing key belongs to the Sealed Secrets controller of one cluster, so a file sealed for one cluster cannot be decrypted by another. Generate the files for your cluster with `infrastructure/scripts/seal-secrets.ps1` and commit them. Only sealed (encrypted) files are committed. Never commit a Kubernetes `Secret` with `data` or `stringData`, and never commit `.env`.

Until the files are generated, this folder contains only this `README.md`.

Procedure, inventory, rotation and leak response: [docs/runbooks/secrets.md](../../docs/runbooks/secrets.md).
