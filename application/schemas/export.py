"""Export the JSON Schemas of chronosml_schemas.py.

Usage: python application/schemas/export.py [output_dir]
Default output: application/schemas/json/ (committed).
"""
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import chronosml_schemas as cs  # noqa: E402

DIALECT = "https://json-schema.org/draft/2020-12/schema"

MODELS = {
    "transaction-event.v1.schema.json": cs.TransactionEventV1,
    "predict-request.schema.json": cs.PredictRequest,
    "predict-response.schema.json": cs.PredictResponse,
    "ready-response.schema.json": cs.ReadyResponse,
    "error-response.schema.json": cs.ErrorResponse,
}


def build_schemas():
    """Return {file name: schema dict}."""
    result = {}
    for name, model in MODELS.items():
        schema = {"$schema": DIALECT}
        schema.update(model.model_json_schema(mode="validation"))
        result[name] = schema
    return result


def render(schema):
    return (json.dumps(schema, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def export(out_dir=None):
    """Write the schema files (LF line endings) and return their paths."""
    out = Path(out_dir) if out_dir else HERE / "json"
    out.mkdir(parents=True, exist_ok=True)
    paths = []
    for name, schema in build_schemas().items():
        path = out / name
        path.write_bytes(render(schema))
        paths.append(path)
    return paths


if __name__ == "__main__":
    for written in export(sys.argv[1] if len(sys.argv) > 1 else None):
        print(written)
