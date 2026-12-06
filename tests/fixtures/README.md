# Test fixtures (STUBS)

STUB fixtures until E2 delivers the real sample events, sample model and `application/db/init.sql` (CONTRACT.md section 10). Replace them with the Engineer 2 deliverables when available.

Purpose: let Engineer 1 test the platform (Compose, CI, validators) against the contract without waiting for application code.

All data here is synthetic. It contains no personal data and is not the Kaggle credit-card dataset.

| Path | Content (contract section) |
|---|---|
| `events/valid/*.json` | Valid events: fraud labelled, legit labelled, unlabelled |
| `events/invalid/*.json` | Invalid events; `expected.json` maps each file to an expected error substring |
| `events/sample.jsonl` | The valid events, one per line |
| `api/*.json` | Inference API payloads and readiness responses (section 2) |
| `data/generate_sample.py` | Generates `creditcard_sample.csv` (seed 42, 200 rows, 4 with `Class=1`) |
| `data/creditcard_sample.csv` | Generated synthetic dataset |
| `db/init.sql` | SQL of CONTRACT section 6 with a STUB header |

Validators: `tests/_lib/event_schema.py`. Test: `tests/static/test_t008_fixtures.py`.
