# Upgrade and rollback runbook

This runbook covers a clean deployment, an upgrade, the automatic abort of a bad canary and manual rollback, all through GitOps. It supports Sprint 6 task 1 of project.txt section 8 (NF-02 progressive replacement, NF-08 keep the last good version).

The live rehearsal needs a Kind cluster, ArgoCD and a CI run. It is a manual step. Nothing in this file records a real result: every evidence field is a placeholder.

Related: [GitOps release runbook](gitops-release.md), [Kind cluster runbook](kind-cluster.md), [Secrets runbook](secrets.md), [ADR-0015](../decisions/0015-canary-analysis-thresholds.md).

## Clean deploy

1. Create the cluster and install the add-ons with Terraform (see `infrastructure/terraform/README.md`):

   ```bash
   cd infrastructure/terraform
   terraform init
   terraform apply
   ```

2. Seal and commit the secrets as described in [Secrets runbook](secrets.md).
3. Bootstrap ArgoCD with the project and the root application (app of apps, see `gitops/argocd/README.md`):

   ```bash
   kubectl apply -n argocd -f gitops/argocd/project.yaml -f gitops/argocd/root.yaml
   ```

4. Wait until every application is `Synced` and `Healthy`:

   ```bash
   argocd app list
   kubectl argo rollouts get rollout inference-api -n chronosml-app
   ```

## Upgrade

1. Merge a change to `main`. The CI `deploy` job commits `deploy: <short sha> [skip ci]`, which changes `image.tag` in `gitops/envs/local/values-<service>.yaml` (see [GitOps release runbook](gitops-release.md)).
2. ArgoCD syncs the commit. Argo Rollouts starts the canary (25, 50, then 100 percent, with analysis `chronosml-canary-health`).
3. Watch the canary:

   ```bash
   kubectl argo rollouts get rollout inference-api -n chronosml-app --watch
   ```

4. Record the ArgoCD history:

   ```bash
   argocd app history chronosml-inference-api
   ```

## Automatic abort

If the analysis fails (5xx ratio not below the threshold of ADR-0015), Argo Rollouts aborts the canary on its own. The stable ReplicaSet keeps all the traffic and the rollout status becomes `Degraded`. Users keep being served by the previous version.

The Git repository still contains the bad tag, so the desired state differs from what runs. Fix it with a manual rollback commit (next section), or push a corrected version.

## Manual rollback

### Option A: Git rollback (preferred)

Use `infrastructure/scripts/gitops_rollback.py`. It reuses `infrastructure/scripts/update_image_tag.py`, accepts only valid tags (never `latest`) and never pushes.

```bash
# show the diff to the previous distinct tag, change nothing
python infrastructure/scripts/gitops_rollback.py --service inference-api --previous --dry-run

# restore the previous tag and create the commit "rollback: inference-api <old> -> <new>"
python infrastructure/scripts/gitops_rollback.py --service inference-api --previous --commit

# or restore a chosen tag
python infrastructure/scripts/gitops_rollback.py --service inference-api --to-tag <TAG> --commit
```

Then push manually (the operator's step, through the normal review rules): `git push`. ArgoCD syncs the rollback commit and the canary runs again towards the restored version.

### Option B: emergency, cluster first

Use this only when the bad version is being promoted and Option A is too slow:

```bash
kubectl argo rollouts abort inference-api -n chronosml-app
kubectl argo rollouts undo inference-api -n chronosml-app
```

Then make the Git commit with Option A right away. Without it, the desired state in Git still holds the bad tag, and ArgoCD self-heal re-syncs the bad version.

## E3 verification

Engineer 3 verification (`security/deploy/verify_release.py`, T-085) checks signatures, mutable tags, KEDA bounds and secret references of the release in Git. Run it from the repository root before pushing an upgrade commit and before pushing a rollback commit. The rollback target must verify like any other release. It needs PyYAML, bash and cosign, and the same `COSIGN_MODE` variables as the CI `verify` gate ([SIGNING.md](../../security/cosign/SIGNING.md)).

```bash
# before an upgrade or a redeployment: the tags committed in gitops/envs/local
python security/deploy/verify_release.py --env local

# before a rollback: verify the target tag, then run gitops_rollback.py
python security/deploy/verify_release.py --env local --service inference-api --rollback-to inference-api=<TAG>
```

Exit 0 means every image resolved to a digest and verified. Exit 1 means blocked (unsigned image, `latest` or other mutable tag, a changed secret reference, KEDA bounds other than min 1 / max 4, a literal secret value). Exit 2 means the check could not run (registry or tool unavailable). On 1 or 2, do not push. Residual risk: the local cluster has no admission controller, so a manual `kubectl apply` is not checked (see SIGNING.md).

## Model rollback

The model is not rolled back by this runbook. The active model is the MLflow alias `champion` (CONTRACT section 7), which Engineer 2 owns. Engineer 1 never changes it. To return to a previous model, Engineer 2 moves the alias to the earlier version, then restarts or waits for the inference API to reload it.

## Rehearsal checklist

Run on a Kind cluster, then fill the table. Leave the placeholders when nothing was run.

- [ ] Clean deploy: all applications `Synced` and `Healthy`.
- [ ] Upgrade: new tag deployed through the canary to 100 percent.
- [ ] Automatic abort: a failing version is aborted and the stable version keeps serving.
- [ ] Rollback with `gitops_rollback.py`, pushed, and synced by ArgoCD.
- [ ] Emergency `abort` and `undo`, followed by the Git commit.
- [ ] Request error count measured during each change (NF-02).

| Item | Value |
|---|---|
| Operator | `<OPERATOR>` |
| Timestamps (clean deploy, upgrade, abort, rollback) | `<TIMESTAMPS_UTC>` |
| Versions (old tag, new tag, restored tag) | `<VERSIONS>` |
| ArgoCD history output | `<ARGOCD_HISTORY_REFERENCE>` |
| Rollout status output | `<ROLLOUT_OUTPUT_REFERENCE>` |
| Request error count during the change | `<ERROR_COUNT_DURING_CHANGE>` |
| Rollback commit hash | `<ROLLBACK_COMMIT>` |
