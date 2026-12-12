from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest

from ppdata import holdout, paths
from ppdata.dedupe import exact_dupes, near_dupes
from ppdata.prelabel.base import cached_label, request_key
from ppdata.prelabel.fake import FakeLabeler
from ppdata.sample import ir_path, select
from ppdata.scrapers.common import Candidate, load_candidates, save_candidates
from ppdata.verify import arithmetic_problems, auto_verify, quote_in_page, value_in_quote

INVOICE_TEXT = (
    "ACME Corp\nInvoice No: INV-2041\nInvoice Date: 03/14/2026\nWidgets 2 x 50.00 100.00\nTotal: $110.00\n"
)


def cand(
    i: int, source: str = "fcc", hint: str = "invoice", group: str | None = None, sha: str | None = None
) -> Candidate:
    return Candidate(
        cand_id=f"{source}:{i}",
        source=source,
        url=f"https://x/{i}",
        retrieved_at="2026-12-07T00:00:00Z",
        sha256=sha or f"{i:064x}",
        bytes=10,
        file_path=f"real_holdout/files/{source}/{i}.pdf",
        doc_type_hint=hint,
        group=group or f"G{i}",
        published="2026-03-01",
        terms="t",
    )


def write_ir(cand_id: str, text: str, kind: str = "native_text", status: str = "parsed") -> None:
    p = ir_path(cand_id)
    p.parent.mkdir(parents=True, exist_ok=True)
    ir = {
        "pages": [{"page_no": 1, "width": 612, "height": 792, "page_kind": kind}],
        "blocks": [
            {
                "page_no": 1,
                "reading_order": 0,
                "text": text,
                "bbox": [50, 50, 400, 300],
                "spans": [
                    {"text": ln, "bbox": [50, 50 + 20 * i, 400, 66 + 20 * i]}
                    for i, ln in enumerate(text.splitlines())
                ],
            }
        ],
    }
    p.write_text(json.dumps({"document_id": "d", "status": status, "ir": ir if status == "parsed" else None}))


def test_dedupe() -> None:
    assert exact_dupes([("a", "1"), ("b", "2"), ("c", "1")]) == {"c": "a"}
    tmpl = "Station WXYZ invoice for political advertising flight {0} spots at rate {1} total {2} " * 6
    near = near_dupes(
        [
            ("a", tmpl.format(1, 2, 3)),
            ("b", tmpl.format(7, 8, 9)),
            ("c", "completely different text about a lease agreement between landlord and tenant " * 5),
        ]
    )
    assert near == {"b": "a"}


def test_sample_caps_dedupes_and_categorises(data_root: Path) -> None:
    cs = [cand(i, group=f"ST{i % 40}") for i in range(120)]
    cs += [cand(200 + i, hint="contract", group=f"ST{i % 50}") for i in range(100)]
    cs += [cand(400 + i, source="ucsf", hint="invoice", group=f"C{i % 15}") for i in range(50)]
    cs.append(cand(999, sha=cs[0].sha256))  # exact duplicate
    for c in cs[:10]:
        write_ir(c.cand_id, f"unique text number {c.cand_id} " * 20)
    write_ir("fcc:5", "x", status="failed_corrupt")
    picked, comp = select(cs, seed=1)
    main = [p for p in picked if not p["reserve"]]
    assert comp["selected"] == {"invoice": 60, "contract": 60, "messy_scan": 30}
    assert comp["exact_duplicates"] == 1 and comp["not_parsed"] == 1
    assert "fcc:5" not in {p["cand_id"] for p in picked}
    assert len({p["group"] for p in main if p["category"] == "invoice"}) == 40  # round-robin spreads groups
    assert all(p["source"] == "ucsf" for p in main if p["category"] == "messy_scan")


def test_candidates_roundtrip(data_root: Path) -> None:
    save_candidates([cand(1), cand(2)])
    assert set(load_candidates()) == {"fcc:1", "fcc:2"}


def test_verify_rules() -> None:
    assert quote_in_page("Total: $110.00", INVOICE_TEXT) == 100
    assert quote_in_page("Tota1: $110.0O", INVOICE_TEXT) >= 85
    assert value_in_quote("total_amount", "$110.00", "Total: $110.00")
    assert not value_in_quote("total_amount", "$111.00", "Total: $110.00")
    assert (
        arithmetic_problems(
            {"subtotal": "100.00", "tax_total": "10.00", "total_amount": "110.00"}, ["100.00"]
        )
        == []
    )
    probs = arithmetic_problems(
        {"subtotal": "100.00", "tax_total": "10.00", "total_amount": "120.00"}, ["60", "30"]
    )
    assert {p[0] for p in probs} == {"total_amount", "subtotal"}


def test_auto_verify_marks_disputes() -> None:
    label: dict[str, Any] = {
        "fields": [
            {"name": "invoice_number", "value": "INV-2041", "quote": "Invoice No: INV-2041", "page": 1},
            {"name": "total_amount", "value": "$110.00", "quote": "Total: $110.00", "page": 1},
            {"name": "invoice_date", "value": "03/14/2026", "quote": "Due: 03/14/2026", "page": 1},
            {"name": "vendor_name", "value": "ACME Corp", "quote": "ACME Corp", "page": 3},
        ],
        "line_items": [],
    }
    out = auto_verify(
        label, [INVOICE_TEXT], second={"fields": [{"name": "total_amount", "value": "$100.00"}]}
    )
    st = {f["name"]: (f["status"], f["reasons"]) for f in out["fields"]}
    assert st["invoice_number"] == ("auto_ok", [])
    assert st["total_amount"][0] == "disputed" and "second labeler disagrees" in st["total_amount"][1]
    assert st["invoice_date"][0] == "disputed"  # quote not in the document
    assert st["vendor_name"][0] == "auto_ok"  # page out of range -> whole document searched
    assert out["auto_verify"] == {"disputed": 2, "fields": 4}


def test_prelabel_cache_and_key(data_root: Path) -> None:
    calls = []

    class Counting(FakeLabeler):
        def label(self, *a: Any) -> Any:
            calls.append(1)
            return super().label(*a)

    lab = Counting()
    r1 = cached_label(lab, b"%PDF", "application/pdf", "invoice", [INVOICE_TEXT])
    r2 = cached_label(lab, b"%PDF", "application/pdf", "invoice", [INVOICE_TEXT])
    assert len(calls) == 1 and r2.cached and r1.fields == r2.fields
    assert {f["name"] for f in r1.fields} == {"invoice_number", "total_amount", "invoice_date"}
    assert request_key("a", "m1", b"x", "invoice", []) != request_key("a", "m2", b"x", "invoice", [])


def make_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    d = pymupdf.open()
    d.new_page().insert_text((72, 72), INVOICE_TEXT)
    d.save(path)


def setup_labeled(data_root: Path) -> dict[str, Any]:
    c = cand(1)
    make_pdf(paths.resolve(c.file_path))
    write_ir(c.cand_id, INVOICE_TEXT)
    doc = {
        "cand_id": c.cand_id,
        "category": "invoice",
        "reserve": False,
        "source": "fcc",
        "group": "G1",
        "published": "2026-03-01",
        "file_path": c.file_path,
        "sha256": "a" * 64,
        "url": c.url,
    }
    (paths.holdout_dir() / "manifest.json").write_text(json.dumps({"docs": [doc]}))
    assert holdout.prelabel([doc], FakeLabeler()) == {"labeled": 1, "skipped": 0, "remaining": 0}
    return doc


def test_label_server_flow_and_cases(data_root: Path) -> None:
    from http.server import ThreadingHTTPServer

    from ppdata.label.server import Handler

    doc = setup_labeled(data_root)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"
    try:
        q = json.loads(urllib.request.urlopen(f"{base}/api/queue").read())
        assert q[0]["key"] == "fcc_1" and q[0]["pending"] == 3
        d = json.loads(urllib.request.urlopen(f"{base}/api/doc/fcc_1").read())
        names = [f["name"] for f in d["label"]["fields"]]
        assert d["label"]["fields"][names.index("total_amount")]["boxes"]  # evidence located in the IR
        assert urllib.request.urlopen(f"{base}/api/page/fcc_1/1.png").read()[:4] == b"\x89PNG"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"{base}/api/doc/..%2F..%2Fetc")

        def post(body: dict[str, Any], kind: str = "field") -> dict[str, Any]:
            req = urllib.request.Request(
                f"{base}/api/doc/fcc_1/{kind}",
                data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            return json.loads(urllib.request.urlopen(req).read())

        acts = {
            "invoice_number": ("accept", None),
            "total_amount": ("correct", "$110.00"),
            "invoice_date": ("absent", None),
        }
        res: dict[str, Any] = {}
        for i, n in enumerate(names):
            a, v = acts[n]
            res = post({"index": i, "action": a, "value": v})
        assert res["verified_at"]
        post({"name": "vendor_name", "value": "ACME Corp"}, "add")
    finally:
        httpd.shutdown()
    [case] = holdout.verified_cases([doc])
    assert case.split == "real_holdout" and case.gt_quality == "verified" and case.source == "fcc_holdout"
    assert case.ground_truth == {
        "invoice_number": "INV-2041",
        "total_amount": {"amount": "110.00", "currency": None},
        "vendor_name": "ACME Corp",
    }
    rep = holdout.correction_report([doc])
    assert rep["fields_reviewed"] == 3 and rep["corrected"] == 1 and rep["removed_as_absent"] == 1
    assert rep["added_missing"] == 1


def test_ingest_uses_the_api(data_root: Path) -> None:
    c = cand(7)
    make_pdf(paths.resolve(c.file_path))
    polls = {"n": 0}

    def api(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            assert b'name="file"' in req.read()
            return httpx.Response(201, json={"document": {"id": "doc1"}})
        if req.url.path.endswith("/ir"):
            return httpx.Response(200, json={"pages": [], "blocks": []})
        polls["n"] += 1
        return httpx.Response(200, json={"document": {"status": "parsing" if polls["n"] < 2 else "parsed"}})

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))
    assert holdout.ingest(
        [c], "http://api", "k", poll_s=0, client=http, min_interval=0, sleep=lambda s: None
    ) == {"fcc:7": "parsed"}
    assert json.loads(ir_path("fcc:7").read_text())["ir"] == {"pages": [], "blocks": []}


def test_sample_drops_unparsed_and_is_stable(data_root: Path) -> None:
    cs = [cand(i, group=f"ST{i % 20}") for i in range(60)]
    cs += [cand(100 + i, source="ucsf", hint="invoice", group=f"C{i % 10}") for i in range(30)]
    write_ir("fcc:1", "x", status="rejected_413")
    write_ir("fcc:2", "x", status="quarantined")
    targets = {"invoice": 10, "contract": 5, "messy_scan": 10}
    first, _ = select(cs, seed=3, targets=targets)
    ids = {p["cand_id"] for p in first}
    assert not {"fcc:1", "fcc:2"} & ids
    # After ingest a sampled UCSF doc turns out native: it keeps its place and category.
    ucsf_pick = next(p["cand_id"] for p in first if p["source"] == "ucsf")
    write_ir(ucsf_pick, f"native text for {ucsf_pick} " * 20)
    again, comp = select(cs, seed=99, targets=targets, previous=first)
    assert [(p["cand_id"], p["category"]) for p in again] == [(p["cand_id"], p["category"]) for p in first]
    assert comp["kept_from_previous"] == len(first)
    # A kept doc that later fails to parse is replaced, the rest stay.
    write_ir(first[0]["cand_id"], "x", status="failed_corrupt")
    third, _ = select(cs, seed=99, targets=targets, previous=first)
    kept = {p["cand_id"] for p in third}
    assert first[0]["cand_id"] not in kept and {p["cand_id"] for p in first[1:]} <= kept


def test_ingest_resumes_and_survives_api_errors(data_root: Path) -> None:
    c = cand(8)
    make_pdf(paths.resolve(c.file_path))
    ir_path(c.cand_id).parent.mkdir(parents=True, exist_ok=True)
    ir_path(c.cand_id).write_text(json.dumps({"document_id": "doc8", "status": "uploaded"}))
    calls = {"post": 0, "ir": 0, "doc": 0}

    def api(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            calls["post"] += 1
            return httpx.Response(201, json={"document": {"id": "dupe"}})
        if req.url.path.endswith("/ir"):
            calls["ir"] += 1
            if calls["ir"] == 1:
                return httpx.Response(502, text="<html>bad gateway</html>")
            return httpx.Response(200, json={"pages": [], "blocks": []})
        calls["doc"] += 1
        if calls["doc"] == 1:
            return httpx.Response(502, text="not json")
        return httpx.Response(200, json={"document": {"status": "parsed"}})

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))
    assert holdout.ingest(
        [c], "http://api", "k", poll_s=0, client=http, min_interval=0, sleep=lambda s: None
    ) == {"fcc:8": "parsed"}
    assert calls["post"] == 0  # resumed the saved document id instead of uploading again

    def down(req: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    c9 = cand(9)
    make_pdf(paths.resolve(c9.file_path))
    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(down))
    assert holdout.ingest(
        [c9], "http://api", "k", poll_s=0, client=http, min_interval=0, sleep=lambda s: None
    ) == {"fcc:9": "upload_error"}


def test_currency_and_second_labeler_canonical() -> None:
    def lab(cur: str) -> dict[str, Any]:
        return {
            "doc_type": "invoice",
            "fields": [
                {"name": "currency", "verified": {"action": "accept", "value": cur}},
                {"name": "total_amount", "verified": {"action": "accept", "value": "10.00"}},
            ],
        }

    assert holdout.label_to_ground_truth(lab("$"))[1]["currency"] == "USD"
    assert holdout.label_to_ground_truth(lab(" usd "))[1]["total_amount"]["currency"] == "USD"
    gt = holdout.label_to_ground_truth(lab("??"))[1]
    assert "currency" not in gt and gt["total_amount"]["currency"] is None
    first = {
        "fields": [
            {"name": "total_amount", "value": "1,234.50", "quote": "Total 1,234.50", "page": 1},
            {"name": "invoice_date", "value": "2026-03-01", "quote": "Date 2026-03-01", "page": 1},
        ]
    }
    second = {
        "fields": [
            {"name": "total_amount", "value": "1234.5"},
            {"name": "invoice_date", "value": "March 1, 2026"},
        ]
    }
    out = auto_verify(first, ["Total 1,234.50 Date 2026-03-01"], second)
    assert all("second labeler disagrees" not in f["reasons"] for f in out["fields"])


def test_label_server_unverify_and_bad_input(data_root: Path) -> None:
    from http.server import ThreadingHTTPServer

    from ppdata.label.server import Handler

    setup_labeled(data_root)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{httpd.server_address[1]}"

    def post(body: Any, kind: str = "doc") -> tuple[int, dict[str, Any]]:
        req = urllib.request.Request(
            f"{base}/api/doc/fcc_1/{kind}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            r = urllib.request.urlopen(req)
            return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    try:
        assert post({"unusable": True})[1]["verified_at"]
        assert post({"unusable": False})[1]["verified_at"] is None  # undo un-verifies
        assert post({}, "field")[0] == 400
        assert post({"index": "x", "action": "accept"}, "field")[0] == 400
        assert post({"index": 0, "action": "correct", "value": " "}, "field")[0] == 400
        assert post([1], "field")[0] == 400
        for n in (0, 9):
            with pytest.raises(urllib.error.HTTPError) as ei:
                urllib.request.urlopen(f"{base}/api/page/fcc_1/{n}.png")
            assert ei.value.code == 404
    finally:
        httpd.shutdown()


def test_ingest_waits_out_rate_limits_and_skips_hard_failures(data_root: Path) -> None:
    c, done = cand(10), cand(11)
    make_pdf(paths.resolve(c.file_path))
    ir_path(done.cand_id).parent.mkdir(parents=True, exist_ok=True)
    ir_path(done.cand_id).write_text(json.dumps({"document_id": "d11", "status": "failed_limits"}))
    limited = cand(12)
    make_pdf(paths.resolve(limited.file_path))
    ir_path(limited.cand_id).write_text(json.dumps({"document_id": None, "status": "rejected_429"}))
    calls = {"post": 0}
    slept: list[float] = []

    def api(req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            calls["post"] += 1
            if calls["post"] < 3:
                return httpx.Response(429, headers={"Retry-After": "7"}, json={"error": {}})
            return httpx.Response(201, json={"document": {"id": "d10"}})
        if req.url.path.endswith("/ir"):
            return httpx.Response(200, json={"pages": [], "blocks": []})
        return httpx.Response(200, json={"document": {"status": "parsed"}})

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))
    out = holdout.ingest(
        [c, done, limited], "http://api", "k", poll_s=0, client=http, min_interval=0, sleep=slept.append
    )
    assert out == {"fcc:10": "parsed", "fcc:11": "failed_limits", "fcc:12": "parsed"}
    assert calls["post"] == 4 and slept.count(7.0) == 2  # a past 429 is retried, failed_limits is not


def test_ingest_ignores_stale_ir_while_reparsing(data_root: Path) -> None:
    # A re-queued document still points at its previous IR, and GET /ir serves it.
    c = cand(13)
    make_pdf(paths.resolve(c.file_path))
    ir_path(c.cand_id).parent.mkdir(parents=True, exist_ok=True)
    ir_path(c.cand_id).write_text(json.dumps({"document_id": "d13", "status": "uploaded"}))
    polls = {"n": 0}

    def api(req: httpx.Request) -> httpx.Response:
        if req.url.path.endswith("/ir"):
            fresh = polls["n"] >= 3
            return httpx.Response(200, json={"pages": [], "blocks": [], "mode": "fast" if fresh else "stale"})
        polls["n"] += 1
        status = "preflighted" if polls["n"] < 3 else "parsed"
        return httpx.Response(200, json={"document": {"status": status}})

    http = httpx.Client(base_url="http://api", transport=httpx.MockTransport(api))
    assert holdout.ingest(
        [c], "http://api", "k", poll_s=0, client=http, min_interval=0, sleep=lambda s: None
    ) == {"fcc:13": "parsed"}
    assert json.loads(ir_path("fcc:13").read_text())["ir"]["mode"] == "fast"


DAILY_429 = (
    "429 RESOURCE_EXHAUSTED. {'error': {'code': 429, 'message': 'Quota exceeded for metric: "
    "generate_content_free_tier_requests, limit: 20, model: m', 'details': [{'quotaId': "
    "'GenerateRequestsPerDayPerProjectPerModel-FreeTier'}, {'@type': "
    "'type.googleapis.com/google.rpc.RetryInfo', 'retryDelay': '10434s'}]}}"
)


def test_gemini_quota_errors_are_classified() -> None:
    from ppdata.prelabel.gemini import quota_exhausted, retry_delay_s

    assert retry_delay_s(Exception(DAILY_429)) == 10434.0
    assert quota_exhausted(Exception(DAILY_429)) == "the daily quota is used up"
    assert "limit 0" in str(quota_exhausted(Exception(DAILY_429.replace("limit: 20", "limit: 0"))))
    per_minute = DAILY_429.replace("PerDay", "PerMinute").replace("10434s", "21s")
    assert retry_delay_s(Exception(per_minute)) == 21.0 and quota_exhausted(Exception(per_minute)) is None


def test_prelabel_stops_cleanly_when_quota_runs_out(data_root: Path) -> None:
    from ppdata.prelabel.base import QuotaExhausted

    docs = []
    for i in (1, 2, 3):
        c = cand(i)
        make_pdf(paths.resolve(c.file_path))
        write_ir(c.cand_id, INVOICE_TEXT + f" doc {i}")
        docs.append({"cand_id": c.cand_id, "category": "invoice", "file_path": c.file_path})

    class TwoPerDay(FakeLabeler):
        n = 0

        def label(self, *a: Any) -> Any:
            TwoPerDay.n += 1
            if TwoPerDay.n > 2:
                raise QuotaExhausted("m: the daily quota is used up")
            return super().label(*a)

    out = holdout.prelabel(docs, TwoPerDay())
    assert out == {"labeled": 2, "skipped": 0, "remaining": 1, "stopped": "m: the daily quota is used up"}
    assert [holdout.label_path(d["cand_id"]).exists() for d in docs] == [True, True, False]
    # Next day: the two done docs are skipped, the third is labeled.
    assert holdout.prelabel(docs, FakeLabeler()) == {"labeled": 1, "skipped": 2, "remaining": 0}


def test_daily_limit_with_a_short_retry_delay_stops_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    from google.genai import errors

    from ppdata.prelabel import gemini
    from ppdata.prelabel.base import QuotaExhausted

    waits: list[float] = []
    monkeypatch.setattr(gemini.time, "sleep", waits.append)
    labeler = gemini.GeminiLabeler("m", api_key="test", max_retries=2)

    def limited(**kw: Any) -> Any:
        raise errors.APIError(429, {"error": {"message": DAILY_429.replace("10434s", "40s")}})

    monkeypatch.setattr(labeler._client.models, "generate_content", limited)
    with pytest.raises(QuotaExhausted, match="after 2 retries"):
        labeler.label(b"", "application/pdf", "invoice", [])
    assert waits == [40.0, 40.0]
