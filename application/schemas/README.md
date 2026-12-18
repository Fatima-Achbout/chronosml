# Event schema and API models

Owner: Engineer 2. Contract: [docs/CONTRACT.md](../../docs/CONTRACT.md) sections 2 and 5.

| File | Content |
|---|---|
| `chronosml_schemas.py` | Self-contained pydantic v2 module: `TransactionEventV1`, `PredictRequest`, `PredictResponse`, `ReadyResponse`, `ErrorResponse`, `validate_event(obj)`, `FEATURE_NAMES` (`Time`, `V1`..`V28`), `MODEL_FEATURES` (`FEATURE_NAMES` + `Amount`, the column order of the model). |
| `export.py` | Writes the JSON Schemas to `json/`. Run `python application/schemas/export.py`. |
| `json/` | Committed JSON Schemas (`transaction-event.v1`, `predict-request`, `predict-response`, `ready-response`, `error-response`). A test compares them with a fresh export. |
| `examples/` | Example payloads with all 30 features (data is synthetic). |

`validate_event(obj)` returns `(event, "")` or `(None, message)`. The message names the
offending field, for example `features.V3 is missing`.

## Versioning rule

The schema is versioned by the `schema_version` field. A breaking change (removed or
renamed field, changed type or meaning) means `schema_version` 2 and the topic
`transactions.v2`, introduced through a contract pull request that changes
`docs/CONTRACT.md`. Adding an optional field is not breaking. After any model change,
re-run `export.py` and commit the updated `json/` files.

## Vendoring rule

Services build with their own folder as Docker context, so they cannot import this
folder. Each service keeps a byte-identical copy of `chronosml_schemas.py` in its own
folder. The tests of the service tasks enforce that the copy equals this file. Edit
only this file, then copy it.
