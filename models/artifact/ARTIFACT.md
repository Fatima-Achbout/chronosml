# Model artifact format

Implements [docs/CONTRACT.md](../../docs/CONTRACT.md) section 7. Library: [chronosml_artifact.py](chronosml_artifact.py) (Python stdlib only, so a service can vendor a byte-identical copy). Models are trained on SYNTHETIC data; metrics in `metadata.json` describe that data only and never real-world performance.

## Layout

```
<dir>/
  model.json          XGBoost native JSON from Booster.save_model
  model.json.sha256   '<64 hex>  model.json' + LF (sha256sum -c compatible)
  metadata.json       sorted keys, LF
  model.json.sig      optional, Cosign signature (Engineer 3)
  model.json.bundle   optional, Cosign bundle (Engineer 3)
  model.json.pem      optional, Cosign certificate (Engineer 3)
```

Any other file or sub-directory is rejected. Forbidden extensions: `.pkl .pickle .joblib .dill .pt .pth .h5 .keras .sav .npy .npz .zip .tar .gz`.

## metadata.json fields

| Field | Meaning |
|---|---|
| `model_name` | Always `chronosml-fraud` (MLflow registered model name). |
| `version` | MLflow model version, written as a string of digits (`"1"`, `"2"`). `"0"` means a local unregistered build that never went through the registry. |
| `train_date` | ISO 8601 UTC timestamp of training, e.g. `2026-12-18T16:00:00Z`. |
| `metrics` | Object of evaluation metrics computed by code from a real run (synthetic data). |
| `feature_names` | Ordered input features, exactly `MODEL_FEATURES`: `Time`, `V1`..`V28`, `Amount`. |
| `data_version` | Identifier of the dataset version used (for example a DVC revision or dataset sha256). |

## Hash format

`model.json.sha256` holds one line: lowercase SHA-256 hex of `model.json`, two spaces, `model.json`, LF. `sha256sum -c model.json.sha256` run inside the directory validates it. The verifier also accepts a single separator space.

## Signatures

Engineer 3 signs `model.json` with Cosign and stores the result next to it as `model.json.sig` (plus `model.json.bundle` or `model.json.pem` depending on the Cosign mode, ADR-0010). Signatures are optional for the format check; promotion and deploy gates (CONTRACT section 9) require them. This library does not verify signatures.

## Export name

`export_name(version)` returns `chronosml-fraud-v<version>.json`, the file name used when `model.json` is exported outside the artifact directory.

## Verify

```
python models/artifact/chronosml_artifact.py verify <dir>
```

Exit 0 valid, 1 invalid (one `INVALID:` line per problem on stderr), 2 usage error.

## Loading rules for the inference API

1. Call `verify_artifact(dir)` before loading. A non-empty result means refuse to load and keep the previous model serving.
2. Load only `model.json` with `xgboost.Booster().load_model`. Never unpickle anything; refuse any directory containing a forbidden extension.
3. Use `metadata.json` `version` for `/ready`, `X-Model-Version`, `/predict` and `chronosml_model_info`.
4. Feature order for inference is `feature_names`, equal to `MODEL_FEATURES`.
