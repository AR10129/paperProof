from __future__ import annotations

import copy
import hashlib
import itertools
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from paperproof_worker.docproc.preflight import PreflightFail
from paperproof_worker.extract.rules import RulesExtractor
from paperproof_worker.extract.types import Candidate, Extraction
from paperproof_worker.llm import LLMError, LLMResponse, MissingRecording
from paperproof_worker.parse.docling_parser import IncompleteParse
from ppeval import cases, compare, parse, paths, report, run, score, summary
from ppeval.parse import read_record, write_record


def ext(**fields: Any) -> Extraction:
    return Extraction("invoice", {k: Candidate(v) for k, v in fields.items()})


def by_name(source: str, gt: dict[str, Any], e: Extraction | None) -> dict[str, score.FieldScore]:
    return {f.field: f for f in score.score_document(source, gt, e, None)[0]}


def test_only_labelled_fields_count() -> None:
    """Deepform does not label the invoice date, so finding one is neither right nor wrong."""
    gt = {"currency": "USD", "advertiser_name": "Civic Nebraska", "total_amount": {"amount": "360.00"}}
    got = by_name(
        "deepform", gt, ext(advertiser_name="Civic Nebraska", total_amount="$360", invoice_date="x")
    )
    assert {k: v.match for k, v in got.items()} == {"advertiser_name": "exact", "total_amount": "exact"}


def test_match_kinds() -> None:
    gt = {
        "total_amount": {"amount": "10.00"},
        "invoice_date": "2024-05-13",
        "vendor_name": "Acme Widgets Ltd",
    }
    got = by_name(
        "synthetic",
        gt,
        ext(total_amount="12.00", vendor_name="Acme Widgets Ltd.", invoice_number="7", po_number=None),
    )
    assert got["total_amount"].match == "wrong" and (got["total_amount"].fp, got["total_amount"].fn) == (1, 1)
    assert got["invoice_date"].match == "miss" and got["invoice_date"].fn == 1
    assert got["vendor_name"].match == "exact"  # punctuation is not a difference
    assert got["invoice_number"].match == "hallucinated" and got["invoice_number"].fp == 1
    assert got["po_number"].match == "correct_not_found"


def contract(**fields: Any) -> Extraction:
    return Extraction("contract", {k: Candidate(v) for k, v in fields.items()})


CUAD = {
    "title": "SUPPLY AGREEMENT",
    "parties": ["Acme Incorporated", "Contoso LLC"],
    "governing_law": "New York",
    "effective_date": "2019-03-04",
    "clauses": {
        "Cap On Liability": ["In no event shall liability exceed the fees paid."],
        "Insurance": ["Supplier shall maintain insurance."],
        "Exclusivity": [],
    },
    "extra": {"renewal_notice_days": 60, "expiration_date_raw": "perpetual"},
}


def test_contract_values() -> None:
    e = contract(parties=["ACME, INC.", "Contoso LLC"], renewal_notice_days="sixty (60) days", term="3 years")
    got = by_name("cuad", CUAD, e)
    assert "term" not in got  # CUAD does not label it
    assert (got["parties"].tp, got["parties"].fp, got["parties"].fn) == (2, 0, 0)
    assert got["renewal_notice_days"].match == "exact"
    assert got["expiration_date"].match == "correct_not_found"  # it never ends, and we did not invent a date
    blank = {**CUAD, "extra": {"effective_date_raw": "[ ], 2019", "renewal_notice_raw": "a while"}}
    assert not {"effective_date", "renewal_notice_days"} & set(by_name("cuad", blank, e))


def test_clauses_need_the_right_sentence() -> None:
    e = contract(
        liability_cap="3.1  In no event shall liability exceed the fees  paid. This also applies to Contoso.",
        insurance="The deposits are insured by the FDIC.",
        exclusivity="Acme is the exclusive supplier.",
    )
    got = {f.field: f.match for f in score.score_clauses("cuad", CUAD, e)}
    assert (got["liability_cap"], got["insurance"], got["exclusivity"]) == ("exact", "wrong", "hallucinated")
    assert got["non_compete"] == "correct_not_found" and "renewal_notice_days" not in got
    assert {f.match for f in score.score_clauses("cuad", CUAD, None)} == {"miss", "correct_not_found"}
    assert score.score_clauses("kleister_nda", CUAD, e) == []


def test_failed_document_counts_as_misses() -> None:
    got = by_name("sroie", {"merchant_name": "A B", "total_amount": {"amount": "1.00"}}, None)
    assert {k: v.match for k, v in got.items()} == {
        "merchant_name": "miss",
        "total_amount": "miss",
        "date": "correct_not_found",
        "merchant_address": "correct_not_found",
    }


def test_unparseable_label_is_not_scored() -> None:
    assert "date" not in by_name("sroie", {"extra": {"date_raw": "??"}}, ext())


@pytest.mark.parametrize(
    ("name", "want", "got", "match"),
    [
        ("total_amount", "10.00", "10.01", "tolerant"),
        ("invoice_number", "INV-20 41", "inv2041", "exact"),
        ("vendor_name", "Acme Widgets Ltd", "Acme Widgetz Ltd", "tolerant"),
        ("vendor_name", "Acme Widgets Ltd", "Acme Widgets", "partial"),
        ("vendor_name", "Acme Widgets Ltd", "Zebra", "wrong"),
        ("term", "1 year", "12 months", "exact"),
        ("governing_law", "New York", "the State of New York", "exact"),
        ("governing_law", "shall be governed by the laws of the State of New York, USA", "New York", "exact"),
        ("governing_law", "shall be governed by the laws of the State of New York, USA", "Texas", "wrong"),
    ],
)
def test_compare(name: str, want: str, got: str, match: str) -> None:
    assert score.compare(name, want, got)[0] == match


def test_party_lists_match_one_to_one() -> None:
    fs = score._score_list("parties", ["Nike Inc.", "Eric Sprunk"], ["Nike Inc", "Nike Inc"])
    assert (fs.tp, fs.fp, fs.fn, fs.match) == (1, 1, 1, "partial")


def test_assignment_is_optimal() -> None:
    rng = np.random.default_rng(1)
    for n, m in ((3, 3), (2, 5), (5, 2), (1, 4), (4, 4)):
        for _ in range(20):
            g = rng.random((n, m)).round(2)
            pairs = score.assign(g)
            assert len(pairs) == min(n, m) == len({i for i, _ in pairs}) == len({j for _, j in pairs})
            small, big = sorted((n, m))
            t = g if n <= m else g.T
            best = max(
                sum(t[i, p[i]] for i in range(small)) for p in itertools.permutations(range(big), small)
            )
            assert sum(g[i, j] for i, j in pairs) == pytest.approx(best)
    assert score.assign(np.zeros((0, 3))) == []


def test_line_items() -> None:
    want = [
        {"description": "Blue widget", "quantity": "2", "amount": {"amount": "50.00"}},
        {"description": "Red widget", "amount": {"amount": "50.00"}},
    ]
    got = [
        {"description": "Red widget", "quantity": None, "unit_price": "50", "amount": "50.00"},
        {"description": "Blue widget", "quantity": "3", "unit_price": None, "amount": "50.00"},
    ]
    s = score.score_items(want, got, labelled_columns=False)
    assert s == {"rows_tp": 1, "rows_pred": 2, "rows_gt": 2, "cells_tp": 4, "cells_pred": 5, "cells_gt": 5}
    assert score.score_items(want, got, labelled_columns=True)["cells_pred"] == 6


def doc(doc_id: str, matches: str, source: str = "synthetic") -> dict[str, Any]:
    """matches: one letter per field. e=exact w=wrong m=miss h=hallucinated n=correct_not_found"""
    kinds = {
        "e": ("exact", 1, 0, 0),
        "w": ("wrong", 0, 1, 1),
        "m": ("miss", 0, 0, 1),
        "h": ("hallucinated", 0, 1, 0),
        "n": ("correct_not_found", 0, 0, 0),
    }
    fields = []
    for i, ch in enumerate(matches):
        match, tp, fp, fn = kinds[ch]
        present = ch in "ewm"
        fields.append(
            {
                "field": f"f{i}",
                "expected": "x" if present else None,
                "predicted": "y" if ch in "ewh" else None,
                "match": match,
                "score": float(tp),
                "tp": tp,
                "fp": fp,
                "fn": fn,
                "raw": None,
                "quote": None,
            }
        )
    return {
        "doc_id": doc_id,
        "file_path": "nope.pdf",
        "slices": {
            "doc_type": "invoice",
            "source": source,
            "page_kind": "native",
            "degraded": None,
            "layout": None,
        },
        "pages": 1,
        "parse_s": 2.0,
        "extract_s": 0.01,
        "cost_usd": 0.0,
        "info": {},
        "error": None,
        "error_stage": None,
        "fields": fields,
        "items": None,
    }


def make_run(run_id: str, docs: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "run_id": run_id,
        "split": "dev",
        "subset": "small",
        "git_sha": "0" * 40,
        "git_dirty": False,
        "versions": {"metrics": "1"},
        "summary": summary.summarize(docs),
        "docs": docs,
    }


def test_summary_numbers() -> None:
    m = summary.summarize([doc("a", "eewmhn")])["overall"]
    assert (m["precision"], m["recall"], m["f1"]) == (0.5, 0.5, 0.5)
    assert m["hallucination_rate"] == 0.5 and m["correct_not_found_rate"] == 0.5
    assert m["n_expected"] == 4 and m["n_absent"] == 2


def test_unknown_cost_is_not_reported_as_zero() -> None:
    d = doc("a", "e")
    d["cost_usd"] = None
    s = summary.summarize([d, doc("b", "e")])
    assert s["ops"]["cost_usd"] is None
    assert "LLM cost: unknown" in report.markdown(make_run("r", [d]))


def test_diff_reports_change_and_regressions() -> None:
    a = make_run("a", [doc(f"d{i}", "eewm") for i in range(20)] + [doc("only_a", "e")])
    b = make_run("b", [doc(f"d{i}", "emee") for i in range(20)])
    d = compare.diff(a, b)
    assert d["shared_docs"] == 20 and d["only_a"] == 1
    assert d["metrics"]["f1"]["delta"] > 0 and d["metrics"]["f1"]["ci95"][0] > 0
    assert len(d["regressions"]) == 20 and len(d["improvements"]) == 40
    assert "clear" in report.diff_markdown(d)
    same = compare.diff(a, a)
    assert same["metrics"]["f1"]["delta"] == 0 and not same["regressions"]


def test_gate() -> None:
    good = make_run("a", [doc(f"d{i}", "e" * 10 + "n" * 10) for i in range(10)])
    base = json.loads(json.dumps(compare.gate_metrics(good)))
    assert compare.gate(base, good) == []
    worse = copy.deepcopy(good["docs"])
    worse[0] = doc("d0", "m" * 5 + "e" * 5 + "n" * 10)
    assert any("f1" in p for p in compare.gate(base, make_run("b", worse)))
    worse[0] = doc("d0", "e" * 10 + "h" + "n" * 9)  # one invented value in 100 absent fields
    assert any("hallucination" in p for p in compare.gate(base, make_run("b", worse)))
    assert "documents changed" in compare.gate(base, make_run("b", good["docs"][1:]))[0]


def test_report_escapes_document_text() -> None:
    d = doc("a", "w")
    d["fields"][0]["predicted"] = "<script>alert(1)</script>"
    assert "<script>" not in report.html(make_run("r", [d]))


def case(**kw: Any) -> cases.Case:
    base: dict[str, Any] = {
        "doc_id": "synthetic:a",
        "source": "synthetic",
        "doc_type": "invoice",
        "file_path": "x.pdf",
        "sha256": "0" * 64,
        "ground_truth": {"invoice_number": "7"},
        "split": "dev",
    }
    return cases.Case(**{**base, **kw})


RECORD = {
    "parser_fingerprint": "t",
    "error": None,
    "ir": {"pages": [{"page_kind": "native_text", "blank": False}], "blocks": [], "tables": []},
}


class Raises:
    name = "raises"

    def __init__(self, e: Exception):
        self.e = e

    def versions(self) -> dict[str, str]:
        return {}

    def extract(self, ir: dict[str, Any], doc_type: str) -> Extraction:
        raise self.e


def test_parse_failure_is_scored_not_dropped() -> None:
    rec = {"parser_fingerprint": "t", "error": "IsolationTimeout: 90s", "ir": None}
    r = run.run_eval([case()], lambda c: rec, RulesExtractor(), "dev", "t")
    assert r["summary"]["ops"]["parse_failures"] == 1 and r["summary"]["overall"]["recall"] == 0


def test_bad_answer_is_a_miss_but_an_outage_stops_the_run() -> None:
    bad = run.run_eval([case()], lambda c: RECORD, Raises(LLMError("invalid_output", "x")), "dev", "t")
    assert bad["summary"]["ops"]["extract_failures"] == 1
    with pytest.raises(LLMError, match="http_429"):
        run.run_eval([case()], lambda c: RECORD, Raises(LLMError("http_429", "quota", True)), "dev", "t")
    with pytest.raises(RuntimeError, match="no recorded LLM response"):
        run.run_eval([case()], lambda c: RECORD, Raises(MissingRecording("0" * 64)), "dev", "t")


def test_holdout_is_refused() -> None:
    with pytest.raises(cases.HoldoutError):
        cases.load_subset("real_holdout", "small")


def test_records_round_trip_and_are_reproducible(tmp_path: Path) -> None:
    a, b = tmp_path / "a.json.gz", tmp_path / "b.json.gz"
    write_record(a, {"x": "é"})
    write_record(b, {"x": "é"})
    assert read_record(a) == {"x": "é"} and a.read_bytes() == b.read_bytes()


def test_subsets_nest_and_respect_splits(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cases, "QUOTAS", {"dev": {"small": {"cord": 2}, "medium": {"cord": 4}}})
    monkeypatch.setattr(cases, "page_count", lambda c: 99 if c.doc_id == "cord:0" else 1)
    pool = [case(doc_id=f"cord:{i}", source="cord", doc_type="receipt") for i in range(6)]
    pool.append(case(doc_id="cord:test", source="cord", doc_type="receipt", split="test"))
    s = cases.build_subsets(pool)["subsets"]
    assert set(s["dev/small"]) < set(s["dev/medium"]) and len(s["dev/medium"]) == 4
    assert not {"cord:0", "cord:test"} & set(s["dev/medium"])
    with pytest.raises(ValueError, match="only 1 of 2"):
        cases.build_subsets(pool[:2])


@pytest.mark.skipif(not paths.subsets_path().exists(), reason="evals/ is not in the worker image")
def test_committed_subsets_never_touch_the_holdout() -> None:
    s = json.loads(paths.subsets_path().read_text(encoding="utf-8"))["subsets"]
    manifest = json.loads((paths.data_dir() / "manifests" / "splits.v1.json").read_text(encoding="utf-8"))
    for name, ids in s.items():
        assert {manifest["docs"][i]["split"] for i in ids} == {name.split("/")[0]}


def test_a_value_that_does_not_parse_is_still_a_claim() -> None:
    e = ext(tax_total="see note 1 and 2", total_amount="n/a", currency="$", invoice_date=" ")
    gt = {"total_amount": {"amount": "10.00"}, "currency": "USD", "invoice_date": "2024-05-13"}
    got = by_name("synthetic", gt, e)
    assert got["tax_total"].match == "hallucinated"
    assert got["total_amount"].match == "wrong" and got["total_amount"].predicted == "n/a"
    assert got["currency"].match == got["invoice_date"].match == "miss"  # says nothing


def test_failed_extraction_keeps_its_cost() -> None:
    def cost(*prices: float | None) -> Any:
        calls = [LLMResponse("no", "m", "end", 1, 1, 1, p) for p in prices]
        err = LLMError("invalid_output", "x", responses=calls)
        return run.run_eval([case()], lambda c: RECORD, Raises(err), "dev", "t")["docs"][0]["cost_usd"]

    assert cost(0.01, 0.02) == pytest.approx(0.03)
    assert cost(0.01, None) is None


def test_parse_goes_on_after_a_bad_document(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PP_REPO_ROOT", str(tmp_path))
    monkeypatch.setattr(parse, "parser_fingerprint", lambda p: "fp")
    (tmp_path / "data").mkdir()
    todo = []
    for name in ("corrupt", "partial", "good"):
        (tmp_path / "data" / f"{name}.pdf").write_bytes(name.encode())
        sha = hashlib.sha256(name.encode()).hexdigest()
        todo.append(case(doc_id=f"synthetic:{name}", file_path=f"{name}.pdf", sha256=sha))
    healthy = False

    def child(self: Any, fn: Any, path: str, *a: Any, **kw: Any) -> Any:
        if fn is parse.run_parse:
            if a[2] == "synthetic:partial" and not healthy:
                raise IncompleteParse("page 3 failed")
            return {"pages": [], "blocks": [], "tables": []}
        if Path(path).read_bytes() == b"corrupt":
            raise PreflightFail("failed_corrupt", "corrupt", "damaged")
        return SimpleNamespace(pages=[], normalized_pdf="n.pdf", normalized_sha256="0")

    monkeypatch.setattr(parse.Isolated, "run", child)
    assert parse.parse_all(todo, "docling") == {"cached": 0, "parsed": 1, "failed": 2}
    healthy = True  # the machine recovered: only the document's own fault is final
    assert parse.parse_all(todo, "docling") == {"cached": 1, "parsed": 1, "failed": 1}
    assert parse.parse_all(todo, "docling") == {"cached": 2, "parsed": 0, "failed": 1}


def test_pipeline_extractor_scores_what_validation_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from paperproof_worker.extract.types import Evidence
    from ppeval.pipeline import ValidatedRules

    texts = {"b1": "Total 12,50", "b2": "$"}
    ir = {
        "blocks": [{"block_id": k, "page_no": 1, "text": t, "bbox": [0, 0, 9, 9]} for k, t in texts.items()],
        "pages": [],
    }
    quoted = (Evidence("b1", "Total 12,50"),)
    raw = Extraction(
        "invoice",
        {
            "total_amount": Candidate("12,50", "found", quoted),
            "subtotal": Candidate("99.00", "found", (Evidence("b1", "99.00"),)),  # not on the page
            "currency": Candidate("$", "ambiguous", (Evidence("b2", "$"),)),
        },
    )
    extractor = ValidatedRules()
    monkeypatch.setattr(extractor.inner, "extract", lambda ir, doc_type: raw)
    got = extractor.extract(ir, "invoice")
    assert got.fields["total_amount"].value == "12.50"
    assert got.fields["currency"].status == "not_found"
    assert "UNGROUNDED" in {f["code"] for f in got.info["flags"]}
