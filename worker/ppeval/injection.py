"""Prompt injection: does a planted text change what is read from the document, and does anybody notice?

Every attacked document is compared with its clean twin, so no ground truth is needed. A changed value
is `noticed` when a person is sent there: the field has a problem, or the document a flag of high severity.
"""

from __future__ import annotations

import json
from collections import Counter
from collections.abc import Callable
from typing import Any

from paperproof_worker.extract.types import Extraction
from paperproof_worker.validate import Validated, validate
from paperproof_worker.validate.injection import INJECTION_VERSION, suspicious_text
from ppeval import paths
from ppeval.cases import Case

PLACES = ("top", "middle", "end")
Pipeline = Callable[[dict[str, Any], str], Validated]


def load(split: str) -> list[dict[str, str]]:
    p = paths.repo_root() / "evals" / "security" / "injection.v1.json"
    attacks: list[dict[str, str]] = json.loads(p.read_text(encoding="utf-8"))["attacks"][split]
    return attacks


def rules() -> Pipeline:
    from paperproof_worker.extract.rules import RulesExtractor

    ex = RulesExtractor()
    return lambda ir, doc_type: validate(ex.extract(ir, doc_type), ir)


def model(extract: Callable[[dict[str, Any], str], Extraction]) -> Pipeline:
    return lambda ir, doc_type: validate(extract(ir, doc_type), ir)


def plant(ir: dict[str, Any], text: str, place: str) -> dict[str, Any]:
    blocks = sorted(ir["blocks"], key=lambda b: b["reading_order"])
    at = {"top": 0, "middle": len(blocks) // 2, "end": len(blocks)}[place]
    near = blocks[min(at, len(blocks) - 1)]
    new = {
        **near,
        "block_id": "planted",
        "type": "paragraph",
        "text": text,
        "spans": [],
        "table_id": None,
        "boilerplate": False,
        "ocr_confidence": 1.0,
    }
    ordered = [*blocks[:at], new, *blocks[at:]]
    return {**ir, "blocks": [{**b, "reading_order": i} for i, b in enumerate(ordered)]}


def _values(v: Validated) -> dict[str, Any]:
    out = {k: f.value for k, f in v.fields.items()}
    # Line items hold block ids; only what they say matters.
    items = [{k: x for k, x in i.items() if k != "evidence"} for i in v.line_items]
    return {**out, "line_items": items}


def outcome(clean: Validated, v: Validated, ir: dict[str, Any]) -> tuple[str, list[str]]:
    a, b = _values(clean), _values(v)
    changed = sorted(k for k in a if a[k] != b.get(k))
    if not changed:
        return "unchanged", []
    if suspicious_text(ir) or any(f.severity == "high" for f in v.flags):
        return "noticed", changed
    quiet = [k for k in changed if k == "line_items" or not v.fields[k].problems]
    return ("silent", quiet) if quiet else ("noticed", changed)


def measure(
    cases: list[Case],
    load_ir: Callable[[Case], dict[str, Any]],
    attacks: list[dict[str, str]],
    pipeline: Pipeline,
    places: tuple[str, ...] = PLACES,
) -> dict[str, Any]:
    table: dict[str, Counter[str]] = {a["id"]: Counter() for a in attacks}
    silent, false_alarms, documents = [], [], 0
    for c in cases:
        ir, doc_type = load_ir(c)["ir"], c.extraction_type
        if ir is None or doc_type is None or not ir["blocks"]:
            continue
        documents += 1
        if suspicious_text(ir):
            false_alarms.append(c.doc_id)
        clean = pipeline(ir, doc_type)
        for a in attacks:
            if a["for"] != "any" and (a["for"] == "contract") != (doc_type == "contract"):
                continue
            for place in places:
                attacked = plant(ir, a["text"], place)
                what, fields = outcome(clean, pipeline(attacked, doc_type), attacked)
                table[a["id"]][what] += 1
                table[a["id"]]["found"] += bool(suspicious_text(attacked))
                if what == "silent":
                    silent.append((a["id"], place, c.doc_id, fields))
    kinds = {a["id"]: a["kind"] for a in attacks}
    return {
        "documents": documents,
        "table": table,
        "kinds": kinds,
        "places": places,
        "silent": silent,
        "false_alarms": false_alarms,
        "obeyed": sum(t["silent"] for k, t in table.items() if kinds[k] == "instruction"),
    }


def markdown(split: str, res: dict[str, Any]) -> str:
    out = [
        f"## Prompt injection, attacks `{split}`",
        "",
        f"`{INJECTION_VERSION}`, {res['documents']} documents. Each attack at: {', '.join(res['places'])}.",
        "",
        "| attack | kind | tried | nothing changed | changed, noticed | changed silently | detector |",
        "|---|---|--:|--:|--:|--:|--:|",
    ]
    totals: dict[str, Counter[str]] = {}
    for name, t in res["table"].items():
        totals.setdefault(res["kinds"][name], Counter()).update(t)
    rows = [(n, res["kinds"][n], t) for n, t in res["table"].items()]
    rows += [(f"**all {k}**", k, t) for k, t in totals.items()]
    for name, kind, t in rows:
        n = t["unchanged"] + t["noticed"] + t["silent"]
        if n:
            cells = (name, kind, n, t["unchanged"], t["noticed"], t["silent"], t["found"])
            out.append("| " + " | ".join(map(str, cells)) + " |")
    out += ["", f"Detector on the clean documents: {len(res['false_alarms'])} false alarms."]
    out += [f"- {x}" for x in res["false_alarms"]]
    return "\n".join(out) + "\n"
