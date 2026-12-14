"""Ground truth for hiding personal data: what is in the made-up documents, and lines as they stand on
real forms, letters and signature pages. Every person here is invented."""

from __future__ import annotations

import json
import random
from typing import Any

from faker import Faker

from ppdata import paths
from ppdata.cases import EvalCase, read_jsonl
from ppdata.synth.generate import make_doc
from ppdata.synth.render import LAYOUTS

LOCALES = ("en_US", "en_US", "en_GB", "en_IN", "es_MX", "de_DE", "fr_FR", "it_IT", "pl_PL")

# {n} person, {N} PERSON IN CAPITALS, {e} e-mail, {p} phone, {a} account number, {i} IBAN, {s} SSN,
# {d} credit card, {c} company. The two lists share no line: `test` is read once, at the end.
LINES = {
    "dev": """Attn: {n}
Bill to: {n}
Ship to: {n}, 14 Elm Street, Dayton OH 45402
SOLD TO {N}
Contact {n} at {p} or {e}
Tel: {p}  Fax: {p}
Questions about this invoice? Call {p}
By: /s/ {n}
Name: {n}
Dear {n},
Cashier: {n}
This Agreement is made between {c} and {n}, an individual residing in Austin, Texas.
Please pay to account no. {a}, quoting the invoice number.
IBAN: {i}
Social Security No. {s}
Card number {d}
Notices to {c} shall be sent to {n}, General Counsel, with a copy to {e}.
In the event of {n}'s death or disability, the Company shall pay the accrued salary.
Mr. {n} will act as project manager.
Approved by {n} on 12 March 2025
{n}
{N}
Prepared by: {N}
{e}
Remit to {c}, routing {a}""",
    "test": """Customer: {n}
Deliver to {n}, Flat 3, 22 Park Lane, Leeds LS1 4DY
INSURED: {N}
For billing enquiries please contact {n} ({e}) or ring {p}.
Phone {p}
Mobile no. {p}
IN WITNESS WHEREOF, {n} has signed this Agreement.
Print name: {n}
Hello {n}, thank you for your order.
You were served by {n}
{c} hereby employs {n} as Vice President of Sales.
Wire to acct # {a}
Beneficiary IBAN {i}
SSN: {s}
Paid with card {d}
With a copy to: {n}, Esq., e-mail {e}
{n} may terminate this Agreement upon thirty days' notice to {c}.
Signed for and on behalf of {c} by {n}, Director
The Consultant, {n}, shall report to the Board.
TENANT: {N}
Salesperson: {n}    Order date: 04/11/2025
Emergency contact {p}
{n}, CEO
Reply to {e} within 10 days""",
}
# Nothing here is personal data.
CLEAN = {
    "dev": """Invoice No. 20418   Date 03/04/2025
Bill to   Ship to   Terms Net 30
Subtotal 1,240.00  Tax 99.20  Total $1,339.20
This Agreement shall be governed by the laws of the State of Delaware.
Qty Description Unit price Amount
PO Number 4500012345
Acme Plumbing Supplies Inc.
EXHIBIT A   Schedule of Services
Thank you for your business!
The initial term is three (3) years from the Effective Date.
Order ref 8841-2207-19  Batch 00482
Black Toner Cartridge HP 26A  2  89.99  179.98""",
    "test": """Receipt #004417   Table 12   Guests 2
VAT Reg No GB 428 7196 33
Amount Due: 5,310.75 EUR by 30 June 2025
Neither party shall be liable for indirect or consequential damages.
Delivery note 77120-03, 4 pallets
Wilson Brothers Ltd.
Section 8.2 Confidentiality
Payment is due within 45 days after receipt of the invoice.
Grilled Salmon 1 18.50
Item 4410 92 331 in stock
Amendment No. 2 to Distribution Agreement
Net weight 12.400 kg""",
}


def lines(split: str, per_line: int, seed: int = 20261214) -> list[dict[str, Any]]:
    rng = random.Random(f"{seed}:{split}")
    fakers = [Faker(x) for x in LOCALES]
    for i, f in enumerate(fakers):
        f.seed_instance(rng.randrange(2**31) + i)
    us = fakers[0]
    out: list[dict[str, Any]] = []
    for template in LINES[split].splitlines():
        for _ in range(per_line):
            local = rng.choice(fakers)
            name = f"{local.first_name()} {local.last_name()}"
            card = us.credit_card_number("visa")
            made = {
                "n": ("PERSON", name),
                "N": ("PERSON", name.upper()),
                "e": ("EMAIL", us.email()),
                "p": ("PHONE", rng.choice((fakers[0], fakers[2], fakers[3])).phone_number()),
                "a": ("ACCOUNT", str(rng.randrange(10**8, 10**11))),
                "i": ("IBAN", rng.choice((fakers[2], fakers[5])).iban()),
                "s": ("SSN", us.ssn()),
                "d": ("CARD", " ".join(card[i : i + 4] for i in range(0, 16, 4))),
                "c": ("", us.company()),
            }
            used = {k: v for k, v in made.items() if "{" + k + "}" in template}
            text = template.format(**{k: v[1] for k, v in made.items()})
            values = [{"kind": kind, "text": v} for kind, v in used.values() if kind]
            out.append({"text": text, "values": values})
    return out + [{"text": t, "values": []} for t in CLEAN[split].splitlines()]


def in_document(case: EvalCase) -> list[dict[str, str]]:
    """The personal data that was printed on a made-up document, from its seed."""
    layout = LAYOUTS[case.meta["layout_id"]]
    doc = make_doc(layout, random.Random(case.meta["seed"]))
    out = []
    for p in (doc.vendor, doc.customer, doc.ship_to):
        if p is None:
            continue
        # A company has a tax number or none; `_party` gives people none at all.
        out += [{"kind": k, "text": v} for k, v in (("EMAIL", p.email), ("PHONE", p.phone)) if v]
    if doc.ship_to:
        out.append({"kind": "PERSON", "text": doc.ship_to.name})
    if doc.bank:
        for part in doc.bank.split(" · "):
            label, number = part.split(" ", 1)
            out.append({"kind": "IBAN" if label == "IBAN" else "ACCOUNT", "text": number})
    return out


def build(cases: list[EvalCase], per_line: int = 8) -> dict[str, Any]:
    docs = {
        s: {c.doc_id: v for c in cases if c.source == "synthetic" and c.split == s and (v := in_document(c))}
        for s in ("dev", "test")
    }
    return {"version": 1, "lines": {s: lines(s, per_line) for s in LINES}, "documents": docs}


def main() -> None:
    root = paths.repo_root() / "evals"
    subsets = json.loads((root / "subsets" / "subsets.v1.json").read_text(encoding="utf-8"))["subsets"]
    wanted = {i for name, ids in subsets.items() if name.startswith(("dev/", "test/")) for i in ids}
    cases = [c for c in read_jsonl(paths.cases_dir() / "synthetic.jsonl") if c.doc_id in wanted]
    out = root / "privacy" / "personal_data.v1.json"
    body = json.dumps(build(cases), ensure_ascii=False, indent=1) + "\n"
    out.write_text(body, encoding="utf-8", newline="\n")
    print(out)


if __name__ == "__main__":
    main()
