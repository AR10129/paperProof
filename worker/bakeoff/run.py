"""Run the parser bake-off.

    python -m bakeoff.run --out /work/bakeoff                 # all parsers, one subprocess each
    python -m bakeoff.run --out /work/bakeoff --parser docling  # one parser in this process

Preflight runs once per document and is shared by every parser, so the numbers
compare parsers only. Each parser runs in its own process (warm models, honest
peak RSS); the first document is a warm-up and is excluded from timing.
"""

from __future__ import annotations

import argparse
import json
import resource
import subprocess
import sys
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from bakeoff import corpus, metrics
from paperproof_worker.docproc.preflight import Limits, run_preflight
from paperproof_worker.parse.runner import PARSERS, get_parser, run_parse


def prepare(out: Path) -> list[dict[str, Any]]:
    """Build the corpus and preflight every document once (cached on disk)."""
    manifest_path = out / "preflighted.json"
    if manifest_path.exists():
        return list(json.loads(manifest_path.read_text(encoding="utf-8")))
    items = corpus.build()
    corpus.write(items, out / "corpus")
    rows = []
    for it in items:
        d = out / "pre" / it.doc_id
        d.mkdir(parents=True, exist_ok=True)
        raw = d / "raw.bin"
        raw.write_bytes(it.data)
        t0 = time.perf_counter()
        pre = run_preflight(str(raw), it.mime, str(d), Limits())
        rows.append(
            {
                "doc_id": it.doc_id,
                "variant": it.variant,
                "pdf": str(d / pre.normalized_pdf),
                "normalized_sha256": pre.normalized_sha256,
                "pages": [
                    {
                        k: v
                        for k, v in asdict(p).items()
                        if k
                        in {"page_no", "width", "height", "page_kind", "blank", "rotation", "deskew_angle"}
                    }
                    for p in pre.pages
                ],
                "preflight_s": round(time.perf_counter() - t0, 3),
                "gt_pages": it.gt_pages,
                "spec": it.spec.to_json(),
            }
        )
        print(f"preflight {it.doc_id}: {len(pre.pages)} pages {rows[-1]['preflight_s']}s", flush=True)
    manifest_path.write_text(json.dumps(rows), encoding="utf-8")
    return rows


def _spec(d: dict[str, Any]) -> Any:
    from bakeoff.synth import Block, DocSpec, PageSpec, Table

    pages = [
        PageSpec(
            [Block(b["kind"], b["text"], Table(b["rows"]) if b["rows"] else None) for b in p["blocks"]],
            header=p["header"],
            footer=p["footer"],
        )
        for p in d["pages"]
    ]
    return DocSpec(d["doc_id"], d["family"], pages, d["lang"], d["meta"])


def run_one(parser: str, out: Path) -> dict[str, Any]:
    rows = prepare(out)
    t_init = time.perf_counter()
    info = get_parser(parser).info()
    init_s = time.perf_counter() - t_init
    results = []
    for i, r in enumerate(rows):
        t0 = time.perf_counter()
        try:
            ir = run_parse(r["pdf"], r["pages"], parser, r["doc_id"], "0" * 64, r["normalized_sha256"])
            err = None
        except Exception as e:  # a parser crash is a result, not a harness failure
            ir, err = None, f"{type(e).__name__}: {e}"[:300]
        secs = time.perf_counter() - t0
        spec = _spec(r["spec"])
        res: dict[str, Any] = {
            "doc_id": r["doc_id"],
            "variant": r["variant"],
            "pages": len(r["pages"]),
            "seconds": round(secs, 3),
            "warmup": i == 0,
            "error": err,
        }
        if ir is not None:
            res["text"] = metrics.text_scores(metrics.gt_words(spec, r["gt_pages"]), metrics.ir_words(ir))
            res["tables"] = metrics.table_scores(spec, ir, r["gt_pages"])
            (out / "ir" / parser).mkdir(parents=True, exist_ok=True)
            (out / "ir" / parser / f"{r['doc_id']}.json").write_text(json.dumps(ir), encoding="utf-8")
        results.append(res)
        print(
            f"{parser} {r['doc_id']}: {res.get('text')} {res.get('tables')} {secs:.1f}s {err or ''}",
            flush=True,
        )
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024
    summary = {
        "parser": {"name": info.name, "version": info.version, "ocr": info.ocr, "config": info.config},
        "init_s": round(init_s, 2),
        "peak_rss_mb": round(peak_mb),
        "docs": results,
    }
    (out / f"results-{parser}.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    return summary


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--parser", choices=PARSERS)
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    if args.parser:
        run_one(args.parser, args.out)
        return
    prepare(args.out)
    for p in PARSERS:
        subprocess.run(
            [sys.executable, "-m", "bakeoff.run", "--out", str(args.out), "--parser", p], check=True
        )
    from bakeoff.report import write_report

    write_report(args.out)


if __name__ == "__main__":
    main()
