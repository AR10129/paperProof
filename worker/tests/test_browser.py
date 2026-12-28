"""The entry point of the demo page. web/live.test.mjs runs the same code in WebAssembly on real PDFs."""

import json
import subprocess
import sys

from paperproof_worker import browser

LINES = [
    (72, 60, "INVOICE"),
    (72, 90, "Pennywhistle Paper Co."),
    (72, 130, "Invoice number: PW-20931"),
    (72, 145, "Invoice date: October 6, 2026"),
    (72, 200, "Subtotal"),
    (400, 200, "$602.00"),
    (72, 215, "Sales tax"),
    (400, 215, "$49.66"),
    (72, 230, "Total due"),
    (400, 230, "$651.66"),
]


def page(lines: list[tuple[int, int, str]]) -> dict:
    words = []
    for x, y, text in lines:
        for w in text.split():
            words.append([w, x, y, x + 6 * len(w), y + 10])
            x += 6 * len(w) + 3
    return {"page_no": 1, "width": 612, "height": 792, "words": words}


def test_an_invoice_gives_the_result_of_the_api() -> None:
    (doc,) = json.loads(browser.run(json.dumps([page(LINES)])))["documents"]
    assert doc["doc_type"] == "invoice"
    total = doc["fields"]["total_amount"]
    assert total["value"] == {"amount": "651.66", "currency": None}  # "$" is more than one currency
    assert 0 < total["confidence"] <= 1
    assert total["route"] == "needs_review" and not total["settled"]
    x0, y0, x1, y1 = total["evidence"][0]["bbox"]
    assert x0 < x1 and 225 <= y0 < y1 <= 245


def test_a_page_without_text_is_a_scan() -> None:
    assert json.loads(browser.run(json.dumps([page([])]))) == {"error": "no_text"}


def test_nothing_is_imported_that_the_browser_does_not_have() -> None:
    code = (
        "import sys; before = set(sys.modules); import paperproof_worker.browser; "
        "print(*{m.split('.')[0] for m in set(sys.modules) - before} - set(sys.stdlib_module_names))"
    )
    run = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    # The compiled rapidfuzz of this machine brings Cython; the browser has the Python one.
    found = {m for m in run.stdout.split() if "cython" not in m}
    assert found == {"paperproof_worker", "rapidfuzz"}
