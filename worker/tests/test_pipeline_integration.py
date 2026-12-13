"""preflight -> parse through the real queue, RLS and stages (DB + tools).

Object storage is in-memory; everything else is the production code path.
"""

from __future__ import annotations

import hashlib
import json
import shutil

import psycopg
import pytest
from psycopg.rows import dict_row
from ulid import ULID

from bakeoff import synth
from paperproof_worker import queue
from paperproof_worker.config import Config
from paperproof_worker.isolate import Isolated
from paperproof_worker.main import Worker
from paperproof_worker.stages.base import ProcessingConfig

pytestmark = [
    pytest.mark.integration,
    pytest.mark.tools,
    pytest.mark.skipif(
        not all(shutil.which(t) for t in ("qpdf", "tesseract")), reason="qpdf/tesseract missing"
    ),
]


class MemBlob:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}

    def get(self, key: str, max_bytes: int) -> bytes:
        data = self.objects[key]
        if len(data) > max_bytes:
            raise ValueError("too big")
        return data

    def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = data


@pytest.fixture(scope="module")
def isolated():
    iso = Isolated(rlimit_as_mb=0)
    yield iso
    iso.kill()


def setup_doc(admin: psycopg.Connection, blob: MemBlob, data: bytes, mime: str = "application/pdf"):
    tid, did = f"ten_{ULID()}", f"doc_{ULID()}"
    sha = hashlib.sha256(data).hexdigest()
    raw_key = f"tenant/{tid}/raw/{sha}"
    blob.put(raw_key, data, mime)
    admin.execute("INSERT INTO tenants (id, name) VALUES (%s, 't')", (tid,))
    admin.execute("INSERT INTO tenant_settings (tenant_id) VALUES (%s)", (tid,))
    admin.execute(
        """INSERT INTO documents (id, tenant_id, sha256, original_filename, mime, size_bytes, raw_key)
           VALUES (%s, %s, %s, 'x', %s, %s, %s)""",
        (did, tid, sha, mime, len(data), raw_key),
    )
    admin.execute(
        """INSERT INTO jobs (id, tenant_id, document_id, type, idempotency_key, input)
           VALUES (%s, %s, %s, 'preflight', %s, %s)""",
        (
            f"job_{ULID()}",
            tid,
            did,
            f"pf-{did}",
            json.dumps({"raw_key": raw_key, "sha256": sha, "mime": mime}),
        ),
    )
    return tid, did


def make_worker(db_url: str, blob: MemBlob, isolated: Isolated) -> Worker:
    cfg = Config(
        database_url=db_url,
        s3_endpoint="mem://",
        s3_access_key="x",
        s3_secret_key="x",
        s3_bucket="x",
        worker_id="w-test",
        job_types=("preflight", "parse"),
        proc=ProcessingConfig(parser="pymupdf-tesseract"),
    )
    w = Worker(cfg, blob)  # type: ignore[arg-type]
    w.ctx.isolated = isolated
    return w


def drain(worker: Worker, db_url: str, max_jobs: int = 5) -> None:
    with psycopg.connect(db_url, autocommit=True) as conn:
        conn.execute("SET ROLE pp_app")
        for _ in range(max_jobs):
            job = queue.claim(conn, "w-test", ("preflight", "parse"))
            if job is None:
                return
            worker.process(conn, job)


def doc_row(admin: psycopg.Connection, did: str) -> dict:
    cur = admin.cursor(row_factory=dict_row)
    cur.execute("SELECT * FROM documents WHERE id = %s", (did,))
    row = cur.fetchone()
    assert row
    return row


def test_pdf_flows_to_parsed_with_pages_and_ir(db_url, admin_conn, isolated):
    blob = MemBlob()
    spec = synth.invoice(31, n_items=5, pages=2)
    _tid, did = setup_doc(admin_conn, blob, synth.render_native(spec))
    drain(make_worker(db_url, blob, isolated), db_url)

    doc = doc_row(admin_conn, did)
    assert doc["status"] == "parsed", doc["status_reason"]
    assert doc["page_count"] == 2 and doc["language"] == "en" and doc["ir_version"] == "1.0"
    pages = admin_conn.execute(
        "SELECT page_no, page_kind, image_key FROM pages WHERE document_id = %s ORDER BY page_no", (did,)
    ).fetchall()
    assert [(p[0], p[1]) for p in pages] == [(1, "native_text"), (2, "native_text")]
    assert all(p[2] in blob.objects for p in pages)
    ir = json.loads(blob.objects[doc["ir_key"]])
    assert ir["document_id"] == did and any(len(t["page_nos"]) == 2 for t in ir["tables"])
    jobs = admin_conn.execute(
        "SELECT type, status FROM jobs WHERE document_id = %s ORDER BY created_at", (did,)
    ).fetchall()
    # classify waits for its own stage (test_understand_integration); this worker runs only the first two.
    assert jobs == [("preflight", "succeeded"), ("parse", "succeeded"), ("classify", "queued")]


def test_foreign_language_is_terminal(db_url, admin_conn, isolated):
    blob = MemBlob()
    _tid, did = setup_doc(admin_conn, blob, synth.render_native(synth.foreign("de")))
    drain(make_worker(db_url, blob, isolated), db_url)
    doc = doc_row(admin_conn, did)
    assert doc["status"] == "failed_unsupported_language"
    assert "'de'" in doc["status_reason"]


def test_encrypted_pdf_fails_preflight_without_parse(db_url, admin_conn, isolated):
    blob = MemBlob()
    _tid, did = setup_doc(admin_conn, blob, synth.encrypted_pdf("pw"))
    drain(make_worker(db_url, blob, isolated), db_url)
    doc = doc_row(admin_conn, did)
    assert doc["status"] == "failed_encrypted"
    types = [
        r[0] for r in admin_conn.execute("SELECT type FROM jobs WHERE document_id = %s", (did,)).fetchall()
    ]
    assert types == ["preflight"]


def test_preflight_rerun_is_idempotent(db_url, admin_conn, isolated):
    """A re-delivered preflight (crash after commit-less run) upserts pages and
    does not enqueue a second parse job."""
    blob = MemBlob()
    tid, did = setup_doc(admin_conn, blob, synth.render_native(synth.contract(32, pages=2)))
    worker = make_worker(db_url, blob, isolated)
    drain(worker, db_url)
    admin_conn.execute(
        """INSERT INTO jobs (id, tenant_id, document_id, type, idempotency_key, input)
           SELECT %s, tenant_id, document_id, type, idempotency_key || '-again', input
           FROM jobs WHERE document_id = %s AND type = 'preflight'""",
        (f"job_{ULID()}", did),
    )
    drain(worker, db_url)
    n_pages = admin_conn.execute("SELECT count(*) FROM pages WHERE document_id = %s", (did,)).fetchone()
    n_parse = admin_conn.execute(
        "SELECT count(*) FROM jobs WHERE document_id = %s AND type = 'parse'", (did,)
    ).fetchone()
    assert n_pages == (2,) and n_parse == (1,)
    assert tid


def test_same_file_in_two_tenants_both_parse(db_url, admin_conn, isolated):
    """The parse idempotency key is global: identical normalized PDFs in two
    documents must not dedupe each other's parse job."""
    blob = MemBlob()
    data = synth.render_native(synth.contract(33, pages=1))
    _t1, d1 = setup_doc(admin_conn, blob, data)
    _t2, d2 = setup_doc(admin_conn, blob, data)
    drain(make_worker(db_url, blob, isolated), db_url, max_jobs=8)
    assert doc_row(admin_conn, d1)["status"] == "parsed"
    assert doc_row(admin_conn, d2)["status"] == "parsed"
