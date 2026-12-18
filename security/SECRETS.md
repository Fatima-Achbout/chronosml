# Secret inventory

Owner: Engineer 3 (policy and inventory). Engineer 1 seals and wires the secrets (CONTRACT section 10, deliverable "list of secrets to seal"). Implements NF-03: no plaintext secret in Git and none in an image. The mechanism is Sealed Secrets, accepted in [ADR-0002](../docs/decisions/0002-secrets-sealed-secrets-vs-vault.md); the policy is [sealed-secrets/POLICY.md](sealed-secrets/POLICY.md) and `sealed-secrets/check_sealed.py` verifies the manifests under `gitops/`. The sealing procedure is in [docs/runbooks/secrets.md](../docs/runbooks/secrets.md).

Everything below is a demo: the dev placeholder values in `.env.example` protect nothing and must never be used outside a throwaway local machine.

## Inventory

| Secret | Consumers | Compose source | Kubernetes source | CI source | Who seals | Rotation |
|---|---|---|---|---|---|---|
| `POSTGRES_USER` | postgres, inference-api, mlflow, prefect | `.env` | Secret `chronosml-postgres`, key `POSTGRES_USER` | not used | Engineer 1 | With the password |
| `POSTGRES_PASSWORD` | postgres, inference-api, mlflow, prefect | `.env` | Secret `chronosml-postgres`, key `POSTGRES_PASSWORD` | not used | Engineer 1 | See Rotation |
| `AWS_ACCESS_KEY_ID` | minio (root user), mlflow, inference-api, model and data jobs | `.env` | Secret `chronosml-minio`, key `AWS_ACCESS_KEY_ID` | not used | Engineer 1 | With the secret key |
| `AWS_SECRET_ACCESS_KEY` | minio (root password), mlflow, inference-api, model and data jobs | `.env` | Secret `chronosml-minio`, key `AWS_SECRET_ACCESS_KEY` | not used | Engineer 1 | See Rotation |
| `GRAFANA_ADMIN_PASSWORD` | grafana (`GF_SECURITY_ADMIN_PASSWORD`) | `.env` | Secret `chronosml-grafana`, key `admin-password` | not used | Engineer 1 | See Rotation |
| `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` (key mode only) | `cosign-sign` job | not used | not used | GitHub Actions secrets of the repository | Engineer 3 | See Rotation |
| `GITHUB_TOKEN` | GHCR login in the build and sign jobs | not used | not used | Provided by GitHub for each run (`secrets.GITHUB_TOKEN`), nothing to store | GitHub | Per run, automatic |

`POSTGRES_USER` is a credential identifier, not a secret by itself. It is sealed with the password because the chart reads both from one Secret.

### Consumers

- Compose: `docker-compose.yml` reads the variables through `${VAR:?...}` interpolation, so a missing value stops `docker compose up`. No service has a literal value.
- Kubernetes: the charts never render a Secret. They reference existing Secrets: `chronosml-postgres` and `chronosml-minio` through `secretKeyRef` in `infrastructure/helm/chronosml-data` and `infrastructure/helm/chronosml-mlops`, `chronosml-grafana` through `secretKeyRef` in `infrastructure/helm/chronosml-obs`, and application pods through `envFromSecrets` of `infrastructure/helm/chronosml-service` (`gitops/envs/local/values-inference-api.yaml` lists `chronosml-postgres`, `gitops/envs/test/values-inference-api.yaml` lists `chronosml-postgres` and `chronosml-minio`).
- CI: `ci.yml` logs in to GHCR with `secrets.GITHUB_TOKEN`.

### Source per environment

| Environment | Where the value comes from |
|---|---|
| Compose | Untracked `.env`, copied from `.env.example` (dev placeholders only). `.env` is in `.gitignore`. |
| Kubernetes (Kind) | `SealedSecret` files in `gitops/secrets/<namespace>/<name>.sealed.yaml`, generated per cluster by `infrastructure/scripts/seal-secrets.ps1` from a local `.env` holding real values. The controller creates the `Secret`. |
| CI | GitHub Actions secrets and the GitHub OIDC token. In keyless mode (ADR-0010 proposal) Cosign needs no stored key: the job requests an OIDC identity token (`id-token: write`). In key mode `COSIGN_PRIVATE_KEY` and `COSIGN_PASSWORD` are GitHub secrets; the key pair is generated outside the repository, only the public key may be committed. |

### Who seals

Engineer 1 seals the five runtime values (`seal-secrets.ps1`) and commits the sealed files. Engineer 3 owns the Cosign key material in key mode and approves any change to this inventory. Nobody commits a plaintext value, a Kubernetes `Secret` with `data` or `stringData`, a `.env` file or a key file.

## Rotation

1. Change the value in the source: `.env` locally, GitHub secrets for CI.
2. Kubernetes: seal again with `seal-secrets.ps1`, commit the sealed files, let ArgoCD sync, restart the workloads that read the Secret. PostgreSQL and MinIO keep their credentials in their own data volume, so change them inside the service as well.
3. Cosign key mode: generate a new key pair, replace both GitHub secrets, publish the new public key and re-sign the images that must stay verifiable. Rotate on any suspected exposure and at every demo reset of the repository.
4. Treat a leaked value as burnt even after the commit is removed: Git history and clones keep it (leak response: [docs/runbooks/secrets.md](../docs/runbooks/secrets.md)).

Rotation cadence for the demo: on suspicion of exposure and before each public demo. This is a project choice, not a compliance requirement.

## Enforcement

The `secrets` gate scans the git-tracked files and the built images:

```bash
bash infrastructure/ci/run-gate.sh secrets
bash infrastructure/ci/run-gate.sh secrets --image <image-ref>
```

Implementation, rules and exit codes: `security/secrets/check_secrets.py`, [secrets/README.md](secrets/README.md) and [ci/README.md](ci/README.md). The gate wiring in `ci.yml` is added by T-069. The static guard `tests/static/test_t021_secrets.py` stays in place as a second check.
