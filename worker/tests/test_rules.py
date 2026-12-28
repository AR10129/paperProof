from __future__ import annotations

from typing import Any

import pytest

from paperproof_worker.extract.layout import build_lines
from paperproof_worker.extract.rules import RulesExtractor
from paperproof_worker.extract.types import Extraction
from paperproof_worker.validate import validate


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
                    "section_path": [],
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


def station_invoice(*changes: tuple[int, list[tuple[float, str]]]) -> dict[str, Any]:
    """The usual invoice of a TV station: who is paid, the campaign and the billed agency side by side."""
    rows: dict[int, list[tuple[float, str]]] = {
        10: [(300, "INVOICE")],
        30: [(100, "Remit Address:")],
        42: [(100, "KXYZ"), (250, "DUPLICATE"), (550, "Invoice #"), (650, "2390072-1")],
        54: [(100, "PO Box 41977"), (330, "Advertiser"), (430, "Pat Doe for Senate"), (550, "Invoice Date")],
        66: [(100, "Boston, MA 02241"), (330, "Product"), (430, "Candidate 52"), (650, "02/23/20")],
        78: [(100, "Main: (540) 555-0127"), (330, "Estimate Number"), (430, "1877")],
        90: [(100, "Billing: (214) 555-0103"), (550, "Order #"), (650, "2390072")],
        114: [(50, "Billing Address:")],
        138: [(80, "Bluebird Media"), (330, "Sales Region"), (430, "National")],
        150: [(80, "Attention: Accounts Payable")],
        162: [(80, "100 Grand Avenue")],
        174: [(80, "Denver, CO 80220")],
        300: [(330, "Gross Total"), (550, "$730.00")],
        312: [(330, "Agency Commission"), (550, "$109.50")],
        324: [(330, "Net Amount Due"), (550, "$620.50")],
        336: [(330, "Invoice Balance as of 03/01/20"), (550, "$0.00")],
    }
    return make_ir([(y, cells) for y, cells in sorted({**rows, **dict(changes)}.items())])


def test_station_invoice() -> None:
    got = found(station_invoice())
    assert got["invoice_number"] == "2390072-1"
    assert (got["vendor_name"], got["vendor_address"]) == ("KXYZ", "PO Box 41977, Boston, MA 02241")
    assert (got["customer_name"], got["customer_address"]) == (
        "Bluebird Media",
        "100 Grand Avenue, Denver, CO 80220",
    )
    assert got["advertiser_name"] == "Pat Doe for Senate"
    assert (got["total_amount"], got["amount_due"]) == ("$730.00", "$620.50")
    assert "subtotal" not in got


def test_net_total_after_a_commission_is_what_is_due() -> None:
    net: tuple[int, list[tuple[float, str]]] = (324, [(330, "Net Total"), (550, "$620.50")])
    got = found(station_invoice(net))
    assert (got["amount_due"], "subtotal" in got) == ("$620.50", False)
    # Without a commission it is the sum before tax.
    got = found(station_invoice(net, (312, [(330, "VAT"), (550, "$109.50")])))
    assert (got["subtotal"], "amount_due" in got) == ("$620.50", False)


def test_tax_after_a_commission() -> None:
    """The net is then the sum before tax, and the amount under the tax is the one to pay."""
    tax: tuple[int, list[tuple[float, str]]] = (336, [(330, "State Tax"), (450, "4.000%"), (550, "$24.82")])
    got = found(station_invoice(tax, (348, [(330, "Amount Due"), (550, "$645.32")])))
    assert (got["total_amount"], got["subtotal"]) == ("$730.00", "$620.50")
    assert (got["tax_total"], got["amount_due"]) == ("$24.82", "$645.32")


def test_tax_after_a_commission_must_add_up() -> None:
    tax: tuple[int, list[tuple[float, str]]] = (336, [(330, "State Tax"), (550, "$24.82")])
    got = found(station_invoice(tax, (348, [(330, "Amount Due"), (550, "$700.00")])))
    assert got["amount_due"] == "$620.50" and "subtotal" not in got


def test_two_taxes_after_a_commission() -> None:
    state: tuple[int, list[tuple[float, str]]] = (336, [(330, "State Tax"), (550, "$24.82")])
    city: tuple[int, list[tuple[float, str]]] = (348, [(330, "City Tax"), (550, "$3.10")])
    got = found(station_invoice(state, city, (360, [(330, "Total Amount Due"), (550, "$648.42")])))
    assert (got["subtotal"], got["tax_total"], got["amount_due"]) == ("$620.50", "27.92", "$648.42")


def test_invoice_number_when_the_order_has_one_too() -> None:
    order_first = station_invoice(
        (42, [(100, "KXYZ"), (550, "Order #"), (650, "2390072")]),
        (90, [(550, "Invoice #"), (650, "2390072-1")]),
    )
    assert found(order_first)["invoice_number"] == "2390072-1"
    bare = station_invoice((42, [(100, "KXYZ"), (550, "Invoice"), (650, "2390072-1")]))
    assert found(bare)["invoice_number"] == "2390072-1"
    title = make_ir(
        [(10, [(50, "INVOICE"), (300, "28814 Leeds")]), (30, [(50, "Order #"), (120, "2390072")])]
    )
    assert found(title)["invoice_number"] == "2390072"


def test_labels_beside_each_other_are_not_names() -> None:
    got = found(
        make_ir(
            [
                (10, [(50, "INVOICE")]),
                (22, [(300, "Property"), (430, "KXYZ")]),
                (34, [(50, "Terms: www.example.com/advertising")]),
                (46, [(50, "KXYZ Television")]),
                (90, [(100, "Advertiser"), (250, "Product"), (400, "Estimate Number")]),
                (102, [(100, "Pat Doe for Senate"), (250, "CANDIDATE"), (400, "1196")]),
            ]
        )
    )
    assert (got["vendor_name"], got["advertiser_name"]) == ("KXYZ Television", "Pat Doe for Senate")


def test_the_advertiser_is_the_customer_if_no_agency_is_billed() -> None:
    got = found(station_invoice((114, []), (138, []), (150, []), (162, []), (174, [])))
    assert (got["customer_name"], got["advertiser_name"]) == ("Pat Doe for Senate", "Pat Doe for Senate")
    assert "customer_address" not in got  # the next rows of the form are not an address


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


def _page(*rows: str) -> dict[str, Any]:
    """Rows of "x:text | x:text", 20 points apart."""
    cells = [[c.split(":", 1) for c in row.split(" | ")] for row in rows]
    return make_ir([(40 + 20 * i, [(float(x), t) for x, t in row]) for i, row in enumerate(cells)])


def _values(*rows: str) -> dict[str, Any]:
    return {k: c.value for k, c in RulesExtractor().extract(_page(*rows), "invoice").fields.items()}


def test_vendor_without_a_company_suffix_is_not_replaced_by_the_customer() -> None:
    v = _values(
        "50:Green and Clarke",
        "50:1 High Street",
        "50:Leeds LS1 4AP",
        "50:VAT No. GB925929739",
        "50:INVOICE",
        "50:BILL TO",
        "50:Collinder Ltd",
        "50:55 Black Street",
        "50:York YO1 2AB",
        "50:VAT No. GB111111111",
    )
    assert (v["vendor_name"], v["customer_name"]) == ("Green and Clarke", "Collinder Ltd")
    assert v["vendor_address"] == "1 High Street, Leeds LS1 4AP"
    assert v["customer_address"] == "55 Black Street, York YO1 2AB"
    assert v["vendor_tax_id"] == "GB925929739"


def test_a_stamp_is_not_the_vendor() -> None:
    def vendor(name: str) -> str | None:
        rows = [(20, [(50, name), (400, "INVOICE")]), (60, [(50, "Invoice No: INV-1")])]
        return RulesExtractor().extract(make_ir(rows), "invoice").fields["vendor_name"].value

    assert vendor("RECEIVED") is None
    assert vendor("Paid Media Ltd") == "Paid Media Ltd"


def test_the_issuer_of_a_purchase_order_is_the_buyer() -> None:
    v = _values(
        "50:Purchase Order: 7460198",
        "50:BUYER | 300:SUPPLIER",
        "50:Vega Sherman | 300:Glover Sims",
        "50:9539 Jason Road | 300:45848 Jamie Road",
        "50:Tax ID 94-2949957 | 300:Tax ID 47-1134825",
    )
    assert (v["vendor_name"], v["customer_name"]) == ("Glover Sims", "Vega Sherman")
    assert (v["vendor_address"], v["vendor_tax_id"]) == ("45848 Jamie Road", "47-1134825")
    assert v["po_number"] == "7460198"


def test_a_window_envelope_names_sender_and_recipient() -> None:
    v = _values(
        "400:Le Goff",
        "50:Le Goff · 709, boulevard de Thierry, 18613 Meunier",
        "50:Pauline Besson",
        "50:13, avenue Ramos",
        "50:65728 Hebert",
    )
    assert v["vendor_address"] == "709, boulevard de Thierry, 18613 Meunier"
    assert (v["customer_name"], v["customer_address"]) == ("Pauline Besson", "13, avenue Ramos, 65728 Hebert")


def test_tax_at_two_rates_is_added_up_and_grounded() -> None:
    page = _page(
        "50:ACME GmbH",
        "50:MwSt. 7% | 300:2.967,49 €",
        "50:MwSt. 19% | 300:1.065,69 €",
        "50:Gesamtbetrag | 300:52.034,84 €",
    )
    ext = RulesExtractor().extract(page, "invoice")
    tax = ext.fields["tax_total"]
    assert tax.value == "4033.18" and len(tax.evidence) == 2
    f = validate(ext, page).fields["tax_total"]
    assert (f.value, f.status) == ({"amount": "4033.18", "currency": "EUR"}, "found")


def test_label_and_value_run_together() -> None:
    assert _values("50:ACME Ltd", "50:Payment TermsNet 14")["payment_terms"] == "Net 14"


def test_evidence_names_every_block_it_came_from() -> None:
    page = _page("50:ACME Ltd", "50:Invoice No.: | 112:RE131097")
    c = RulesExtractor().extract(page, "invoice").fields["invoice_number"]
    assert [(e.block_id, e.quote) for e in c.evidence] == [
        ("p1_b0001", "Invoice No.:"),
        ("p1_b0002", "RE131097"),
    ]
    assert (
        validate(Extraction("invoice", {"invoice_number": c}), page).fields["invoice_number"].status
        == "found"
    )


def _receipt(*rows: str) -> Extraction:
    return RulesExtractor().extract(_page(*rows), "receipt")


def test_receipt_items_with_unit_price_and_names_on_their_own_line() -> None:
    items = _receipt(
        "20:2X Matcha Latte @25,000 | 250:50,000",
        "20:Less ice",
        "20:green tea",
        "20:1 8,500 | 250:8,500",
        "20:SUBTTL | 250:58,500",
        "20:SVC CHG 6% | 250:3,510",
    ).line_items
    assert items == [
        {"description": "Matcha Latte", "quantity": "2", "unit_price": "25,000", "amount": "50,000"},
        {"description": "green tea", "quantity": "1", "unit_price": "8,500", "amount": "8,500"},
    ]


def test_total_printed_half_a_line_above_its_label() -> None:
    ir = make_ir(
        [(40, [(20, "CHEESE JOHN"), (250, "9.500,00")]), (93, [(250, "9.500,00")]), (100, [(20, "Total")])]
    )
    assert RulesExtractor().extract(ir, "receipt").fields["total_amount"].value == "9.500,00"


def test_an_empty_buyer_row_does_not_hide_the_advertiser() -> None:
    rows = (
        ("Advertiser", "Agency", "Buyer", "Salesperson"),
        ("Bloomberg 2020 (2961)", "Assembly", "", "Phila"),
    )
    page = _page(*(f"50:{a} | 200:{b}" if b else f"50:{a}" for a, b in zip(*rows, strict=True)))
    got = found(page)
    assert (got["advertiser_name"], got["customer_name"]) == ("Bloomberg 2020 (2961)", "Assembly")


def test_spanish_and_french_labels_as_ocr_reads_them() -> None:
    v = _values(
        "50:Acero S.L. | 300:N.°de factura INV-2026",
        "50:NIF ES642956704 | 300:Fecha: 14/10/2026",
        "50:FACTURAR A | 300:N.º de pedido: PO-710894",
        "50:Hermanos Pazos S.L. | 300:Forma de pago: Net 60",
        "50:Calle Simó 59",
        "50:NIFES488145334",
        "50:Base imponible | 300:9.217,41 €",
    )
    assert (v["invoice_number"], v["po_number"], v["payment_terms"]) == ("INV-2026", "PO-710894", "Net 60")
    assert (v["customer_name"], v["customer_address"]) == ("Hermanos Pazos S.L.", "Calle Simó 59")
    assert (v["vendor_tax_id"], v["subtotal"]) == ("ES642956704", "9.217,41 €")
    v = _values(
        "50:Lebon S.A.R.L. | 300:N° defacture: IN636033", "50:FACTURER À", "50:Launay", "50:rue de Lebon 4"
    )
    assert (v["invoice_number"], v["customer_name"]) == ("IN636033", "Launay")


def test_a_word_claimed_by_two_blocks_is_read_once() -> None:
    ir = make_ir([(40.4, [(50.4, "Acme")]), (41.6, [(51.6, "Acme")]), (80, [(50, "Acme")])])
    assert [ln.text for ln in build_lines(ir)] == ["Acme", "Acme"]


def test_a_tax_number_is_not_a_tax_amount() -> None:
    v = _values("50:Morales Ltd", "50:Tax ID19-2724708", "50:Total | 300:$2,158.42")
    assert (v["tax_total"], v["vendor_tax_id"]) == (None, "19-2724708")


@pytest.mark.parametrize(
    ("top", "name"),
    [
        (("MYDIN", "TRI SHAAS SDN BHD (728515-M)", "LOT 5 JALAN UTAMA"), "TRI SHAAS SDN BHD"),
        (("POPULAR BOOK", "CO. (M) SDN BHD", "(CO. NO. 113825-W)", "LOT 5 JALAN UTAMA"),
         "POPULAR BOOK CO. (M) SDN BHD"),
        (("AIK HUAT HARDWARE", "ENTERPRISE (SETIA", "ALAM) SDN BHD", "822737-X", "LOT 5 JALAN UTAMA"),
         "AIK HUAT HARDWARE ENTERPRISE (SETIA ALAM) SDN BHD"),
        (("OLD ASIA", "OWN BY: CHEF LEE SDN BHD", "LOT 5 JALAN UTAMA"), "CHEF LEE SDN BHD"),
        (("RESTORAN WAN SHENG", "002043319-W", "LOT 5 JALAN UTAMA"), "RESTORAN WAN SHENG"),
    ],
)  # fmt: skip
def test_shop_name_at_the_top_of_a_receipt(top: tuple[str, ...], name: str) -> None:
    rows = [f"50:{t}" for t in (*top, "40000 SHAH ALAM", "TEL: 03-5519 0823", "BILL TO:", "ABC SDN BHD")]
    f = _receipt(*rows).fields
    assert f["merchant_name"].value == name
    assert f["merchant_address"].value == "LOT 5 JALAN UTAMA, 40000 SHAH ALAM"


def test_the_total_to_pay_is_the_one_after_rounding_and_not_of_the_tax_table() -> None:
    rows = [
        "20:TOTAL SALES (INCL GST 6%) | 250:64.13",
        "20:ROUNDING ADJUSTMENT | 250:0.02",
        "20:TOTAL | 250:64.15",
    ]
    table = ["20:GST SUMMARY | 150:AMOUNT | 250:TAX", "20:TOTAL | 150:60.50 | 250:3.63"]
    assert _receipt(*rows, *table).fields["total_amount"].value == "64.15"
    assert _receipt(rows[0], *table).fields["total_amount"].value == "64.13"


@pytest.mark.parametrize("label", ["TL", "DUE", "Netto", "3 Total", "TAKEOUT TOTAL (INCL GST)"])
def test_short_total_labels(label: str) -> None:
    f = _receipt(
        "20:Kopi | 250:14,000", f"20:{label} | 250:14,000", "20:TOTAL INCLUDES 6% GST | 250:1,000"
    ).fields
    assert f["total_amount"].value == "14,000"


@pytest.mark.parametrize(
    ("row", "want"),
    [
        ("Silky Green Tea 1x 12,500 | 250:12,500", ("Silky Green Tea", "1", "12,500", "12,500")),
        ("KOREAN COLD TEA 1 9,000 | 250:9,000", ("KOREAN COLD TEA", "1", "9,000", "9,000")),
        ("RTD Madu Aloevera 1 | 250:15000", ("RTD Madu Aloevera", "1", None, "15000")),
        ("2 PAKET CHICKEN 4 | 250:58,000", ("PAKET CHICKEN 4", "2", None, "58,000")),
        ("MEGA Rp | 250:30,000", ("MEGA", None, None, "30,000")),
    ],
)
def test_receipt_row(row: str, want: tuple[str | None, ...]) -> None:
    items = _receipt(
        f"20:{row}", "20:ITEMS: 1 | 250:99,000", "20:TL | 250:99,000", "20:Tunai | 250:99,000"
    ).line_items
    assert [tuple(i[k] for k in ("description", "quantity", "unit_price", "amount")) for i in items] == [want]


def test_an_amount_alone_is_not_a_quantity_and_a_price() -> None:
    assert _receipt("20:TRIPPLE CHEESE", "20:17,000 | 250:17,000").line_items == []


def test_the_items_are_not_the_address_of_a_customer_without_one() -> None:
    def customer(*address: tuple[int, list[tuple[int, str]]]) -> object:
        ir = make_ir(
            [
                (10, [(60, "INVOICE")]),
                (40, [(60, "Acme Widgets Ltd")]),
                (52, [(60, "12 High Street, Leeds LS1 4AP")]),
                (80, [(60, "Bill to:")]),
                (92, [(60, "Orchard Foods")]),
                *address,
                (116, [(60, "Description"), (300, "Qty"), (400, "Unit price"), (500, "Amount")]),
                (128, [(60, "Copy paper A4, box of 5 reams"), (300, "12"), (400, "31.50"), (500, "378.00")]),
                (140, [(60, "Archive boxes, pack of 10"), (300, "5"), (400, "22.00"), (500, "110.00")]),
            ]
        )
        fields = RulesExtractor().extract(ir, "invoice").fields
        assert fields["customer_name"].value == "Orchard Foods"
        return fields["customer_address"].value

    assert customer() is None
    assert customer((104, [(60, "4 Mill Lane, York")])) == "4 Mill Lane, York"
