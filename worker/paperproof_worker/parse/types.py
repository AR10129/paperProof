"""Parser-neutral intermediate structures. Parsers fill these; postprocess turns
them into IR v1. Parser-specific objects (Docling, PyMuPDF) never leave the parser."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Protocol


class ParseFail(Exception):
    """Terminal, user-facing parse failure (maps to a document status); picklable."""

    def __init__(self, doc_status: str, code: str, message: str):
        super().__init__(doc_status, code, message)
        self.doc_status, self.code, self.message = doc_status, code, message

    def __str__(self) -> str:
        return self.message


BBox = tuple[float, float, float, float]


@dataclass
class RawSpan:
    text: str
    bbox: BBox
    conf: float | None = None


@dataclass
class RawCell:
    row: int
    col: int
    text: str
    bbox: BBox | None = None
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False


@dataclass
class RawTable:
    bbox: BBox
    cells: list[RawCell]
    n_rows: int
    n_cols: int
    header_rows: int = 0


@dataclass
class RawBlock:
    type: str  # heading | paragraph | list | kv | header | footer | table
    text: str
    bbox: BBox
    ocr_confidence: float | None = None
    spans: list[RawSpan] = field(default_factory=list)
    table: RawTable | None = None  # set when type == "table"
    boilerplate: bool = False


@dataclass
class PageInput:
    """What preflight learned about a page (job input to parse)."""

    page_no: int
    width: float
    height: float
    page_kind: str
    blank: bool
    rotation: int = 0
    deskew_angle: float = 0.0
    image_key: str | None = None
    dpi: int | None = None


@dataclass
class ParsedPage:
    page_no: int
    blocks: list[RawBlock]  # in reading order
    ocr_used: bool = False


@dataclass(frozen=True)
class ParserInfo:
    name: str
    version: str
    ocr: str
    config: dict[str, Any]

    @property
    def config_hash(self) -> str:
        blob = json.dumps({"name": self.name, "version": self.version, **self.config}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()[:16]


class Parser(Protocol):
    def info(self) -> ParserInfo: ...

    def parse(self, pdf_path: str, pages: list[PageInput]) -> list[ParsedPage]: ...


def union(boxes: list[BBox]) -> BBox:
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def overlap_ratio(inner: BBox, outer: BBox) -> float:
    """Fraction of `inner`'s area that lies inside `outer`."""
    ix0, iy0 = max(inner[0], outer[0]), max(inner[1], outer[1])
    ix1, iy1 = min(inner[2], outer[2]), min(inner[3], outer[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    area = max(1e-6, (inner[2] - inner[0]) * (inner[3] - inner[1]))
    return (ix1 - ix0) * (iy1 - iy0) / area


def center_in(b: BBox, outer: BBox) -> bool:
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    return outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3]
