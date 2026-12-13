"""Compare two runs (eval-diff) and gate a run against a committed baseline (CI)."""

from __future__ import annotations

from typing import Any

import numpy as np

from ppeval.score import CORRECT

# Largest allowed drop, in points of 100 (EVAL_PLAN.md §4). ECE and injection join in M7 and M9.
TOLERANCE = {"f1": 1.5, "row_f1": 1.5, "clause_f1": 1.5, "hallucination_rate": 0.5}
BOOTSTRAP = 2000


def _counts(doc: dict[str, Any]) -> list[int]:
    f = doc["fields"]
    it = doc["items"] or {"rows_tp": 0, "rows_pred": 0, "rows_gt": 0}
    return [
        sum(x["tp"] for x in f),
        sum(x["fp"] for x in f),
        sum(x["fn"] for x in f),
        sum(x["match"] == "hallucinated" for x in f),
        sum(x["match"] in ("hallucinated", "correct_not_found") for x in f),
        it["rows_tp"],
        it["rows_pred"],
        it["rows_gt"],
    ]


def _rates(t: np.ndarray) -> np.ndarray:
    """(…, 8) counts -> (…, 3) f1, hallucination rate, row f1; nan where undefined."""
    t = t.astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        f1 = 2 * t[..., 0] / (2 * t[..., 0] + t[..., 1] + t[..., 2])
        hal = t[..., 3] / t[..., 4]
        row = 2 * t[..., 5] / (t[..., 6] + t[..., 7])
    return np.stack([f1, hal, row], axis=-1)


METRICS = ("f1", "hallucination_rate", "row_f1")


def diff(a: dict[str, Any], b: dict[str, Any], seed: int = 0) -> dict[str, Any]:
    """b minus a over the documents both runs scored, with paired bootstrap 95% intervals."""
    da, db = ({d["doc_id"]: d for d in r["docs"]} for r in (a, b))
    ids = sorted(da.keys() & db.keys())
    if not ids:
        raise ValueError("the runs share no documents")
    ca, cb = (np.array([_counts(m[i]) for i in ids]) for m in (da, db))
    ra, rb = _rates(ca.sum(axis=0)), _rates(cb.sum(axis=0))
    # Resample documents, not fields: fields of one document fail together.
    pick = np.random.default_rng(seed).integers(0, len(ids), size=(BOOTSTRAP, len(ids)))
    delta = _rates(cb[pick].sum(axis=1)) - _rates(ca[pick].sum(axis=1))
    out: dict[str, Any] = {
        "a": a["run_id"],
        "b": b["run_id"],
        "shared_docs": len(ids),
        "only_a": len(da.keys() - db.keys()),
        "only_b": len(db.keys() - da.keys()),
        "metrics": {},
        "regressions": [],
        "improvements": [],
    }
    for k, name in enumerate(METRICS):
        ok = delta[:, k][~np.isnan(delta[:, k])]
        if np.isnan(ra[k]) or np.isnan(rb[k]) or not len(ok):
            continue
        lo, hi = np.percentile(ok, [2.5, 97.5])
        out["metrics"][name] = {
            "a": round(float(ra[k]), 4),
            "b": round(float(rb[k]), 4),
            "delta": round(float(rb[k] - ra[k]), 4),
            "ci95": [round(float(lo), 4), round(float(hi), 4)],
        }
    good = CORRECT | {"correct_not_found"}
    for i in ids:
        fa = {f["field"]: f for f in da[i]["fields"]}
        for f in db[i]["fields"]:
            old = fa.get(f["field"])
            if old is None or (old["match"] in good) == (f["match"] in good):
                continue
            row = {
                "doc_id": i,
                "field": f["field"],
                "expected": f["expected"],
                "a": old["predicted"],
                "b": f["predicted"],
                "match": f"{old['match']} -> {f['match']}",
            }
            out["improvements" if f["match"] in good else "regressions"].append(row)
    return out


def gate_metrics(run: dict[str, Any]) -> dict[str, Any]:
    s = run["summary"]
    slices = {"overall": s["overall"], **s["slices"]["doc_type"]}
    return {
        "docs": sorted(d["doc_id"] for d in run["docs"]),
        "metrics_version": run["versions"]["metrics"],
        "slices": {
            k: {
                "f1": m["f1"],
                "hallucination_rate": m["hallucination_rate"],
                "row_f1": (m["line_items"] or {}).get("row_f1"),
                "clause_f1": (m["clauses"] or {}).get("f1"),
            }
            for k, m in slices.items()
        },
    }


def gate(baseline: dict[str, Any], run: dict[str, Any]) -> list[str]:
    """Reasons to fail the build; empty if the run is within tolerance of the baseline."""
    now = gate_metrics(run)
    if now["docs"] != baseline["docs"]:
        return ["the gate documents changed: regenerate the baseline (`ppeval gate --update`)"]
    if now["metrics_version"] != baseline["metrics_version"]:
        return ["the metrics version changed: regenerate the baseline (`ppeval gate --update`)"]
    problems = []
    for name, base in baseline["slices"].items():
        cur = now["slices"].get(name)
        if cur is None:
            problems.append(f"{name}: slice is gone")
            continue
        for metric, tolerance in TOLERANCE.items():
            was, value = base[metric], cur[metric]
            if was is None:
                continue
            if value is None:
                problems.append(f"{name} {metric}: no longer measured (was {was:.4f})")
                continue
            drop = (value - was if metric == "hallucination_rate" else was - value) * 100
            if drop > tolerance + 1e-9:
                problems.append(f"{name} {metric}: {was:.4f} -> {value:.4f} (allowed {tolerance} points)")
    return problems
