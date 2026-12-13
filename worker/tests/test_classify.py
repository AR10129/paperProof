from __future__ import annotations

from typing import Any

from paperproof_worker.classify import classify_document, classify_text

INVOICE = """Acme Widgets Ltd
INVOICE
Invoice No: {no}
Invoice date: 12 May 2024
Due date: 11 June 2024
Bill to: Globex Corporation
Description Qty Unit price Amount
Blue widget 2 30.00 60.00
Subtotal 60.00
VAT 12.00
Total due 72.00
IBAN GB00 0000 0000"""
CONTRACT = """MASTER SERVICES AGREEMENT
This Agreement is entered into by and between the parties hereto. WHEREAS the parties wish to agree,
each party shall keep confidential information confidential. This Agreement shall be governed by the
laws of the State of Delaware. Either party may terminate this Agreement. Neither party shall have any
liability hereunder. In witness whereof the parties have executed this Agreement."""
RECEIPT = """KEDAI MAKAN SDN BHD
RECEIPT
Cashier: 01 Table 4
Nasi lemak 8.50
Teh tarik 2.00
Total 10.50
Cash 20.00
Change 9.50
Thank you, please come again"""


def ir(*pages: str) -> dict[str, Any]:
    blocks = []
    for n, text in enumerate(pages, 1):
        for i, line in enumerate(text.splitlines()):
            blocks.append(
                {
                    "block_id": f"p{n}_b{i}",
                    "page_no": n,
                    "type": "paragraph",
                    "text": line,
                    "bbox": [50, 50 + 20 * i, 400, 62 + 20 * i],
                    "reading_order": len(blocks),
                    "boilerplate": False,
                    "section_path": [],
                    "spans": [],
                }
            )
    page = {"width": 595, "height": 842, "page_kind": "native_text"}
    meta = [{"page_no": n, **page} for n in range(1, len(pages) + 1)]
    return {"pages": meta, "blocks": blocks, "tables": []}


def parts(*pages: str) -> list[tuple[int, int, str]]:
    return [(s.page_start, s.page_end, s.doc_type) for s in classify_document(ir(*pages))[1]]


def test_labels() -> None:
    assert classify_text(INVOICE.format(no="INV-1")).label == "invoice"
    assert classify_text(CONTRACT).label == "contract"
    assert classify_text(RECEIPT).label == "receipt"
    p = classify_text(CONTRACT)
    assert abs(sum(p.probs.values()) - 1) < 1e-9 and p.confidence == max(p.probs.values())


def test_three_invoices_scanned_together() -> None:
    pages = [INVOICE.format(no=f"INV-{i}") for i in (1, 2, 3)]
    assert parts(*pages) == [(1, 1, "invoice"), (2, 2, "invoice"), (3, 3, "invoice")]


def test_invoice_then_contract() -> None:
    assert parts(INVOICE.format(no="INV-1"), CONTRACT, CONTRACT) == [(1, 1, "invoice"), (2, 3, "contract")]


def test_the_pages_of_one_invoice_stay_together() -> None:
    same = INVOICE.format(no="INV-1")
    assert parts(same, same) == [(1, 2, "invoice")]
    # A page counter outranks both the number and the look of the page.
    assert parts(same + "\nPage 1 of 2", CONTRACT + "\nPage 2 of 2") == [(1, 2, "invoice")]


def test_page_one_of_n_starts_a_new_invoice() -> None:
    same = INVOICE.format(no="INV-1")
    pages = [f"{same}\nPage {n} of 2" for n in (1, 2, 1, 2)]
    assert parts(*pages) == [(1, 2, "invoice"), (3, 4, "invoice")]


def test_two_receipts() -> None:
    assert parts(RECEIPT, RECEIPT) == [(1, 1, "receipt"), (2, 2, "receipt")]


def test_exhibits_stay_with_their_contract() -> None:
    assert parts(CONTRACT + "\nPage 1 of 1", CONTRACT + "\nPage 1 of 1") == [(1, 2, "contract")]


def test_a_contract_is_not_cut_at_a_page_that_looks_different() -> None:
    signatures = "By:\nName:\nTitle:\nPrint name of Agent Member\nBy:\nName:\nTitle:\nDate:"
    assert parts(CONTRACT, signatures, CONTRACT) == [(1, 3, "contract")]
    invoice = INVOICE.format(no="INV-1")
    assert parts(CONTRACT, "Exhibit B - Form of Invoice\n" + invoice, CONTRACT) == [(1, 3, "contract")]
    assert parts(CONTRACT, invoice) == [(1, 1, "contract"), (2, 2, "invoice")]


def test_blank_pages() -> None:
    assert parts(INVOICE.format(no="INV-1"), "", INVOICE.format(no="INV-1")) == [(1, 3, "invoice")]
    labels, segs = classify_document(ir("", ""))
    assert labels == {} and [(s.page_end, s.doc_type, s.confidence) for s in segs] == [(2, "other", 0.0)]
