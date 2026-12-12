from __future__ import annotations

from typing import Any

import pytest

from paperproof_worker.extract.layout import build_lines
from paperproof_worker.extract.rules import RulesExtractor


def make_ir(rows: list[tuple[float, list[tuple[float, str]]]], tables: Any = ()) -> dict[str, Any]:
    """rows: (y, [(x, text)]). One block per cell, one span per word, 5 pt per character."""
    blocks = []
    for y, cells in rows:
        for x, text in cells:
            spans, cx = [], x
            for w in text.split(" "):
                spans.append({"text": w, "bbox": [cx, y, cx + 5 * len(w), y + 10], "conf": None})
                cx += 5 * len(w) + 3
            blocks.append(
                {
                    "block_id": f"p1_b{len(blocks):04d}",
                    "page_no": 1,
                    "type": "paragraph",
                    "text": text,
                    "bbox": [x, y, cx, y + 10],
                    "reading_order": len(blocks),
                    "boilerplate": False,
                    "spans": spans,
                    "table_id": None,
                }
            )
    return {"blocks": blocks, "tables": list(tables)}


def table(*rows: tuple[str, ...]) -> dict[str, Any]:
    cells = [{"row": r, "col": c, "text": t} for r, row in enumerate(rows) for c, t in enumerate(row)]
    return {"cells": cells}


INVOICE = make_ir(
    [
        (20, [(50, "Acme Widgets Ltd"), (400, "INVOICE")]),
        (34, [(50, "12 High Street")]),
        (46, [(50, "Leeds LS1 4AP")]),
        (90, [(50, "Invoice No: INV-2041"), (300, "Invoice Date:"), (400, "13/05/2024")]),
        (104, [(50, "PO Number"), (300, "Due date")]),
        (116, [(50, "PO-77"), (300, "12/06/2024")]),
        (150, [(50, "Bill to")]),
        (162, [(50, "Orchard Foods")]),
        (174, [(50, "4 Mill Lane")]),
        (300, [(300, "Subtotal"), (450, "£100.00")]),
        (314, [(300, "VAT (20%)"), (450, "£20.00")]),
        (328, [(300, "Total"), (450, "£120.00")]),
    ],
    [
        table(
            ("Description", "Qty", "Unit price", "Amount"),
            ("Blue widget", "2", "25.00", "50.00"),
            ("Red widget", "1", "50.00", "50.00"),
            ("Total", "", "", "100.00"),
        )
    ],
)


def test_invoice_fields_by_position() -> None:
    ext = RulesExtractor().extract(INVOICE, "invoice")
    got = {k: c.value for k, c in ext.fields.items() if c.status == "found"}
    assert got == {
        "invoice_number": "INV-2041",
        "invoice_date": "13/05/2024",
        "po_number": "PO-77",
        "due_date": "12/06/2024",
        "vendor_name": "Acme Widgets Ltd",
        "vendor_address": "12 High Street, Leeds LS1 4AP",
        "customer_name": "Orchard Foods",
        "customer_address": "4 Mill Lane",
        "subtotal": "£100.00",
        "tax_total": "£20.00",
        "total_amount": "£120.00",
        "currency": "GBP",
    }
    assert [i["amount"] for i in ext.line_items] == ["50.00", "50.00"]  # the total row is not an item
    ids = {b["block_id"] for b in INVOICE["blocks"]}
    assert all(e.block_id in ids for c in ext.fields.values() for e in c.evidence)


def test_receipt() -> None:
    ir = make_ir(
        [
            (10, [(60, "KEDAI MAKAN SDN BHD")]),
            (30, [(10, "03/04/2018 12:31")]),
            (50, [(10, "2 TEH TARIK"), (200, "4.00")]),
            (62, [(10, "NASI LEMAK"), (200, "5.00")]),
            (80, [(10, "TOTAL"), (200, "9.00")]),
            (92, [(10, "CASH"), (200, "10.00")]),
        ]
    )
    ext = RulesExtractor().extract(ir, "receipt")
    assert ext.fields["merchant_name"].value == "KEDAI MAKAN SDN BHD"
    assert ext.fields["total_amount"].value == "9.00"
    assert [(i["description"], i["quantity"], i["amount"]) for i in ext.line_items] == [
        ("TEH TARIK", "2", "4.00"),
        ("NASI LEMAK", None, "5.00"),
    ]


def test_contract() -> None:
    ir = make_ir(
        [
            (10, [(50, "MUTUAL NON-DISCLOSURE AGREEMENT")]),
            (
                30,
                [
                    (
                        50,
                        "This Agreement is entered into as of March 4, 2019 between Northwind Inc., a "
                        "Delaware corporation, and Contoso LLC (the Recipient).",
                    )
                ],
            ),
            (50, [(50, "It remains in force for a period of two (2) years.")]),
            (70, [(50, "This Agreement is governed by the laws of the State of New York.")]),
        ]
    )
    got = {k: c.value for k, c in RulesExtractor().extract(ir, "contract").fields.items() if c.value}
    assert got == {
        "title": "MUTUAL NON-DISCLOSURE AGREEMENT",
        "parties": ["Northwind Inc.", "Contoso LLC"],
        "effective_date": "March 4, 2019",
        "term": "2 years",
        "governing_law": "New York",
    }


def test_empty_document_finds_nothing() -> None:
    for t in ("invoice", "receipt", "contract"):
        ext = RulesExtractor().extract({"blocks": [], "tables": []}, t)
        assert all(c.status == "not_found" for c in ext.fields.values()) and not ext.line_items


def test_wide_gaps_split_a_line_into_segments() -> None:
    line = build_lines(make_ir([(10, [(10, "Invoice No:"), (200, "77")])]))[0]
    assert [s.text for s in line.segments] == ["Invoice No:", "77"]


def found(ir: dict[str, Any], doc_type: str = "invoice") -> dict[str, Any]:
    return {k: c.value for k, c in RulesExtractor().extract(ir, doc_type).fields.items() if c.value}


def test_broadcast_invoice() -> None:
    """Ad invoices: split labels, spot counts next to totals, gross shown beside net."""
    got = found(
        make_ir(
            [
                (10, [(50, "KXYZ-TV")]),
                (60, [(50, "Advertiser"), (120, "Name:"), (200, "Civic Nebraska")]),
                (90, [(50, "Start Date"), (150, "Gross Amount"), (300, "Net Amount")]),
                (102, [(50, "06/01/2020"), (150, "$1,000.00"), (300, "$850.00")]),
                (140, [(50, "Totals"), (150, "33"), (200, "$4,850.00"), (300, "$4,122.50"), (400, "0.00")]),
                (170, [(50, "Total Spots"), (150, "47")]),
            ]
        )
    )
    assert got["customer_name"] == "Civic Nebraska"
    assert got["total_amount"] == "$4,850.00"


def test_bill_to_block_beside_invoice_details() -> None:
    got = found(
        make_ir(
            [
                (10, [(50, "Acme Ltd")]),
                (60, [(50, "BILL TO"), (300, "Invoice No."), (400, "#2025954664")]),
                (72, [(50, "Orchard Foods"), (300, "VAT No."), (400, "GB145520596")]),
            ]
        )
    )
    assert got["customer_name"] == "Orchard Foods"
    assert got["invoice_number"] == "2025954664"
    assert "tax_total" not in got  # a VAT number is not an amount of VAT


def test_governing_law_is_the_governing_clause() -> None:
    text = (
        "It is protected by the patent laws of the United States and the laws of Japan. Elsewhere "
        + "the parties agree on many other things at length. " * 5
        + "This Agreement shall be governed by the laws of the State of Illinois. The obligations shall "
        "terminate five (5) years from the date above."
    )
    got = found(make_ir([(10, [(50, text)])]), "contract")
    assert got["governing_law"] == "Illinois" and got["term"] == "5 years"


@pytest.mark.parametrize(
    ("cells", "want"),
    [
        (["Total -120.00"], "-120.00"),  # a credit note is not a charge
        (["Total: -$120.00"], "-$120.00"),
        (["Total - 120.00"], "120.00"),  # a dash between label and value
        (["Total-120.00"], "120.00"),
        (["Total", "-120.00"], "-120.00"),
        (["Total 500"], "500"),
        (["Total", "45 000"], "45 000"),
        (["Total", "47"], None),
        (["Total Spots", "470"], None),
        (["Totals", "230", "115"], None),
    ],
)
def test_labelled_amounts(cells: list[str], want: str | None) -> None:
    row = [(50.0 + 150 * i, t) for i, t in enumerate(cells)]
    assert found(make_ir([(10, [(50, "Acme Ltd")]), (60, row)])).get("total_amount") == want


def test_marked_money_beats_bare_digits() -> None:
    rows = [(10, [(50, "Total"), (200, "$80.00")]), (40, [(50, "Total"), (200, "500")])]
    assert found(make_ir(rows))["total_amount"] == "$80.00"


def test_receipt_headings_do_not_end_the_items() -> None:
    ir = make_ir(
        [
            (10, [(50, "TAX INVOICE")]),
            (24, [(50, "TAX INVOICE 00123")]),
            (38, [(50, "CASH SALES COUNTER")]),
            (52, [(50, "Nasi Lemak"), (300, "8.70")]),
            (66, [(50, "Service Charge 10%"), (300, "0.87")]),
            (80, [(50, "Not an item"), (300, "9.57")]),
        ]
    )
    assert [r["description"] for r in RulesExtractor().extract(ir, "receipt").line_items] == ["Nasi Lemak"]


def test_total_rows_and_services_in_tables() -> None:
    names = ("Service fee", "Tax consulting", "VAT @ 20%", "Service charge", "Total incl. VAT", "Subtotal")
    t = table(("Description", "Amount"), *((n, "10.00") for n in names))
    items = RulesExtractor().extract(make_ir([(10, [(50, "Acme Ltd")])], [t]), "invoice").line_items
    assert [r["description"] for r in items] == ["Service fee", "Tax consulting"]
