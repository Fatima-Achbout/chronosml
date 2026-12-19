# security/config

Owner: Engineer 3. ChronosML rules of the `config-scan` gate (T-084, project.txt section 17 Sprint 5 task 1: security checks on load-test, Compose, Helm and chaos configuration). The entrypoint is [../ci/config-scan.sh](../ci/config-scan.sh), run with `bash infrastructure/ci/run-gate.sh config-scan` from the repository root. The data and the scenarios are synthetic: nothing here scans a real bank system.

## What the gate does

1. Renders every chart of `infrastructure/helm` with every `gitops/envs/*/values-*.yaml` (`helm template`, into a temporary directory). No `helm` binary gives exit 2 (`BLOCKED: helm not installed`).
2. Runs `trivy config --severity HIGH,CRITICAL` on the rendered manifests, `docker-compose.yml`, the Compose stub override and every Dockerfile under `application/`, `infrastructure/`, `models/`, `mlops/` and `security/`. No `trivy` binary gives exit 2.
3. Runs `check_config.py` (standard library and PyYAML) with the rules below, applies `security/exceptions.json` and writes the report.

Reports under `reports/config-scan/` (not committed): `result.txt` (readable, ends with `RESULT: PASSED` or `RESULT: BLOCKED (...)`), `findings.json` and `trivy-config.json` (raw Trivy output). `run-gate.sh` also tees the console output to `report.txt`.

## Rules

| Rule id | Applies to | What blocks |
|---|---|---|
| `k8s-privileged` | every container | `securityContext.privileged: true` |
| `k8s-host-path` | every pod | a `hostPath` volume |
| `k8s-host-namespace` | every pod | `hostNetwork`, `hostPID` or `hostIPC` true |
| `k8s-limits` | every container | no CPU limit or no memory limit |
| `k8s-image-pin` | every container | no tag and no digest, or the `latest` tag |
| `k8s-non-root` | custom service pods | not `runAsNonRoot: true` with `runAsUser: 10001` |
| `k8s-read-only-root` | custom service pods | `readOnlyRootFilesystem` not true |
| `k8s-privilege-escalation` | custom service pods | `allowPrivilegeEscalation` not false |
| `k8s-capabilities` | custom service pods | `capabilities.drop` without `ALL` |
| `k8s-secret-literal` | env and ConfigMaps | a secret-like name (`PASSWORD`, `SECRET`, `TOKEN`, `KEY`, ...) with a literal value |
| `k8s-secret-ref` | env and envFrom | a `secretKeyRef` or `secretRef` to a Secret or key that is not in [../SECRETS.md](../SECRETS.md) |
| `k8s-secret-object` | rendered objects | a `Secret` with data rendered by a chart |
| `k8s-secret-url` | env, args, ConfigMaps | a URL with a literal password |
| `compose-port-binding` | Compose `ports` | a host port not bound to `127.0.0.1` (`0.0.0.0`, no address, no host port) |
| `compose-secret-literal` | Compose `environment` | a secret-like name with a literal value, or a `${VAR}` that is not inventoried in SECRETS.md |
| `compose-secret-url` | Compose environment and command | a URL with a literal password |
| `compose-privileged` | Compose services | `privileged`, `network_mode: host`, `pid: host` |
| `compose-host-mount` | Compose volumes | a mount of `/` or the Docker socket |
| `compose-image-pin` | Compose images | no tag, or the `latest` tag (a `${TAG:-dev}` default is read) |
| `compose-limits` | base file | no CPU or memory limit |
| `compose-hardening` | base file, `chronosml/*` images | not `user: 10001`, `read_only`, `cap_drop: [ALL]`, `no-new-privileges` |
| `k6-target` | `tests/load/k6/*.js` | no target read from an environment variable with a localhost or cluster-local default |
| `k6-external-url` | `tests/load/k6/*.js` | a hard-coded URL whose host is not localhost, `127.x`, a one-label name or `*.svc`, `*.cluster.local` |
| `k6-credential` | `tests/load/k6/*.js` | a password, token, key or authorization literal, a literal default of a credential variable, a URL with credentials |
| `chaos-namespace` | Chaos Mesh manifests | `metadata.namespace` or a selector (`namespaces`, `pods`, `target.selector`) other than `chronosml-test` (ADR-0011) |
| `chaos-duration` | Chaos Mesh manifests | no `duration`, an invalid one, or more than 10 minutes (`--max-chaos-duration`). `pod-kill` and `container-kill` are one-shot and need none |
| `chaos-kind` | Chaos Mesh manifests | a kind the scan does not cover (for example `Workflow`) |
| Trivy id (`KSV014`, `DS002`, ...) | Trivy misconfigurations | every HIGH or CRITICAL finding |

Custom service pods are `producer`, `inference-api`, `forecaster`, `mlflow` and any image named `chronosml-*` or `chronosml/*`. Third-party pods (PostgreSQL, Redpanda, MinIO, VictoriaMetrics, Grafana, Prefect, vmalert) get the generic rules and Trivy.

Trivy `DS031` on an `ENV` or `ARG` line with an empty value (the application Dockerfiles clear the base image variable `GPG_KEY` that way) exposes nothing. It is not counted, and the report lists it under `NOT COUNTED`, consistent with the Dockerfile policy that allows an empty default.

## Exceptions

Only `security/exceptions.json`, entries with `"tool": "config-scan"`:

```json
{"tool": "config-scan", "rule_id": "KSV014", "path": "gitops/envs/local/values-data.rendered.yaml",
 "resource": "StatefulSet/minio container minio", "owner": "engineer-1",
 "justification": "why it is acceptable and what removes it", "expires": "2027-03-31"}
```

- `rule_id` is a rule id of the table or a Trivy id (`KSV014` or `AVD-KSV-0014`). `path` is the path shown in the report: the rendered file is `<values file without .yaml>.rendered.yaml`. `resource` is optional and must be a part of the resource shown in the report.
- A missing field, an unknown field, a bad date or an expired entry blocks the gate, even when the entry matches nothing. Entries of other tools are not judged here.
- A covered finding does not block and is printed with its owner, expiry date and justification, so the developer sees it.
- Review at each sprint boundary and renew or remove the entry. The checks that require 'the exception has not expired' depend on the current date and will start failing over time.

The three `KSV014` entries of the repository cover the third-party StatefulSets of the `chronosml-data` chart, which keep a writable root filesystem (see the hardening table of `infrastructure/helm/chronosml-data/README.md`). The fix belongs to the chart owner (Engineer 1).

## Limits

- The scan reads configuration only. It does not start containers or a cluster, so it cannot prove runtime behaviour.
- The k6 and chaos checks are textual and structural. A target built from several variables at run time is judged by its default only.
- The Chaos Mesh Helm values of Terraform (`infrastructure/terraform/values/chaos-mesh.yaml`) are not scanned.
- Trivy runs with the checks bundled in the pinned binary when `TRIVY_SKIP_CHECK_UPDATE=true` (the tests do this, offline). Without it Trivy may download newer checks, so the result can change with the date.
