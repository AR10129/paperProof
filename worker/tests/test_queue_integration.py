"""Queue behaviour against real Postgres (edge cases #27, #28 and RLS)."""

from __future__ import annotations

import threading

import psycopg
import pytest
from ulid import ULID

from paperproof_worker import queue
from paperproof_worker.errors import LostLease, StageError
from paperproof_worker.queue import NextJob

pytestmark = pytest.mark.integration


def make_tenant(admin: psycopg.Connection) -> str:
    tid = f"ten_{ULID()}"
    admin.execute("INSERT INTO tenants (id, name) VALUES (%s, 't')", (tid,))
    admin.execute("INSERT INTO tenant_settings (tenant_id) VALUES (%s)", (tid,))
    return tid


def make_doc(admin: psycopg.Connection, tid: str) -> str:
    did = f"doc_{ULID()}"
    admin.execute(
        """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key)
           VALUES (%s, %s, %s, 'a.pdf', 'application/pdf', 10, 'k')""",
        (did, tid, ULID().hex.ljust(64, "0")[:64]),
    )
    return did


def make_job(
    admin: psycopg.Connection,
    tid: str,
    did: str,
    *,
    jtype: str = "testjob",
    max_attempts: int = 5,
    lease: int = 300,
) -> str:
    jid = f"job_{ULID()}"
    admin.execute(
        """INSERT INTO jobs (id, tenant_id, document_id, type, idempotency_key, max_attempts, lease_seconds)
           VALUES (%s, %s, %s, %s, %s, %s, %s)""",
        (jid, tid, did, jtype, jid, max_attempts, lease),
    )
    return jid


def job_row(admin: psycopg.Connection, jid: str) -> dict:
    cur = admin.cursor(row_factory=psycopg.rows.dict_row)
    cur.execute("SELECT * FROM jobs WHERE id = %s", (jid,))
    row = cur.fetchone()
    assert row
    return row


def test_concurrent_claims_never_share_a_job(db_url, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jobs = {make_job(admin_conn, tid, did, jtype="race") for _ in range(20)}
    claimed: list[str] = []
    lock = threading.Lock()

    def worker(n: int) -> None:
        with psycopg.connect(db_url, autocommit=True) as c:
            c.execute("SET ROLE pp_app")
            while (j := queue.claim(c, f"w{n}", ("race",))) is not None:
                with lock:
                    claimed.append(j.id)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(claimed) == sorted(jobs)  # every job exactly once


def test_complete_enqueues_next_job_idempotently(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="c1")
    job = queue.claim(app_conn, "w", ("c1",))
    assert job and job.id == jid
    nxt = NextJob(type="c2", idempotency_key=f"next-{jid}")
    queue.complete(
        app_conn,
        job,
        "w",
        output={"ok": True},
        duration_ms=5,
        doc_status="preflighted",
        doc_fields={"page_count": 3},
        next_jobs=[nxt, nxt],
    )
    row = job_row(admin_conn, jid)
    assert row["status"] == "succeeded" and row["output"] == {"ok": True} and row["locked_by"] is None
    n = admin_conn.execute(
        "SELECT count(*) FROM jobs WHERE idempotency_key = %s", (f"next-{jid}",)
    ).fetchone()
    assert n == (1,)
    doc = admin_conn.execute("SELECT status, page_count FROM documents WHERE id = %s", (did,)).fetchone()
    assert doc == ("preflighted", 3)


def test_expired_lease_is_reaped_and_stale_worker_cannot_commit(app_conn, admin_conn, db_url):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="crash", lease=1)
    job = queue.claim(app_conn, "crashed-worker", ("crash",))
    assert job
    admin_conn.execute("UPDATE jobs SET locked_at = now() - interval '10 seconds' WHERE id = %s", (jid,))
    assert queue.reap(app_conn) >= 1
    assert job_row(admin_conn, jid)["status"] == "queued"
    # A new worker takes it; the crashed worker's late result must be rejected.
    with psycopg.connect(db_url, autocommit=True) as c2:
        c2.execute("SET ROLE pp_app")
        again = queue.claim(c2, "new-worker", ("crash",))
        assert again and again.id == jid and again.attempts == 2
        with pytest.raises(LostLease):
            queue.complete(app_conn, job, "crashed-worker", output={}, duration_ms=1, doc_status=None)
        queue.complete(c2, again, "new-worker", output={"by": "new"}, duration_ms=1, doc_status=None)
    assert job_row(admin_conn, jid)["output"] == {"by": "new"}


def test_reaper_dead_letters_when_out_of_attempts(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="dl", max_attempts=1, lease=1)
    assert queue.claim(app_conn, "w", ("dl",))
    admin_conn.execute("UPDATE jobs SET locked_at = now() - interval '10 seconds' WHERE id = %s", (jid,))
    queue.reap(app_conn)
    assert job_row(admin_conn, jid)["status"] == "dead"


def test_fail_retryable_requeues_with_backoff_then_dead(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="flaky", max_attempts=2)
    err = StageError("storage_unavailable", "boom", retryable=True)
    job = queue.claim(app_conn, "w", ("flaky",))
    assert job
    assert queue.fail(app_conn, job, "w", err, duration_ms=1) == "queued"
    row = job_row(admin_conn, jid)
    assert row["run_after"] >= row["finished_at"] and row["error"]["code"] == "storage_unavailable"
    admin_conn.execute("UPDATE jobs SET run_after = now() WHERE id = %s", (jid,))
    job = queue.claim(app_conn, "w", ("flaky",))
    assert job and job.attempts == 2
    assert queue.fail(app_conn, job, "w", err, duration_ms=1) == "dead"
    doc = admin_conn.execute("SELECT status, status_reason FROM documents WHERE id = %s", (did,)).fetchone()
    assert doc[0] == "failed_stage" and "storage_unavailable" in doc[1]


def test_fail_terminal_sets_document_status(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    make_job(admin_conn, tid, did, jtype="enc")
    job = queue.claim(app_conn, "w", ("enc",))
    assert job
    err = StageError("encrypted", "PDF is password protected", retryable=False, doc_status="failed_encrypted")
    assert queue.fail(app_conn, job, "w", err, duration_ms=1) == "failed"
    assert admin_conn.execute("SELECT status FROM documents WHERE id = %s", (did,)).fetchone() == (
        "failed_encrypted",
    )


def test_rls_isolates_tenants(app_conn, admin_conn):
    t1, t2 = make_tenant(admin_conn), make_tenant(admin_conn)
    d1, d2 = make_doc(admin_conn, t1), make_doc(admin_conn, t2)
    with queue.tenant_tx(app_conn, t1) as cur:
        cur.execute("SELECT id FROM documents")
        seen = {r["id"] for r in cur.fetchall()}
    assert d1 in seen and d2 not in seen
    # No tenant set → nothing visible.
    with app_conn.transaction(), app_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM documents")
        assert cur.fetchone() == (0,)
    # Cannot write rows for another tenant.
    with pytest.raises(psycopg.errors.InsufficientPrivilege), queue.tenant_tx(app_conn, t1) as cur:
        cur.execute(
            """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key)
               VALUES (%s, %s, %s, 'x', 'application/pdf', 1, 'k')""",
            (f"doc_{ULID()}", t2, "a" * 64),
        )


def test_audit_log_is_append_only_for_app(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    with queue.tenant_tx(app_conn, tid) as cur:
        cur.execute(
            """INSERT INTO audit_log (tenant_id, actor_type, actor_id, action, target_type, target_id)
               VALUES (%s, 'system', 'test', 'x', 'y', 'z')""",
            (tid,),
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), queue.tenant_tx(app_conn, tid) as cur:
        cur.execute("DELETE FROM audit_log WHERE tenant_id = %s", (tid,))


def test_every_table_has_rls(admin_conn):
    rows = admin_conn.execute(
        """SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
           WHERE n.nspname = 'public' AND c.relkind = 'r'
             AND NOT (c.relrowsecurity AND c.relforcerowsecurity)"""
    ).fetchall()
    assert rows == [], f"tables without forced RLS: {rows}"


def test_reaper_dead_letter_fails_the_document(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="oom", max_attempts=1, lease=1)
    job = queue.claim(app_conn, "w", ("oom",))
    assert job
    queue.set_document_status(app_conn, job, "w", "preflighting")
    admin_conn.execute("UPDATE jobs SET locked_at = now() - interval '10 seconds' WHERE id = %s", (jid,))
    queue.reap(app_conn)
    row = job_row(admin_conn, jid)
    assert row["status"] == "dead" and row["error"]["retryable"] is False and row["finished_at"]
    status, reason = admin_conn.execute(
        "SELECT status, status_reason FROM documents WHERE id = %s", (did,)
    ).fetchone()
    assert status == "failed_stage" and "lease_expired" in reason


def test_reaper_requeue_leaves_document_status_alone(app_conn, admin_conn):
    tid = make_tenant(admin_conn)
    did = make_doc(admin_conn, tid)
    jid = make_job(admin_conn, tid, did, jtype="crash1", max_attempts=3, lease=1)
    job = queue.claim(app_conn, "w", ("crash1",))
    assert job
    queue.set_document_status(app_conn, job, "w", "preflighting")
    admin_conn.execute("UPDATE jobs SET locked_at = now() - interval '10 seconds' WHERE id = %s", (jid,))
    queue.reap(app_conn)
    assert job_row(admin_conn, jid)["status"] == "queued"
    assert admin_conn.execute("SELECT status FROM documents WHERE id = %s", (did,)).fetchone() == (
        "preflighting",
    )


def test_security_definer_functions_pin_search_path_with_pg_temp_last(admin_conn):
    rows = admin_conn.execute(
        """SELECT p.proname, p.proconfig FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace
           WHERE n.nspname = 'public' AND p.prosecdef"""
    ).fetchall()
    assert {r[0] for r in rows} == {
        "auth_api_key",
        "auth_session",
        "auth_users_by_email",
        "claim_job",
        "claim_webhook_deliveries",
        "reap_expired_jobs",
    }
    for name, config in rows:
        sp = next(c for c in config if c.startswith("search_path="))
        assert sp.replace(" ", "").endswith(",pg_temp"), (name, sp)


def test_temp_table_cannot_shadow_api_keys(app_conn, admin_conn):
    """A pp_app session's temp table must not hijack the auth lookup."""
    with app_conn.transaction():
        app_conn.execute(
            """CREATE TEMP TABLE api_keys ON COMMIT DROP AS
               SELECT 'key_forged'::text id, 'ten_victim'::text tenant_id, decode('00', 'hex') key_hash,
                      1000 rate_limit_per_min, NULL::timestamptz revoked_at, 'forged00'::text prefix"""
        )
        assert app_conn.execute("SELECT * FROM auth_api_key('forged00')").fetchall() == []
