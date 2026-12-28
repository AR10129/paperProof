"""Aggregate per-document results into metrics, overall and per slice."""

from __future__ import annotations

from collections.abc import Iterable
from statistics import quantiles
from typing import Any

TEXT_FIELDS = frozenset(
    {
        "vendor_name",
        "vendor_address",
        "customer_name",
        "customer_address",
        "advertiser_name",
        "payment_terms",
        "merchant_name",
        "merchant_address",
        "title",
    }
)


def _ratio(a: float, b: float) -> float | None:
    return round(a / b, 4) if b else None


def prf(tp: int, fp: int, fn: int) -> dict[str, float | None]:
    return {
        "precision": _ratio(tp, tp + fp),
        "recall": _ratio(tp, tp + fn),
        "f1": _ratio(2 * tp, 2 * tp + fp + fn),
    }


def field_metrics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    absent = [r for r in rows if r["match"] in ("hallucinated", "correct_not_found")]
    halluc = sum(r["match"] == "hallucinated" for r in absent)
    text = [r["score"] for r in rows if r["field"] in TEXT_FIELDS and r["expected"] is not None]
    return {
        **prf(sum(r["tp"] for r in rows), sum(r["fp"] for r in rows), sum(r["fn"] for r in rows)),
        "n_expected": len(rows) - len(absent),
        "n_absent": len(absent),
        "hallucination_rate": _ratio(halluc, len(absent)),
        "correct_not_found_rate": _ratio(len(absent) - halluc, len(absent)),
        "anls": _ratio(sum(text), len(text)),
    }


def item_metrics(docs: list[dict[str, Any]]) -> dict[str, Any] | None:
    items = [d["items"] for d in docs if d["items"]]
    if not items:
        return None
    t = {k: sum(i[k] for i in items) for k in items[0]}
    return {
        "docs": len(items),
        "rows_gt": t["rows_gt"],
        "row_f1": _ratio(2 * t["rows_tp"], t["rows_pred"] + t["rows_gt"]),
        "cell_f1": _ratio(2 * t["cells_tp"], t["cells_pred"] + t["cells_gt"]),
    }


def metrics(docs: list[dict[str, Any]]) -> dict[str, Any]:
    rows = [f for d in docs for f in d["fields"]]
    clauses = [f for d in docs for f in d.get("clauses", [])]  # runs before metrics 3 have none
    return {
        "docs": len(docs),
        **field_metrics(rows),
        "line_items": item_metrics(docs),
        "clauses": field_metrics(clauses) if clauses else None,
    }


def percentiles(values: Iterable[float]) -> dict[str, float | int | None]:
    v = sorted(values)
    if not v:
        return {"n": 0, "p50": None, "p95": None}
    if len(v) == 1:
        return {"n": 1, "p50": round(v[0], 3), "p95": round(v[0], 3)}
    q = quantiles(v, n=100, method="inclusive")
    return {"n": len(v), "p50": round(q[49], 3), "p95": round(q[94], 3)}


SLICES = ("doc_type", "source", "page_kind", "degraded", "layout")


def summarize(docs: list[dict[str, Any]]) -> dict[str, Any]:
    slices: dict[str, dict[str, Any]] = {}
    for key in SLICES:
        groups: dict[str, list[dict[str, Any]]] = {}
        for d in docs:
            if d["slices"].get(key) is not None:
                groups.setdefault(str(d["slices"][key]), []).append(d)
        slices[key] = {g: metrics(ds) for g, ds in sorted(groups.items())}
    by_field: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        for f in [*d["fields"], *d.get("clauses", [])]:
            by_field.setdefault(f["field"], []).append(f)
    costs = [d["cost_usd"] for d in docs]
    per_page = {
        kind: percentiles(
            d["parse_s"] / d["pages"]
            for d in docs
            if d["parse_s"] and d["pages"] and d["slices"]["page_kind"] == kind
        )
        for kind in ("native", "scanned")
    }
    return {
        "overall": metrics(docs),
        "by_field": {k: field_metrics(v) for k, v in sorted(by_field.items())},
        "slices": slices,
        "ops": {
            "parse_s_per_page": per_page,
            "extract_s_per_doc": percentiles(d["extract_s"] for d in docs if d["extract_s"] is not None),
            "parse_failures": sum(d["error_stage"] == "parse" for d in docs),
            "extract_failures": sum(d["error_stage"] == "extract" for d in docs),
            "cost_usd": None if any(c is None for c in costs) else round(sum(costs), 4),
        },
    }
