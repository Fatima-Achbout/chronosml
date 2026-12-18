# Runbook: secrets (Sealed Secrets)

Implements NF-03 (no plaintext secrets in Git) with Sealed Secrets, the default proposed in [ADR 0002](../decisions/0002-secrets-sealed-secrets-vs-vault.md). ADR 0002 is Accepted (E3 confirmation, policy in `security/sealed-secrets/POLICY.md`). If Vault is chosen instead, update the ADR, this runbook and `gitops/`.

## Prerequisites

- A running cluster with the Sealed Secrets controller in `kube-system` (installed by Terraform, see `infrastructure/terraform/`), and the namespaces created (`docs/runbooks/kind-cluster.md`).
- `kubectl` and `kubeseal` on PATH, `kubectl` pointing at the target cluster.
- A local `.env` (copy of `.env.example`) with real values. `.env` is git-ignored. Never commit it.

## Inventory

| Secret | Namespaces | Keys | Source variable in `.env` |
|---|---|---|---|
| `chronosml-postgres` | `chronosml-data`, `chronosml-app`, `chronosml-mlops` | `POSTGRES_USER`, `POSTGRES_PASSWORD` | same names |
| `chronosml-minio` | `chronosml-data`, `chronosml-app`, `chronosml-mlops` | `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | same names |
| `chronosml-grafana` | `chronosml-obs` | `admin-password` | `GRAFANA_ADMIN_PASSWORD` |

That is 7 sealed files, written to `gitops/secrets/<namespace>/<name>.sealed.yaml`.

## Seal

List what would be written (key names only, no values, no cluster needed):

```powershell
.\infrastructure\scripts\seal-secrets.ps1 -DryRun
```

Seal and write the files:

```powershell
.\infrastructure\scripts\seal-secrets.ps1 -EnvFile .env
git add gitops/secrets
```

The script refuses `.env.example` and any file holding the `change-me` dev placeholders. For a throwaway dev cluster only, add `-AllowDevPlaceholders`. Use `-KubeContext <name>` to target a specific cluster (for example `kind-chronosml`).

## Rotate

1. Change the value in `.env`.
2. Run the seal command again and commit the changed files.
3. Let ArgoCD sync. The controller replaces the Kubernetes `Secret`.
4. Restart the workloads that read the secret (`kubectl -n <namespace> rollout restart deployment/<name>`; for the data StatefulSets use `statefulset/<name>`). PostgreSQL and MinIO also keep their credentials inside their own data volume, so change the user or password in the service itself as well.

## Re-seal after cluster recreation

The sealing key is cluster-specific. After `kind.ps1 -Action delete` and a new `create`, the old sealed files cannot be decrypted. Reinstall the controller, then run the seal command again and commit the new files. Alternative: back up the controller key before deleting the cluster (`kubectl -n kube-system get secret -l sealedsecrets.bitnami.com/sealed-secrets-key -o yaml`) and store it outside Git, in a secure place.

## Verify

```bash
kubectl get sealedsecrets -A
kubectl get secrets -A | grep chronosml-
```

Every sealed secret should report a synced status and the matching `Secret` should exist in each namespace. Evidence placeholder (fill after a real run): date, cluster, output of both commands: `<to be filled>`.

## E3 verification

Run the Engineer 3 check after sealing and before every release. It validates every manifest under `gitops/` (SealedSecret only, ciphertext-looking values, allowed namespaces, chart references in the inventory). Policy: [security/sealed-secrets/POLICY.md](../../security/sealed-secrets/POLICY.md).

```bash
python security/sealed-secrets/check_sealed.py
```

Exit 0 is a pass. While `gitops/secrets/` only holds its README, the seven expected files are listed as `PENDING: seal with the cluster key` and do not fail. Exit 1 means a plaintext or policy violation (the message names the file and the rule); exit 2 means a missing input.

The static guard `python -m pytest tests/static/test_t021_secrets.py` scans `infrastructure/`, `gitops/`, `observability/`, `.github/` and `docker-compose.yml`. It fails on: a `Secret` document with `data` or `stringData` (YAML parsed in full; Helm templates are regex-scanned; `SealedSecret` is allowed), a PEM private key header, an AWS-style access key id or secret key (all text files), and the dev placeholder value (only in config and manifest files: YAML, JSON, Terraform, templates, scripts, env files, Dockerfiles). Markdown docs are excluded from the placeholder scan only, because `infrastructure/stubs/README.md` documents the dev placeholder. The test also checks that the scanner detects synthetic bad samples, that the script parses, that `-DryRun -AllowDevPlaceholders` lists the 7 pairs without printing values, and that `.env.example` is refused without `-AllowDevPlaceholders`.

## If a secret leaked

1. Treat the value as compromised. Do not only delete the commit: Git history and clones keep it.
2. Change the value at the source (database password, MinIO keys, Grafana admin password).
3. Put the new value in `.env`, re-seal, commit, sync (see Rotate).
4. Rewrite history only with the agreement of the team, and still consider the old value burnt.
5. Record the incident and the date in the evidence folder and tell E3.
