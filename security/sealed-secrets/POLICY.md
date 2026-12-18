# Sealed Secrets policy

Owner: Engineer 3. Confirms [ADR-0002](../../docs/decisions/0002-secrets-sealed-secrets-vs-vault.md) (Sealed Secrets, not Vault). Inventory: [../SECRETS.md](../SECRETS.md). Sealing procedure: [docs/runbooks/secrets.md](../../docs/runbooks/secrets.md). Verification: `check_sealed.py` in this folder.

This is a demo on a local Kind cluster. Nothing here is a production or certified control.

## Scope (strict)

- Sealed Secrets covers the Kubernetes runtime secrets listed in the inventory: `chronosml-postgres`, `chronosml-minio`, `chronosml-grafana`.
- Every secret that reaches the cluster through Git is a `SealedSecret` under `gitops/secrets/<namespace>/<name>.sealed.yaml`. A Kubernetes `Secret`, `data`, `stringData` or plaintext in `spec.template` anywhere under `gitops/` is a violation.
- Charts never render a Secret. They only reference existing Secret names (`existingSecret`, `envFromSecrets`, `secretKeyRef`). Every referenced name must be in the inventory.
- Out of scope: Compose (untracked `.env`), CI secrets (GitHub Actions secrets, Cosign key material, see ADR-0010), and the controller key itself.
- Allowed namespaces: the CONTRACT namespaces `chronosml-app`, `chronosml-data`, `chronosml-mlops`, `chronosml-obs`, and `chronosml-test` (ADR-0011, only if a sealed secret is needed there).

## Who may seal

- Engineer 1 seals the runtime values with `infrastructure/scripts/seal-secrets.ps1` from a local `.env` holding real values, against the cluster that will decrypt them, and commits the sealed files.
- Engineer 3 owns this policy and the inventory, approves any new secret or namespace, and runs the verification below before a release.
- Nobody seals a dev placeholder for a shared cluster. Nobody commits `.env`, a plaintext Secret, or the controller key.

## Expected SealedSecret per namespace

Derived from `security/SECRETS.md` and the chart references (`infrastructure/helm/*/values.yaml`, `gitops/envs/*/values-*.yaml`).

| Namespace | SealedSecret | Keys | Referenced by |
|---|---|---|---|
| `chronosml-data` | `chronosml-postgres` | `POSTGRES_USER`, `POSTGRES_PASSWORD` | chart `chronosml-data` (`postgres.existingSecret`) |
| `chronosml-data` | `chronosml-minio` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | chart `chronosml-data` (`minio.existingSecret`) |
| `chronosml-app` | `chronosml-postgres` | `POSTGRES_USER`, `POSTGRES_PASSWORD` | inference-api `envFromSecrets` |
| `chronosml-app` | `chronosml-minio` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | inference-api `envFromSecrets` |
| `chronosml-mlops` | `chronosml-postgres` | `POSTGRES_USER`, `POSTGRES_PASSWORD` | chart `chronosml-mlops` (`postgres.existingSecret`) |
| `chronosml-mlops` | `chronosml-minio` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | chart `chronosml-mlops` (`minio.existingSecret`) |
| `chronosml-obs` | `chronosml-grafana` | `admin-password` | chart `chronosml-obs` (`grafana.existingSecret`) |

Seven files in total. The test environment values (`gitops/envs/test/values-inference-api.yaml`, namespace `chronosml-test`) reference the same two names; if that environment is deployed, `chronosml-postgres` and `chronosml-minio` must also be sealed for `chronosml-test`.

## What the check enforces

`python security/sealed-secrets/check_sealed.py` (exit 0 pass, 1 violation, 2 unusable input):

- Only `SealedSecret` carries secret material under `gitops/`.
- `spec.encryptedData` is non-empty, every value is base64 of at least 64 characters and is not the base64 of an `.env.example` value. This detects obvious plaintext. It cannot prove that a value was encrypted with the cluster key.
- `metadata.namespace` is an allowed namespace and matches the folder; the name is in the inventory with its expected keys.
- Every Secret name referenced by the charts and gitops values is in the inventory.
- While `gitops/secrets/` holds only its README, each missing file is printed as `PENDING: seal with the cluster key` and does not fail. Once at least one sealed manifest exists, a missing one fails.

## Controller key: backup and rotation

- The controller key pair lives only in the cluster (`kube-system`, label `sealedsecrets.bitnami.com/sealed-secrets-key`). The private key is never committed, never put in CI, never pasted in an issue or a log. Only the public certificate may be shared (`kubeseal --fetch-cert`).
- Backup: export the key Secrets with `kubectl -n kube-system get secret -l sealedsecrets.bitnami.com/sealed-secrets-key -o yaml`, write the output outside the repository (encrypted disk or a password manager vault) and restrict access to Engineer 1 and Engineer 3. Test a restore on a throwaway cluster before relying on it.
- Without a backup, recreating the cluster makes every sealed file undecryptable. The recovery is to reinstall the controller, seal again and commit (runbook: re-seal after cluster recreation).
- Rotation: the controller generates a new key on its own schedule (default 30 days) and keeps old keys to decrypt existing files. Re-sealing with the newest certificate is done on any value rotation. If the private key is suspected exposed, treat every sealed value as burnt: change the values at the source, delete the old key Secrets after re-sealing, and re-seal everything.

## Residual risk

- A sealed file is only as safe as the controller private key. Anyone holding that key (or cluster admin rights) can read every secret.
- Git history keeps old sealed files. After a leak of the key, old ciphertexts are readable by the attacker; rotate the underlying values.
- The check is static: it cannot confirm that a sealed value decrypts, nor that the cluster holds the matching `Secret`. That is verified with `kubectl get sealedsecrets -A` after a real run (evidence pending).
- Dev placeholders sealed on a throwaway cluster protect nothing.
