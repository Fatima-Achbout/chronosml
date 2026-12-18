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
| `model/model.json`, `model.json.sha256`, `metadata.json` | Smoke-test model artifact (CONTRACT section 10, format in `models/artifact/ARTIFACT.md`) |

Validators: `tests/_lib/event_schema.py`. Test: `tests/static/test_t008_fixtures.py`.

## Sample model (`model/`)

Real artifact, trained by the training image of `models/training/` on `data/creditcard_sample.csv` (200 SYNTHETIC rows, 4 with `Class=1`; split with `data/prepare.py`, seed 42). It exists to test model loading, artifact verification and inference code. **Its metrics are meaningless**: they come from 40 test rows with a single positive, on synthetic data, and say nothing about model quality.

Parameters: `models/training/params.fixture.yaml` (10 trees, depth 2). Version `0`, `train_date` fixed to `2026-12-18T00:00:00Z` so the bytes are reproducible.

Regeneration (from the repository root, PowerShell; needs Docker). The build is deterministic: `tests/ml/test_t050_training.py` retrains and compares the three files byte for byte.

```powershell
$t = Join-Path $env:TEMP "t050fix"; New-Item -ItemType Directory -Force $t | Out-Null
python data/prepare.py --input tests/fixtures/data/creditcard_sample.csv --out-dir $t --seed 42
docker build -f models/training/Dockerfile -t chronosml-trainer:local models
docker run --rm -v "${t}:/work" chronosml-trainer:local --train /work/train.csv --test /work/test.csv --out /work/model --seed 42 --version 0 --train-date 2026-12-18T00:00:00Z --params /app/params.fixture.yaml
Copy-Item $t\model\* tests\fixtures\model\
```

On Linux or macOS use `-v "$t:/work"` and `cp`. The three files use LF line endings (`.gitattributes`).
