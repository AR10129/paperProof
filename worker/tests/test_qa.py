"""Passages, quotes and refusals, with fake models: what is tested is the code around them."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pytest

from paperproof_worker.extract.types import field_names
from paperproof_worker.qa import answer as qa
from paperproof_worker.qa import fields
from paperproof_worker.qa.chunk import MAX_WORDS, chunk_document
from paperproof_worker.qa.models import EMBEDDING_DIM, LocalModels, Span, models_dir
from paperproof_worker.qa.search import Found, Scope, numbers_in
from tests.test_classify import CONTRACT, INVOICE, ir


def words(s: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", s.lower()))


class FakeModels:
    """Similar is what shares words. The answer is what follows the last word of the question."""

    def embed(self, texts: Sequence[str], query: bool = False) -> Any:
        v = np.full((len(texts), EMBEDDING_DIM), 1e-3, dtype=np.float32)
        for i, t in enumerate(texts):
            for w in words(t):
                v[i, sum(map(ord, w)) % EMBEDDING_DIM] += 1
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def rerank(self, question: str, passages: Sequence[str]) -> list[float]:
        return [float(len(words(question) & words(p))) for p in passages]

    def read(self, question: str, passages: Sequence[str]) -> list[Span]:
        key = (re.findall(r"\w+", question) or ["-"])[-1]
        out = []
        for p in passages:
            m = re.search(rf"{key}\W+(\w+)", p, re.I)
            out.append(Span(m.start(1), m.end(1), 15.0) if m else Span(0, 0, -15.0))
        return out


def found(text: str, part: str = "") -> Found:
    pieces, pos = [], 0
    for i, line in enumerate(text.split("\n")):
        place = {"block_id": f"b{i}", "page": i + 1, "bbox": [0, 0, 1, 1]}
        pieces.append({**place, "start": pos, "end": pos + len(line)})
        pos += len(line) + 1
    return Found("chk_1", "doc_1", "sub_1", "other", text, part, ["Article 9"], pieces)


def ask(monkeypatch: pytest.MonkeyPatch, question: str, *passages: Found) -> list[qa.Citation]:
    monkeypatch.setattr(qa, "search", lambda *a: list(passages))
    return qa.answer(None, question, Scope(), FakeModels())  # type: ignore[arg-type]


def test_the_weights_fit_the_wordings_and_the_extractor():
    weights = json.loads(fields.WEIGHTS.read_text(encoding="utf-8"))
    for kind, m in weights["types"].items():
        of_fields = {fields._SAME_AS.get(t, t) for t in m["topics"] if not t.startswith("-")}
        assert of_fields <= set(field_names(kind)), kind
        assert np.array(m["weights"]).shape == (EMBEDDING_DIM + 1, len(m["topics"]))
    # Asked for a field it does not know, the classifier gives the nearest one: the vendor for the advertiser.
    assert set(field_names("invoice")) - {"line_items"} <= set(weights["types"]["invoice"]["topics"])
    wordings = Path(__file__).parents[2] / "evals" / "qa" / "ways_to_ask.txt"
    if not wordings.exists():
        pytest.skip("evals/ is not in the worker image")
    sha = hashlib.sha256(wordings.read_text(encoding="utf-8").encode()).hexdigest()
    assert weights["trained_on"] == sha, "run `ppeval ask-fields --train`"


def test_topics_without_a_field_and_unsure_matches_are_left_to_the_passages(monkeypatch):
    def unit(i: int) -> Any:
        return np.eye(1, EMBEDDING_DIM, i, dtype=np.float32)[0]

    w = np.zeros((EMBEDDING_DIM + 1, 3), dtype=np.float32)
    w[0, 0] = w[1, 1] = w[2, 2] = 5
    monkeypatch.setattr(fields, "_weights", lambda: {"contract": (["term", "signing_date", "-penalty"], w)})
    assert fields.field_for("contract", unit(0)) == "term"
    assert fields.field_for("contract", unit(1)) == "effective_date"
    assert fields.field_for("contract", unit(2)) is None
    assert fields.field_for("contract", unit(9)) is None  # all the same to it
    assert fields.field_for("other", unit(0)) is None


def test_every_character_of_a_passage_has_a_place():
    doc = ir(INVOICE.format(no="INV-1"), CONTRACT)
    for c in chunk_document(doc, "contract"):
        blocks = {b["block_id"]: b["text"] for b in doc["blocks"]}
        assert c.words <= MAX_WORDS
        pos = 0
        for p in c.pieces:
            assert p.start <= pos + 1 and c.text[p.start : p.end] in blocks[p.block_id]
            pos = p.end
        assert pos == len(c.text)


def test_the_answer_is_a_sentence_of_the_document(monkeypatch):
    text = (
        "The term is two years. This Agreement is governed by the laws of Delaware. Notices are in writing."
    )
    (c,) = ask(monkeypatch, "Which state, by the laws of?", found(text))
    assert c.quote == "This Agreement is governed by the laws of Delaware." and c.highlight == "Delaware"
    assert c.quote in text and [p["page"] for p in c.places] == [1]


def test_only_the_blocks_of_the_quote_are_cited(monkeypatch):
    (c,) = ask(monkeypatch, "What is the total?", found("Invoice 12\nTotal 72.00\nThank you"))
    assert c.quote == "Total 72.00" and [p["block_id"] for p in c.places] == ["b1"]


@pytest.mark.parametrize(
    ("text", "quote"),
    [
        ("Seller: Acme\nInvoice No: X\nTotal 5", "Invoice No: X"),
        ("It ends. Sent to Acme Inc. Attn X by mail; The rest.", "Sent to Acme Inc. Attn X by mail;"),
        ("1. Term. The term of\nthis contract is X years.\nNext.", "The term of\nthis contract is X years."),
        ("one long line with X in it", "one long line with X in it"),
        ('He said "go." X is next.', "X is next."),
    ],
)
def test_where_a_quote_begins_and_ends(text, quote):
    at = text.index("X")
    a, z = qa.quote_around(text, at, at + 1)
    assert text[a:z] == quote


def test_numbers_that_must_be_in_the_document():
    q = "In 2024, what is the total of invoice F223, order 4500123 or RE-2024/17, due in 30 days?"
    assert numbers_in(q) == ["f223", "4500123", "re-2024/17"]


@pytest.mark.parametrize(
    ("asked", "left"),
    [
        ("What is the total of invoice F223?", "What is the total?"),
        ("Who pays? In invoice no. 45001.", "Who pays?"),
        ("What is the due date?", "What is the due date?"),
    ],
)
def test_the_number_of_the_document_is_not_the_question(asked, left):
    assert qa.without_numbers(asked) == left


def test_no_support_is_no_answer(monkeypatch):
    assert ask(monkeypatch, "Who won the cup?", found("The term is two years.")) == []
    assert ask(monkeypatch, "Who won the cup?") == []


def test_a_heading_is_not_an_answer(monkeypatch):
    """The models see the heading of the part; it is not printed in the passage, so it has no place."""
    assert ask(monkeypatch, "What is the exhibit?", found("Two years.", part="Exhibit B")) == []


def row(**kw: Any) -> dict[str, Any]:
    e = {
        "block_id": "b7",
        "page": 2,
        "bbox": [0, 0, 9, 9],
        "quote": "Total due 72.00",
        "grounding_score": 100.0,
    }
    base = {"field": "total_amount", "value": {"amount": "72.00", "currency": "GBP"}, "raw_value": "72.00",
            "final_value": None, "final_source": None, "evidence": [e], "origin": None}  # fmt: skip
    return {**base, **kw}


def test_an_extracted_value_is_cited_with_its_evidence():
    c = qa.cite_field(found("x"), row(), 1.0)
    assert c and (c.highlight, c.quote, c.field) == ("72.00", "Total due 72.00", "total_amount")
    assert c.places == [{"block_id": "b7", "page": 2, "bbox": [0, 0, 9, 9]}]


def test_a_corrected_value_needs_evidence_that_holds_it():
    def corrected(amount: str) -> dict[str, Any]:
        return row(final_source="human", final_value={"amount": amount, "currency": "GBP"})

    assert qa.cite_field(found("x"), corrected("72.00"), 1.0)  # accepted
    assert qa.cite_field(found("x"), corrected("77.00"), 1.0) is None
    assert qa.cite_field(found("x"), row(final_source="human"), 1.0) is None  # "not present"


def test_evidence_that_does_not_hold_the_quote_is_no_evidence():
    bad = [{**row()["evidence"][0], "grounding_score": 40.0}]
    assert qa.cite_field(found("x"), row(evidence=bad), 1.0) is None


def test_a_quote_without_a_place_is_dropped():
    f = found("Total 72.00")
    assert qa.cite(Found(**{**vars(f), "pieces": []}), 6, 8, 1.0) is None


@pytest.mark.skipif(not (models_dir() / "reader.safetensors").exists(), reason="Q&A models not here")
class TestRealModels:
    models = property(lambda self: LocalModels(Path(models_dir())))

    def test_they_find_and_refuse(self):
        m = self.models
        a = "This Agreement shall be governed by the laws of the State of Delaware."
        b = "The Supplier shall deliver the goods within thirty days."
        v = m.embed([a, b])
        q = m.embed(["Which law applies?"], query=True)[0]
        assert v.shape == (2, EMBEDDING_DIM) and v[0] @ q > v[1] @ q
        ranked = m.rerank("Which law applies?", [a, b])
        assert ranked[0] > ranked[1]
        yes, no = m.read("Which state's law governs the agreement?", [a, b])
        assert "Delaware" in a[yes.start : yes.end] and yes.score > 0 > no.score

    def test_the_numpy_reader_is_the_published_model(self):
        """Same numbers as the library the model was made with."""
        torch = pytest.importorskip("torch")
        tf = pytest.importorskip("transformers")
        from safetensors.torch import load_file

        from paperproof_worker.qa.models import BertReader, load_safetensors

        path = models_dir() / "reader.safetensors"
        cfg = tf.BertConfig(hidden_size=384, num_hidden_layers=12, num_attention_heads=12,
                            intermediate_size=1536)  # fmt: skip
        ref = tf.BertForQuestionAnswering(cfg).eval()
        missing = ref.load_state_dict(load_file(path), strict=False).missing_keys
        assert not [k for k in missing if "position_ids" not in k]
        ids, types = [101, 2029, 2375, 102, 1996, 4277, 1997, 8452, 6611, 102], [0] * 4 + [1] * 6
        with torch.no_grad():
            out = ref(torch.tensor([ids]), token_type_ids=torch.tensor([types]))
        start, end = BertReader(load_safetensors(path)).logits(ids, types)
        assert np.allclose(start, out.start_logits[0].numpy(), atol=1e-3)
        assert np.allclose(end, out.end_logits[0].numpy(), atol=1e-3)
