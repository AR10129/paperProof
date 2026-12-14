"""Deleting a document removes its files and every word of it, whatever was going on at the time."""

from __future__ import annotations

import json
from typing import Any

import psycopg
import pytest

from paperproof_worker import queue
from paperproof_worker.main import Worker
from paperproof_worker.stages.understand import ExtractStage
from tests.test_classify import INVOICE, ir
from tests.test_understand_integration import Env, isolated  # noqa: F401 - fixture

pytestmark = pytest.mark.integration
SECRET = "Zebulon Quartermain"
TEXT_TABLES = (
    "documents jobs audit_log pages sub_documents extractions line_items flags reviews eval_cases "
    "chunks questions citations webhook_deliveries llm_calls"
)


def give_files(e: Env) -> None:
    """The blob of Env, with the keys the pipeline uses and the calls that deleting needs."""
    blob: Any = e.blob
    blob.list = lambda prefix: [k for k in blob.objects if k.startswith(prefix)]
    blob.delete = lambda key: blob.objects.pop(key, None)
    e.raw = f"tenant/{e.tenant}/documents/{e.doc}/raw"  # type: ignore[attr-defined]
    blob.objects[e.raw] = SECRET.encode()  # type: ignore[attr-defined]
    e.admin.execute(
        "UPDATE documents SET raw_key = %s, original_filename = %s WHERE id = %s",
        (e.raw, f"{SECRET}.pdf", e.doc),  # type: ignore[attr-defined]
    )


def as_app(e: Env, sql: str, *args: Any) -> Any:
    with psycopg.connect(e.db_url, autocommit=True) as c:
        c.execute("SET ROLE pp_app")
        with c.transaction():
            c.execute("SELECT set_config('app.tenant_id', %s, true)", (e.tenant,))
            return c.execute(sql, args).fetchone()


def delete(e: Env, doc: str | None = None) -> bool:
    sql = "SELECT delete_document(%s, 'requested', 'user', 'usr_1', NULL)"
    return bool(as_app(e, sql, doc or e.doc)[0])


def run(e: Env, types: tuple[str, ...] = ("retention",)) -> None:
    cfg = queue_config(e, types)
    w = Worker(cfg, e.blob)  # type: ignore[arg-type]
    w.ctx.isolated = e.isolated
    with psycopg.connect(e.db_url, autocommit=True) as conn:
        conn.execute("SET ROLE pp_app")
        while job := queue.claim(conn, "w-test", types):
            w.process(conn, job)


def queue_config(e: Env, types: tuple[str, ...]) -> Any:
    from paperproof_worker.config import Config

    return Config(e.db_url, "mem://", "x", "x", "x", "w-test", types)


def everything(e: Env) -> str:
    out = []
    for t in TEXT_TABLES.split():
        rows = e.admin.execute(f"SELECT to_jsonb(x)::text FROM {t} x WHERE tenant_id = %s", (e.tenant,))
        out += [r[0] for r in rows]
    return "\n".join(out)


@pytest.fixture
def processed(db_url, admin_conn, isolated):  # noqa: F811
    e = Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-40") + f"\nCustomer: {SECRET}"))
    give_files(e)
    e.run()
    admin_conn.execute(
        """INSERT INTO audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id, after)
           SELECT %s, 'user', 'usr_1', 'review.edit', 'extraction', x.id, %s
             FROM extractions x JOIN sub_documents s ON s.id = x.sub_document_id
            WHERE s.document_id = %s LIMIT 1""",
        (e.tenant, json.dumps({"value": SECRET}), e.doc),
    )
    for q, scope in ((f"q1_{e.doc}", {}), (f"q2_{e.doc}", {"document_ids": [e.doc]})):  # q1 cites, q2 asks
        admin_conn.execute(
            """INSERT INTO questions (id, tenant_id, actor_type, actor_id, question, scope, status, answer)
               VALUES (%s, %s, 'user', 'u', 'Who is the customer?', %s, 'answered', %s)""",
            (q, e.tenant, json.dumps(scope), SECRET),
        )
    admin_conn.execute(
        """INSERT INTO citations (question_id, citation_no, tenant_id, document_id, sub_document_id, quote,
                                  places, score)
           SELECT %s, 1, tenant_id, document_id, id, %s, '[]', 1 FROM sub_documents
            WHERE document_id = %s""",
        (f"q1_{e.doc}", SECRET, e.doc),
    )
    return e


def test_nothing_is_left(processed):
    e = processed
    assert SECRET in everything(e) and len(e.blob.objects) >= 4
    ir_key = e.input["ir_key"]  # Env keeps it outside the document's folder
    assert delete(e) and not delete(e)  # a second click is not an error
    run(e)
    assert SECRET not in everything(e) and "INV-40" not in everything(e)
    assert [k for k in e.blob.objects if k != ir_key] == []
    d = e.document()
    assert (d["status"], d["original_filename"], d["ir_key"]) == ("deleted", "", None)
    log = [r["action"] for r in e.rows("SELECT action FROM audit_log WHERE target_id = %s ORDER BY id")]
    assert log[-2:] == ["document.delete", "document.purged"]


def test_the_same_file_can_come_back(processed):
    e = processed
    sha = e.document()["sha256"]
    delete(e)
    run(e)
    e.admin.execute(
        """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key)
           VALUES (%s, %s, %s, 'x', 'application/pdf', 1, 'y')""",
        (e.doc + "b", e.tenant, sha),
    )


def test_a_file_shared_with_a_live_document_stays(processed):
    e = processed
    shared = f"tenant/{e.tenant}/raw/abc"
    e.blob.objects[shared] = b"x"
    e.admin.execute("UPDATE documents SET raw_key = %s WHERE id = %s", (shared, e.doc))
    e.admin.execute(
        """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key)
           VALUES (%s, %s, %s, 'x', 'application/pdf', 1, %s)""",
        (e.doc + "b", e.tenant, "f" * 64, shared),
    )
    delete(e)
    run(e)
    assert shared in e.blob.objects and e.document()["status"] == "deleted"


def test_a_document_deleted_while_it_is_read(db_url, admin_conn, isolated, monkeypatch):  # noqa: F811
    """The running stage finishes, but no next stage starts, and the files wait for it."""
    e = Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-41")))
    give_files(e)
    real = ExtractStage.run
    seen: dict[str, Any] = {}

    def deleted_meanwhile(self: Any, job: Any, ctx: Any) -> Any:
        assert delete(e)
        run(e)
        seen["raw file"] = e.raw in e.blob.objects
        return real(self, job, ctx)

    monkeypatch.setattr(ExtractStage, "run", deleted_meanwhile)
    e.run()
    assert seen == {"raw file": True}
    jobs = {r["type"]: r["status"] for r in e.rows("SELECT type, status FROM jobs WHERE document_id = %s")}
    assert jobs == {"classify": "succeeded", "extract": "succeeded", "validate": "cancelled"}
    admin_conn.execute("UPDATE jobs SET run_after = now() WHERE tenant_id = %s", (e.tenant,))
    run(e)
    assert e.document()["status"] == "deleted"
    assert e.blob.list(f"tenant/{e.tenant}/") == []


@pytest.mark.parametrize(
    ("age", "status", "goes"),
    [
        (29, "finalized", False),
        (31, "finalized", True),
        (31, "needs_review", False),
        (38, "needs_review", True),
    ],
)
def test_the_retention_period(db_url, admin_conn, isolated, age, status, goes):  # noqa: F811
    e = Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-42")))
    give_files(e)
    admin_conn.execute(
        "UPDATE documents SET status = %s, created_at = now() - make_interval(days => %s) WHERE id = %s",
        (status, age, e.doc),
    )
    admin_conn.execute(
        """INSERT INTO questions (id, tenant_id, actor_type, actor_id, question, created_at)
           VALUES (%s, %s, 'user', 'u', %s, now() - make_interval(days => %s))""",
        (f"q_{e.doc}", e.tenant, SECRET, age),
    )
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("SET ROLE pp_app")
        queue.expire_documents(conn)
    run(e)
    assert (e.document()["status"] == "deleted") == goes
    left = admin_conn.execute("SELECT count(*) FROM questions WHERE tenant_id = %s", (e.tenant,)).fetchone()
    assert left[0] == (1 if age <= 30 else 0)


def test_nobody_deletes_for_another_tenant(processed, db_url, admin_conn, isolated):  # noqa: F811
    other = Env(db_url, admin_conn, isolated, ir(INVOICE.format(no="INV-43")))
    assert not delete(other, processed.doc)
    with pytest.raises(psycopg.errors.RaiseException, match="is not deleted"):
        as_app(other, "SELECT purge_document(%s)", processed.doc)
    with pytest.raises(psycopg.errors.RaiseException, match="is not deleted"):  # nor a live one
        as_app(processed, "SELECT purge_document(%s)", processed.doc)
    assert processed.document()["status"] != "deleted"
