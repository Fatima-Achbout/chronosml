# ADR 0019: Promotion freeze during an incident

## Status

Proposed

## Decider

E3 with E2

## Contract reference

CONTRACT.md section 3 (environment variables) and section 7 (failure rule); project.txt section 17 Sprint 5 task 4 (an untrusted model candidate cannot be promoted during a traffic incident)

## Context

The promotion policy (`security/policy/approve.py`, T-077) decides from gate reports only. It does not know whether the platform is in trouble. Replacing the champion while error ratio, latency or consumer lag alerts fire adds a change to an unstable system and makes the cause harder to find. All data is SYNTHETIC and the alert thresholds are initial assumptions (docs/observability/alerts.md).

## Options considered

- Freeze in the pipeline only (skip the promote step): the approval record would not show why, and a direct call of the policy would still approve.
- Read the alert state from vmalert: needs a port the contract does not list for this use.
- Query VictoriaMetrics for the `ALERTS` series written by vmalert (ADR-0012) from `approve.py`, plus a manual switch: no new service, the denial is recorded in `approval.json`.

## Decision

Proposed (E3 proposal):

1. `approve.py` queries `VM_URL` (`/api/v1/query`) for `ALERTS{alertstate="firing",alertname=~"<names>"}`. The names are `incident_alerts` of `security/policy/promotion.yaml`: `InferenceHighErrorRate`, `InferenceLatencyP99AboveObjective`, `ConsumerLagHigh` (names from `observability/alerts/chronosml-rules.yml`).
2. Env `CHRONOSML_PROMOTION_FREEZE=true` (also `1`, `yes`, `on`) is a manual freeze.
3. During an incident every new candidate is denied with the reason `incident: ...`. Unsigned or unverified candidates stay denied by the existing checks.
4. Fail closed: a missing `VM_URL`, an unreachable VictoriaMetrics or an unexpected answer is denied with the reason `incident check unavailable: ...`.
5. A rollback of the alias to the recorded previous champion (`--rollback`) is not frozen: that model was already trusted and the gates, including the signature verification, must pass again. The rollback target is chosen by the caller from the `chronosml.previous_champion` tag (ADR-0016); the policy does not check that the candidate really is that version. A rollback is also not blocked when the incident state cannot be read (VictoriaMetrics may be down during the incident itself); the approval record notes it.
6. The pipeline `approve` command passes `--vm-url=<VM_URL>` and `--rollback=<true|false>` (`mlops/pipeline/pipeline.yaml`). `VM_URL` comes from the environment of the pipeline process and `rollback` from the pipeline configuration (default false).

## Consequences

`VM_URL` and `CHRONOSML_PROMOTION_FREEZE` are not in CONTRACT section 3 until a contract PR is merged. Every environment that runs the pipeline must provide `VM_URL` (the local setups of T-079 and T-080 start a VictoriaMetrics without firing alerts). A promotion cannot proceed while VictoriaMetrics is down. Alert names in the policy must follow the rule file: a test compares them.

## How to change

Edit `incident_alerts` in `security/policy/promotion.yaml` (the policy sha256 changes) or the env variables. E3 updates this ADR, `security/policy/README.md` and `tests/security/test_t087_incident_freeze.py` together, then opens a CONTRACT section 3 pull request approved by all three engineers.
