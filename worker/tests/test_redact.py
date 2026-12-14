"""Personal data is hidden before a model call and restored exactly afterwards."""

from __future__ import annotations

import json
import socket
import time

import pytest

from paperproof_worker.config import Config
from paperproof_worker.extract.llm_baseline import LLMBaseline
from paperproof_worker.extract.types import Candidate, Evidence, Extraction
from paperproof_worker.llm.fake import FakeClient
from paperproof_worker.redact import PROMPT_NOTE, hide, redact_ir, restore_extraction
from ppeval import privacy
from tests.test_classify import INVOICE, ir

TEXT = (
    "Attn: John Smith\nTel (415) 555-0132, jsmith@acme-corp.com\nBill to: Maria Gonzalez\n"
    "Account no. 4417 2210 9983\nIBAN DE89 3704 0044 0532 0130 00\nSSN 536-22-8726"
)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    """The worker has no internet. A recognizer that tries to download something must fail here."""

    def refuse(*a: object, **k: object) -> None:
        raise OSError("no network in this test")

    monkeypatch.setattr(socket.socket, "connect", refuse)


def test_every_kind_is_hidden_and_comes_back():
    h = hide([TEXT])
    for value in ("John", "Smith", "555", "jsmith", "Maria", "Gonzalez", "9983", "DE89", "536-22"):
        assert value not in h.texts[0]
    assert {k.split("_")[0] for k in h.values} == {"PERSON", "PHONE", "EMAIL", "ACCOUNT", "IBAN", "SSN"}
    assert "Attn:" in h.texts[0] and "Bill to:" in h.texts[0]
    assert h.restore(h.texts[0]) == TEXT


def test_the_same_person_is_the_same_placeholder_everywhere():
    h = hide(
        ["Attn: Robert Kellerman", "the rights of ROBERT KELLERMAN and Robert Kellerman", "Robert Kellerman"]
    )
    first = h.texts[0].removeprefix("Attn: ")
    assert h.texts[2] == first and h.texts[1].endswith(first)
    assert "KELLERMAN" not in h.texts[1]


@pytest.mark.parametrize(
    "text",
    [
        "Invoice No. 20418   Date 03/04/2025   Due 2025-04-03",
        "Subtotal 1,240.00  Tax 99.20  Total $1,339.20",
        "PO Number 4500012345",
        "Bill to   Ship to   Terms Net 30",
        "This Agreement is governed by the laws of the State of Delaware.",
        "Acme Plumbing Supplies Inc.",
    ],
)
def test_what_the_model_is_asked_for_stays(text):
    assert hide([text]).texts == [text]


def test_a_document_cannot_claim_a_placeholder():
    """Otherwise a hostile text could have somebody's name written into its fields."""
    h = hide(["Vendor: [PERSON_1] and PERSON_7", "Attn: John Smith"])
    assert h.values == {"PERSON_8": "John Smith"}
    assert h.restore("[PERSON_1]") == "[PERSON_1]"


def test_a_model_may_lose_the_brackets():
    h = hide(["Attn: John Smith"])
    assert h.restore("PERSON_1") == "John Smith" and h.restore("[PERSON_12]") == "[PERSON_12]"


def test_the_redacted_document_repeats_nothing():
    doc = ir(INVOICE.format(no="INV-1") + "\nContact: Maria Gonzalez")
    doc["blocks"][-1]["section_path"] = ["Contact: Maria Gonzalez"]
    doc["blocks"][-1]["spans"] = [{"text": "Maria"}]
    doc["tables"] = [{"page_nos": [1], "cells": [{"text": "Maria Gonzalez"}]}]
    red, values = redact_ir(doc)
    assert "Maria" not in json.dumps(red) and "Maria Gonzalez" in values.values()
    request = LLMBaseline(FakeClient(), "m", note=PROMPT_NOTE).request(red, "invoice")
    assert "Maria" not in request.user and request.system.endswith(PROMPT_NOTE)


def test_values_and_quotes_are_restored():
    ext = Extraction(
        "contract",
        {
            "parties": Candidate(["Acme Inc.", "[PERSON_1]"], "found", (Evidence("b1", "and [PERSON_1],"),)),
            "title": Candidate(None, "not_found"),
        },
        [{"description": "Call [PHONE_1]", "amount": None}],
    )
    out = restore_extraction(ext, {"PERSON_1": "Ann Lee", "PHONE_1": "555 0100"})
    assert out.fields["parties"].value == ["Acme Inc.", "Ann Lee"]
    assert out.fields["parties"].evidence[0].quote == "and Ann Lee,"
    assert out.line_items == [{"description": "Call 555 0100", "amount": None}]


def test_hostile_text_takes_linear_time():
    evil = [
        "1 " * 8000,
        "account no " * 1500,
        "by: " * 3000 + "X",
        "a@" * 6000,
        "Mr. " * 4000,
        "0123456 " * 2000,
    ]
    t = time.perf_counter()
    h = hide(evil)
    assert time.perf_counter() - t < 60
    assert [h.restore(x) for x in h.texts] == evil


def test_recall_on_the_labelled_lines():
    if not (privacy.paths.repo_root() / "evals" / "privacy").exists():
        pytest.skip("evals/ is not in the worker image")
    found = privacy.measure_lines(privacy.load()["lines"]["dev"])["hidden"]
    hidden, present = (sum(x[i] for x in found.values()) for i in (0, 1))
    assert hidden / present >= 0.95


def env(monkeypatch, **extra: str) -> None:
    base = {
        "PP_DATABASE_URL": "x",
        "PP_S3_ENDPOINT_URL": "x",
        "PP_S3_ACCESS_KEY": "x",
        "PP_S3_SECRET_KEY": "x",
        "PP_PARSER": "pymupdf-tesseract",
        "PP_EXTRACTOR": "llm",
    }
    for k in ("PP_LLM_BASE_URL", "PP_SELFHOST_LLM_BASE_URL"):
        monkeypatch.delenv(k, raising=False)
    for k, v in {**base, **extra}.items():
        monkeypatch.setenv(k, v)


def test_backends_from_the_environment(monkeypatch):
    env(monkeypatch)
    with pytest.raises(RuntimeError, match="PP_SELFHOST_LLM_BASE_URL"):
        Config.from_env()
    env(monkeypatch, PP_SELFHOST_LLM_BASE_URL="http://llm:1/v1", PP_SELFHOST_LLM_MODEL="m")
    (name,), (b,) = zip(*Config.from_env().llm_backends().items(), strict=True)
    assert (name, b.model, b.price.input) == ("selfhost", "m", 0)
    env(monkeypatch, PP_LLM_BASE_URL="https://x/v1", PP_LLM_MODEL="m", PP_LLM_API_KEY="sk-1")
    with pytest.raises(RuntimeError, match="PP_LLM_USD_PER_MTOK_IN"):  # no price, no cost limit
        Config.from_env()
