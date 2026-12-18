# ADR 0016: Model promotion tag and alias conventions

## Status

Proposed

## Decider

E2 (gate tags confirmed by E3)

## Contract reference

CONTRACT.md section 7 (alias `champion`, failure rule); section 10; project.txt section 14 Sprint 3 task 4 and section 15

## Context

CONTRACT section 7 says the active model version carries the alias `champion` and that a model failing any check never changes it. The contract is silent on how a candidate is marked in the MLflow registry, how gate results are recorded, and how the previous champion is remembered for rollback. [mlops/PROMOTION.md](../../mlops/PROMOTION.md) describes the promotion path and needs these names. All data is SYNTHETIC.

## Options considered

- Registry stages (`Staging`, `Production`): deprecated in MLflow in favour of aliases and tags.
- Several aliases (`candidate`, `champion`): an alias points to one version only, so gate results cannot be stored on it.
- Tags on the model version plus the single alias `champion`: gate results and lineage stay on the version, and the alias is the only moving pointer.

## Decision

Proposed (E2 proposal, gate tags to be confirmed by E3): use model version tags and the single alias `champion`. Gate tags have the value `passed` or `failed`. The alias is moved only by the promotion pipeline. The tags are:

## Tags

| Tag | Set by | Value |
|---|---|---|
| `chronosml.stage` | registration step, then the pipeline | `candidate` at registration, `rejected` when a gate fails |
| `chronosml.gate.cleanlab` | pipeline | `passed` or `failed` |
| `chronosml.gate.modelscan` | pipeline | `passed` or `failed` |
| `chronosml.gate.evaluation` | pipeline | `passed` or `failed` |
| `chronosml.gate.signature` | pipeline | `passed` or `failed` |
| `chronosml.gate.<name>.report_sha256` | pipeline | sha256 of the report of gate `<name>` |
| `chronosml.previous_champion` | pipeline, on the new champion version | MLflow version number that held `champion` before |

The only alias is `champion`. Rollback moves the alias back to the version in `chronosml.previous_champion`.

## Consequences

Registration (T-064) already sets no alias, which stays true. The inference API keeps loading `models:/chronosml-fraud@champion` at start (CONTRACT section 7) and a new champion takes effect through a rollout restart. An E3 approval record (security/policy) is required before the alias moves. The `modelscan`, `cleanlab`, `evaluation` and `signature` names must match the gate names of ADR-0013.

## How to change

E2 and E3 update this ADR and [mlops/PROMOTION.md](../../mlops/PROMOTION.md) together, then the pipeline code. A change that renames the alias `champion` needs a CONTRACT pull request approved by all three engineers.
