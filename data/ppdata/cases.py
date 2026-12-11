"""Unified eval case format: schemas/eval/eval_case.v1.json is the source of truth (ADR-0006)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from functools import cache
from pathlib import Path
from typing import Any, Literal

import jsonschema
from pydantic import BaseModel, ConfigDict, Field

from ppdata import paths

DocType = Literal["invoice", "receipt", "contract", "purchase_order", "claim_form", "form", "other"]
Split = Literal["dev", "test", "test_unseen_layout", "real_holdout"]
GtQuality = Literal["gold", "synthetic", "verified", "prelabel"]


class EvalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    doc_id: str
    source: str
    doc_type: DocType
    file_path: str
    sha256: str
    ground_truth: dict[str, Any]
    gt_quality: GtQuality
    split: Split
    meta: dict[str, Any] = Field(default_factory=dict)

    def to_json(self) -> dict[str, Any]:
        return self.model_dump(mode="json", exclude_none=False)


@cache
def _validator() -> jsonschema.Draft202012Validator:
    schema = json.loads((paths.schemas_dir() / "eval" / "eval_case.v1.json").read_text(encoding="utf-8"))
    jsonschema.Draft202012Validator.check_schema(schema)
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def validate(case: EvalCase | dict[str, Any]) -> None:
    """Raise jsonschema.ValidationError (best match) if the case violates the schema."""
    obj = case.to_json() if isinstance(case, EvalCase) else case
    err = jsonschema.exceptions.best_match(_validator().iter_errors(obj))
    if err is not None:
        raise err


def write_jsonl(path: Path, cases: Iterable[EvalCase]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="\n") as f:
        seen: set[str] = set()
        for c in cases:
            if c.doc_id in seen:
                raise ValueError(f"duplicate doc_id {c.doc_id}")
            seen.add(c.doc_id)
            validate(c)
            f.write(json.dumps(c.to_json(), ensure_ascii=False, sort_keys=True) + "\n")
            n += 1
    tmp.replace(path)
    return n


def read_jsonl(path: Path) -> Iterator[EvalCase]:
    with path.open(encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield EvalCase.model_validate_json(line)


def all_cases() -> Iterator[EvalCase]:
    d = paths.cases_dir()
    if d.exists():
        for p in sorted(d.glob("*.jsonl")):
            yield from read_jsonl(p)


def money(amount: str, currency: str | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"amount": amount}
    if currency is not None:
        out["currency"] = currency
    return out
