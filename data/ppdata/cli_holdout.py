"""`ppdata holdout ...`: scrape → ingest → sample → prelabel → label → cases (spec §5.3)."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from ppdata import cases, paths


def load_dotenv() -> None:
    """Minimal .env reader (repo root); existing environment variables win."""
    p = paths.repo_root() / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def _manifest_docs(include_reserve: bool) -> list[dict[str, Any]]:
    p = paths.holdout_dir() / "manifest.json"
    if not p.exists():
        raise SystemExit("no data/real_holdout/manifest.json — run `ppdata holdout sample` first")
    docs: list[dict[str, Any]] = json.loads(p.read_text(encoding="utf-8"))["docs"]
    return [d for d in docs if include_reserve or not d["reserve"]]


def cmd_scrape(a: argparse.Namespace) -> int:
    from ppdata.datasets import deepform
    from ppdata.datasets.common import fetch, load_manifest
    from ppdata.http import PoliteClient
    from ppdata.scrapers import fcc, ucsf
    from ppdata.scrapers.common import load_candidates, save_candidates

    cands = load_candidates()
    with PoliteClient() as client:
        if "fcc" in a.sources:
            fetch(deepform.ARTIFACTS[1], client, load_manifest())  # station list for separation
            exclude = set(deepform.callsigns().values())
            print(f"fcc: excluding {len(exclude)} stations used by Deepform")
            for c in fcc.scrape(client, a.fcc, a.seed, exclude, cands):
                cands[c.cand_id] = c
                save_candidates(cands.values())
                print(f"  {c.cand_id} {c.group} {c.doc_type_hint} {c.meta['file_name'][:60]}")
        if "ucsf" in a.sources:
            for c in ucsf.scrape(
                client, {"invoice": a.ucsf_invoice, "contract": a.ucsf_contract}, a.seed, cands
            ):
                cands[c.cand_id] = c
                save_candidates(cands.values())
                print(f"  {c.cand_id} {c.group} {c.doc_type_hint}")
    print(f"{len(cands)} candidates")
    return 0


def cmd_ingest(a: argparse.Namespace) -> int:
    from ppdata.holdout import ingest
    from ppdata.scrapers.common import load_candidates

    load_dotenv()
    key = os.environ.get(a.api_key_env)
    if not key:
        raise SystemExit(f"set {a.api_key_env} to an API key of the holdout tenant (ppctl create-tenant)")
    cands = load_candidates()
    if a.only_sampled:
        wanted = {d["cand_id"] for d in _manifest_docs(include_reserve=True)}
        todo = [c for c in cands.values() if c.cand_id in wanted]
    else:
        todo = list(cands.values())
    statuses = ingest(todo, a.api_url, key, timeout_s=a.timeout_s, retry_failed=a.retry_failed)
    counts: dict[str, int] = {}
    for s in statuses.values():
        counts[s] = counts.get(s, 0) + 1
    print(json.dumps(counts, indent=1))
    return 0


def cmd_sample(a: argparse.Namespace) -> int:
    from ppdata.sample import select, write_manifest
    from ppdata.scrapers.common import load_candidates

    mp = paths.holdout_dir() / "manifest.json"
    previous = [] if a.fresh or not mp.exists() else json.loads(mp.read_text(encoding="utf-8"))["docs"]
    picked, comp = select(list(load_candidates().values()), a.seed, previous=previous)
    p = write_manifest(picked, comp, a.seed)
    print(json.dumps(comp, indent=1))
    print(f"wrote {p}")
    return 0


def cmd_prelabel(a: argparse.Namespace) -> int:
    from ppdata.holdout import prelabel
    from ppdata.prelabel import get_labeler

    load_dotenv()
    labeler = get_labeler(a.labeler, a.model)
    second = get_labeler(a.second) if a.second else None
    docs = _manifest_docs(include_reserve=a.include_reserve)
    if a.only:
        wanted = json.loads(Path(a.only).read_text(encoding="utf-8"))["cand_ids"]
        docs = [d for d in docs if d["cand_id"] in wanted]
    print(json.dumps(prelabel(docs, labeler, second), indent=1))
    return 0


def cmd_label(a: argparse.Namespace) -> int:
    from ppdata.label.server import serve

    serve(a.port)
    return 0


def cmd_cases(a: argparse.Namespace) -> int:
    from ppdata.holdout import correction_report, verified_cases

    docs = _manifest_docs(include_reserve=True)
    by_source: dict[str, list[cases.EvalCase]] = {}
    for c in verified_cases(docs):
        by_source.setdefault(c.source, []).append(c)
    for src, cs in by_source.items():
        print(f"{src}: {cases.write_jsonl(paths.cases_dir() / f'{src}.jsonl', cs)} verified cases")
    print(json.dumps(correction_report(docs), indent=1))
    return 0


def register(sub: Any) -> None:
    h = sub.add_parser("holdout", help="real holdout: scrape, ingest, sample, prelabel, label, cases")
    hs = h.add_subparsers(dest="holdout_cmd", required=True)

    s = hs.add_parser("scrape", help="collect candidate documents (≤1 req/s, robots.txt, cached)")
    s.add_argument("--sources", nargs="+", default=["fcc", "ucsf"], choices=["fcc", "ucsf"])
    s.add_argument("--fcc", type=int, default=180, help="FCC candidates")
    s.add_argument("--ucsf-invoice", type=int, default=50)
    s.add_argument("--ucsf-contract", type=int, default=70)
    s.add_argument("--seed", type=int, default=20261207)
    s.set_defaults(fn=cmd_scrape)

    i = hs.add_parser("ingest", help="upload candidates through the API (safety checks) and store the IR")
    i.add_argument("--api-url", default="http://127.0.0.1:8000")
    i.add_argument("--api-key-env", default="PP_HOLDOUT_API_KEY")
    i.add_argument("--only-sampled", action="store_true", help="only documents in manifest.json")
    i.add_argument("--retry-failed", action="store_true", help="re-upload documents the pipeline failed")
    i.add_argument(
        "--timeout-s", type=float, default=1800, help="give up on a document after this long (resumable)"
    )
    i.set_defaults(fn=cmd_ingest)

    sm = hs.add_parser("sample", help="dedupe + stratified sample -> data/real_holdout/manifest.json")
    sm.add_argument("--seed", type=int, default=20261207)
    sm.add_argument(
        "--fresh", action="store_true", help="ignore the existing manifest.json (default: keep its picks)"
    )
    sm.set_defaults(fn=cmd_sample)

    p = hs.add_parser("prelabel", help="pre-label sampled docs + auto-verify (needs GEMINI_API_KEY)")
    p.add_argument("--labeler", default="gemini", choices=["gemini", "fake"])
    p.add_argument("--model", help="override PP_PRELABEL_MODEL")
    p.add_argument("--second", choices=["gemini", "fake"], help="optional second labeler for disagreement")
    p.add_argument("--include-reserve", action="store_true")
    p.add_argument("--only", help='JSON file with {"cand_ids": [...]}: only these documents')
    p.set_defaults(fn=cmd_prelabel)

    lb = hs.add_parser("label", help="owner verification tool on 127.0.0.1")
    lb.add_argument("--port", type=int, default=8765)
    lb.set_defaults(fn=cmd_label)

    cs = hs.add_parser("cases", help="verified labels -> eval cases + pre-labeler correction report")
    cs.set_defaults(fn=cmd_cases)
