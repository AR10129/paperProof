"""The pipeline inside a web page (Pyodide): words with their places in, the result of the api out.

The page reads the text layer of a PDF with pdf.js, and web/src/live.worker.ts calls `run`. The stages are
those of the server (steps.py). What is missing is Docling, OCR and the database: scans cannot be read, and
lines and tables are put together here.
"""

from __future__ import annotations

import json
from statistics import median
from typing import Any

from paperproof_worker import steps
from paperproof_worker.classify.model import CLASSIFIER_VERSION
from paperproof_worker.extract.layout import Line, Segment, build_lines
from paperproof_worker.extract.rules import RulesExtractor, _is_table_head, _is_total
from paperproof_worker.extract.types import DOC_TYPES
from paperproof_worker.parse.postprocess import assemble, section_number
from paperproof_worker.parse.types import (
    BBox,
    PageInput,
    ParsedPage,
    ParserInfo,
    RawBlock,
    RawCell,
    RawSpan,
    RawTable,
    union,
)
from paperproof_worker.validate import RULE_VERSION
from paperproof_worker.validate.injection import INJECTION_VERSION

PARSER = ParserInfo("text-layer", "1", "none", {})
MIN_WORDS_PER_PAGE = 5  # fewer: a scan, with at most a stamp in its text layer


def _box(s: Segment) -> BBox:
    return (s.x0, s.y0, s.x1, s.y1)


def _rows(words: list[RawSpan], page_no: int) -> list[Line]:
    """Lines as the extractor sees them; `block_id` of a segment is not used."""
    block = {"block_id": "", "page_no": page_no, "text": "", "bbox": [0, 0, 0, 0]}
    return build_lines({"blocks": [{**block, "spans": [{"text": w.text, "bbox": w.bbox} for w in words]}]})


def _table(lines: list[Line], i: int) -> tuple[RawTable, int] | None:
    """The table whose header is line i, and the line after it. Cells go to the nearest column."""
    head = lines[i].segments
    grid: list[list[list[Segment]]] = [[[s] for s in head]]
    end = i + 1
    for ln in lines[i + 1 :]:
        above = lines[end - 1]
        if ln.y0 - above.y1 > 3 * max(s.height for s in above.segments) or _is_total(ln.text):
            break
        row: list[list[Segment]] = [[] for _ in head]
        for s in ln.segments:
            far = [max(h.x0 - s.x1, s.x0 - h.x1, 0) + abs((h.x0 + h.x1) - (s.x0 + s.x1)) / 1000 for h in head]
            row[far.index(min(far))].append(s)
        grid.append(row)
        end += 1
    if len(grid) < 2:
        return None
    cells = [
        RawCell(r, c, " ".join(s.text for s in segs), union([_box(s) for s in segs]), is_header=r == 0)
        for r, row in enumerate(grid)
        for c, segs in enumerate(row)
        if segs
    ]
    return RawTable(union([c.bbox for c in cells if c.bbox]), cells, len(grid), len(head), 1), end


def _blocks(lines: list[Line], words: list[RawSpan]) -> list[RawBlock]:
    out: list[RawBlock] = []
    open_: list[list[Segment]] = []
    i = 0
    while i < len(lines):
        if _is_table_head(lines[i]) and (found := _table(lines, i)):
            t, i = found
            rows: dict[int, list[str]] = {}
            for c in t.cells:
                rows.setdefault(c.row, []).append(c.text)
            text = "\n".join(" | ".join(r) for r in rows.values())
            out.append(RawBlock("table", text, t.bbox, table=t))
            continue
        for s in lines[i].segments:
            # Goes on under what is above it in the same column, unless a new clause starts.
            on = next(
                (
                    b
                    for b in reversed(open_)
                    if 0 <= s.y0 - b[-1].y1 + 0.5 * s.height <= 1.4 * s.height
                    and abs(s.height - b[-1].height) <= 0.25 * s.height
                    and (abs(s.x0 - b[-1].x0) <= 2 * s.height or (b[-1].x0 <= s.x0 <= b[-1].x1))
                ),
                None,
            )
            if on is None or section_number(s.text, "paragraph"):
                open_.append([s])
            else:
                on.append(s)
        i += 1
    size = median(s.height for b in open_ for s in b) if open_ else 1.0
    for b in open_:
        text = "\n".join(s.text for s in b)
        big = len(b) <= 2 and len(text) <= 120 and b[0].height >= 1.15 * size
        out.append(RawBlock("heading" if big else "paragraph", text, union([_box(s) for s in b])))
    for w in words:
        x, y = (w.bbox[0] + w.bbox[2]) / 2, (w.bbox[1] + w.bbox[3]) / 2
        inside = [b for b in out if b.bbox[0] <= x <= b.bbox[2] and b.bbox[1] <= y <= b.bbox[3]]
        if inside:  # the smallest: a box around an indented paragraph can cover its neighbour
            min(inside, key=lambda b: (b.bbox[2] - b.bbox[0]) * (b.bbox[3] - b.bbox[1])).spans.append(w)
    return sorted(out, key=lambda b: (round(b.bbox[1] / 4), b.bbox[0]))


def to_ir(pages: list[dict[str, Any]]) -> dict[str, Any]:
    """`pages`: page_no, width, height and words [text, x0, y0, x1, y1] in points from the top left."""
    given, parsed = [], []
    for p in pages:
        words = [
            RawSpan(t, (x0, y0, x1, y1))
            for t, x0, y0, x1, y1 in p["words"]
            if t.strip() and x1 > x0 and y1 > y0
        ]
        blank = not words
        given.append(PageInput(p["page_no"], p["width"], p["height"], "native_text", blank))
        parsed.append(ParsedPage(p["page_no"], _blocks(_rows(words, p["page_no"]), words)))
    return assemble(
        document_id="", source_sha256="", normalized_sha256="", parser=PARSER, pages_in=given, parsed=parsed
    )


class NoText(Exception):
    """A scan or a photo."""


def understand(pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The documents in the file, as GET /v1/documents/{id}/result gives them."""
    if sum(len(p["words"]) for p in pages) < MIN_WORDS_PER_PAGE * len(pages):
        raise NoText
    ir = to_ir(pages)
    parts = [{**p, "id": f"sub{n}"} for n, p in enumerate(steps.classify(ir)["parts"], 1)]
    todo = [p for p in parts if p["doc_type"] in DOC_TYPES]
    versions = {
        "classifier": CLASSIFIER_VERSION,
        "validate": RULE_VERSION,
        "injection": INJECTION_VERSION,
        **RulesExtractor().versions(),
    }
    raw = {"versions": versions, "results": steps.extract(ir, todo), "over_budget": []}
    checked = steps.check(ir, raw, parts)
    routed = steps.score(ir, {"versions": versions, "results": checked}, parts, None)
    out = []
    for p in parts:
        r, route = checked[p["id"]], {f["field"]: f for f in routed[p["id"]]["fields"]}
        fields = {
            name: {
                "id": f"{p['id']}.{name}",
                "version": 1,
                **f,
                "confidence": route[name]["confidence"],
                "route": route[name]["route"],
                "review_reasons": route[name]["reasons"],
                "settled": route[name]["route"] == "auto_accepted",
                "review": None,
            }
            for name, f in r["fields"].items()
        }
        out.append(
            {
                "id": p["id"],
                "page_start": p["page_start"],
                "page_end": p["page_end"],
                "doc_type": p["doc_type"],
                "doc_type_confidence": p["confidence"],
                "status": "needs_review",
                "version": 1,
                "sign_off": {"reasons": routed[p["id"]]["sign_off"], "by": None, "at": None},
                "fields": fields,
                "line_items": r["line_items"],
                "structure": r["structure"],
                "flags": r["flags"],
            }
        )
    return out


def run(pages: str) -> str:
    """JSON in and out, for a page that has no other types."""
    try:
        return json.dumps({"documents": understand(json.loads(pages))}, ensure_ascii=False)
    except NoText:
        return json.dumps({"error": "no_text"})
