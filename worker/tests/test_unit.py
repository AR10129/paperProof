import random

import pytest

from paperproof_worker.backoff import CAP_S, delay_seconds
from paperproof_worker.errors import StageError
from paperproof_worker.queue import Job
from paperproof_worker.stages.base import StageContext, idempotency_key
from paperproof_worker.stages.preflight import PreflightStage

# Same inputs as api/internal/queue/queue_test.go TestIdempotencyKeyMatchesWorker.
GO_PARITY_KEY = "feddba572b02050b980995ef877085dd6d3abb3563308299cdaa4b8f559082d3"


def test_idempotency_key_matches_go():
    assert idempotency_key("preflight", "1", "doc_1", "abc") == GO_PARITY_KEY


def test_backoff_bounds():
    rng = random.Random(1)
    for attempt in range(1, 40):
        d = delay_seconds(attempt, rng=rng)
        assert 0 <= d <= min(CAP_S, 5 * 2 ** (attempt - 1))
    with pytest.raises(ValueError):
        delay_seconds(0)


class FakeBlob:
    def __init__(self, objects):
        self.objects = objects

    def get(self, key, max_bytes):
        data = self.objects[key]
        if len(data) > max_bytes:
            raise ValueError("too big")
        return data


def make_job(**inp):
    return Job(
        id="job_1",
        tenant_id="ten_1",
        document_id="doc_1",
        type="preflight",
        attempts=1,
        max_attempts=5,
        lease_seconds=300,
        input=inp,
        versions={},
        traceparent=None,
        started_at=None,
    )


def test_preflight_verifies_checksum():
    data = b"%PDF-1.4 hello"
    import hashlib

    sha = hashlib.sha256(data).hexdigest()
    ctx = StageContext(blob=FakeBlob({"k": data}))  # type: ignore[arg-type]
    res = PreflightStage().run(make_job(raw_key="k", sha256=sha), ctx)
    assert res.doc_status == "preflighted"
    assert res.output == {"verified_sha256": sha, "bytes": len(data)}


def test_preflight_checksum_mismatch_is_terminal():
    ctx = StageContext(blob=FakeBlob({"k": b"x"}))  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="k", sha256="0" * 64), ctx)
    assert ei.value.code == "checksum_mismatch" and not ei.value.retryable


def test_preflight_missing_object_is_retryable():
    ctx = StageContext(blob=FakeBlob({}))  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="missing", sha256="0" * 64), ctx)
    assert ei.value.retryable


def test_preflight_too_large_is_terminal():
    ctx = StageContext(blob=FakeBlob({"k": b"xx"}), max_object_bytes=1)  # type: ignore[arg-type]
    with pytest.raises(StageError) as ei:
        PreflightStage().run(make_job(raw_key="k", sha256="0" * 64), ctx)
    assert ei.value.doc_status == "failed_limits"
