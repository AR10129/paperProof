#!/usr/bin/env bash
# Regenerate Pydantic IR models from the JSON Schema (ADR-0006: the schema is the source).
# Usage: scripts/gen_ir_models.sh [output]   (default: paperproof_worker/ir/models.py)
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=${1:-paperproof_worker/ir/models.py}
uv run --frozen datamodel-codegen \
  --input ../schemas/ir/document_ir.v1.json --input-file-type jsonschema \
  --output "$OUT" --output-model-type pydantic_v2.BaseModel \
  --target-python-version 3.12 --use-annotated --field-constraints --use-double-quotes \
  --disable-timestamp --use-field-description --enum-field-as-literal all \
  --extra-fields forbid --collapse-root-models --formatters ruff-format 2>/dev/null
# Stable header: the generator writes the input path as given.
sed -i '2s#.*#\#   filename:  schemas/ir/document_ir.v1.json#' "$OUT"
