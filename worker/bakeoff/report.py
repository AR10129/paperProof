"""Summarize bake-off results into markdown (committed under evals/reports/)."""

from __future__ import annotations

import json
import statistics
import sys
from pathlib import Path
from typing import Any

VARIANTS = ["native", "scanned", "rotated", "skewed", "mixed", "docx", "photo", "tiff"]


def _mean(xs: list[float]) -> float | None:
    return round(statistics.fmean(xs), 4) if xs else None


def summarize(res: dict[str, Any]) -> dict[str, Any]:
    docs = [d for d in res["docs"] if d.get("text")]
    timed = [d for d in res["docs"] if not d["warmup"] and not d["error"]]
    per_page = sorted(d["seconds"] / d["pages"] for d in timed)
    out: dict[str, Any] = {
        "parser": res["parser"]["name"],
        "version": res["parser"]["version"],
        "errors": sum(1 for d in res["docs"] if d["error"]),
        "cer": _mean([d["text"]["cer"] for d in docs]),
        "wer": _mean([d["text"]["wer"] for d in docs]),
        "bow_f1": _mean([d["text"]["bow_f1"] for d in docs]),
        "table_adj_f1": _mean([d["tables"]["adj_f1"] for d in docs if d.get("tables")]),
        "table_count_exact": _mean(
            [float(d["tables"]["pred_tables"] == d["tables"]["gt_tables"]) for d in docs if d.get("tables")]
        ),
        "s_per_page_mean": round(statistics.fmean(per_page), 3) if per_page else None,
        "s_per_page_p95": round(per_page[int(0.95 * (len(per_page) - 1))], 3) if per_page else None,
        "init_s": res["init_s"],
        "peak_rss_mb": res["peak_rss_mb"],
        "by_variant": {},
    }
    for v in VARIANTS:
        vd = [d for d in docs if d["variant"] == v]
        if not vd:
            continue
        out["by_variant"][v] = {
            "n": len(vd),
            "cer": _mean([d["text"]["cer"] for d in vd]),
            "bow_f1": _mean([d["text"]["bow_f1"] for d in vd]),
            "table_adj_f1": _mean([d["tables"]["adj_f1"] for d in vd if d.get("tables")]),
        }
    return out


def _fmt(x: float | None, pct: bool = False) -> str:
    if x is None:
        return "-"
    return f"{100 * x:.1f}" if pct else f"{x:g}"


def write_report(out: Path) -> Path:
    sums = [summarize(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(out.glob("results-*.json"))]
    lines = [
        "# M2 parser bake-off",
        "",
        "50 synthetic documents with exact ground truth (worker/bakeoff/corpus.py); shared preflight.",
        "CER/WER: % edit distance (lower is better). BoW F1, table adjacency F1: % (higher is better).",
        "",
        "| parser | CER | WER | BoW F1 | table adj F1 | table count exact | s/page mean | s/page p95 | init s | peak RSS MB | errors |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for s in sums:
        lines.append(
            f"| {s['parser']} | {_fmt(s['cer'], True)} | {_fmt(s['wer'], True)} | {_fmt(s['bow_f1'], True)} | "
            f"{_fmt(s['table_adj_f1'], True)} | {_fmt(s['table_count_exact'], True)} | {_fmt(s['s_per_page_mean'])} | "
            f"{_fmt(s['s_per_page_p95'])} | {_fmt(s['init_s'])} | {s['peak_rss_mb']} | {s['errors']} |"
        )
    lines += ["", "## By variant (CER % / table adjacency F1 %)", ""]
    header = "| variant | n | " + " | ".join(s["parser"] for s in sums) + " |"
    lines += [header, "|---|---|" + "---|" * len(sums)]
    for v in VARIANTS:
        cells = []
        n = 0
        for s in sums:
            bv = s["by_variant"].get(v)
            if bv:
                n = bv["n"]
                cells.append(f"{_fmt(bv['cer'], True)} / {_fmt(bv['table_adj_f1'], True)}")
            else:
                cells.append("-")
        if n:
            lines.append(f"| {v} | {n} | " + " | ".join(cells) + " |")
    lines += ["", "Versions: " + "; ".join(f"{s['parser']} = {s['version']}" for s in sums), ""]
    path = out / "REPORT.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(sums, indent=1), encoding="utf-8")
    return path


if __name__ == "__main__":
    print(write_report(Path(sys.argv[1])).read_text(encoding="utf-8"))
