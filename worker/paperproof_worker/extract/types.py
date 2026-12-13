"""What every extractor returns, whether rules or an LLM produced it."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any, Protocol

DOC_TYPES = ("invoice", "receipt", "contract")
SCHEMA_VERSIONS = {"invoice": "v1", "receipt": "v1", "contract": "v2"}
SCHEMAS = ", ".join(f"{k}.{v}" for k, v in sorted(SCHEMA_VERSIONS.items()))
LINE_KEYS = ("description", "quantity", "unit_price", "amount")


@dataclass(frozen=True)
class Evidence:
    block_id: str
    quote: str


@dataclass(frozen=True)
class Candidate:
    """A raw value as printed. `value` is a list only for list fields (contract parties)."""

    value: str | list[str] | None
    status: str = "found"  # found | not_found | ambiguous
    evidence: tuple[Evidence, ...] = ()
    # Contracts: which part of the file the value is from and what it replaced (extract/contracts.py).
    origin: dict[str, Any] | None = None


@dataclass
class Extraction:
    doc_type: str
    fields: dict[str, Candidate]
    line_items: list[dict[str, str | None]] = field(default_factory=list)
    info: dict[str, Any] = field(default_factory=dict)  # tokens, cost, model version
    structure: list[dict[str, Any]] = field(
        default_factory=list
    )  # contracts: agreement, exhibits, amendments


class Extractor(Protocol):
    name: str

    def versions(self) -> dict[str, str]: ...

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction: ...


def schemas_dir() -> Path:
    env = os.environ.get("PP_SCHEMAS_DIR")
    return Path(env) if env else Path(__file__).resolve().parents[3] / "schemas"


@cache
def extraction_schema(doc_type: str) -> dict[str, Any]:
    if doc_type not in DOC_TYPES:
        raise ValueError(f"no extraction schema for {doc_type!r}")
    path = schemas_dir() / "extraction" / f"{doc_type}.{SCHEMA_VERSIONS[doc_type]}.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def field_names(doc_type: str) -> tuple[str, ...]:
    return tuple(extraction_schema(doc_type)["properties"]["fields"]["properties"])
