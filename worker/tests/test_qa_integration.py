"""Index and qa jobs on a real database: hybrid search, scope, tenants, failures."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest
from psycopg.rows import dict_row
from ulid import ULID

from paperproof_worker import queue
from paperproof_worker.qa import answer
from paperproof_worker.stages import ask
from tests import test_understand_integration as u
from tests.test_classify import CONTRACT, INVOICE, RECEIPT, ir
from tests.test_qa import FakeModels

pytestmark = pytest.mark.integration
isolated = u.isolated


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    monkeypatch.setattr(ask, "load_models", FakeModels)
    monkeypatch.setattr(u, "TYPES", (*u.TYPES, "index", "qa"))


def put_question(e: u.Env, text: str, tenant: str | None = None, **scope: Any) -> dict[str, Any]:
    qid = f"qst_{ULID()}"
    tenant = tenant or e.tenant
    e.admin.execute(
        """INSERT INTO questions (id, tenant_id, actor_type, actor_id, question, scope)
           VALUES (%s, %s, 'user', 'usr_1', %s, %s)""",
        (qid, tenant, text, json.dumps(scope)),
    )
    e.admin.execute(
        "INSERT INTO jobs (id, tenant_id, type, idempotency_key, input) VALUES (%s, %s, 'qa', %s, %s)",
        (f"job_{ULID()}", tenant, qid, json.dumps({"question_id": qid})),
    )
    e.run()
    with e.admin.cursor(row_factory=dict_row) as cur:
        row = cur.execute("SELECT * FROM questions WHERE id = %s", (qid,)).fetchone()
        assert row
        sql = "SELECT * FROM citations WHERE question_id = %s ORDER BY citation_no"
        row["citations"] = cur.execute(sql, (qid,)).fetchall()
    return row


def test_a_document_is_indexed_and_answers(db_url, admin_conn, isolated):
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-77"), CONTRACT, RECEIPT))
    e.run()
    d = e.document()
    assert d["index_status"] == "ready" and d["status"] == "needs_review"
    q = put_question(e, "Which number, on the Invoice No?", document_ids=[e.doc])
    (c, *_) = q["citations"]
    assert q["status"] == "answered" and q["answer"] == "INV" and "INV-77" in c["quote"]
    blocks = {b["block_id"]: b for b in json.loads(next(iter(e.blob.objects.values())))["blocks"]}
    for p in c["places"]:
        assert blocks[p["block_id"]]["page_no"] == p["page"] and blocks[p["block_id"]]["text"] in c["quote"]

    nothing = put_question(e, "Who won the football cup?")
    assert nothing["status"] == "not_found" and nothing["citations"] == []

    # Only in the part of the file that has the wanted type.
    assert put_question(e, "Invoice No?", doc_type="receipt")["status"] == "not_found"
    # By what was extracted.
    assert put_question(e, "Invoice No?", counterparty="globex")["status"] == "answered"
    assert put_question(e, "Invoice No?", counterparty="Nobody & Sons")["status"] == "not_found"
    e.admin.execute(
        """UPDATE extractions SET value = '"Pat Doe for Senate"', status = 'found'
            WHERE tenant_id = %s AND field = 'advertiser_name'""",
        (e.tenant,),
    )
    assert put_question(e, "Invoice No?", counterparty="pat doe")["status"] == "answered"
    assert (
        put_question(e, "Invoice No?", date_from="2024-05-01", date_to="2024-05-31")["status"] == "answered"
    )
    assert put_question(e, "Invoice No?", date_from="2024-06-01")["status"] == "not_found"


def test_a_number_that_is_not_there_is_not_found(db_url, admin_conn, isolated, monkeypatch):
    monkeypatch.setattr(answer, "field_for", lambda doc_type, question: "subtotal")
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-7788")))
    e.run()
    assert put_question(e, "Subtotal of INV-7788, the subtotal?")["answer"] == "60.00"
    assert put_question(e, "Subtotal of INV-7799, the subtotal?")["status"] == "not_found"


@pytest.mark.parametrize(
    "text", ["who is it", "'); DROP TABLE chunks; --", r"a\'b & | ! :* <-> (c)", "?", "%s %(q)s"]
)
def test_any_text_is_a_question(db_url, admin_conn, isolated, text):
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-3"), CONTRACT))
    e.run()
    assert put_question(e, text)["status"] in ("answered", "not_found")


def test_another_tenant_finds_nothing(db_url, admin_conn, isolated):
    a = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-1")))
    a.run()
    b = u.Env(db_url, admin_conn, isolated, ir(CONTRACT))
    b.run()
    assert put_question(b, "Invoice No?")["status"] == "not_found"
    assert put_question(b, "Invoice No?", document_ids=[a.doc])["status"] == "not_found"
    with psycopg.connect(db_url, autocommit=True) as c:
        c.execute("SET ROLE pp_app")
        with queue.tenant_tx(c, b.tenant) as cur:
            for t in ("chunks", "questions", "citations"):
                cur.execute(f"SELECT count(*) AS n FROM {t} WHERE tenant_id = %s", (a.tenant,))  # type: ignore[call-overload]
                assert cur.fetchone()["n"] == 0


def test_a_long_document_is_indexed_in_steps(db_url, admin_conn, isolated, monkeypatch):
    monkeypatch.setattr(ask, "BATCH", 1)
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-5"), CONTRACT, RECEIPT))
    e.run()
    (n,) = admin_conn.execute("SELECT count(*) FROM chunks WHERE document_id = %s", (e.doc,)).fetchone()
    (jobs,) = admin_conn.execute(
        "SELECT count(*) FROM jobs WHERE type = 'index' AND tenant_id = %s", (e.tenant,)
    ).fetchone()
    assert e.document()["index_status"] == "ready" and n == jobs >= 3


def test_a_failed_index_leaves_the_document_alone(db_url, admin_conn, isolated, monkeypatch):
    class Broken(FakeModels):
        def embed(self, texts: Any, query: bool = False) -> Any:
            raise ask.StageError("broken", "no", retryable=False)

    monkeypatch.setattr(ask, "load_models", Broken)
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-6")))
    e.run()
    assert e.document()["index_status"] == "failed" and e.document()["status"] == "needs_review"
    assert put_question(e, "Invoice No?")["status"] == "failed"


def test_a_deleted_document_is_not_quoted(db_url, admin_conn, isolated):
    e = u.Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-8")))
    e.run()
    admin_conn.execute("UPDATE documents SET deleted_at = now() WHERE id = %s", (e.doc,))
    assert put_question(e, "Invoice No?")["status"] == "not_found"
