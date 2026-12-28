"""The text work of the stages without queue, storage or database: classify -> extract -> check -> score.

The stages run these in an isolated child (stages/understand.py), the demo page in the browser (browser.py).
So nothing in here may import more than the standard library and rapidfuzz.
"""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from paperproof_worker.classify.segment import CERTAIN, classify_document
from paperproof_worker.confidence import decide, load_scorer
from paperproof_worker.extract.rules import RulesExtractor
from paperproof_worker.extract.types import Candidate, Evidence, Extraction
from paperproof_worker.validate import Flag, validate
from paperproof_worker.validate.injection import suspicious_text


def ir_part(ir: dict[str, Any], start: int, end: int) -> dict[str, Any]:
    """The IR of one document in the file. Page numbers stay those of the file."""
    pages = range(start, end + 1)
    return {
        **ir,
        "pages": [p for p in ir["pages"] if p["page_no"] in pages],
        "blocks": [b for b in ir["blocks"] if b["page_no"] in pages],
        "tables": [t for t in ir["tables"] if any(n in pages for n in t["page_nos"])],
    }


def classify(ir: dict[str, Any]) -> dict[str, Any]:
    labels, parts = classify_document(ir)
    return {
        "labels": {n: (x.label, x.confidence) for n, x in labels.items()},
        "parts": [asdict(p) for p in parts],
    }


def dump(ext: Extraction) -> dict[str, Any]:
    return {
        "doc_type": ext.doc_type,
        "fields": {k: asdict(c) for k, c in ext.fields.items()},
        "line_items": ext.line_items,
        "info": ext.info,
        "structure": ext.structure,
    }


def load(d: dict[str, Any]) -> Extraction:
    fields = {
        k: Candidate(c["value"], c["status"], tuple(Evidence(**e) for e in c["evidence"]), c.get("origin"))
        for k, c in d["fields"].items()
    }
    return Extraction(d["doc_type"], fields, d["line_items"], d["info"], d.get("structure", []))


def extract(ir: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    ex = RulesExtractor()
    return {
        p["id"]: dump(ex.extract(ir_part(ir, p["page_start"], p["page_end"]), p["doc_type"])) for p in parts
    }


def check(ir: dict[str, Any], raw: dict[str, Any], parts: list[dict[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for p in parts:
        flags: list[Flag] = []
        if p["confidence"] < CERTAIN:
            msg = f"read as {p['doc_type']} with confidence {p['confidence']:.2f}"
            flags.append(Flag("DOC_TYPE_UNCERTAIN", "high", msg))
        if p["id"] in raw["over_budget"]:
            msg = "extraction stopped: the cost limit for this file would be exceeded"
            flags.append(Flag("BUDGET_EXCEEDED", "high", msg))
        part = ir_part(ir, p["page_start"], p["page_end"])
        if talks := suspicious_text(part):
            msg = "the document contains text that addresses a language model; check every value"
            flags.append(Flag("SUSPICIOUS_TEXT", "high", msg, evidence=talks))
        fields: dict[str, Any] = {}
        structure: list[dict[str, Any]] = []
        items: list[dict[str, Any]] = []
        if r := raw["results"].get(p["id"]):
            v = validate(load(r), part)
            fields, items = {k: asdict(f) for k, f in v.fields.items()}, v.line_items
            flags += v.flags
            structure = r.get("structure", [])
        out[p["id"]] = {
            "fields": fields,
            "line_items": items,
            "flags": [asdict(f) for f in flags],
            "structure": structure,
        }
    return out


def score(
    ir: dict[str, Any], validated: dict[str, Any], parts: list[dict[str, Any]], threshold: float | None
) -> dict[str, Any]:
    scorer = load_scorer()
    out: dict[str, Any] = {}
    for p in parts:
        part_ir = ir_part(ir, p["page_start"], p["page_end"])
        fields, sign_off = decide(
            scorer, p["doc_type"], validated["results"][p["id"]], part_ir, validated["versions"], threshold
        )
        out[p["id"]] = {
            "fields": [asdict(f) for f in fields],
            "sign_off": sign_off,
            "threshold": scorer.threshold(p["doc_type"], threshold),
        }
    return out
