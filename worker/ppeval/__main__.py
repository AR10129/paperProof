"""`python -m ppeval`: parse cases to IR, run an eval, compare runs, gate CI."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Any

from paperproof_worker.extract.types import Extractor
from ppeval import cases, paths


def _extractor(a: argparse.Namespace) -> Extractor:
    if a.extractor == "pipeline":
        from ppeval.pipeline import ValidatedRules

        return ValidatedRules()
    if a.extractor == "rules":
        from paperproof_worker.extract.rules import RulesExtractor

        return RulesExtractor()
    from paperproof_worker.extract.llm_baseline import LLMBaseline
    from paperproof_worker.llm.openai_compat import OpenAICompatClient
    from paperproof_worker.llm.recording import RecordingClient

    if not a.model:
        raise SystemExit("--model is required with --extractor llm")
    inner = None
    if a.live:  # calls a server, and may cost money: never the default
        url = os.environ.get("PP_LLM_BASE_URL")
        if not url:
            raise SystemExit("--live needs PP_LLM_BASE_URL (an OpenAI-compatible endpoint)")
        inner = OpenAICompatClient(url, os.environ.get("PP_LLM_API_KEY"), timeout_s=3600)
    client = RecordingClient(paths.cache_dir() / "llm", inner)
    params: dict[str, Any] = {"temperature": 0, **json.loads(a.params)}
    if a.extractor == "llm":
        return LLMBaseline(client, a.model, params)
    from paperproof_worker.extract.llm_sections import LLMSections
    from paperproof_worker.redact import PROMPT_NOTE
    from ppeval.pipeline import Redacted, ValidatedRules

    ex: Extractor = LLMSections(client, a.model, params, PROMPT_NOTE if a.redact else "")
    if a.extractor == "llm-sections":
        return ex
    return ValidatedRules(Redacted(ex) if a.redact else ex)


def _cached_ir(parser: str) -> Any:
    from ppeval.parse import ir_path, read_record

    # The host has no Docling, so it cannot compute the fingerprint; the parse step records it.
    fp = json.loads((paths.cache_dir() / "ir" / "fingerprints.json").read_text(encoding="utf-8"))[parser]

    def load(c: cases.Case) -> dict[str, Any]:
        p = ir_path(c, fp)
        if not p.exists():
            raise SystemExit(f"{c.doc_id} is not parsed yet: run `make eval-parse` first")
        return read_record(p)

    return load


def cmd_subsets(a: argparse.Namespace) -> int:
    new = cases.build_subsets(cases.all_cases())
    text = json.dumps(new, indent=1) + "\n"
    p = paths.subsets_path()
    old = json.loads(p.read_text(encoding="utf-8"))["subsets"] if p.exists() else {}
    # A new subset is harmless; a changed one is not.
    if any(new["subsets"].get(k) != v for k, v in old.items()) and not a.force:
        print("subsets would change, which makes old runs incomparable; use --force", file=sys.stderr)
        return 1
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")
    return 0


def cmd_parse(a: argparse.Namespace) -> int:
    from paperproof_worker.parse.versions import parser_fingerprint
    from ppeval.parse import parse_all

    p = paths.cache_dir() / "ir" / "fingerprints.json"
    known = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({**known, a.parser: parser_fingerprint(a.parser)}), encoding="utf-8")
    for name in a.subsets:
        split, subset = name.split("/", 1)
        print(f"== {name}", flush=True)
        print(json.dumps({name: parse_all(cases.load_subset(split, subset), a.parser)}), flush=True)
    return 0


def cmd_run(a: argparse.Namespace) -> int:
    from ppeval.report import html, markdown
    from ppeval.run import run_eval, save_run

    picked = [c for c in cases.load_subset(a.split, a.subset) if a.source in (None, c.source)]
    subset = f"{a.subset}-{a.source}" if a.source else a.subset
    run = run_eval(picked, _cached_ir(a.parser), _extractor(a), a.split, subset)
    d = save_run(run)
    md = markdown(run)
    (d / "report.md").write_text(md, encoding="utf-8")
    (d / "report.html").write_text(html(run), encoding="utf-8")
    print(md)
    print(f"report: {d / 'report.html'}")
    return 0


def cmd_diff(a: argparse.Namespace) -> int:
    from ppeval.compare import diff
    from ppeval.report import diff_markdown
    from ppeval.run import load_run

    print(diff_markdown(diff(load_run(a.a), load_run(a.b))))
    return 0


def cmd_fixtures(a: argparse.Namespace) -> int:
    """Copy dev/ci (cases and parsed IR) to evals/ci, which is committed."""
    from ppeval.parse import write_record

    redistributable = {"synthetic", "cuad"}  # ours, and CC BY 4.0: see evals/ci/README.md
    load, ci = _cached_ir(a.parser), paths.ci_dir()
    picked = cases.load_subset("dev", "ci")
    if bad := {c.source for c in picked} - redistributable:
        raise SystemExit(f"not redistributable: {sorted(bad)}")
    recs = [(c, load(c)) for c in picked]
    if failed := [c.doc_id for c, r in recs if r["error"]]:
        raise SystemExit(f"not parsed: {failed}")
    for old in (ci / "ir").glob("*.json.gz"):
        old.unlink()
    for c, r in recs:
        write_record(ci / "ir" / f"{c.sha256}.json.gz", r)
    lines = "".join(json.dumps(asdict(c), ensure_ascii=False) + "\n" for c in picked)
    (ci / "cases.jsonl").write_text(lines, encoding="utf-8", newline="\n")
    print(f"{len(picked)} fixtures -> {ci}")
    return 0


def cmd_gate(a: argparse.Namespace) -> int:
    """Score the committed fixtures. Needs no dataset, no model and no network."""
    from ppeval.compare import gate, gate_metrics
    from ppeval.parse import read_record
    from ppeval.pipeline import ValidatedRules
    from ppeval.report import markdown
    from ppeval.run import run_eval

    ci = paths.ci_dir()
    fixtures = list(cases.read_jsonl(ci / "cases.jsonl"))
    run = run_eval(
        fixtures, lambda c: read_record(ci / "ir" / f"{c.sha256}.json.gz"), ValidatedRules(), "dev", "ci"
    )
    print(markdown(run))
    baseline = ci / "baseline.json"
    if a.update:
        baseline.write_text(json.dumps(gate_metrics(run), indent=1) + "\n", encoding="utf-8", newline="\n")
        print(f"wrote {baseline}")
        return 0
    problems = gate(json.loads(baseline.read_text(encoding="utf-8")), run)
    print("\n".join(f"GATE: {p}" for p in problems) or "gate passed")
    return 1 if problems else 0


def cmd_classifier(a: argparse.Namespace) -> int:
    from ppeval import classifier

    if a.train:
        print(json.dumps(classifier.train(), indent=1))
    load = _cached_ir(a.parser)
    for name in a.subsets:
        split, subset = name.split("/", 1)
        res = classifier.score_document_types(cases.load_subset(split, subset), load)
        print(json.dumps({name: res}, indent=1, ensure_ascii=False))
    return 0


def cmd_confidence(a: argparse.Namespace) -> int:
    """Measure the committed confidence model; --fit replaces it first."""
    from paperproof_worker.confidence.model import Scorer, load_scorer
    from ppeval import confidence as cf
    from ppeval.pipeline import ValidatedRules

    load = _cached_ir(a.parser)
    if a.fit:
        empty = Scorer({"calibrated_for": {}, "features": "", "groups": {}, "thresholds": {}})
        todo = cf.fitting_cases()
        # A crash of ours says nothing about the document, so it may not drop out of the sample.
        if crashed := [c.doc_id for c in todo if load(c).get("try_again") and c.doc_id not in cf.UNPARSEABLE]:
            raise SystemExit(f"{len(crashed)} documents must be parsed again, e.g. {crashed[0]}")
        rows, _ = cf.collect(todo, load, empty)
        artifact, held_out = cf.fit(rows, ValidatedRules().stage_versions())
        cf.save(artifact)
        load_scorer.cache_clear()
        print(
            json.dumps(
                held_out if a.curve else {k: {**v, "curve": None} for k, v in held_out.items()}, indent=1
            )
        )
    for name in a.subsets:
        split, subset = name.split("/", 1)
        rows, docs = cf.collect(cases.load_subset(split, subset), load, load_scorer())
        print(cf.markdown(name, cf.measure(rows, docs), cf.reliability(rows)))
    return 0


def cmd_privacy(a: argparse.Namespace) -> int:
    """What the redactor misses and what it hides for nothing."""
    from ppeval import privacy

    data = privacy.load()
    found = privacy.measure_lines(data["lines"][a.split])
    docs = None
    if a.subset:
        picked = cases.load_subset(a.split, a.subset)
        docs = privacy.measure_documents(picked, _cached_ir(a.parser), data["documents"][a.split])
    print(privacy.markdown(a.split, found, docs))
    if a.show:
        for x in (*found["missed"], *found["clean_hidden"], *(docs["missed"] if docs else [])):
            print(x)
    return 0


def cmd_injection(a: argparse.Namespace) -> int:
    """Plant attack texts in documents and compare each with its clean twin."""
    from ppeval import injection

    if a.ci:  # the committed documents: no dataset needed
        from ppeval.parse import read_record

        ci = paths.ci_dir()
        picked = list(cases.read_jsonl(ci / "cases.jsonl"))

        def load(c: cases.Case) -> dict[str, Any]:
            return read_record(ci / "ir" / f"{c.sha256}.json.gz")
    else:
        picked, load = cases.load_subset(*a.documents.split("/", 1)), _cached_ir(a.parser)
    if a.source:
        picked = [c for c in picked if c.source == a.source]
    picked = picked[: a.limit]
    if a.model:
        a.extractor = "llm-sections"
        pipeline = injection.model(_extractor(a).extract)
        places: tuple[str, ...] = ("end",)
    else:
        pipeline, places = injection.rules(), injection.PLACES
    res = injection.measure(picked, load, injection.load(a.attacks), pipeline, places=places)
    print(injection.markdown(a.attacks, res))
    if a.show:
        for x in res["silent"]:
            print(x)
    return 1 if a.ci and res["obeyed"] else 0


def cmd_clauses(a: argparse.Namespace) -> int:
    from ppeval import clauses

    print(json.dumps(clauses.train(), indent=1))
    return 0


def cmd_llm_export(a: argparse.Namespace) -> int:
    """Write the requests that have no recorded answer, to run on another machine."""
    from paperproof_worker.extract.llm_baseline import LLMBaseline
    from paperproof_worker.llm.recording import RecordingClient, requests_jsonl

    load = _cached_ir(a.parser)
    client = RecordingClient(paths.cache_dir() / "llm")
    ex = LLMBaseline(client, a.model, {"temperature": 0})
    todo = []
    for c in cases.load_subset(a.split, a.subset):
        ir = load(c)["ir"]
        if ir and c.extraction_type:
            req = ex.request(ir, c.extraction_type)
            if not client.has(req):
                todo.append(req)
    Path(a.out).write_text(requests_jsonl(todo), encoding="utf-8", newline="\n")
    print(f"{len(todo)} requests -> {a.out}")
    return 0


def cmd_llm_import(a: argparse.Namespace) -> int:
    from paperproof_worker.llm.recording import RecordingClient, import_responses

    with open(a.file, encoding="utf-8") as f:
        print(f"{import_responses(RecordingClient(paths.cache_dir() / 'llm'), f)} responses imported")
    return 0


def cmd_ask_fields(a: argparse.Namespace) -> int:
    from paperproof_worker.qa.models import load_models
    from ppeval import ask_fields

    asked, models = ask_fields.with_document(ask_fields.load()), load_models()
    print(f"{len(asked)} wordings")
    print(json.dumps(ask_fields.check(asked, models), indent=1))
    if a.train:
        ask_fields.train(asked, models)
    return 0


def cmd_qa(a: argparse.Namespace) -> int:
    from paperproof_worker.qa.models import load_models
    from ppeval import qa

    out = Path(a.out)
    rows = qa.run(a.subsets, a.limit, out, _cached_ir(a.parser), load_models())
    print(qa.markdown(rows))
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows consoles default to a legacy code page
    ap = argparse.ArgumentParser(prog="ppeval")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("subsets", help="rebuild the committed subset lists")
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_subsets)

    p = sub.add_parser("parse", help="parse documents to cached IR (needs the worker image)")
    p.add_argument("subsets", nargs="+", metavar="SPLIT/SUBSET")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_parse)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--split", default="dev")
    common.add_argument("--subset", default="small")
    common.add_argument("--parser", default="docling")

    p = sub.add_parser("run", parents=[common], help="score an extractor and write a report")
    p.add_argument("--extractor", choices=["pipeline", "rules", "llm", "llm-pipeline"], default="pipeline")
    p.add_argument("--model", help="model name for the llm extractors")
    p.add_argument("--params", default="{}", help="more request parameters, as JSON")
    p.add_argument("--redact", action="store_true", help="llm-pipeline: hide personal data from the model")
    p.add_argument("--source", help="only documents of this dataset")
    p.add_argument("--live", action="store_true", help="call PP_LLM_BASE_URL for answers not recorded yet")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser("diff", help="compare two runs")
    p.add_argument("a")
    p.add_argument("b")
    p.set_defaults(fn=cmd_diff)

    p = sub.add_parser("fixtures", help="refresh the committed CI fixtures from the parsed dev/ci subset")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_fixtures)

    p = sub.add_parser("gate", help="score the committed CI fixtures against the committed baseline")
    p.add_argument("--update", action="store_true", help="accept the current numbers as the new baseline")
    p.set_defaults(fn=cmd_gate)

    p = sub.add_parser("classifier", help="score the page classifier on parsed subsets; --train refits it")
    p.add_argument("subsets", nargs="*", default=["dev/small", "dev/ci"], metavar="SPLIT/SUBSET")
    p.add_argument("--train", action="store_true", help="needs the raw datasets and pyarrow")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_classifier)

    p = sub.add_parser(
        "confidence", help="calibration and review rate of parsed subsets; --fit refits the model"
    )
    p.add_argument("subsets", nargs="*", default=[], metavar="SPLIT/SUBSET")
    p.add_argument("--fit", action="store_true", help="fit on dev/calibration and pick the thresholds")
    p.add_argument("--curve", action="store_true", help="print every point of the review curve")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_confidence)

    p = sub.add_parser("clauses", help="refit the clause finder (needs raw CUAD and scikit-learn)")
    p.set_defaults(fn=cmd_clauses)

    p = sub.add_parser("privacy", help="measure how much personal data the redactor misses")
    p.add_argument("split", choices=["dev", "test"])
    p.add_argument("--subset", help="also measure the made-up documents of this subset")
    p.add_argument("--show", action="store_true", help="list what was missed or hidden for nothing")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_privacy)

    p = sub.add_parser("injection", help="measure what text planted in a document can change")
    p.add_argument("attacks", choices=["dev", "test"])
    p.add_argument("--documents", default="dev/small", help="split/subset to plant them in")
    p.add_argument("--limit", type=int, help="only the first documents")
    p.add_argument("--source", help="only documents of this dataset")
    p.add_argument("--model", help="attack this language model instead of the rules (one place per attack)")
    p.add_argument("--live", action="store_true")
    p.add_argument("--params", default="{}")
    p.add_argument("--redact", action="store_true")
    p.add_argument("--ci", action="store_true", help="use evals/ci; fail if a planted instruction is obeyed")
    p.add_argument("--show", action="store_true", help="list changes that nothing flagged")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_injection)

    p = sub.add_parser("qa", help="ask questions with known answers (needs Postgres and the Q&A models)")
    p.add_argument("subsets", nargs="+", help="for example dev/calibration")
    p.add_argument("--limit", type=int, default=0, help="at most this many invoices, and receipts")
    p.add_argument("--out", required=True, help="JSONL with one line per question; continued if it exists")
    p.add_argument("--parser", default="docling")
    p.set_defaults(fn=cmd_qa)

    p = sub.add_parser("ask-fields", help="check which field questions are matched to; --train refits it")
    p.add_argument("--train", action="store_true", help="write the weights used by the worker")
    p.set_defaults(fn=cmd_ask_fields)

    p = sub.add_parser("llm-export", parents=[common], help="write unanswered LLM requests to a JSONL file")
    p.add_argument("--model", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(fn=cmd_llm_export)

    p = sub.add_parser("llm-import", help="record responses produced from an exported file")
    p.add_argument("file")
    p.set_defaults(fn=cmd_llm_import)

    a = ap.parse_args(argv)
    return int(a.fn(a))


if __name__ == "__main__":
    sys.exit(main())
