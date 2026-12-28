from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from paperproof_worker.extract.types import Candidate, Evidence, Extraction
from paperproof_worker.validate import Validated, validate
from paperproof_worker.validate.ground import MIN_SCORE, quote_score, value_in_quote
from paperproof_worker.validate.rules import tolerance


def make(
    values: dict[str, str | None], *extra: str, items: Any = (), doc_type: str = "invoice", **quotes: str
) -> Validated:
    """One block per field holding "label value"; `extra` are more blocks of text."""
    blocks, fields = [], {}
    for i, (name, v) in enumerate(values.items()):
        quote = quotes.get(name, f"{name}: {v}")
        if v is None:
            fields[name] = Candidate(None, "not_found")
            continue
        text = f"{name}: {v}"
        blocks.append(
            {"block_id": f"b{i}", "page_no": 1, "text": text, "bbox": [0, i, 9, i + 1], "spans": []}
        )
        fields[name] = Candidate(v, "found", (Evidence(f"b{i}", quote),))
    for j, t in enumerate(extra):
        blocks.append({"block_id": f"x{j}", "page_no": 1, "text": t, "bbox": [0, 0, 1, 1], "spans": []})
    return validate(Extraction(doc_type, fields, list(items)), {"blocks": blocks})


def codes(v: Validated) -> set[str]:
    return {f.code for f in v.flags}


OK = {"invoice_number": "INV-1", "vendor_name": "Acme Ltd", "total_amount": "£120.00"}


def row(amount: str, qty: str | None = None, price: str | None = None) -> dict[str, str | None]:
    return {"description": "x", "quantity": qty, "unit_price": price, "amount": amount}


def test_a_consistent_invoice_has_no_flags() -> None:
    v = make(
        {**OK, "subtotal": "£100.00", "tax_total": "£20.00", "invoice_date": "13/05/2024"},
        items=[row("£60.00", "2", "£30.00"), row("£40.00")],
    )
    assert codes(v) == set()
    assert v.fields["total_amount"].value == {"amount": "120.00", "currency": "GBP"}
    assert v.fields["total_amount"].raw_value == "£120.00"
    assert v.fields["invoice_date"].value == "2024-05-13"
    assert v.line_items[0]["amount"] == {"amount": "60.00", "currency": "GBP"}


def test_totals_that_do_not_add_up() -> None:
    v = make({**OK, "subtotal": "£90.00", "tax_total": "£20.00"}, items=[row("£60.00"), row("£35.00")])
    assert codes(v) == {"TOTAL_MISMATCH", "LINE_ITEMS_MISMATCH"}
    flag = next(f for f in v.flags if f.code == "TOTAL_MISMATCH")
    assert flag.severity == "high" and "110.00" in flag.message and len(flag.evidence) == 3


def test_the_commission_of_an_agency_explains_the_difference_only_if_printed() -> None:
    gross = {**OK, "total_amount": "£1,000.00", "subtotal": "£850.00", "tax_total": "£34.00"}
    paid = {**gross, "amount_due": "£884.00"}
    assert codes(make(paid, "Agency Commission", "£150.00")) == set()
    assert codes(make(paid)) == {"TOTAL_MISMATCH"}
    assert codes(make(paid, "Agency Commission", "£1,150.00")) == {"TOTAL_MISMATCH"}
    assert codes(make({**paid, "amount_due": "£900.00"}, "Agency Commission £150.00")) == {"TOTAL_MISMATCH"}
    assert codes(make({**paid, "total_amount": "£9,000.00"}, "Agency Commission £150.00")) == {
        "TOTAL_MISMATCH"
    }


def test_tax_inclusive_prices_are_not_a_mismatch() -> None:
    v = make({**OK, "subtotal": "£120.00", "tax_total": "£20.00"}, items=[row("£120.00")])
    assert codes(v) == set()


def test_rounding_is_tolerated_but_capped() -> None:
    assert tolerance(Decimal(100), 3) == Decimal("0.5")
    assert tolerance(Decimal(1), 2) == Decimal("0.02")
    assert tolerance(Decimal(1_000_000), 500) == 1
    v = make({**OK, "subtotal": "£100.00", "tax_total": "£20.01"}, items=[row("£99.99")])
    assert codes(v) == set()


def test_quantity_times_price() -> None:
    v = make({**OK}, items=[row("£120.00", "2", "£50.00")])
    assert codes(v) == {"LINE_AMOUNT_MISMATCH"}


@pytest.mark.parametrize(
    ("raw", "context", "value", "status"),
    [
        ("03/04/2025", "", "2025-03-04", "ambiguous"),
        ("03/04/2025", "Paid 25/03/2025", "2025-04-03", "found"),  # another date decides
        ("03/04/2025", "Austin, TX 78701", "2025-03-04", "found"),  # the country decides
        ("13/04/2025", "", "2025-04-13", "found"),
        ("31/31/2025", "", None, "ambiguous"),
    ],
)
def test_dates(raw: str, context: str, value: str | None, status: str) -> None:
    f = make({"invoice_date": raw}, context).fields["invoice_date"]
    assert (f.value, f.status) == (value, status)


@pytest.mark.parametrize(
    ("context", "currency", "flag"),
    [
        ("", None, {"AMBIGUOUS_CURRENCY"}),
        ("Austin, TX 78701", "USD", set()),
        ("Toronto, ON M5V 2T6", "CAD", set()),
        ("ABN 12 345 678 901", "AUD", set()),
        ("Austin, TX 78701. Toronto, ON M5V 2T6", None, {"AMBIGUOUS_CURRENCY"}),
        ("Austin, TX 78701. All prices in CAD", "CAD", set()),
    ],
)
def test_a_bare_dollar_sign(context: str, currency: str | None, flag: set[str]) -> None:
    v = make({**OK, "total_amount": "$120.00"}, context)
    assert v.fields["total_amount"].value["currency"] == currency and codes(v) == flag


def test_mixed_currencies() -> None:
    v = make({**OK, "subtotal": "€100.00"})
    assert "MIXED_CURRENCY" in codes(v)  # each amount keeps the currency printed with it
    assert [v.fields[k].value["currency"] for k in ("subtotal", "total_amount")] == ["EUR", "GBP"]


def test_negative_total_needs_a_credit_note() -> None:
    values = {**OK, "total_amount": "-£120.00"}
    assert codes(make(values)) == {"NEGATIVE_TOTAL"}
    credit = make(values, "CREDIT NOTE")
    assert codes(credit) == set() and credit.fields["total_amount"].value["amount"] == "-120.00"


def test_due_before_issue_and_missing_fields() -> None:
    v = make({**OK, "vendor_name": None, "invoice_date": "2024-05-13", "due_date": "2024-05-01"})
    assert codes(v) == {"DUE_BEFORE_ISSUE", "MISSING_FIELD"}
    assert v.fields["vendor_name"].status == "not_found" and v.fields["vendor_name"].value is None


def test_invented_evidence_is_not_accepted() -> None:
    made_up = make({**OK}, total_amount="Grand total due: £999.00")
    assert made_up.fields["total_amount"].status == "ambiguous" and "UNGROUNDED" in codes(made_up)
    # A real quote that does not contain the value proves nothing either.
    other = make({**OK, "invoice_number": "INV-2"}, invoice_number="invoice_number")
    assert other.fields["invoice_number"].status == "ambiguous"
    ext = Extraction("invoice", {"vendor_name": Candidate("Acme", "found", (Evidence("nope", "Acme"),))})
    assert validate(ext, {"blocks": []}).fields["vendor_name"].problems == ["UNGROUNDED"]


def test_quotes() -> None:
    block = "Invoice No: INV-20391\nInter-\nnational Widgets  Ltd, total $1,840.50"
    assert quote_score("international widgets ltd", block) == 100
    assert quote_score("Internationa1 Widgets Ltd", "International Widgets Ltd") < MIN_SCORE  # a digit
    assert quote_score("lnternational Widgets Ltd", "International Widgets Ltd") >= MIN_SCORE  # OCR
    assert quote_score("total $1,340.50 ", block) < MIN_SCORE  # a different amount is not "similar"
    assert quote_score("Total due $651.66", "Sales tax | $49.66\nTotal due | $651.66") == 100  # table cells
    assert quote_score("12", "INV 3") == 0
    assert value_in_quote("total_amount", "1840.5", "total $1,840.50")
    assert value_in_quote("due_date", "2025-04-03", "Due 3 April 2025")
    assert not value_in_quote("vendor_name", "Acme Ltd", "Widgets")


def test_address_read_from_several_lines() -> None:
    lines = ("12 High Street", "Leeds LS1 4AP")
    blocks = [
        {"block_id": f"b{i}", "page_no": 1, "text": t, "bbox": [0, i, 9, i + 1], "spans": []}
        for i, t in enumerate(lines)
    ]
    c = Candidate(", ".join(lines), "found", tuple(Evidence(f"b{i}", t) for i, t in enumerate(lines)))
    v = validate(Extraction("invoice", {"vendor_address": c}), {"blocks": blocks})
    assert v.fields["vendor_address"].status == "found"


def test_evidence_box_covers_the_quoted_words_only() -> None:
    spans = [
        {"text": t, "bbox": [i * 10, 0, i * 10 + 8, 5]} for i, t in enumerate(["Net", "5", "Total", "£9.00"])
    ]
    b = {"block_id": "b", "page_no": 2, "text": "Net 5 Total £9.00", "bbox": [0, 0, 99, 5], "spans": spans}
    c = Candidate("£9.00", "found", (Evidence("b", "Total £9.00"),))
    e = (
        validate(Extraction("receipt", {"total_amount": c}), {"blocks": [b]})
        .fields["total_amount"]
        .evidence[0]
    )
    assert (e["page"], e["bbox"]) == (2, [20, 0, 38, 5])
