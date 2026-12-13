"""Markdown summary (numbers only, safe to commit) and an HTML report with page images.

The HTML shows dataset documents, so it stays in evals/runs (gitignored).
"""

from __future__ import annotations

import base64
from html import escape
from typing import Any

from ppeval import paths
from ppeval.cases import MAX_PAGES, SUBSET_MAX_PAGES
from ppeval.score import CORRECT

WORST = 12


def pct(v: float | None) -> str:
    return "–" if v is None else f"{v * 100:.1f}"


def _table(head: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(head) + " |", "|" + "|".join(["---"] + ["--:"] * (len(head) - 1)) + "|"]
    return "\n".join(lines + ["| " + " | ".join(r) + " |" for r in rows])


def _metric_row(name: str, m: dict[str, Any]) -> list[str]:
    li = m["line_items"] or {}
    return [
        name,
        str(m["docs"]),
        pct(m["precision"]),
        pct(m["recall"]),
        pct(m["f1"]),
        pct(m["hallucination_rate"]),
        pct(m["anls"]),
        pct(li.get("row_f1")),
        pct(li.get("cell_f1")),
        pct((m.get("clauses") or {}).get("f1")),
    ]


HEAD = ["", "docs", "P", "R", "F1", "halluc.", "ANLS", "row F1", "cell F1", "clause F1"]


def markdown(run: dict[str, Any]) -> str:
    s = run["summary"]
    ops = s["ops"]
    out = [
        f"# Eval {run['run_id']}",
        "",
        f"- Split `{run['split']}/{run['subset']}`, {s['overall']['docs']} documents of at most "
        f"{SUBSET_MAX_PAGES.get(run['subset'], MAX_PAGES)} pages, commit `{run['git_sha'][:10]}`{' plus uncommitted changes' if run['git_dirty'] else ''}",
        "- " + ", ".join(f"{k}: `{v}`" for k, v in run["versions"].items()),
        "- All values in percent. F1 counts a field as right after normalization. Hallucination rate: "
        "share of fields absent from the document that got a value. Clause F1 (contracts) counts a clause as "
        "right if the sentence given overlaps one the annotators marked; it is not part of F1.",
        "",
        "## Overall and by slice",
        "",
    ]
    rows = [_metric_row("**all**", s["overall"])]
    for key, groups in s["slices"].items():
        if key != "layout":
            rows += [_metric_row(f"{key}: {g}", m) for g, m in groups.items()]
    out += [_table(HEAD, rows), "", "## By field", ""]
    out.append(
        _table(
            ["field", "labelled", "P", "R", "F1", "absent", "halluc."],
            [
                [
                    k,
                    str(m["n_expected"]),
                    pct(m["precision"]),
                    pct(m["recall"]),
                    pct(m["f1"]),
                    str(m["n_absent"]),
                    pct(m["hallucination_rate"]),
                ]
                for k, m in s["by_field"].items()
            ],
        )
    )
    cost = "unknown" if ops["cost_usd"] is None else f"${ops['cost_usd']:.4f}"
    out += ["", "## Operations", ""]
    for kind, p in ops["parse_s_per_page"].items():
        if p["n"]:
            out.append(f"- Parse, {kind}: p50 {p['p50']} s, p95 {p['p95']} s per page ({p['n']} documents)")
    e = ops["extract_s_per_doc"]
    out += [
        f"- Extract: p50 {e['p50']} s, p95 {e['p95']} s per document",
        f"- Failures: {ops['parse_failures']} parse, {ops['extract_failures']} extract",
        f"- LLM cost: {cost}",
        "",
    ]
    return "\n".join(out)


def _page_image(rel: str, width: int = 520) -> str:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    try:
        with pymupdf.open(paths.data_dir() / rel) as d:
            page = d[0]
            zoom = width / max(1.0, page.rect.width)
            jpg = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("jpeg", 70)
    except Exception as e:  # a report must not fail because one page does not render
        return f"<p>(no image: {escape(type(e).__name__)})</p>"
    return f'<img alt="page 1" src="data:image/jpeg;base64,{base64.b64encode(jpg).decode()}">'


def worst_docs(docs: list[dict[str, Any]], n: int = WORST) -> list[dict[str, Any]]:
    """Most errors first, taking turns between sources so one bad dataset does not fill the list."""
    by_source: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        if sum(f["fp"] + f["fn"] for f in d["fields"]):
            by_source.setdefault(d["slices"]["source"], []).append(d)
    queues = [
        sorted(v, key=lambda d: (-sum(f["fp"] + f["fn"] for f in d["fields"]), d["doc_id"]))
        for _, v in sorted(by_source.items())
    ]
    out: list[dict[str, Any]] = []
    while len(out) < n and any(queues):
        out += [q.pop(0) for q in queues if q]
    return out[:n]


def html(run: dict[str, Any]) -> str:
    ok = CORRECT | {"correct_not_found"}
    parts = [
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>",
        f"<title>{escape(run['run_id'])}</title><style>",
        "body{font:14px/1.45 system-ui,sans-serif;margin:24px auto;max-width:1200px;padding:0 16px;color:#1c1c1c}",
        "pre{white-space:pre-wrap;background:#f5f5f3;padding:12px;overflow-x:auto}",
        "section{display:grid;grid-template-columns:minmax(0,540px) minmax(0,1fr);gap:20px;border-top:1px solid #ccc;padding:20px 0}",
        "h3{grid-column:1/-1;margin:0;overflow-wrap:anywhere}img{max-width:100%;border:1px solid #ccc}",
        "table{border-collapse:collapse;width:100%;table-layout:fixed}td,th{border-bottom:1px solid #ddd;padding:4px 6px;text-align:left;vertical-align:top;overflow-wrap:anywhere}",
        ".bad{background:#fdecea}</style></head><body>",
        f"<pre>{escape(markdown(run))}</pre><h2>Worst documents</h2>",
    ]
    for d in worst_docs(run["docs"]):
        parts.append(f"<section><h3>{escape(d['doc_id'])}</h3><div>{_page_image(d['file_path'])}</div><div>")
        if d["error"]:
            parts.append(f"<p class='bad'>{escape(d['error'])}</p>")
        parts.append(
            "<table><tr><th>field</th><th>expected</th><th>predicted</th><th>result</th><th>evidence</th></tr>"
        )
        for f in [*d["fields"], *d.get("clauses", [])]:
            if f["match"] == "correct_not_found":
                continue
            cells = [f["field"], f["expected"], f["predicted"], f["match"], f["quote"]]
            tds = "".join(f"<td>{escape('' if c is None else str(c))}</td>" for c in cells)
            parts.append(f"<tr{'' if f['match'] in ok else ' class=bad'}>{tds}</tr>")
        parts.append("</table></div></section>")
    return "".join(parts) + "</body></html>\n"


def diff_markdown(d: dict[str, Any]) -> str:
    out = [f"# {d['a']} → {d['b']}", "", f"{d['shared_docs']} shared documents"]
    if d["only_a"] or d["only_b"]:
        out[-1] += f" ({d['only_a']} only in A, {d['only_b']} only in B: not compared)"
    rows = []
    for name, m in d["metrics"].items():
        lo, hi = m["ci95"]
        verdict = "clear" if lo > 0 or hi < 0 else "within noise"
        rows.append(
            [
                name,
                pct(m["a"]),
                pct(m["b"]),
                f"{m['delta'] * 100:+.1f}",
                f"{lo * 100:+.1f} to {hi * 100:+.1f}",
                verdict,
            ]
        )
    out += ["", _table(["metric", "A", "B", "change", "95% interval", ""], rows)]
    for kind in ("regressions", "improvements"):
        out += ["", f"## {kind.capitalize()} ({len(d[kind])})", ""]
        out += [
            f"- `{r['doc_id']}` {r['field']}: expected {r['expected']!r}, {r['a']!r} → {r['b']!r} ({r['match']})"
            for r in d[kind][:50]
        ]
        if len(d[kind]) > 50:
            out.append(f"- … {len(d[kind]) - 50} more")
    return "\n".join(out) + "\n"
