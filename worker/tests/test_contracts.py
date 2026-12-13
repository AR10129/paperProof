"""Contracts made of several texts (EDGE_CASES #17-19): precedence, section map and risk flags."""

from __future__ import annotations

from typing import Any

import pytest

from paperproof_worker.extract.clauses import find_clauses, sentences
from paperproof_worker.extract.contracts import changed_sections, extract_contract
from paperproof_worker.extract.llm_sections import CHUNK_CHARS, LLMSections, chunks
from paperproof_worker.extract.structure import Part, split_parts
from paperproof_worker.extract.types import Extraction
from paperproof_worker.llm import LLMRequest
from paperproof_worker.llm.fake import FakeClient, empty_answer
from paperproof_worker.normalize import parse_duration
from paperproof_worker.validate import Validated, validate

FILLER = (
    "The parties shall meet from time to time to discuss the progress of the work, and each of them "
    "shall appoint a person who answers questions about it within a reasonable time. "
)

BASE = [
    ("", "MASTER SERVICES AGREEMENT"),
    (
        "",
        'This Master Services Agreement is entered into as of March 4, 2019 (the "Effective Date") between '
        'Northwind Inc., a Delaware corporation ("Northwind"), and Contoso LLC, a Texas limited liability '
        'company ("Contoso").',
    ),
    ("1", "1. Services. " + FILLER),
    ("2", "2. Term"),
    (
        "2.1",
        "2.1 This Agreement shall commence on the Effective Date and continue in effect for an initial term "
        "of three (3) years.",
    ),
    (
        "2.2",
        "2.2 Thereafter this Agreement shall automatically renew for successive one (1) year terms unless "
        "either party gives the other written notice of non-renewal at least ninety (90) days prior to the "
        "end of the then-current term.",
    ),
    ("3", "3. Limitation of Liability"),
    (
        "3.1",
        "3.1 In no event shall either party's aggregate liability arising out of this Agreement exceed the "
        "total amount of fees paid by Contoso in the twelve (12) months before the claim.",
    ),
    ("4", "4. Governing Law. This Agreement shall be governed by the laws of the State of New York."),
]

AMENDMENT_1 = [
    ("", "AMENDMENT NO. 1 TO MASTER SERVICES AGREEMENT"),
    (
        "",
        "This Amendment No. 1 is made effective as of June 1, 2020 and amends the Master Services Agreement "
        "between Northwind Inc. and Contoso LLC. " + FILLER,
    ),
    (
        "1",
        "1. Section 2.2 of the Agreement is amended and restated as follows: This Agreement shall "
        "automatically renew for successive one (1) year terms unless either party gives the other written "
        "notice of non-renewal at least thirty (30) days prior to the end of the then-current term.",
    ),
    ("2", "2. All other terms of the Agreement remain unchanged."),
]

EXHIBIT_A = [
    ("", "EXHIBIT A"),
    ("", "Insurance and records. " + FILLER),
    (
        "1",
        "1. Contoso shall maintain commercial general liability insurance with limits of not less than "
        "$1,000,000 per occurrence during the term of this Agreement.",
    ),
    ("2", "2. This Exhibit shall be governed by the laws of the State of Texas."),
]


def ir(*parts: list[tuple[str, str]]) -> dict[str, Any]:
    """(section number, text) per block; one page per part."""
    blocks = []
    for page, part in enumerate(parts, 1):
        for number, text in part:
            path = [".".join(number.split(".")[: i + 1]) for i in range(number.count(".") + 1)]
            blocks.append(
                {
                    "block_id": f"p{page}_b{len(blocks):04d}",
                    "page_no": page,
                    "type": "paragraph",
                    "text": text,
                    "bbox": [50, 10, 500, 20],
                    "reading_order": len(blocks),
                    "boilerplate": False,
                    "section_path": path if number else [],
                    "spans": [],
                    "table_id": None,
                }
            )
    return {"blocks": blocks, "tables": []}


def read(*parts: list[tuple[str, str]]) -> tuple[Extraction, Validated]:
    doc = ir(*parts)
    ext = extract_contract(doc)
    return ext, validate(ext, doc)


def codes(v: Validated) -> dict[str, Any]:
    return {f.code: f for f in v.flags}


def test_one_agreement() -> None:
    ext, v = read(BASE)
    got = {k: f.value for k, f in v.fields.items() if f.value}
    assert got["title"] == "MASTER SERVICES AGREEMENT"
    assert got["parties"] == ["Northwind Inc.", "Contoso LLC"]
    assert (got["governing_law"], got["effective_date"], got["term"]) == ("New York", "2019-03-04", "3 years")
    assert got["renewal_notice_days"] == 90
    assert got["auto_renewal"] == got["renewal_term"] and got["auto_renewal"].startswith("2.2 Thereafter")
    assert "aggregate liability" in got["liability_cap"]
    origin = ext.fields["liability_cap"].origin
    assert origin == {"kind": "agreement", "section": "3.1", "page": 1}
    # Nothing is made up: these clauses are not in the agreement, and say so.
    for name in ("insurance", "non_compete", "revenue_share", "uncapped_liability", "expiration_date"):
        assert ext.fields[name].status == "not_found" and ext.fields[name].value is None
    assert [s["number"] for s in ext.structure[0]["sections"]] == ["1", "2", "3", "4"]
    assert set(codes(v)) == {"AUTO_RENEWAL"}


def test_an_amendment_overrides_the_agreement() -> None:
    """EDGE_CASES #18."""
    ext, v = read(BASE, AMENDMENT_1)
    notice = v.fields["renewal_notice_days"]
    assert notice.value == 30 and notice.evidence[0]["page"] == 2
    assert notice.origin is not None and notice.origin["kind"] == "amendment"
    assert notice.origin["replaces"]["section"] == "2.2" and "ninety" in notice.origin["replaces"]["value"]
    # What the amendment does not touch stays; its own title, date and party list replace nothing.
    assert v.fields["title"].value == "MASTER SERVICES AGREEMENT"
    assert v.fields["effective_date"].value == "2019-03-04"
    assert v.fields["governing_law"].value == "New York" and v.fields["term"].value == "3 years"
    assert [(p["kind"], p["precedence"]) for p in ext.structure] == [("agreement", 2), ("amendment", 1)]
    assert ext.structure[1]["changes"] == ["2.2"]
    flags = codes(v)
    assert flags["AMENDED_TERM"].evidence
    assert "30 days" in flags["AUTO_RENEWAL_SHORT_NOTICE"].message


def test_an_amendment_does_not_lend_its_title_or_date() -> None:
    ext, _ = read(BASE[2:], AMENDMENT_1)  # the first page is missing
    assert ext.fields["title"].status == ext.fields["effective_date"].status == "not_found"
    assert ext.fields["parties"].value == ["Northwind Inc.", "Contoso LLC"]


def test_the_later_amendment_wins_whatever_the_order_in_the_file() -> None:
    second = [
        (n, t.replace("NO. 1", "NO. 2").replace("2020", "2022").replace("thirty (30)", "sixty (60)"))
        for n, t in AMENDMENT_1
    ]
    for order in ((AMENDMENT_1, second), (second, AMENDMENT_1)):
        _, v = read(BASE, *order)
        assert v.fields["renewal_notice_days"].value == 60


def test_a_changed_section_without_a_readable_value_is_flagged() -> None:
    vague = [
        *AMENDMENT_1[:2],
        ("1", "1. Section 4 of the Agreement is deleted in its entirety and replaced by Schedule 9."),
    ]
    _, v = read(BASE, vague)
    assert v.fields["governing_law"].value == "New York"
    f = next(f for f in v.flags if f.code == "AMENDED_SECTION" and f.fields == ("governing_law",))
    assert f.severity == "high" and "AMENDMENT NO. 1" in f.message


def test_an_amendment_alone() -> None:
    ext, v = read(AMENDMENT_1)
    assert [p["kind"] for p in ext.structure] == ["amendment"]
    assert v.fields["renewal_notice_days"].value == 30 and "BASE_AGREEMENT_MISSING" in codes(v)


def test_exhibits_fill_gaps_and_do_not_override() -> None:
    """EDGE_CASES #19."""
    ext, v = read(BASE, EXHIBIT_A)
    insurance = ext.fields["insurance"]
    assert "general liability insurance" in insurance.value and insurance.origin is not None
    assert insurance.origin["kind"] == "exhibit" and insurance.origin["part"] == "EXHIBIT A"
    assert v.fields["governing_law"].value == "New York"
    assert codes(v)["EXHIBIT_DIFFERS"].fields == ("governing_law",)


def test_a_table_of_contents_is_not_a_list_of_exhibits() -> None:
    toc = [("", "EXHIBIT A"), ("", "EXHIBIT B"), ("", "Schedule 1 - Prices")]
    assert len(split_parts(ir([BASE[0], *toc, *BASE[1:]]))) == 1
    # A clause about amendments is not one, nor is the label the file was sent in under.
    clause = [("", "EXHIBIT 10.2"), *BASE, ("5", "5. Amendment. Only in writing. " + FILLER)]
    assert [p.kind for p in split_parts(ir(clause))] == ["agreement"]


def test_a_state_addendum_is_not_an_amendment_for_everyone() -> None:
    state = [("", "AMENDMENT TO MASTER SERVICES AGREEMENT FOR THE STATE OF ILLINOIS"), *AMENDMENT_1[1:]]
    ext, v = read(BASE, state)
    assert [p["kind"] for p in ext.structure] == ["agreement", "exhibit"]
    assert v.fields["renewal_notice_days"].value == 90


def test_a_long_contract_is_read_to_the_end() -> None:
    """EDGE_CASES #17: the clause is on page 120 and nothing is cut off."""
    pages = [[(str(i), f"{i}. Cooperation. " + FILLER)] for i in range(10, 128)]
    ext, _ = read(BASE[:3], *pages, BASE[3:])
    cap = ext.fields["liability_cap"]
    assert cap.origin is not None and cap.origin["page"] == 120


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("Sections 2.2, 3 and 4.1 of the Agreement are hereby deleted.", ["2.2", "3", "4.1"]),
        ("Section 7 of the Agreement describes the services.", []),
    ],
)
def test_changed_sections(text: str, want: list[str]) -> None:
    assert changed_sections(Part("amendment", "", ir([("", text)])["blocks"])) == want


def test_flags_about_dates_and_liability() -> None:
    ended = [
        (n, t.replace("for an initial term of three (3) years", "until January 1, 2018")) for n, t in BASE
    ]
    uncapped = (
        "3.2",
        "3.2 The limitations of liability in this Section shall not apply to a party's indemnification "
        "obligations, breach of confidentiality, gross negligence or willful misconduct.",
    )
    _, v = read([*ended, uncapped])
    assert v.fields["expiration_date"].value == "2018-01-01"
    assert codes(v)["ENDS_BEFORE_START"].severity == "high" and codes(v)["UNCAPPED_LIABILITY"].evidence
    _, v = read(BASE[:2])
    assert {"NO_LIABILITY_CAP", "MISSING_FIELD"} <= set(codes(v))


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("ninety (90) days", (90, "day")),
        ("2 years", (2, "year")),
        ("twenty-four months", (24, "month")),
        ("thirty", None),
        ("a while", None),
    ],
)
def test_durations(raw: str, want: tuple[int, str] | None) -> None:
    assert parse_duration(raw) == want


def test_clause_text_comes_from_the_document() -> None:
    doc = ir(BASE)
    texts = {b["block_id"]: b["text"] for b in doc["blocks"]}
    for hits in find_clauses(sentences(doc["blocks"])).values():
        for h in hits:
            assert all(t in texts[i] for i, t in h.sentence.pieces)


# ---------------------------------------------------------------- with a model


def by_reading(req: LLMRequest) -> dict[str, Any]:
    """A model that finds the notice period in whatever part it is given."""
    out = empty_answer(req.schema)
    for block, words in (("p1_b0005", "ninety (90) days"), ("p2_b0011", "thirty (30) days")):
        if words in req.user:
            out["fields"]["renewal_notice_days"] = {
                "value": words,
                "status": "found",
                "evidence": [{"block_id": block, "quote": words}, {"block_id": "invented", "quote": "x"}],
            }
    return out


def test_llm_reads_parts_separately_and_merges_like_the_rules() -> None:
    client = FakeClient(by_reading)
    doc = ir(BASE, AMENDMENT_1)
    ext = LLMSections(client, "fake-1").extract(doc, "contract")
    first, second = client.requests  # one request per part, each with its own text only
    assert "is: agreement" in first.system and "ninety" in first.user
    assert "is: amendment" in second.system and "ninety" not in second.user
    f = ext.fields["renewal_notice_days"]
    assert f.value == "thirty (30) days" and [e.block_id for e in f.evidence] == ["p2_b0011"]
    assert f.origin is not None and f.origin["replaces"]["value"] == "ninety (90) days"
    assert ext.info["calls"] == 2 and ext.fields["parties"].value == []
    assert validate(ext, doc).fields["renewal_notice_days"].value == 30


def test_chunks_hold_every_block_once() -> None:
    part = split_parts(ir([(str(i), f"{i}. " + FILLER * 4) for i in range(1, 120)]))[0]
    got = chunks(part)
    assert [b for c in got for b in c] == part.blocks and len(got) > 2
    assert all(sum(len(b["text"]) for b in c) <= CHUNK_CHARS for c in got)
