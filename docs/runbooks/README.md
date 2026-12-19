# Runbooks index

## Purpose

Entry point for the operational documentation of ChronosML (project.txt section 8, Sprint 6 task 3, and the handover of section 12.7). It lists every runbook with its purpose and owner, and says which one to open for deploy, inspect, scale, rollback and recovery. Everything here is a demonstration platform on simulated data. Nothing in these runbooks records a real measurement or a real run: evidence fields stay placeholders until an operator fills them.

## Prerequisites

- A clone of the repository and, for the Compose path, Docker with Compose v2 and a `.env` copied from `.env.example`.
- For the Kubernetes path: Kind, `kubectl`, Terraform, ArgoCD CLI and the Argo Rollouts kubectl plugin (see [deploy.md](deploy.md)).
- The Engineer 2 and Engineer 3 code is in the repository (`application/`, `data/`, `models/`, `mlops/`, `security/`). Their scripts are referenced from the runbooks: `mlops/demo/`, `security/scenarios/`, `application/perf/`, `security/audit/` and `models/evaluation/`. The E1 stubs of [local-compose.md](local-compose.md) stay for platform tests. A step marked "E2 deliverable" or "E3 deliverable" refers to a path that is still missing.

## Steps

Pick the task, open the runbook, follow it from the top.

| Task | Open |
|---|---|
| Deploy (Compose, or Kind with ArgoCD) | [deploy.md](deploy.md) |
| Inspect health, logs, dashboards, alerts, decisions, model version | [inspect.md](inspect.md) |
| Scale, toggle the forecast trigger, override and revert | [scale.md](scale.md) |
| Roll back a release | [upgrade-rollback.md](upgrade-rollback.md) |
| Recover from a failure or reset the environment | [recover.md](recover.md) |

### Index of all runbooks

| Runbook | Purpose | Owner |
|---|---|---|
| [README.md](README.md) | This index | Engineer 1 (Platform / DevOps) |
| [deploy.md](deploy.md) | Deploy with Compose or with Kind, Terraform and ArgoCD | Engineer 1 |
| [inspect.md](inspect.md) | Inspect health, logs, dashboards, alerts, decisions and the active model | Engineer 1 |
| [scale.md](scale.md) | KEDA bounds, forecast and lag triggers, manual override | Engineer 1 |
| [recover.md](recover.md) | Recover from crashes, data volume problems, backlog, lost secrets, lost cluster | Engineer 1 |
| [upgrade-rollback.md](upgrade-rollback.md) | Clean deploy, upgrade, canary abort and rollback through GitOps | Engineer 1 |
| [gitops-release.md](gitops-release.md) | CI release flow, artifacts, signatures, blocked release | Engineer 1 (security policy: Engineer 3) |
| [local-compose.md](local-compose.md) | Start, status, reset and troubleshoot the Compose stack | Engineer 1 |
| [kind-cluster.md](kind-cluster.md) | Create, verify and delete the local Kind cluster | Engineer 1 |
| [secrets.md](secrets.md) | Seal, rotate and re-seal secrets with Sealed Secrets | Engineer 1 (inventory to confirm with Engineer 3) |
| [load-tests.md](load-tests.md) | Baseline and spike load tests with k6 | Engineer 1 |
| [chaos.md](chaos.md) | Bounded Chaos Mesh experiments in the test namespace | Engineer 1 |
| [demo.md](demo.md) | Resettable demonstration environment (`demo.ps1`) and scenario run order | Engineer 1 |
| [scenario-3-predictive-scaling.md](scenario-3-predictive-scaling.md) | Reactive versus forecast-assisted scaling run and evidence capture | Engineer 1 (forecast: Engineer 2) |

| [scenario-1-blocked-release.md](scenario-1-blocked-release.md) | Scenario 1 platform side: a failed cleanlab or modelscan gate blocks the release and the active model is unchanged | Engineer 1 (data checks and signing policy: Engineers 2 and 3) |
| [scenario-2-progressive-model-rollout.md](scenario-2-progressive-model-rollout.md) | Scenario 2 platform side: canary rollout of a new model version with a zero-5xx availability check | Engineer 1 (drift and retraining: Engineer 2) |

Owners follow `docs/CODEOWNERS` and CONTRACT section 10.

## Verification

Run `python -m pytest tests/repo/test_t041_runbooks.py`. It checks that this index lists every runbook file, that links resolve, that the new runbooks have the same headings, that every repository path, Grafana dashboard uid and alert name they mention exists. It does not run any command from the runbooks.

## Abort or rollback

The index changes no state. To undo an edit to a runbook, revert the commit that changed it.

## Evidence

Evidence of real runs goes to `docs/evidence/` using the templates and the test ID format described in `docs/evidence/README.md`. Runbooks contain placeholders only.
